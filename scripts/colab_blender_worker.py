"""Worker executed on a Google Colab VM via `colab exec -f`.

Reads `/content/gemini_3d_job/job_config.json`, unpacks `scene_bundle.tar.gz`,
locates or installs Blender 4.5.x, renders the requested pass/frame range, writes
`render_report.json`, and packs outputs into `/content/gemini_3d_job/output.tar.gz`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

DEFAULT_BLENDER_VERSION = "4.5.3"
JOB_DIR = Path("/content/gemini_3d_job")
DRIVE_BLENDER_BIN = Path("/content/drive/MyDrive/gemini-3d-studio/blender/blender")
LOCAL_BLENDER_DIR = Path("/content/tools/blender")


def resolve_blender_download_url(version: str = DEFAULT_BLENDER_VERSION) -> str:
    """Return official Blender Linux x64 tarball URL for a given X.Y.Z version."""
    parts = version.split(".")
    major_minor = ".".join(parts[:2]) if len(parts) >= 2 else version
    return (
        f"https://download.blender.org/release/Blender{major_minor}/"
        f"blender-{version}-linux-x64.tar.xz"
    )


def estimate_sequence_seconds(elapsed_seconds: float, rendered_frames: int, total_frames: int = 120) -> float:
    """Extrapolate expected render duration for a full sequence."""
    if rendered_frames <= 0:
        return 0.0
    return round((elapsed_seconds / float(rendered_frames)) * float(total_frames), 2)


def build_blender_command(
    blender_bin: str,
    scene_script: Path,
    render_pass: str,
    out_dir: Path,
    samples: int,
    width: int,
    height: int,
    frame: Optional[int] = None,
    start: Optional[int] = None,
    end: Optional[int] = None,
    audio_out: Optional[Path] = None,
) -> List[str]:
    """Build headless Blender command line arguments."""
    cmd = [
        blender_bin,
        "-b",
        "--factory-startup",
        "--python",
        str(scene_script),
        "--",
        "--pass",
        render_pass,
        "--samples",
        str(samples),
        "--width",
        str(width),
        "--height",
        str(height),
        "--out",
        str(out_dir),
    ]
    if frame is not None:
        cmd.extend(["--frame", str(frame)])
    else:
        cmd.extend(["--start", str(start if start is not None else 1)])
        cmd.extend(["--end", str(end if end is not None else 120)])
    if audio_out is not None:
        cmd.extend(["--audio-out", str(audio_out)])
    return cmd


def _detect_gpu() -> str:
    if not shutil.which("nvidia-smi"):
        return "CPU"
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        line = proc.stdout.strip().splitlines()
        return line[0] if proc.returncode == 0 and line else "CPU"
    except Exception:
        return "CPU"


def _run_streamed(cmd: List[str]) -> None:
    """Run a command and stream combined stdout/stderr so colab exec sees live output."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        print(line, end="", flush=True)
    rc = proc.wait()
    if rc != 0:
        raise subprocess.CalledProcessError(rc, cmd)


def _ensure_blender(version: str, custom_url: Optional[str]) -> str:
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    if DRIVE_BLENDER_BIN.is_file():
        return str(DRIVE_BLENDER_BIN)
    cached_bin = LOCAL_BLENDER_DIR / "dist" / "blender"
    if cached_bin.is_file():
        return str(cached_bin)
    path_bin = shutil.which("blender")
    if path_bin:
        return path_bin

    url = custom_url or resolve_blender_download_url(version)
    LOCAL_BLENDER_DIR.parent.mkdir(parents=True, exist_ok=True)
    archive_path = LOCAL_BLENDER_DIR.parent / "blender.tar.xz"
    print(f"[worker] downloading Blender from {url}", flush=True)
    if shutil.which("curl"):
        _run_streamed(["curl", "-fsSL", "--retry", "3", "-o", str(archive_path), url])
    else:
        urllib.request.urlretrieve(url, archive_path)
    size_mb = archive_path.stat().st_size / (1024.0 * 1024.0)
    print(f"[worker] downloaded {archive_path.name} ({size_mb:.1f} MB)", flush=True)
    if LOCAL_BLENDER_DIR.exists():
        shutil.rmtree(LOCAL_BLENDER_DIR)
    LOCAL_BLENDER_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[worker] extracting {archive_path.name}...", flush=True)
    if shutil.which("tar"):
        _run_streamed(["tar", "-xf", str(archive_path), "-C", str(LOCAL_BLENDER_DIR.parent)])
    else:
        with tarfile.open(archive_path, "r:xz") as tf:
            tf.extractall(LOCAL_BLENDER_DIR.parent)
    archive_path.unlink(missing_ok=True)
    extracted = sorted(LOCAL_BLENDER_DIR.parent.glob("blender-*-linux-x64"))
    if not extracted:
        raise RuntimeError(f"Failed to locate extracted Blender directory under {LOCAL_BLENDER_DIR.parent}")
    shutil.move(str(extracted[0]), str(LOCAL_BLENDER_DIR / "dist"))
    bin_path = LOCAL_BLENDER_DIR / "dist" / "blender"
    if not bin_path.is_file():
        raise RuntimeError(f"Blender binary missing after extract: {bin_path}")
    print(f"[worker] Blender ready at {bin_path}", flush=True)
    return str(bin_path)


def _get_blender_version(blender_bin: str) -> str:
    try:
        proc = subprocess.run([blender_bin, "--version"], capture_output=True, text=True, timeout=15, check=False)
        output = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode != 0:
            print(f"[worker] blender --version failed (rc={proc.returncode}): {output}", flush=True)
            return f"error (rc={proc.returncode}): {output}"
        lines = output.splitlines()
        return lines[0] if lines else "unknown"
    except Exception as exc:
        return f"unknown ({exc})"


def _run_job(job_dir: Path = JOB_DIR) -> Dict[str, object]:
    config_path = job_dir / "job_config.json"
    bundle_path = job_dir / "scene_bundle.tar.gz"
    if not config_path.is_file():
        raise FileNotFoundError(f"Missing job config: {config_path}")
    if not bundle_path.is_file():
        raise FileNotFoundError(f"Missing scene bundle: {bundle_path}")

    config = json.loads(config_path.read_text(encoding="utf-8"))
    scene_dir = job_dir / "scene"
    out_root = job_dir / "out"
    if scene_dir.exists():
        shutil.rmtree(scene_dir)
    if out_root.exists():
        shutil.rmtree(out_root)
    scene_dir.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)

    with tarfile.open(bundle_path, "r:gz") as tf:
        tf.extractall(scene_dir)

    scene_script = scene_dir / config["scene_script"]
    if not scene_script.is_file():
        raise FileNotFoundError(f"Scene script not found in bundle: {scene_script}")

    blender_bin = _ensure_blender(
        version=config.get("blender_version", DEFAULT_BLENDER_VERSION),
        custom_url=config.get("blender_url"),
    )
    gpu_name = _detect_gpu()
    blender_version = _get_blender_version(blender_bin)

    passes: List[str] = config.get("passes", ["final"])
    frame = config.get("frame")
    start = config.get("start", 1)
    end = config.get("end", 120)
    samples = int(config.get("samples", 32))
    width = int(config.get("width", 1920))
    height = int(config.get("height", 1080))
    generate_audio = bool(config.get("generate_audio", False))

    timings = []
    total_rendered_frames = 0
    total_elapsed = 0.0
    output_files: List[str] = []

    for idx, p in enumerate(passes):
        target_dir = out_root / p if len(passes) > 1 else out_root / "frames"
        audio_path = out_root / "audio.wav" if (generate_audio and idx == 0) else None
        cmd = build_blender_command(
            blender_bin=blender_bin,
            scene_script=scene_script,
            render_pass=p,
            out_dir=target_dir,
            samples=samples,
            width=width,
            height=height,
            frame=frame,
            start=start,
            end=end,
            audio_out=audio_path,
        )
        t0 = time.monotonic()
        print(f"[worker] running pass={p}: {' '.join(cmd)}", flush=True)
        _run_streamed(cmd)
        elapsed = round(time.monotonic() - t0, 3)
        pngs = sorted(target_dir.glob("*.png"))
        frame_count = len(pngs)
        total_rendered_frames += frame_count
        total_elapsed += elapsed
        output_files.extend(str(f.relative_to(out_root)) for f in pngs)
        if audio_path and audio_path.is_file():
            output_files.append(str(audio_path.relative_to(out_root)))
        timings.append(
            {
                "pass": p,
                "frames": frame_count,
                "elapsed_seconds": elapsed,
                "estimated_120_frames_seconds": estimate_sequence_seconds(elapsed, frame_count, 120),
            }
        )

    report: Dict[str, object] = {
        "gpu": gpu_name,
        "blender_version": blender_version,
        "samples": samples,
        "resolution": f"{width}x{height}",
        "total_rendered_frames": total_rendered_frames,
        "total_elapsed_seconds": round(total_elapsed, 3),
        "estimated_120_frames_seconds": estimate_sequence_seconds(total_elapsed, total_rendered_frames, 120),
        "timings": timings,
        "output_files": output_files,
    }
    report_path = out_root / "render_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    output_tar = job_dir / "output.tar.gz"
    with tarfile.open(output_tar, "w:gz") as tf:
        for item in sorted(out_root.rglob("*")):
            if item.is_file():
                tf.add(item, arcname=str(item.relative_to(out_root)))
    print(f"[worker] packed {output_tar} ({output_tar.stat().st_size} bytes)", flush=True)
    return report


def main() -> int:
    report = _run_job()
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
