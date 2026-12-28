"""Mechanical repository hygiene checks and rendered shot verification."""

from __future__ import annotations

import argparse
import json
import py_compile
import re
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES: Tuple[str, ...] = (
    ".gitignore",
    ".agents/environment.json",
    "AGENTS.md",
    "README.md",
    ".agents/skills/colab-operator/SKILL.md",
    ".agents/skills/gemini-3d-studio/SKILL.md",
    "prompts/shot-brief-template.md",
    "prompts/reviewer-prompt.md",
    "examples/first-shot/BRIEF.md",
    "examples/first-shot/build_ball_scene.py",
    "scripts/doctor.py",
    "scripts/colab_blender_worker.py",
    "scripts/colab_render.py",
    "scripts/encode_mp4.py",
    "scripts/studio_check.py",
    "scripts/test_studio_scripts.py",
)

SECRET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"Bearer\s+[0-9A-Za-z\._\-]{20,}"),
)

HARDCODED_PATH_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"/Users/[A-Za-z0-9_.\-]+/"),
    re.compile(r"/home/[A-Za-z0-9_.\-]+/"),
)

BANNED_SLOP_WORDS: Tuple[str, ...] = (
    "赋能",
    "抓手",
    "范式",
    "至关重要",
    "毋庸置疑",
    "总而言之",
)

TEXT_SUFFIXES = {".md", ".py", ".json", ".txt", ".yaml", ".yml", ".toml", ".sh"}


def check_repo_hygiene(repo_root: Path = ROOT) -> Tuple[bool, List[str]]:
    errors: List[str] = []

    for rel in REQUIRED_FILES:
        if not (repo_root / rel).is_file():
            errors.append(f"missing required file: {rel}")

    env_path = repo_root / ".agents/environment.json"
    if env_path.is_file():
        try:
            env_data = json.loads(env_path.read_text(encoding="utf-8"))
            install_cmd = env_data.get("install", "")
            if not isinstance(install_cmd, str) or not install_cmd.strip():
                errors.append(".agents/environment.json must contain non-empty string 'install'")
        except Exception as exc:
            errors.append(f".agents/environment.json invalid JSON: {exc}")

    self_rel = Path("scripts/studio_check.py")
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root)
        if ".git" in rel.parts or "__pycache__" in rel.parts or "renders" in rel.parts or "work" in rel.parts:
            continue
        if path.suffix not in TEXT_SUFFIXES and path.name != ".gitignore":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        # Skip pattern definitions inside this checker file itself.
        if rel != self_rel:
            for pat in SECRET_PATTERNS:
                if pat.search(text):
                    errors.append(f"secret-like pattern found in {rel}: {pat.pattern}")
            for pat in HARDCODED_PATH_PATTERNS:
                if pat.search(text):
                    errors.append(f"hardcoded user path found in {rel}: {pat.pattern}")

        if path.suffix == ".md":
            if "\u2014" in text or "\u2013" in text:
                errors.append(f"em/en dash found in {rel}")
            for word in BANNED_SLOP_WORDS:
                if word in text:
                    errors.append(f"banned buzzword '{word}' found in {rel}")

        if path.suffix == ".py":
            try:
                py_compile.compile(str(path), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"python syntax error in {rel}: {exc}")

    return (len(errors) == 0), errors


def check_frame_sequence(frames_dir: Path, expected_frames: int, pattern_prefix: str = "frame_") -> Tuple[bool, List[str]]:
    errors: List[str] = []
    if not frames_dir.is_dir():
        return False, [f"frames directory does not exist: {frames_dir}"]

    for idx in range(1, expected_frames + 1):
        frame_path = frames_dir / f"{pattern_prefix}{idx:04d}.png"
        if not frame_path.is_file():
            errors.append(f"missing frame: {frame_path.name}")
        elif frame_path.stat().st_size == 0:
            errors.append(f"empty frame file: {frame_path.name}")

    return (len(errors) == 0), errors


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Gemini 3D Studio repo hygiene or shot outputs.")
    parser.add_argument("--check-repo", action="store_true")
    parser.add_argument("--check-shot", type=Path, default=None)
    parser.add_argument("--expected-frames", type=int, default=120)
    parser.add_argument("--mp4", type=Path, default=None)
    args = parser.parse_args(argv)

    if not args.check_repo and args.check_shot is None:
        parser.error("Specify --check-repo and/or --check-shot.")

    all_errors: List[str] = []

    if args.check_repo:
        ok, errs = check_repo_hygiene(ROOT)
        all_errors.extend(errs)
        print(f"REPO_CHECK={'PASS' if ok else 'FAIL'} ({len(errs)} errors)")

    if args.check_shot is not None:
        ok, errs = check_frame_sequence(args.check_shot, args.expected_frames)
        all_errors.extend(errs)
        print(f"SHOT_FRAMES={'PASS' if ok else 'FAIL'} ({len(errs)} errors)")

        if args.mp4 is not None:
            from encode_mp4 import probe_mp4, verify_ffprobe_payload

            try:
                payload = probe_mp4(args.mp4)
                mp4_ok, mp4_errs = verify_ffprobe_payload(
                    payload,
                    expected_fps=24,
                    expected_frames=args.expected_frames,
                    require_audio=False,
                )
                all_errors.extend(mp4_errs)
                print(f"SHOT_MP4={'PASS' if mp4_ok else 'FAIL'} ({len(mp4_errs)} errors)")
            except Exception as exc:
                all_errors.append(f"ffprobe failed on {args.mp4}: {exc}")
                print("SHOT_MP4=FAIL (ffprobe error)")

    for err in all_errors:
        print(f"  - {err}", file=sys.stderr)
    return 0 if not all_errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
