# First shot brief: red ball on limestone steps

## 1. Shot identity

- Shot slug: `first-shot`
- One-sentence summary: A glossy red rubber ball bounces down three matte limestone steps and settles on the studio floor.
- Route: Blender Cycles on Colab GPU
- Target output: `renders/first-shot/final_v1.mp4`

## 2. Format and locked camera

- Resolution: `1920x1080`
- Frame rate: `24 fps`
- Total duration: `5.0 seconds` (`120 frames`, `1..120`)
- Camera lock: position `(4.35, -6.55, 2.55)`, focal length `42 mm`, tracking `(0.70, 0.0, 0.72)`
- Phone-width check: the red sphere and three horizontal step risers remain distinct at 360 px width, with full sphere clearance inside all four frame edges across frames `1..120`.

## 3. Subject, geometry, and materials

- Hero object: Icosphere (`subdivisions 3`), radius `0.22 m`, smooth shading (uniform geodesic mesh with no UV-pole dot in wireframe), deep glossy red rubber (`Base Color (0.56, 0.016, 0.016)`, `Roughness 0.15`, `Coat Weight 0.80`).
- Environment props: three beveled matte limestone steps (`bevel 0.015 m`, subtle procedural noise bump/color variation, `Roughness 0.82`) dropping `0.28 m` per tread, resting flush on a wide continuous `30 m x 30 m` matte studio floor (`StudioFloorMat`, `Roughness 0.75`).
- Contact constraints: ball center sits at `step_top_z + 0.22` at each bounce contact frame (with slight squash-and-stretch on impact) and eases to rest on the floor by frame `120` (`x = 2.60 m`, `z = 0.22 m`).
- Seeded randomness: none (fully deterministic analytic physics).

## 4. Lighting and palette

- Key light: warm area light above front-right, `energy 260`, size `1.8 m`.
- Fill light: cool area light left, `energy 65`, size `3.2 m`.
- Rim light: neutral back area light, `energy 135`, size `2.6 m`.
- Background: neutral dark studio gray `(0.08, 0.09, 0.11)` (`Strength 0.45` in `final`; even diffuse ambient `Strength 1.65` in `materials`).

## 5. Four-pass breakdown timeline

All transitions perform smooth feathered horizontal left-to-right wipes across the 12-frame transition windows.

- Frames `1..24`: `clay`
- Frames `25..36`: transition `clay` to `wireframe` (horizontal wipe)
- Frames `37..60`: `wireframe`
- Frames `61..72`: transition `wireframe` to `materials` (horizontal wipe)
- Frames `73..96`: `materials`
- Frames `97..108`: transition `materials` to `final` (horizontal wipe)
- Frames `109..120`: `final`

Alignment probe frame: `50`

## 6. Sound design

- Format: stereo 16-bit PCM WAV, `48000 Hz`, `5.0 seconds`.
- Procedural damped thumps synthesized at every contact event returned by `ball_state_at_frame()`.

## 7. Acceptance criteria

- Frame `50` aligns across `clay`, `wireframe`, `materials`, and `final` with zero camera shift.
- `studio_check.py --check-shot` verifies frames `frame_0001.png` through `frame_0120.png`.
- `ffprobe` confirms `h264`, `yuv420p`, `24/1`, `120` frames, `48000 Hz`, 2 channels.
