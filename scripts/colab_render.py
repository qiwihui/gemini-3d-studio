"""Orchestrate remote Blender renders on Google Colab GPUs via `colab` CLI."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
WORKER_SCRIPT = Path(__file__).resolve().parent / "colab_blender_worker.py"
REMOTE_JOB_DIR = "/content/gemini_3d_job"
SUPPORTED_GPUS = ("T4", "L4", "G4", "A100", "H100")

RunnerFn = Callable[[List[str]], subprocess.CompletedProcess]


def compute_chunks(start: int, end: int, chunk_size: int) -> List[Tuple[int, int]]:
    """Split inclusive [start, end] frame range into deterministic sub-ranges."""
    if start > end:
        raise ValueError(f"start ({start}) must be <= end ({end})")
    if chunk_size <= 0:
        raise ValueError(f"chunk_size ({chunk_size}) must be > 0")
    chunks: List[Tuple[int, int]] = []
    cur = start
    while cur <= end:
        hi = min(end, cur + chunk_size - 1)
        chunks.append((cur, hi))
        cur = hi + 1
    return chunks


def colab_cmd(
    auth: str,
    subargs: Sequence[str],
    config_path: Optional[str] = None,
) -> List[str]:
    """Build a `colab` argv list with global flags strictly before the subcommand."""
    cmd = ["colab", f"--auth={auth}"]
    if config_path:
        cmd.extend(["--config", config_path])
    cmd.extend(subargs)
    return cmd


def _default_runner(cmd: List[str]) -> subprocess.CompletedProcess:
    print(f"$ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, check=True)


def _pack_scene_bundle(scene_path: Path, bundle_path: Path) -> str:
    scene_path = scene_path.resolve()
    if not scene_path.is_file():
        raise FileNotFoundError(f"Scene script not found: {scene_path}")
    scene_dir = scene_path.parent
    with tarfile.open(bundle_path, "w:gz") as tf:
        for item in sorted(scene_dir.rglob("*")):
            if item.is_file() and "__pycache__" not in item.parts and not item.name.endswith(".pyc"):
                tf.add(item, arcname=str(item.relative_to(scene_dir)))
    return scene_path.name


def _extract_archive(archive_path: Path, out_dir: Path) -> List[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted: List[str] = []
    with tarfile.open(archive_path, "r:gz") as tf:
        tf.extractall(out_dir)
        extracted = [m.name for m in tf.getmembers() if m.isfile()]
    return extracted


def _write_prepare_script(tmp_dir: Path) -> Path:
    prep_script = tmp_dir / "prepare_job_dir.py"
    prep_script.write_text(
        "import os\n"
        f"os.makedirs({REMOTE_JOB_DIR!r}, exist_ok=True)\n"
        f"print('[colab] prepared {REMOTE_JOB_DIR}', flush=True)\n",
        encoding="utf-8",
    )
    return prep_script


def build_single_plan(args: argparse.Namespace) -> Dict[str, object]:
    passes = [p.strip() for p in args.passes.split(",") if p.strip()]
    config = {
        "scene_script": Path(args.scene).name,
        "passes": passes,
        "frame": args.frame,
        "start": args.frame,
        "end": args.frame,
        "samples": args.samples,
        "width": args.width,
        "height": args.height,
        "blender_version": args.blender_version,
        "generate_audio": False,
    }
    commands = [
        colab_cmd(args.auth, ["new", "-s", args.session, "--gpu", args.gpu], args.config),
        colab_cmd(args.auth, ["exec", "-s", args.session, "-f", "<prepare_job_dir.py>"], args.config),
        colab_cmd(args.auth, ["upload", "-s", args.session, "<scene_bundle.tar.gz>", f"{REMOTE_JOB_DIR}/scene_bundle.tar.gz"], args.config),
        colab_cmd(args.auth, ["upload", "-s", args.session, "<job_config.json>", f"{REMOTE_JOB_DIR}/job_config.json"], args.config),
        colab_cmd(args.auth, ["exec", "-s", args.session, "--timeout", str(args.exec_timeout), "-f", str(WORKER_SCRIPT)], args.config),
        colab_cmd(args.auth, ["download", "-s", args.session, f"{REMOTE_JOB_DIR}/output.tar.gz", "<output.tar.gz>"], args.config),
    ]
    if not args.keep_session:
        commands.append(colab_cmd(args.auth, ["stop", "-s", args.session], args.config))
    return {"mode": "single", "gpu": args.gpu, "session": args.session, "out": str(args.out), "config": config, "commands": commands}


def build_render_plan(args: argparse.Namespace) -> Dict[str, object]:
    chunks = compute_chunks(args.start, args.end, args.chunk)
    commands = [
        colab_cmd(args.auth, ["new", "-s", args.session, "--gpu", args.gpu], args.config),
        colab_cmd(args.auth, ["exec", "-s", args.session, "-f", "<prepare_job_dir.py>"], args.config),
        colab_cmd(args.auth, ["upload", "-s", args.session, "<scene_bundle.tar.gz>", f"{REMOTE_JOB_DIR}/scene_bundle.tar.gz"], args.config),
    ]
    chunk_configs = []
    for idx, (c_start, c_end) in enumerate(chunks):
        cfg = {
            "scene_script": Path(args.scene).name,
            "passes": [args.render_pass],
            "frame": None,
            "start": c_start,
            "end": c_end,
            "samples": args.samples,
            "width": args.width,
            "height": args.height,
            "blender_version": args.blender_version,
            "generate_audio": bool(args.audio and idx == 0),
        }
        chunk_configs.append(cfg)
        commands.extend(
            [
                colab_cmd(args.auth, ["upload", "-s", args.session, f"<job_config_{c_start}_{c_end}.json>", f"{REMOTE_JOB_DIR}/job_config.json"], args.config),
                colab_cmd(args.auth, ["exec", "-s", args.session, "--timeout", str(args.exec_timeout), "-f", str(WORKER_SCRIPT)], args.config),
                colab_cmd(args.auth, ["download", "-s", args.session, f"{REMOTE_JOB_DIR}/output.tar.gz", f"<output_{c_start}_{c_end}.tar.gz>"], args.config),
            ]
        )
    if not args.keep_session:
        commands.append(colab_cmd(args.auth, ["stop", "-s", args.session], args.config))
    return {
        "mode": "render",
        "gpu": args.gpu,
        "session": args.session,
        "out": str(args.out),
        "chunks": chunks,
        "chunk_configs": chunk_configs,
        "commands": commands,
    }


def execute_single(args: argparse.Namespace, runner: RunnerFn = _default_runner) -> int:
    plan = build_single_plan(args)
    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    scene_path = Path(args.scene)
    if not scene_path.is_absolute():
        scene_path = ROOT / scene_path
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir

    session_created = False
    try:
        with tempfile.TemporaryDirectory(prefix="gemini3d_single_") as tmp:
            tmp_dir = Path(tmp)
            bundle = tmp_dir / "scene_bundle.tar.gz"
            config_file = tmp_dir / "job_config.json"
            output_tar = tmp_dir / "output.tar.gz"
            prep_script = _write_prepare_script(tmp_dir)
            config = dict(plan["config"])
            config["scene_script"] = _pack_scene_bundle(scene_path, bundle)
            config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")

            if not args.reuse_session:
                runner(colab_cmd(args.auth, ["new", "-s", args.session, "--gpu", args.gpu], args.config))
                session_created = True
            runner(colab_cmd(args.auth, ["exec", "-s", args.session, "-f", str(prep_script)], args.config))
            runner(colab_cmd(args.auth, ["upload", "-s", args.session, str(bundle), f"{REMOTE_JOB_DIR}/scene_bundle.tar.gz"], args.config))
            runner(colab_cmd(args.auth, ["upload", "-s", args.session, str(config_file), f"{REMOTE_JOB_DIR}/job_config.json"], args.config))
            runner(colab_cmd(args.auth, ["exec", "-s", args.session, "--timeout", str(args.exec_timeout), "-f", str(WORKER_SCRIPT)], args.config))
            runner(colab_cmd(args.auth, ["download", "-s", args.session, f"{REMOTE_JOB_DIR}/output.tar.gz", str(output_tar)], args.config))
            if output_tar.is_file():
                _extract_archive(output_tar, out_dir)
    finally:
        if session_created and not args.keep_session:
            runner(colab_cmd(args.auth, ["stop", "-s", args.session], args.config))
    return 0


def execute_render(args: argparse.Namespace, runner: RunnerFn = _default_runner) -> int:
    plan = build_render_plan(args)
    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    scene_path = Path(args.scene)
    if not scene_path.is_absolute():
        scene_path = ROOT / scene_path
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir

    chunks: List[Tuple[int, int]] = plan["chunks"]  # type: ignore[assignment]
    session_created = False
    try:
        with tempfile.TemporaryDirectory(prefix="gemini3d_render_") as tmp:
            tmp_dir = Path(tmp)
            bundle = tmp_dir / "scene_bundle.tar.gz"
            prep_script = _write_prepare_script(tmp_dir)
            scene_name = _pack_scene_bundle(scene_path, bundle)

            if not args.reuse_session:
                runner(colab_cmd(args.auth, ["new", "-s", args.session, "--gpu", args.gpu], args.config))
                session_created = True
            runner(colab_cmd(args.auth, ["exec", "-s", args.session, "-f", str(prep_script)], args.config))
            runner(colab_cmd(args.auth, ["upload", "-s", args.session, str(bundle), f"{REMOTE_JOB_DIR}/scene_bundle.tar.gz"], args.config))

            for idx, (c_start, c_end) in enumerate(chunks):
                cfg = dict(plan["chunk_configs"][idx])  # type: ignore[index]
                cfg["scene_script"] = scene_name
                cfg_file = tmp_dir / f"job_config_{c_start}_{c_end}.json"
                out_tar = tmp_dir / f"output_{c_start}_{c_end}.tar.gz"
                cfg_file.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
                runner(colab_cmd(args.auth, ["upload", "-s", args.session, str(cfg_file), f"{REMOTE_JOB_DIR}/job_config.json"], args.config))
                runner(colab_cmd(args.auth, ["exec", "-s", args.session, "--timeout", str(args.exec_timeout), "-f", str(WORKER_SCRIPT)], args.config))
                runner(colab_cmd(args.auth, ["download", "-s", args.session, f"{REMOTE_JOB_DIR}/output.tar.gz", str(out_tar)], args.config))
                if out_tar.is_file():
                    _extract_archive(out_tar, out_dir)
    finally:
        if session_created and not args.keep_session:
            runner(colab_cmd(args.auth, ["stop", "-s", args.session], args.config))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Colab GPU render orchestrator for Gemini 3D Studio.")
    parser.add_argument("--auth", choices=["adc", "oauth2"], default=os.environ.get("COLAB_AUTH", "adc"))
    parser.add_argument("--config", default=None, help="Optional isolated colab sessions config path.")
    parser.add_argument("--exec-timeout", type=int, default=0, help="Inactivity timeout in seconds passed to 'colab exec --timeout' (0 for no limit).")
    parser.add_argument("--dry-run", action="store_true", help="Print planned commands without calling Colab.")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("probe", help="Check Colab identity, active sessions, and compute-unit usage.")

    p_stop = sub.add_parser("stop", help="Stop a running Colab session.")
    p_stop.add_argument("--session", default="gemini-3d")

    p_single = sub.add_parser("single", help="Render one alignment frame across passes.")
    p_single.add_argument("--scene", default="examples/first-shot/build_ball_scene.py")
    p_single.add_argument("--frame", type=int, default=50)
    p_single.add_argument("--passes", default="clay,wireframe,materials,final")
    p_single.add_argument("--samples", type=int, default=32)
    p_single.add_argument("--width", type=int, default=1920)
    p_single.add_argument("--height", type=int, default=1080)
    p_single.add_argument("--gpu", choices=SUPPORTED_GPUS, default="T4")
    p_single.add_argument("--session", default="gemini-3d")
    p_single.add_argument("--blender-version", default="4.5.3")
    p_single.add_argument("--out", default="renders/first-shot/preview_f0050")
    p_single.add_argument("--reuse-session", action="store_true")
    p_single.add_argument("--keep-session", action="store_true")

    p_render = sub.add_parser("render", help="Render a frame sequence in chunks.")
    p_render.add_argument("--scene", default="examples/first-shot/build_ball_scene.py")
    p_render.add_argument("--start", type=int, default=1)
    p_render.add_argument("--end", type=int, default=120)
    p_render.add_argument("--chunk", type=int, default=60)
    p_render.add_argument("--pass", dest="render_pass", choices=["clay", "wireframe", "materials", "final", "breakdown"], default="breakdown")
    p_render.add_argument("--samples", type=int, default=64)
    p_render.add_argument("--width", type=int, default=1920)
    p_render.add_argument("--height", type=int, default=1080)
    p_render.add_argument("--gpu", choices=SUPPORTED_GPUS, default="L4")
    p_render.add_argument("--session", default="gemini-3d")
    p_render.add_argument("--blender-version", default="4.5.3")
    p_render.add_argument("--audio", action="store_true")
    p_render.add_argument("--out", default="renders/first-shot")
    p_render.add_argument("--reuse-session", action="store_true")
    p_render.add_argument("--keep-session", action="store_true")

    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "probe":
        cmds = [
            colab_cmd(args.auth, ["whoami"], args.config),
            colab_cmd(args.auth, ["sessions"], args.config),
            colab_cmd(args.auth, ["usage"], args.config),
        ]
        if args.dry_run:
            print(json.dumps({"mode": "probe", "commands": cmds}, indent=2))
            return 0
        for cmd in cmds:
            _default_runner(cmd)
        return 0
    if args.command == "stop":
        cmd = colab_cmd(args.auth, ["stop", "-s", args.session], args.config)
        if args.dry_run:
            print(json.dumps({"mode": "stop", "commands": [cmd]}, indent=2))
            return 0
        _default_runner(cmd)
        return 0
    if args.command == "single":
        return execute_single(args)
    if args.command == "render":
        return execute_render(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
