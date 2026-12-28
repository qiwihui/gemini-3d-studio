"""Starter 3D shot: glossy red rubber ball bouncing down three limestone steps.

Pure-Python physics, breakdown pass scheduling, and 48 kHz stereo bounce audio
synthesis live at module scope so they can run and be tested without Blender.
Blender (`bpy`) is only imported when executing a render.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import wave
from pathlib import Path
from typing import Dict, List, Tuple

BALL_RADIUS = 0.22
FPS_DEFAULT = 24
TOTAL_FRAMES_DEFAULT = 120
STEP_DROP = 0.28

# Step definitions: (x_min, x_max, top_z)
STEPS: Tuple[Tuple[float, float, float], ...] = (
    (-1.40, -0.30, 0.84),
    (-0.30, 0.70, 0.56),
    (0.70, 1.70, 0.28),
    (1.70, 4.00, 0.00),
)

# Bounce arcs: (start_frame, end_frame, x0, z0, x1, z1, peak_extra_z, impulse)
BOUNCE_ARCS: Tuple[Tuple[int, int, float, float, float, float, float, float], ...] = (
    (1, 20, -1.00, 1.40, -0.48, 0.84, 0.06, 1.00),
    (20, 42, -0.48, 0.84, 0.24, 0.56, 0.54, 0.82),
    (42, 64, 0.24, 0.56, 1.15, 0.28, 0.42, 0.68),
    (64, 86, 1.15, 0.28, 2.06, 0.00, 0.32, 0.56),
    (86, 102, 2.06, 0.00, 2.40, 0.00, 0.17, 0.36),
    (102, 114, 2.40, 0.00, 2.58, 0.00, 0.06, 0.20),
    (114, 120, 2.58, 0.00, 2.60, 0.00, 0.00, 0.00),
)


def ball_state_at_frame(frame: int, fps: int = FPS_DEFAULT) -> Dict[str, float]:
    """Return deterministic ball transform and contact impulse for a 1-based frame."""
    del fps  # Frame schedule is defined directly in 24fps beats for this starter shot.
    f = max(1, min(int(frame), TOTAL_FRAMES_DEFAULT))

    active_arc = BOUNCE_ARCS[-1]
    for arc in BOUNCE_ARCS:
        if arc[0] <= f <= arc[1]:
            active_arc = arc
            break

    f0, f1, x0, z0, x1, z1, peak_extra_z, impulse = active_arc
    span = max(1, f1 - f0)
    u = max(0.0, min(1.0, (f - f0) / span))
    if peak_extra_z == 0.0 and impulse == 0.0:
        # Ease-out final resting roll so the ball visibly settles to a stop by frame 120.
        u = 1.0 - (1.0 - u) * (1.0 - u)

    x = x0 + (x1 - x0) * u
    y = 0.0

    # Quadratic Bezier arc connecting z0 to z1 with apex peak above max(z0, z1).
    apex_z = max(z0, z1) + peak_extra_z
    z_base = (1.0 - u) * z0 + u * z1
    arch = 4.0 * u * (1.0 - u) * max(0.0, apex_z - 0.5 * (z0 + z1))
    z_center = z_base + arch + BALL_RADIUS

    contact_impulse = 0.0
    scale_xy = 1.0
    scale_z = 1.0

    # Apply brief squash at arc end frames and stretch near takeoff/landing slope.
    if f == f1 and f1 < TOTAL_FRAMES_DEFAULT:
        contact_impulse = impulse
        squash = 0.20 * impulse
        scale_z = 1.0 - squash
        scale_xy = 1.0 / math.sqrt(scale_z)
        z_center = z1 + BALL_RADIUS * scale_z
    elif abs(f - f0) == 1 and f0 > 1:
        stretch = 0.10 * impulse
        scale_z = 1.0 + stretch
        scale_xy = 1.0 / math.sqrt(scale_z)

    return {
        "frame": float(f),
        "x": round(x, 5),
        "y": round(y, 5),
        "z": round(z_center, 5),
        "scale_xy": round(scale_xy, 5),
        "scale_z": round(scale_z, 5),
        "contact_impulse": round(contact_impulse, 5),
    }


def contact_events(total_frames: int = TOTAL_FRAMES_DEFAULT) -> List[Tuple[int, float]]:
    """Return sorted (frame, impulse) pairs for audible bounce contacts."""
    events: List[Tuple[int, float]] = []
    seen = set()
    for _, f1, _, _, _, _, _, impulse in BOUNCE_ARCS:
        if f1 <= total_frames and f1 not in seen and impulse > 0.05:
            events.append((f1, impulse))
            seen.add(f1)
    return events


def pass_for_breakdown_frame(frame: int) -> Dict[str, object]:
    """Map frame 1..120 to the 4-pass moving breakdown schedule."""
    f = max(1, min(int(frame), TOTAL_FRAMES_DEFAULT))
    if f <= 24:
        return {"primary": "clay", "secondary": "clay", "blend": 0.0}
    if f <= 36:
        return {
            "primary": "clay",
            "secondary": "wireframe",
            "blend": round((f - 24) / 12.0, 4),
        }
    if f <= 60:
        return {"primary": "wireframe", "secondary": "wireframe", "blend": 0.0}
    if f <= 72:
        return {
            "primary": "wireframe",
            "secondary": "materials",
            "blend": round((f - 60) / 12.0, 4),
        }
    if f <= 96:
        return {"primary": "materials", "secondary": "materials", "blend": 0.0}
    if f <= 108:
        return {
            "primary": "materials",
            "secondary": "final",
            "blend": round((f - 96) / 12.0, 4),
        }
    return {"primary": "final", "secondary": "final", "blend": 0.0}


def generate_bounce_audio(
    output_wav: Path,
    total_frames: int = TOTAL_FRAMES_DEFAULT,
    fps: int = FPS_DEFAULT,
    sample_rate: int = 48000,
) -> Path:
    """Synthesize a stereo 16-bit 48 kHz WAV aligned to ball bounce contact frames."""
    output_wav = Path(output_wav)
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    duration_sec = total_frames / float(fps)
    total_samples = int(round(duration_sec * sample_rate))
    left = [0.0] * total_samples
    right = [0.0] * total_samples

    events = contact_events(total_frames)
    for frame, impulse in events:
        start_idx = int(round(((frame - 1) / float(fps)) * sample_rate))
        # Subtle stereo pan tracks ball progression from left to right.
        pan = min(1.0, max(0.0, frame / float(max(1, total_frames))))
        l_gain = math.cos(pan * math.pi * 0.5)
        r_gain = math.sin(pan * math.pi * 0.5)
        decay_samples = int(0.18 * sample_rate)
        for offset in range(decay_samples):
            idx = start_idx + offset
            if idx >= total_samples:
                break
            t = offset / float(sample_rate)
            freq = 125.0 + 95.0 * math.exp(-t * 28.0)
            body = math.sin(2.0 * math.pi * freq * t) * math.exp(-t * 22.0)
            click = math.sin(2.0 * math.pi * 880.0 * t) * math.exp(-t * 110.0) * 0.25
            sample = (body + click) * 0.65 * impulse
            left[idx] += sample * l_gain
            right[idx] += sample * r_gain

    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for l_val, r_val in zip(left, right):
            l_clamped = max(-0.95, min(0.95, l_val))
            r_clamped = max(-0.95, min(0.95, r_val))
            frames.extend(
                struct.pack("<hh", int(l_clamped * 32767), int(r_clamped * 32767))
            )
        wf.writeframes(bytes(frames))

    return output_wav


def _parse_args(argv: List[str]) -> argparse.Namespace:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    parser = argparse.ArgumentParser(description="Build and render starter ball shot.")
    parser.add_argument(
        "--pass",
        dest="render_pass",
        choices=["clay", "wireframe", "materials", "final", "breakdown"],
        default="final",
    )
    parser.add_argument("--frame", type=int, default=None)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int, default=TOTAL_FRAMES_DEFAULT)
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--out", type=Path, default=Path("renders/first-shot/frames"))
    parser.add_argument("--audio-out", type=Path, default=None)
    parser.add_argument("--check-only", action="store_true")
    return parser.parse_args(argv)


def _setup_cycles(bpy_mod: object, samples: int, width: int, height: int) -> str:
    scene = bpy_mod.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    if hasattr(scene.cycles, "use_animated_seed"):
        scene.cycles.use_animated_seed = True
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS_DEFAULT
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 85

    device_used = "CPU"
    try:
        prefs = bpy_mod.context.preferences.addons["cycles"].preferences
        for backend in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = backend
                prefs.get_devices()
                gpu_found = False
                for dev in prefs.devices:
                    if dev.type in ("OPTIX", "CUDA"):
                        dev.use = True
                        gpu_found = True
                    else:
                        dev.use = False
                if gpu_found:
                    scene.cycles.device = "GPU"
                    device_used = backend
                    break
            except Exception:
                continue
    except Exception:
        scene.cycles.device = "CPU"

    if device_used == "CPU":
        scene.cycles.device = "CPU"
        if hasattr(scene.cycles, "denoiser"):
            try:
                scene.cycles.denoiser = "OPENIMAGEDENOISE"
            except Exception:
                pass
        if hasattr(scene.cycles, "denoising_use_gpu"):
            try:
                scene.cycles.denoising_use_gpu = False
            except Exception:
                pass
    else:
        if hasattr(scene.cycles, "denoiser"):
            try:
                scene.cycles.denoiser = "OPENIMAGEDENOISE"
            except Exception:
                pass
        if hasattr(scene.cycles, "denoising_input_passes"):
            try:
                scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
            except Exception:
                pass
        if hasattr(scene.cycles, "denoising_use_gpu"):
            try:
                scene.cycles.denoising_use_gpu = True
            except Exception:
                pass

    print(
        f"CYCLES_DEVICE={device_used} "
        f"DENOISER={getattr(scene.cycles, 'denoiser', 'default')} "
        f"DENOISE_GPU={getattr(scene.cycles, 'denoising_use_gpu', 'n/a')}",
        flush=True,
    )
    return device_used


def _make_material(
    bpy_mod: object,
    name: str,
    color: Tuple[float, float, float, float],
    roughness: float,
    coat: float = 0.0,
    coat_roughness: float = 0.06,
):
    mat = bpy_mod.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = roughness
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = coat
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = coat_roughness
    return mat


def _make_procedural_stone_material(
    bpy_mod: object,
    name: str,
    color_light: Tuple[float, float, float, float],
    color_dark: Tuple[float, float, float, float],
    roughness: float,
    noise_scale: float = 12.0,
    bump_strength: float = 0.06,
):
    mat = bpy_mod.data.materials.new(name=name)
    mat.use_nodes = True
    tree = mat.node_tree
    nodes = tree.nodes
    links = tree.links
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None:
        return mat

    bsdf.inputs["Roughness"].default_value = roughness
    tex_coord = nodes.new(type="ShaderNodeTexCoord")
    noise = nodes.new(type="ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = noise_scale
    noise.inputs["Detail"].default_value = 8.0
    if "Roughness" in noise.inputs:
        noise.inputs["Roughness"].default_value = 0.65

    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = color_dark
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = color_light

    bump = nodes.new(type="ShaderNodeBump")
    bump.inputs["Strength"].default_value = bump_strength
    bump.inputs["Distance"].default_value = 0.005

    links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _build_scene(bpy_mod: object) -> Dict[str, object]:
    bpy_mod.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy_mod.context.scene

    # World background.
    world = bpy_mod.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.08, 0.09, 0.11, 1.0)
        bg.inputs["Strength"].default_value = 0.45

    # Materials.
    mats = {
        "clay": _make_material(bpy_mod, "ClayMat", (0.62, 0.62, 0.62, 1.0), 0.85),
        "limestone": _make_procedural_stone_material(
            bpy_mod,
            "LimestoneMat",
            color_light=(0.74, 0.71, 0.65, 1.0),
            color_dark=(0.62, 0.59, 0.54, 1.0),
            roughness=0.82,
            noise_scale=12.0,
            bump_strength=0.06,
        ),
        "studio_floor": _make_procedural_stone_material(
            bpy_mod,
            "StudioFloorMat",
            color_light=(0.50, 0.49, 0.47, 1.0),
            color_dark=(0.42, 0.41, 0.39, 1.0),
            roughness=0.75,
            noise_scale=6.0,
            bump_strength=0.03,
        ),
        "rubber_red": _make_material(
            bpy_mod,
            "RedRubberMat",
            (0.56, 0.016, 0.016, 1.0),
            0.15,
            coat=0.80,
            coat_roughness=0.06,
        ),
    }

    # Build three beveled limestone steps resting flush on z = 0.00.
    step_objs = []
    for idx, (x0, x1, top_z) in enumerate(STEPS[:3]):
        width_x = x1 - x0
        depth_y = 3.0
        height_z = top_z
        cx = 0.5 * (x0 + x1)
        cz = 0.5 * top_z
        bpy_mod.ops.mesh.primitive_cube_add(size=1.0, location=(cx, 0.0, cz))
        obj = bpy_mod.context.active_object
        obj.name = f"Step_{idx}"
        obj.scale = (width_x, depth_y, height_z)
        bpy_mod.ops.object.transform_apply(location=False, rotation=False, scale=True)
        bevel = obj.modifiers.new(name="Bevel", type="BEVEL")
        bevel.width = 0.015
        bevel.segments = 3
        obj.data.materials.append(mats["limestone"])
        step_objs.append(obj)

    # Wide continuous studio floor at z = 0.00 so the steps sit grounded.
    bpy_mod.ops.mesh.primitive_grid_add(x_subdivisions=30, y_subdivisions=30, size=30.0, location=(1.0, 0.0, 0.0))
    floor = bpy_mod.context.active_object
    floor.name = "StudioFloor"
    floor.data.materials.append(mats["studio_floor"])
    step_objs.append(floor)

    # Hero red ball (icosphere centered at origin: no UV-pole dot and no baked offset).
    bpy_mod.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=BALL_RADIUS, location=(0.0, 0.0, 0.0))
    ball = bpy_mod.context.active_object
    ball.name = "HeroBall"
    bpy_mod.ops.object.shade_smooth()
    ball.data.materials.append(mats["rubber_red"])

    # Locked camera framed with safe margin for all 120 frames (incl. ball radius).
    cam_data = bpy_mod.data.cameras.new("StudioCam")
    cam_data.lens = 42.0
    cam_obj = bpy_mod.data.objects.new("StudioCam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = (4.35, -6.55, 2.55)
    target = (0.70, 0.0, 0.72)
    direction = (target[0] - cam_obj.location.x, target[1] - cam_obj.location.y, target[2] - cam_obj.location.z)
    from mathutils import Vector

    rot_quat = Vector(direction).to_track_quat("-Z", "Y")
    cam_obj.rotation_euler = rot_quat.to_euler()
    scene.camera = cam_obj

    # Three-point studio area lights.
    lights = []
    light_specs = (
        ("KeyLight", (3.4, -3.6, 4.8), 260.0, 1.8, (1.0, 0.96, 0.90)),
        ("FillLight", (-3.0, -2.6, 2.8), 65.0, 3.2, (0.84, 0.91, 1.0)),
        ("RimLight", (0.9, 3.8, 3.2), 135.0, 2.6, (0.98, 0.98, 1.0)),
    )
    for name, loc, energy, size, color in light_specs:
        ldata = bpy_mod.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.size = size
        ldata.color = color
        lobj = bpy_mod.data.objects.new(name=name, object_data=ldata)
        scene.collection.objects.link(lobj)
        lobj.location = loc
        ldir = (target[0] - loc[0], target[1] - loc[1], target[2] - loc[2])
        lobj.rotation_euler = Vector(ldir).to_track_quat("-Z", "Y").to_euler()
        lights.append(lobj)

    return {"ball": ball, "steps": step_objs, "mats": mats, "lights": lights, "world": world}


def _apply_pass_style(bpy_mod: object, handles: Dict[str, object], active_pass: str) -> None:
    scene = bpy_mod.context.scene
    ball = handles["ball"]
    steps = handles["steps"]
    mats = handles["mats"]
    lights = handles["lights"]
    world = handles["world"]
    bg = world.node_tree.nodes.get("Background") if world and world.use_nodes else None

    # Remove previous wireframe modifiers before applying the target pass.
    for obj in [ball, *steps]:
        mod = obj.modifiers.get("WireOverlay")
        if mod is not None:
            obj.modifiers.remove(mod)

    if active_pass == "clay":
        scene.view_layers[0].material_override = mats["clay"]
        if bg is not None:
            bg.inputs["Color"].default_value = (0.08, 0.09, 0.11, 1.0)
            bg.inputs["Strength"].default_value = 0.55
        for lobj in lights:
            lobj.hide_render = False
    elif active_pass == "wireframe":
        scene.view_layers[0].material_override = mats["clay"]
        if bg is not None:
            bg.inputs["Color"].default_value = (0.08, 0.09, 0.11, 1.0)
            bg.inputs["Strength"].default_value = 0.55
        for obj in [ball, *steps]:
            mod = obj.modifiers.new(name="WireOverlay", type="WIREFRAME")
            mod.thickness = 0.0035 if obj is ball else 0.008
            mod.use_replace = False
        for lobj in lights:
            lobj.hide_render = False
    elif active_pass == "materials":
        scene.view_layers[0].material_override = None
        if bg is not None:
            bg.inputs["Color"].default_value = (0.38, 0.40, 0.44, 1.0)
            bg.inputs["Strength"].default_value = 1.65
        for lobj in lights:
            lobj.hide_render = True
    else:
        scene.view_layers[0].material_override = None
        if bg is not None:
            bg.inputs["Color"].default_value = (0.08, 0.09, 0.11, 1.0)
            bg.inputs["Strength"].default_value = 0.45
        for lobj in lights:
            lobj.hide_render = False


def _composite_wipe(
    bpy_mod: object,
    path_a: Path,
    path_b: Path,
    blend: float,
    out_path: Path,
    feather: float = 0.03,
) -> None:
    """Blend two rendered PNGs left-to-right with a feathered wipe and preserve display color."""
    import numpy as np

    img_a = bpy_mod.data.images.load(str(path_a), check_existing=False)
    img_b = bpy_mod.data.images.load(str(path_b), check_existing=False)
    try:
        w, h = img_a.size
        buf_a = np.empty(w * h * 4, dtype=np.float32)
        buf_b = np.empty(w * h * 4, dtype=np.float32)
        img_a.pixels.foreach_get(buf_a)
        img_b.pixels.foreach_get(buf_b)
        arr_a = buf_a.reshape((h, w, 4))
        arr_b = buf_b.reshape((h, w, 4))

        x_norm = np.linspace(0.0, 1.0, w, dtype=np.float32)
        mask = np.clip((float(blend) - x_norm) / feather + 0.5, 0.0, 1.0)[None, :, None]
        out = arr_a * (1.0 - mask) + arr_b * mask
        img_a.pixels.foreach_set(out.ravel())
        img_a.filepath_raw = str(out_path)
        img_a.file_format = "PNG"
        img_a.save()
    finally:
        bpy_mod.data.images.remove(img_a)
        bpy_mod.data.images.remove(img_b)


def _render_in_blender(args: argparse.Namespace) -> None:
    import bpy  # Imported lazily so pure-Python checks work without Blender.

    handles = _build_scene(bpy)
    _setup_cycles(bpy, samples=args.samples, width=args.width, height=args.height)
    ball = handles["ball"]
    args.out.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene

    frames = [args.frame] if args.frame is not None else list(range(args.start, args.end + 1))
    for frame in frames:
        state = ball_state_at_frame(frame, fps=FPS_DEFAULT)
        ball.location = (state["x"], state["y"], state["z"])
        ball.scale = (state["scale_xy"], state["scale_xy"], state["scale_z"])
        scene.frame_set(frame)
        out_path = args.out / f"frame_{frame:04d}.png"

        if args.render_pass == "breakdown":
            schedule = pass_for_breakdown_frame(frame)
            primary = str(schedule["primary"])
            secondary = str(schedule["secondary"])
            blend = float(schedule["blend"])
            if primary == secondary or blend <= 0.0:
                _apply_pass_style(bpy, handles, primary)
                scene.render.filepath = str(out_path)
                bpy.ops.render.render(write_still=True)
            elif blend >= 1.0:
                _apply_pass_style(bpy, handles, secondary)
                scene.render.filepath = str(out_path)
                bpy.ops.render.render(write_still=True)
            else:
                tmp_a = args.out / f"_tmp_a_{frame:04d}.png"
                tmp_b = args.out / f"_tmp_b_{frame:04d}.png"
                try:
                    _apply_pass_style(bpy, handles, primary)
                    scene.render.filepath = str(tmp_a)
                    bpy.ops.render.render(write_still=True)

                    _apply_pass_style(bpy, handles, secondary)
                    scene.render.filepath = str(tmp_b)
                    bpy.ops.render.render(write_still=True)

                    _composite_wipe(bpy, tmp_a, tmp_b, blend, out_path)
                finally:
                    tmp_a.unlink(missing_ok=True)
                    tmp_b.unlink(missing_ok=True)
        else:
            _apply_pass_style(bpy, handles, args.render_pass)
            scene.render.filepath = str(out_path)
            bpy.ops.render.render(write_still=True)


def main(argv: List[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)

    if args.audio_out is not None:
        generate_bounce_audio(args.audio_out, total_frames=TOTAL_FRAMES_DEFAULT, fps=FPS_DEFAULT)

    if args.check_only:
        summary = {
            "shot": "first-shot",
            "total_frames": TOTAL_FRAMES_DEFAULT,
            "fps": FPS_DEFAULT,
            "contacts": contact_events(TOTAL_FRAMES_DEFAULT),
            "sample_frame_50": ball_state_at_frame(50),
            "breakdown_frame_50": pass_for_breakdown_frame(50),
            "audio_out": str(args.audio_out) if args.audio_out else None,
        }
        print(json.dumps(summary, indent=2))
        return 0

    _render_in_blender(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
