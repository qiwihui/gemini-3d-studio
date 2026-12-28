# Shot brief template

Copy this file to `work/<shot>/BRIEF.md` and replace every bracketed placeholder before starting a build.

## 1. Shot identity

- Shot slug: `[shot-name]`
- One-sentence summary: `[Subject doing concrete action in concrete environment]`
- Route: `[Blender Cycles on Colab GPU | Three.js web scene]`
- Target output: `renders/[shot-name]/final_v1.mp4`

## 2. Format and locked camera

- Resolution: `1920x1080`
- Frame rate: `24 fps`
- Total duration: `5.0 seconds` (`120 frames`, `1..120`)
- Camera lock: `[position, focal length in mm, target point]`
- Phone-width check: `[describe the silhouette feature that must stay readable at 360 px width]`

## 3. Subject, geometry, and materials

- Hero object: `[shape, physical dimensions in meters, material response]`
- Environment props: `[steps/floor/walls, bevel radius, roughness]`
- Contact constraints: `[exact z height or surface contact at each key beat]`
- Seeded randomness: `[fixed seed integer, or "none"]`

## 4. Lighting and palette

- Key light: `[type, direction, color temp, energy]`
- Fill light: `[type, direction, energy]`
- Rim light: `[type, direction, energy]`
- Background: `[hex or RGB value, matte/cyclorama]`

## 5. Four-pass breakdown timeline (Blender)

All passes share identical camera, geometry, and timing.

- Frames `1..24`: hold `clay` (neutral matte gray shader).
- Frames `25..36`: transition `clay` to `wireframe` (top-down wipe or stepped reveal).
- Frames `37..60`: hold `wireframe` (visible edge topology over clay body).
- Frames `61..72`: transition `wireframe` to `materials`.
- Frames `73..96`: hold `materials` (flat/even lit base shaders).
- Frames `97..108`: transition `materials` to `final`.
- Frames `109..120`: hold `final` (full Cycles lighting, reflections, and shadows).

Alignment probe frame: `50` (must pass `clay`, `wireframe`, `materials`, and `final` checks before full render).

## 6. Sound design

- Format: stereo 16-bit PCM WAV, `48000 Hz`.
- Contact frame map:
  - `[Frame XX]` (`[t.ss s]`): `[sound description]`
  - `[Frame YY]` (`[t.ss s]`): `[sound description]`
- Silence floor: `[no clipping, peak <= -1 dBFS]`

## 7. Three.js web scene option (if not using Blender)

- Keep deterministic query parameters:
  - `?t=<seconds>`
  - `?pass=final|clay|wire`
  - `?ui=0`
- Expose `window.__frameReady` and `window.__sceneQA` for frame captures.

## 8. Acceptance criteria

- All four passes align with zero camera shift at frame `50`.
- `render_report.json` records GPU name, Blender version, elapsed seconds, and 120-frame estimate.
- `studio_check.py --check-shot` passes with 120 consecutive non-empty PNGs.
- `ffprobe` confirms `h264`, `yuv420p`, `24/1`, `120` frames, `48000 Hz` stereo audio.
- Read-only visual review reports zero critical contact, clipping, or occlusion defects.
