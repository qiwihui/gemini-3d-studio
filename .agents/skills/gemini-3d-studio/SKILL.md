---
name: gemini-3d-studio
description: End-to-end 3D shot production workflow for Antigravity Remote Agents using Gemini, Blender Python on Google Colab GPUs via colab CLI, or Three.js.
---

# Gemini 3D Studio workflow

Run a complete 3D shot from a one-sentence brief to a verified MP4 and visual review.

## Step 1. Pre-check the environment

Run:

```bash
python3 scripts/doctor.py --check-auth
```

Verify `python3`, `uv`, `colab`, `ffmpeg`, `ffprobe`, and Colab CLI auth before allocating a GPU. If auth is missing in an Antigravity Remote Project, ask the user to complete `gcloud auth application-default login` (with the 4 scopes in `.agents/skills/colab-operator/SKILL.md`) or `colab --auth=oauth2 sessions` in the Interactive Terminal.

## Step 2. Write the shot brief

Copy `prompts/shot-brief-template.md` to `work/<shot>/BRIEF.md` and lock:

- Subject, action, and physical scale in meters.
- Duration and fps (default 5.0 s, 24 fps, 120 frames).
- Locked camera framing and silhouette readability at phone width.
- Four-pass breakdown timeline (`clay`, `wireframe`, `materials`, `final`).
- 48 kHz stereo sound events tied to exact contact frames.
- Acceptance criteria.

## Step 3. Pick the execution route

- **Blender Cycles on Colab GPU**: use for photoreal lighting, beveled limestone/rubber materials, shadows, and 4-pass moving breakdown renders (`scripts/colab_render.py`).
- **Three.js local/web preview**: use for interactive browser scenes, shader experiments, or particle animations. Keep deterministic query parameters `?t=`, `?pass=final|clay|wire`.

## Step 4. Single-frame alignment and timing probe

Never render all 120 frames first. Render one alignment frame (default frame 50) across all four passes on a `T4`:

```bash
python3 scripts/colab_render.py single \
  --scene examples/first-shot/build_ball_scene.py \
  --frame 50 \
  --passes clay,wireframe,materials,final \
  --samples 32 \
  --gpu T4 \
  --out renders/first-shot/preview_f0050
```

Open all four PNGs with `read_file` (`ImageOptions`). Confirm:

1. Subject silhouette matches across `clay`, `wireframe`, `materials`, and `final`.
2. Camera framing, focal length, and horizon match pixel-for-pixel across all four passes.
3. Contact points sit flush with no floating gap or interpenetration.
4. Check `render_report.json` for `estimated_120_frames_seconds` before scaling up.

## Step 5. Chunked full render

After frame 50 passes visual inspection, render frames 1 to 120 in chunks (`60` frames per chunk by default) on `L4` (or `T4` if `L4` quota is unavailable):

```bash
python3 scripts/colab_render.py render \
  --scene examples/first-shot/build_ball_scene.py \
  --start 1 \
  --end 120 \
  --chunk 60 \
  --pass breakdown \
  --samples 64 \
  --gpu L4 \
  --audio \
  --out renders/first-shot
```

Verify the downloaded PNG sequence has zero missing frames and non-zero file sizes.

## Step 6. Encode MP4 and validate streams

```bash
python3 scripts/encode_mp4.py \
  --frames-dir renders/first-shot/frames \
  --pattern "frame_%04d.png" \
  --audio renders/first-shot/audio.wav \
  --fps 24 \
  --out renders/first-shot/final_v1.mp4

python3 scripts/studio_check.py \
  --check-shot renders/first-shot/frames \
  --expected-frames 120 \
  --mp4 renders/first-shot/final_v1.mp4
```

`encode_mp4.py` uses `ffmpeg -n` so it refuses to overwrite an existing file. Version new cuts as `_v2.mp4`, `_v3.mp4`.

## Step 7. Read-only visual review

Invoke a fresh read-only `research` subagent (or dedicated review turn) with `prompts/reviewer-prompt.md` pointing to `renders/<shot>/`. The reviewer must not edit any files.

## Step 8. Targeted fix loop

For each reported defect:

1. Fix the single root cause in the scene script.
2. Re-render the exact same frame (`--frame 50` or the defective frame reported by the reviewer).
3. Compare before and after PNGs at the same frame before re-rendering any sequence chunk.
4. Keep each shot to at most 3 review rounds.
