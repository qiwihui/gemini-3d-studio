"""Encode PNG frame sequence (and optional 48 kHz WAV) to MP4 and verify with ffprobe."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def build_ffmpeg_command(
    frames_dir: Path,
    pattern: str,
    out_mp4: Path,
    fps: int = 24,
    audio_wav: Optional[Path] = None,
    crf: int = 18,
    start_number: int = 1,
) -> List[str]:
    """Construct an ffmpeg command using -n so existing outputs are never overwritten."""
    cmd = [
        "ffmpeg",
        "-n",
        "-framerate",
        str(fps),
        "-start_number",
        str(start_number),
        "-i",
        str(frames_dir / pattern),
    ]
    if audio_wav is not None:
        cmd.extend(["-i", str(audio_wav)])
    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            str(crf),
            "-movflags",
            "+faststart",
        ]
    )
    if audio_wav is not None:
        cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest"])
    cmd.append(str(out_mp4))
    return cmd


def verify_ffprobe_payload(
    payload: Dict[str, object],
    expected_fps: int = 24,
    expected_frames: Optional[int] = None,
    require_audio: bool = False,
    expected_sample_rate: int = 48000,
    expected_channels: int = 2,
) -> Tuple[bool, List[str]]:
    """Validate ffprobe JSON output against studio delivery requirements."""
    errors: List[str] = []
    streams = payload.get("streams", [])
    if not isinstance(streams, list):
        return False, ["ffprobe payload missing streams list"]

    video_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), None)

    if video_stream is None:
        errors.append("missing video stream")
    else:
        if video_stream.get("codec_name") != "h264":
            errors.append(f"unexpected video codec: {video_stream.get('codec_name')}")
        if video_stream.get("pix_fmt") != "yuv420p":
            errors.append(f"unexpected pixel format: {video_stream.get('pix_fmt')}")
        rate = str(video_stream.get("r_frame_rate", ""))
        if rate != f"{expected_fps}/1":
            errors.append(f"unexpected frame rate: {rate} (expected {expected_fps}/1)")
        if expected_frames is not None:
            nb_raw = video_stream.get("nb_frames")
            try:
                nb = int(nb_raw)  # type: ignore[arg-type]
                if nb != expected_frames:
                    errors.append(f"frame count mismatch: got {nb}, expected {expected_frames}")
            except Exception:
                errors.append(f"missing or invalid nb_frames: {nb_raw}")

    if require_audio:
        if audio_stream is None:
            errors.append("missing required audio stream")
        else:
            sr = int(audio_stream.get("sample_rate", 0))
            ch = int(audio_stream.get("channels", 0))
            if sr != expected_sample_rate:
                errors.append(f"unexpected audio sample_rate: {sr} (expected {expected_sample_rate})")
            if ch != expected_channels:
                errors.append(f"unexpected audio channels: {ch} (expected {expected_channels})")

    return (len(errors) == 0), errors


def probe_mp4(mp4_path: Path) -> Dict[str, object]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(mp4_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Encode PNG sequence to MP4 and verify via ffprobe.")
    parser.add_argument("--frames-dir", type=Path, required=True)
    parser.add_argument("--pattern", default="frame_%04d.png")
    parser.add_argument("--audio", type=Path, default=None)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--start-number", type=int, default=1)
    parser.add_argument("--crf", type=int, default=18)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expected-frames", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    cmd = build_ffmpeg_command(
        frames_dir=args.frames_dir,
        pattern=args.pattern,
        out_mp4=args.out,
        fps=args.fps,
        audio_wav=args.audio,
        crf=args.crf,
        start_number=args.start_number,
    )
    if args.dry_run:
        print(json.dumps({"command": cmd}, indent=2))
        return 0

    if args.out.exists():
        print(f"ERROR: output file already exists ({args.out}). Version it (e.g. _v2.mp4) instead of overwriting.", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(cmd, check=True)

    payload = probe_mp4(args.out)
    expected_frames = args.expected_frames
    if expected_frames is None:
        pngs = sorted(args.frames_dir.glob("*.png"))
        expected_frames = len(pngs) if pngs else None
    ok, errors = verify_ffprobe_payload(
        payload,
        expected_fps=args.fps,
        expected_frames=expected_frames,
        require_audio=args.audio is not None,
    )
    if not ok:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"VERIFIED: {args.out} ({expected_frames} frames @ {args.fps} fps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
