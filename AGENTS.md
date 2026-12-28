# Gemini 3D Studio rules

This repository is the workspace template for producing 3D shots in Antigravity Remote Agents with Gemini, Blender Python on Google Colab GPUs via `google-colab-cli`, and optional local Three.js scenes.

## Core workflow

1. Check the local environment with `python3 scripts/doctor.py`.
2. Write or update `work/<shot>/BRIEF.md` from `prompts/shot-brief-template.md`.
3. Build or edit the scene script under `work/<shot>/` (or copy from `examples/first-shot/`).
4. Run a single-frame 4-pass alignment render first (`clay`, `wireframe`, `materials`, `final`).
5. Measure the 1-frame timing before starting any full sequence render.
6. Render the full frame range in chunks via `scripts/colab_render.py render`.
7. Encode PNG frames and 48 kHz stereo WAV into MP4 via `scripts/encode_mp4.py`, then verify with `python3 scripts/studio_check.py --check-shot`.
8. Run a read-only visual review using `prompts/reviewer-prompt.md` and inspect outputs with `read_file`.

## Hard rules

- Show the exact same frame before and after any geometry, lighting, camera, or material change (default alignment frame is `--frame 50`).
- Do not start a full sequence render until a single-frame render proves 4-pass alignment and prints a GPU timing estimate.
- Always stop Colab GPU sessions with `colab stop -s <session>` after work finishes. Prefer `scripts/colab_render.py`, which cleans up in a `finally` block unless `--keep-session` is set.
- Never invoke interactive TTY commands (`colab repl`, `colab auth`, `colab drivemount`, or bare `colab ssh`) from automated agent runs.
- Pass `--auth=adc` or `--auth=oauth2` before the `colab` subcommand, never after it.
- Keep secrets, tokens, and credential files out of the repository and out of `.agents/environment.json`.
- Compute paths relative to the script directory (`Path(__file__).resolve().parent.parent`). Never hardcode user home paths in scripts.

## Dual-agent separation

- Builder agent owns scene code, render orchestration, and FFmpeg encoding.
- Reviewer agent is read-only. It inspects PNG passes and MP4 playback via `read_file`, reports exact frame indices or timestamps where framing, contact shadows, materials, or pass alignment break, and leaves every file untouched.
- Cap visual review loops at 3 rounds per shot unless the user asks for more.

## Output layout

- Intermediate briefs, scene scripts, and logs live in `work/<shot>/` (gitignored).
- Rendered PNG sequences, WAV audio, MP4 cuts, and `render_report.json` live in `renders/<shot>/` (gitignored).
- Reusable templates and verified examples live in `examples/`, `prompts/`, `scripts/`, and `.agents/`.
- Never silently overwrite an existing MP4 with `ffmpeg -y`. `scripts/encode_mp4.py` passes `-n`; bump output filenames to `_v2.mp4`, `_v3.mp4` for new cuts.
