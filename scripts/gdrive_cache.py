"""Optional Google Drive cache sync and restore CLI for Gemini 3D Studio.

Wraps the authenticated `gdrive` CLI to cache Blender Linux x64 tarballs and
shot outputs/intermediates under a Drive root folder (default: `gemini-3d-studio`).

Drive layout:
    <root>/cache/blender/blender-<version>-linux-x64.tar.xz
    <root>/cache/blender/blender-<version>-linux-x64.tar.xz.sha256
    <root>/<shot>/<cut>.mp4
    <root>/<shot>/intermediates/<shot>_<tag>_frames_audio.tar.gz
    <root>/<shot>/intermediates/manifest.json
    <root>/<shot>/intermediates/<preview_dir_name>/*.png
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT_NAME = "gemini-3d-studio"
DEFAULT_BLENDER_VERSION = "4.5.3"
FOLDER_MIME = "application/vnd.google-apps.folder"
TRANSIENT_TOKENS = (
    "ratelimitexceeded",
    "rate limit",
    "quota exceeded",
    "error 429",
    "error 500",
    "error 502",
    "error 503",
    "error 504",
    "backenderror",
    "temporarily unavailable",
)

RunnerFn = Callable[[List[str]], subprocess.CompletedProcess]


def resolve_blender_download_url(version: str = DEFAULT_BLENDER_VERSION) -> str:
    """Return official Blender Linux x64 tarball URL for an X.Y.Z version."""
    parts = version.split(".")
    major_minor = ".".join(parts[:2]) if len(parts) >= 2 else version
    return (
        f"https://download.blender.org/release/Blender{major_minor}/"
        f"blender-{version}-linux-x64.tar.xz"
    )


def blender_tar_name(version: str = DEFAULT_BLENDER_VERSION) -> str:
    """Return canonical Linux x64 Blender tarball filename."""
    return f"blender-{version}-linux-x64.tar.xz"


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute lowercase hexadecimal SHA256 digest of a local file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def write_sha256_sidecar(target_path: Path, sidecar_path: Optional[Path] = None) -> Tuple[Path, str]:
    """Write a standard `sha256sum`-compatible sidecar file and return (path, digest)."""
    digest = sha256_file(target_path)
    out = sidecar_path if sidecar_path is not None else target_path.with_name(f"{target_path.name}.sha256")
    out.write_text(f"{digest}  {target_path.name}\n", encoding="utf-8")
    return out, digest


def verify_sha256_sidecar(target_path: Path, sidecar_path: Path) -> Tuple[bool, str, str]:
    """Verify target_path digest against a `.sha256` sidecar. Returns (ok, expected, actual)."""
    raw = sidecar_path.read_text(encoding="utf-8").strip()
    if not raw:
        raise ValueError(f"Empty SHA256 sidecar: {sidecar_path}")
    expected = raw.split()[0].lower()
    actual = sha256_file(target_path).lower()
    return (actual == expected, expected, actual)


def _is_transient_error(text: str) -> bool:
    low = text.lower()
    return any(tok in low for tok in TRANSIENT_TOKENS)


def _default_runner(cmd: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def run_gdrive(
    args: Sequence[str],
    *,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
    base_delay: float = 1.5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> subprocess.CompletedProcess:
    """Invoke `gdrive` with exponential backoff on transient rate-limit / 5xx errors."""
    cmd = ["gdrive", *args]
    last_proc: Optional[subprocess.CompletedProcess] = None
    attempts = max(1, retries + 1)
    for attempt in range(attempts):
        proc = runner(cmd)
        last_proc = proc
        if proc.returncode == 0:
            return proc
        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        if attempt + 1 < attempts and _is_transient_error(combined):
            sleep_fn(base_delay * (2 ** attempt))
            continue
        raise RuntimeError(f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n{combined.strip()}")
    assert last_proc is not None
    raise RuntimeError(f"Command failed: {' '.join(cmd)}")


def _parse_json_output(proc: subprocess.CompletedProcess, context: str):
    text = (proc.stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON from gdrive during {context}: {text[:400]}") from exc


def list_folder(
    folder_id: str,
    *,
    max_results: int = 200,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
) -> List[Dict[str, object]]:
    """List direct children of a specific Drive folder with a result bound."""
    if not folder_id:
        raise ValueError("folder_id must be a non-empty Drive folder ID; refusing unbounded My Drive ls.")
    args = ["readonly", "ls", folder_id]
    if max_results > 0:
        args.extend(["--max", str(max_results)])
    args.append("--json")
    proc = run_gdrive(args, runner=runner, retries=retries)
    data = _parse_json_output(proc, "list_folder")
    return data if isinstance(data, list) else []


def _find_child(items: Sequence[Dict[str, object]], name: str, mime_type: Optional[str] = None) -> Optional[Dict[str, object]]:
    for item in items:
        if item.get("name") == name:
            if mime_type is None or item.get("mimeType") == mime_type:
                return dict(item)
    return None


def find_child_folder(
    name: str,
    parent_id: Optional[str] = None,
    *,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
) -> Optional[Dict[str, object]]:
    """Find a direct child folder by exact name using a scoped Drive search."""
    proc = run_gdrive(
        [
            "readonly",
            "search",
            "--name-exact",
            name,
            "--type",
            "folder",
            "--parent-id",
            parent_id or "root",
            "--omit-permissions",
            "--max",
            "10",
            "--json",
        ],
        runner=runner,
        retries=retries,
    )
    data = _parse_json_output(proc, f"find_child_folder {name}")
    if not isinstance(data, list):
        return None
    return _find_child(data, name, mime_type=FOLDER_MIME)


def find_folder_path(
    parts: Sequence[str],
    *,
    root_id: Optional[str] = None,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
) -> Optional[str]:
    """Resolve an existing nested Drive folder path without mutating Drive."""
    cur_id = root_id
    for part in parts:
        hit = find_child_folder(part, cur_id, runner=runner, retries=retries)
        if hit is None or not hit.get("id"):
            return None
        cur_id = str(hit["id"])
    return cur_id


def ensure_folder_path(
    parts: Sequence[str],
    *,
    root_id: Optional[str] = None,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
) -> str:
    """Resolve or create nested Drive folders and return the leaf folder ID."""
    cur_id = root_id
    for part in parts:
        hit = find_child_folder(part, cur_id, runner=runner, retries=retries)
        if hit is not None and hit.get("id"):
            cur_id = str(hit["id"])
            continue
        args = ["mutate", "mkdir", part]
        if cur_id:
            args.extend(["--parent", cur_id])
        args.append("--json")
        proc = run_gdrive(args, runner=runner, retries=retries)
        created = _parse_json_output(proc, f"mkdir {part}")
        if not isinstance(created, dict) or not created.get("id"):
            raise RuntimeError(f"gdrive mkdir '{part}' did not return an ID: {proc.stdout}")
        cur_id = str(created["id"])
    if not cur_id:
        raise ValueError("Folder path cannot be empty when root_id is None.")
    return cur_id


def _guess_mime(path: Path) -> Optional[str]:
    if path.name.endswith(".sha256"):
        return "text/plain"
    if path.name.endswith(".tar.xz"):
        return "application/x-xz"
    if path.name.endswith(".tar.gz"):
        return "application/gzip"
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed


def upsert_file(
    local_path: Path,
    parent_id: str,
    *,
    existing_items: Optional[Sequence[Dict[str, object]]] = None,
    skip_existing: bool = False,
    mime_type: Optional[str] = None,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
) -> Dict[str, object]:
    """Upload a file into parent_id, or update in-place when a same-name file already exists."""
    if not local_path.is_file():
        raise FileNotFoundError(f"Local file not found: {local_path}")
    items = list(existing_items) if existing_items is not None else list_folder(parent_id, runner=runner, retries=retries)
    hit = _find_child(items, local_path.name)
    mtype = mime_type or _guess_mime(local_path)

    if hit is not None and hit.get("id"):
        file_id = str(hit["id"])
        if skip_existing:
            return {"action": "skipped", "name": local_path.name, "id": file_id}
        args = ["mutate", "update", file_id, str(local_path)]
        if mtype:
            args.extend(["--mime-type", mtype])
        args.append("--json")
        proc = run_gdrive(args, runner=runner, retries=retries)
        res = _parse_json_output(proc, f"update {local_path.name}")
        return {"action": "updated", "name": local_path.name, "id": file_id, "result": res}

    args = ["mutate", "upload", str(local_path), "--parent", parent_id]
    if mtype:
        args.extend(["--mime-type", mtype])
    args.append("--json")
    proc = run_gdrive(args, runner=runner, retries=retries)
    res = _parse_json_output(proc, f"upload {local_path.name}")
    file_id = str(res.get("id", "")) if isinstance(res, dict) else ""
    return {"action": "uploaded", "name": local_path.name, "id": file_id, "result": res}


def download_file(
    file_id: str,
    dest_path: Path,
    *,
    runner: RunnerFn = _default_runner,
    retries: int = 3,
) -> Path:
    """Download a Drive file ID to dest_path."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    run_gdrive(["readonly", "download", file_id, "--out", str(dest_path)], runner=runner, retries=retries)
    return dest_path


def _add_tree_to_tar(tf: tarfile.TarFile, src_dir: Path, arc_prefix: str) -> int:
    count = 0
    for item in sorted(src_dir.rglob("*")):
        if not item.is_file():
            continue
        if "__pycache__" in item.parts or item.name.endswith(".pyc"):
            continue
        rel = item.relative_to(src_dir).as_posix()
        tf.add(item, arcname=f"{arc_prefix}/{rel}" if arc_prefix else rel)
        count += 1
    return count


def pack_shot_archive(
    archive_path: Path,
    *,
    frames_dir: Optional[Path] = None,
    audio_path: Optional[Path] = None,
    reports_dir: Optional[Path] = None,
    work_dir: Optional[Path] = None,
) -> Dict[str, object]:
    """Pack shot intermediates into a gzipped tar archive and return manifest metadata."""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    contents: Dict[str, object] = {}
    with tarfile.open(archive_path, "w:gz") as tf:
        if frames_dir is not None and frames_dir.is_dir():
            contents["frames"] = _add_tree_to_tar(tf, frames_dir, "frames")
        if audio_path is not None and audio_path.is_file():
            tf.add(audio_path, arcname=f"audio/{audio_path.name}")
            contents["audio"] = audio_path.name
        if reports_dir is not None and reports_dir.is_dir():
            contents["reports"] = _add_tree_to_tar(tf, reports_dir, "reports")
        if work_dir is not None and work_dir.is_dir():
            contents["work"] = _add_tree_to_tar(tf, work_dir, "work")
    if not contents:
        archive_path.unlink(missing_ok=True)
        raise ValueError("No valid frames_dir, audio_path, reports_dir, or work_dir inputs to archive.")
    return {
        "archive": archive_path.name,
        "size_bytes": archive_path.stat().st_size,
        "sha256": sha256_file(archive_path),
        "contents": contents,
    }


def extract_archive_safe(
    archive_path: Path,
    dest_dir: Path,
    *,
    overwrite: bool = False,
    allow_internal_links: bool = False,
) -> List[str]:
    """Safely extract a tar archive, blocking path traversal and existing-file overwrites."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: List[str] = []
    with tarfile.open(archive_path, "r:*") as tf:
        members = tf.getmembers()
        pending_links: List[tarfile.TarInfo] = []
        for member in members:
            member_path = (dest_root / member.name).resolve()
            if dest_root != member_path and dest_root not in member_path.parents:
                raise ValueError(f"Refusing unsafe archive member path: {member.name}")
            if member.issym() or member.islnk():
                if not allow_internal_links:
                    raise ValueError(f"Refusing link member in archive: {member.name}")
                if member.issym():
                    if Path(member.linkname).is_absolute():
                        raise ValueError(f"Refusing absolute symlink target: {member.name} -> {member.linkname}")
                    target_path = (member_path.parent / member.linkname).resolve()
                    if dest_root != target_path and dest_root not in target_path.parents:
                        raise ValueError(f"Refusing symlink escaping archive root: {member.name} -> {member.linkname}")
                else:
                    if Path(member.linkname).is_absolute():
                        raise ValueError(f"Refusing absolute hardlink target: {member.name} -> {member.linkname}")
                    target_path = (dest_root / member.linkname).resolve()
                    if dest_root not in target_path.parents:
                        raise ValueError(f"Refusing hardlink escaping archive root: {member.name} -> {member.linkname}")
                if (member_path.exists() or member_path.is_symlink()) and not overwrite:
                    raise FileExistsError(f"Refusing to overwrite existing file without --overwrite: {member_path}")
                pending_links.append(member)
                continue
            if member.isfile() and (member_path.exists() or member_path.is_symlink()) and not overwrite:
                raise FileExistsError(f"Refusing to overwrite existing file without --overwrite: {member_path}")

        for member in members:
            member_path = (dest_root / member.name).resolve()
            if member.isdir():
                member_path.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                member_path.parent.mkdir(parents=True, exist_ok=True)
                if overwrite and member_path.is_symlink():
                    member_path.unlink()
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, member_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.chmod(member_path, 0o755 if (member.mode & 0o111) else 0o644)
                extracted.append(member.name)

        for member in pending_links:
            member_path = (dest_root / member.name).resolve()
            member_path.parent.mkdir(parents=True, exist_ok=True)
            if overwrite and (member_path.exists() or member_path.is_symlink()):
                member_path.unlink()
            if member.issym():
                os.symlink(member.linkname, member_path)
            else:
                os.link((dest_root / member.linkname).resolve(), member_path)
            extracted.append(member.name)
    return extracted


def _resolve_root_prefix(args: argparse.Namespace) -> Tuple[Optional[str], List[str]]:
    if args.root_id:
        return args.root_id, []
    return None, [args.root_name]


def _resolve_local(path_str: Optional[str]) -> Optional[Path]:
    if not path_str:
        return None
    p = Path(path_str)
    return p if p.is_absolute() else (ROOT / p)


def _cmd_status(args: argparse.Namespace, runner: RunnerFn) -> int:
    if args.dry_run:
        commands: List[List[str]] = [["gdrive", "auth", "status"]]
        if not args.root_id:
            commands.append(
                [
                    "gdrive",
                    "readonly",
                    "search",
                    "--name-exact",
                    args.root_name,
                    "--type",
                    "folder",
                    "--parent-id",
                    "root",
                    "--omit-permissions",
                    "--max",
                    "10",
                    "--json",
                ]
            )
        commands.append(["gdrive", "readonly", "ls", args.root_id or "<root_id>", "--max", "200", "--json"])
        plan = {
            "mode": "status",
            "root_name": args.root_name,
            "root_id": args.root_id,
            "commands": commands,
        }
        print(json.dumps(plan, indent=2))
        return 0

    auth = run_gdrive(["auth", "status"], runner=runner, retries=args.retries)
    auth_text = "\n".join(s for s in ((auth.stdout or "").strip(), (auth.stderr or "").strip()) if s)
    base_id, prefix = _resolve_root_prefix(args)
    root_id = find_folder_path(prefix, root_id=base_id, runner=runner, retries=args.retries) if prefix else base_id
    report: Dict[str, object] = {
        "auth": auth_text,
        "root_name": args.root_name,
        "root_id": root_id,
        "blender_cache": [],
        "shots": [],
    }
    if root_id:
        top_items = list_folder(root_id, runner=runner, retries=args.retries)
        for item in top_items:
            if item.get("mimeType") == FOLDER_MIME and item.get("name") == "cache":
                if item.get("id"):
                    bl_folder = find_child_folder("blender", str(item["id"]), runner=runner, retries=args.retries)
                    if bl_folder and bl_folder.get("id"):
                        report["blender_cache"] = [
                            {"name": x.get("name"), "id": x.get("id")}
                            for x in list_folder(str(bl_folder["id"]), runner=runner, retries=args.retries)
                        ]
            elif item.get("mimeType") == FOLDER_MIME:
                report["shots"].append({"name": item.get("name"), "id": item.get("id")})  # type: ignore[union-attr]
    print(json.dumps(report, indent=2))
    return 0


def _cmd_sync_blender(args: argparse.Namespace, runner: RunnerFn) -> int:
    tar_name = blender_tar_name(args.version)
    url = resolve_blender_download_url(args.version)
    if args.dry_run:
        plan = {
            "mode": "sync-blender",
            "version": args.version,
            "tar_name": tar_name,
            "url": url,
            "drive_path": f"{args.root_name}/cache/blender/{tar_name}",
            "force": bool(args.force),
        }
        print(json.dumps(plan, indent=2))
        return 0

    base_id, prefix = _resolve_root_prefix(args)
    blender_folder_id = ensure_folder_path([*prefix, "cache", "blender"], root_id=base_id, runner=runner, retries=args.retries)
    existing = list_folder(blender_folder_id, runner=runner, retries=args.retries)
    if not args.force and _find_child(existing, tar_name) and _find_child(existing, f"{tar_name}.sha256"):
        print(json.dumps({"action": "skipped", "reason": "already cached", "tar_name": tar_name, "folder_id": blender_folder_id}, indent=2))
        return 0

    local_tar = _resolve_local(args.local_tar)
    with tempfile.TemporaryDirectory(prefix="gdrive_blender_") as tmp:
        tmp_dir = Path(tmp)
        if local_tar is not None and local_tar.is_file():
            tar_path = local_tar
        else:
            tar_path = local_tar if local_tar is not None else (tmp_dir / tar_name)
            tar_path.parent.mkdir(parents=True, exist_ok=True)
            print(f"[gdrive-cache] downloading {url} -> {tar_path}", flush=True)
            if shutil.which("curl"):
                subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(tar_path), url], check=True)
            else:
                urllib.request.urlretrieve(url, tar_path)
        sidecar_path, digest = write_sha256_sidecar(tar_path, tmp_dir / f"{tar_name}.sha256")
        r_tar = upsert_file(tar_path, blender_folder_id, existing_items=existing, runner=runner, retries=args.retries)
        r_sha = upsert_file(sidecar_path, blender_folder_id, existing_items=existing, runner=runner, retries=args.retries)
    print(json.dumps({"folder_id": blender_folder_id, "sha256": digest, "tar": r_tar, "sidecar": r_sha}, indent=2))
    return 0


def _cmd_restore_blender(args: argparse.Namespace, runner: RunnerFn) -> int:
    tar_name = blender_tar_name(args.version)
    dest_dir = _resolve_local(args.dest)
    assert dest_dir is not None
    if args.dry_run:
        plan = {
            "mode": "restore-blender",
            "version": args.version,
            "tar_name": tar_name,
            "drive_path": f"{args.root_name}/cache/blender/{tar_name}",
            "dest": str(dest_dir),
            "extract": bool(args.extract),
            "overwrite": bool(args.overwrite),
        }
        print(json.dumps(plan, indent=2))
        return 0

    base_id, prefix = _resolve_root_prefix(args)
    folder_id = find_folder_path([*prefix, "cache", "blender"], root_id=base_id, runner=runner, retries=args.retries)
    if not folder_id:
        raise FileNotFoundError(f"Drive Blender cache folder not found: {args.root_name}/cache/blender")
    items = list_folder(folder_id, runner=runner, retries=args.retries)
    tar_item = _find_child(items, tar_name)
    sha_item = _find_child(items, f"{tar_name}.sha256")
    if not tar_item or not tar_item.get("id"):
        raise FileNotFoundError(f"Cached Blender tarball not found in Drive: {tar_name}")
    if not sha_item or not sha_item.get("id"):
        raise FileNotFoundError(f"Cached Blender SHA256 sidecar not found in Drive: {tar_name}.sha256")

    tar_dest = dest_dir / tar_name
    sha_dest = dest_dir / f"{tar_name}.sha256"
    if tar_dest.exists() and not args.overwrite:
        raise FileExistsError(f"Refusing to overwrite existing file without --overwrite: {tar_dest}")

    download_file(str(sha_item["id"]), sha_dest, runner=runner, retries=args.retries)
    download_file(str(tar_item["id"]), tar_dest, runner=runner, retries=args.retries)
    ok, expected, actual = verify_sha256_sidecar(tar_dest, sha_dest)
    if not ok:
        raise RuntimeError(f"SHA256 mismatch for {tar_dest}: expected {expected}, got {actual}")

    result: Dict[str, object] = {
        "tar_path": str(tar_dest),
        "sidecar_path": str(sha_dest),
        "sha256": actual,
        "verified": True,
    }
    if args.extract:
        extract_root = dest_dir / "dist"
        if extract_root.exists():
            if not args.overwrite:
                raise FileExistsError(f"Refusing to overwrite existing directory without --overwrite: {extract_root}")
            shutil.rmtree(extract_root)
        extract_archive_safe(tar_dest, extract_root, overwrite=args.overwrite, allow_internal_links=True)
        result["extracted_to"] = str(extract_root)
    print(json.dumps(result, indent=2))
    return 0


def _cmd_push_shot(args: argparse.Namespace, runner: RunnerFn) -> int:
    mp4_path = _resolve_local(args.mp4)
    frames_dir = _resolve_local(args.frames_dir)
    audio_path = _resolve_local(args.audio)
    reports_dir = _resolve_local(args.reports_dir)
    work_dir = _resolve_local(args.work_dir)
    preview_dir = _resolve_local(args.preview_dir)
    archive_name = f"{args.shot}_{args.tag}_frames_audio.tar.gz"
    if args.dry_run:
        plan = {
            "mode": "push-shot",
            "shot": args.shot,
            "tag": args.tag,
            "drive_shot_path": f"{args.root_name}/{args.shot}",
            "mp4": str(mp4_path) if mp4_path else None,
            "archive_name": archive_name if any([frames_dir, audio_path, reports_dir, work_dir]) else None,
            "preview_dir": str(preview_dir) if preview_dir else None,
            "skip_existing": bool(args.skip_existing),
        }
        print(json.dumps(plan, indent=2))
        return 0

    base_id, prefix = _resolve_root_prefix(args)
    shot_folder_id = ensure_folder_path([*prefix, args.shot], root_id=base_id, runner=runner, retries=args.retries)
    shot_items = list_folder(shot_folder_id, runner=runner, retries=args.retries)
    summary: Dict[str, object] = {"shot": args.shot, "shot_folder_id": shot_folder_id, "uploads": []}

    if mp4_path is not None:
        res = upsert_file(mp4_path, shot_folder_id, existing_items=shot_items, skip_existing=args.skip_existing, runner=runner, retries=args.retries)
        summary["uploads"].append(res)  # type: ignore[union-attr]

    has_intermediates = any([frames_dir, audio_path, reports_dir, work_dir, preview_dir])
    if has_intermediates:
        inter_id = ensure_folder_path(["intermediates"], root_id=shot_folder_id, runner=runner, retries=args.retries)
        inter_items = list_folder(inter_id, runner=runner, retries=args.retries)
        manifest: Dict[str, object] = {"shot": args.shot, "tag": args.tag, "files": []}

        if any([frames_dir, audio_path, reports_dir, work_dir]):
            with tempfile.TemporaryDirectory(prefix="gdrive_shot_") as tmp:
                tmp_dir = Path(tmp)
                archive_path = tmp_dir / archive_name
                meta = pack_shot_archive(
                    archive_path,
                    frames_dir=frames_dir,
                    audio_path=audio_path,
                    reports_dir=reports_dir,
                    work_dir=work_dir,
                )
                res_arch = upsert_file(archive_path, inter_id, existing_items=inter_items, skip_existing=args.skip_existing, runner=runner, retries=args.retries)
                summary["uploads"].append(res_arch)  # type: ignore[union-attr]
                manifest["files"].append(meta)  # type: ignore[union-attr]

                manifest_path = tmp_dir / "manifest.json"
                manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                res_man = upsert_file(manifest_path, inter_id, existing_items=inter_items, skip_existing=False, runner=runner, retries=args.retries)
                summary["uploads"].append(res_man)  # type: ignore[union-attr]

        if preview_dir is not None and preview_dir.is_dir():
            p_folder_id = ensure_folder_path([preview_dir.name], root_id=inter_id, runner=runner, retries=args.retries)
            p_items = list_folder(p_folder_id, runner=runner, retries=args.retries)
            for png in sorted(preview_dir.glob("*.png")):
                res_png = upsert_file(png, p_folder_id, existing_items=p_items, skip_existing=args.skip_existing, runner=runner, retries=args.retries)
                summary["uploads"].append(res_png)  # type: ignore[union-attr]

    print(json.dumps(summary, indent=2))
    return 0


def _cmd_pull_shot(args: argparse.Namespace, runner: RunnerFn) -> int:
    dest_dir = _resolve_local(args.dest)
    assert dest_dir is not None
    if args.dry_run:
        plan = {
            "mode": "pull-shot",
            "shot": args.shot,
            "drive_shot_path": f"{args.root_name}/{args.shot}",
            "dest": str(dest_dir),
            "mp4_name": args.mp4_name,
            "archive_name": args.archive_name,
            "list_only": bool(args.list),
            "overwrite": bool(args.overwrite),
        }
        print(json.dumps(plan, indent=2))
        return 0

    base_id, prefix = _resolve_root_prefix(args)
    shot_id = find_folder_path([*prefix, args.shot], root_id=base_id, runner=runner, retries=args.retries)
    if not shot_id:
        raise FileNotFoundError(f"Drive shot folder not found: {args.root_name}/{args.shot}")
    shot_items = list_folder(shot_id, runner=runner, retries=args.retries)
    inter_folder = _find_child(shot_items, "intermediates", mime_type=FOLDER_MIME)
    inter_items = list_folder(str(inter_folder["id"]), runner=runner, retries=args.retries) if inter_folder and inter_folder.get("id") else []

    if args.list or (not args.mp4_name and not args.archive_name):
        print(json.dumps({"shot": args.shot, "shot_folder_id": shot_id, "top_level": shot_items, "intermediates": inter_items}, indent=2))
        return 0

    out: Dict[str, object] = {"shot": args.shot, "downloaded": []}
    if args.mp4_name:
        mp4_item = _find_child(shot_items, args.mp4_name)
        if not mp4_item or not mp4_item.get("id"):
            raise FileNotFoundError(f"MP4 not found in Drive shot folder: {args.mp4_name}")
        target = dest_dir / args.mp4_name
        if target.exists() and not args.overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file without --overwrite: {target}")
        download_file(str(mp4_item["id"]), target, runner=runner, retries=args.retries)
        out["downloaded"].append(str(target))  # type: ignore[union-attr]

    if args.archive_name:
        arch_item = _find_child(inter_items, args.archive_name)
        if not arch_item or not arch_item.get("id"):
            raise FileNotFoundError(f"Archive not found in Drive intermediates: {args.archive_name}")
        with tempfile.TemporaryDirectory(prefix="gdrive_pull_") as tmp:
            tmp_dir = Path(tmp)
            arch_path = tmp_dir / args.archive_name
            download_file(str(arch_item["id"]), arch_path, runner=runner, retries=args.retries)

            man_item = _find_child(inter_items, "manifest.json")
            verified = None
            if man_item and man_item.get("id"):
                man_path = tmp_dir / "manifest.json"
                download_file(str(man_item["id"]), man_path, runner=runner, retries=args.retries)
                man = json.loads(man_path.read_text(encoding="utf-8"))
                for entry in man.get("files", []):
                    if entry.get("archive") == args.archive_name and entry.get("sha256"):
                        actual = sha256_file(arch_path)
                        if actual.lower() != str(entry["sha256"]).lower():
                            raise RuntimeError(f"SHA256 mismatch for {args.archive_name}: expected {entry['sha256']}, got {actual}")
                        verified = actual
                        break
            extracted = extract_archive_safe(arch_path, dest_dir, overwrite=args.overwrite)
            out["downloaded"].append({"archive": args.archive_name, "verified_sha256": verified, "extracted_count": len(extracted)})  # type: ignore[union-attr]

    print(json.dumps(out, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Optional Google Drive cache sync/restore CLI for Gemini 3D Studio.")
    parser.add_argument("--root-name", default=DEFAULT_ROOT_NAME, help="Root folder name in Google Drive My Drive.")
    parser.add_argument(
        "--root-id",
        default=os.environ.get("GDRIVE_CACHE_ROOT_ID") or None,
        help="Optional explicit Google Drive root folder ID (defaults to $GDRIVE_CACHE_ROOT_ID).",
    )
    parser.add_argument("--retries", type=int, default=3, help="Retries for transient Drive rate-limit or 5xx errors.")
    parser.add_argument("--dry-run", action="store_true", help="Print planned actions without calling gdrive.")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Inspect Drive auth status, cached Blender tarballs, and shot folders.")

    p_sb = sub.add_parser("sync-blender", help="Cache Blender Linux x64 tarball and SHA256 sidecar in Drive.")
    p_sb.add_argument("--version", default=DEFAULT_BLENDER_VERSION)
    p_sb.add_argument("--local-tar", default=None, help="Optional local tarball path; downloads official release when absent.")
    p_sb.add_argument("--force", action="store_true", help="Re-upload/update even if version already exists in Drive.")

    p_rb = sub.add_parser("restore-blender", help="Download and verify cached Blender tarball from Drive.")
    p_rb.add_argument("--version", default=DEFAULT_BLENDER_VERSION)
    p_rb.add_argument("--dest", default=".cache/blender")
    p_rb.add_argument("--extract", action="store_true", help="Extract archive into <dest>/dist after SHA256 check.")
    p_rb.add_argument("--overwrite", action="store_true")

    p_ps = sub.add_parser("push-shot", help="Upload or update shot MP4, intermediate archive, manifest, and preview PNGs.")
    p_ps.add_argument("--shot", required=True)
    p_ps.add_argument("--mp4", default=None)
    p_ps.add_argument("--frames-dir", default=None)
    p_ps.add_argument("--audio", default=None)
    p_ps.add_argument("--reports-dir", default=None)
    p_ps.add_argument("--work-dir", default=None)
    p_ps.add_argument("--preview-dir", default=None)
    p_ps.add_argument("--tag", default="v1")
    p_ps.add_argument("--skip-existing", action="store_true")

    p_pl = sub.add_parser("pull-shot", help="List or restore shot MP4 and intermediate archive from Drive.")
    p_pl.add_argument("--shot", required=True)
    p_pl.add_argument("--dest", default=None)
    p_pl.add_argument("--mp4-name", default=None)
    p_pl.add_argument("--archive-name", default=None)
    p_pl.add_argument("--list", action="store_true")
    p_pl.add_argument("--overwrite", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None, runner: RunnerFn = _default_runner) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "pull-shot" and not args.dest:
        args.dest = f"renders/{args.shot}"
    if args.command == "status":
        return _cmd_status(args, runner)
    if args.command == "sync-blender":
        return _cmd_sync_blender(args, runner)
    if args.command == "restore-blender":
        return _cmd_restore_blender(args, runner)
    if args.command == "push-shot":
        return _cmd_push_shot(args, runner)
    if args.command == "pull-shot":
        return _cmd_pull_shot(args, runner)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
