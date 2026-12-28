"""Unit tests for Gemini 3D Studio scripts and starter shot physics."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import colab_blender_worker  # noqa: E402
import colab_render  # noqa: E402
import encode_mp4  # noqa: E402
import gdrive_cache  # noqa: E402
import studio_check  # noqa: E402


def _load_ball_scene():
    spec = importlib.util.spec_from_file_location(
        "build_ball_scene", ROOT / "examples" / "first-shot" / "build_ball_scene.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestColabRender(unittest.TestCase):
    def test_compute_chunks(self) -> None:
        self.assertEqual(colab_render.compute_chunks(1, 120, 60), [(1, 60), (61, 120)])
        self.assertEqual(colab_render.compute_chunks(1, 5, 2), [(1, 2), (3, 4), (5, 5)])
        with self.assertRaises(ValueError):
            colab_render.compute_chunks(10, 5, 2)

    def test_auth_flag_precedes_subcommand(self) -> None:
        cmd = colab_render.colab_cmd("adc", ["new", "-s", "demo", "--gpu", "T4"], "/tmp/c.json")
        self.assertEqual(cmd, ["colab", "--auth=adc", "--config", "/tmp/c.json", "new", "-s", "demo", "--gpu", "T4"])

    def test_single_plan_stops_session_by_default(self) -> None:
        args = colab_render.build_parser().parse_args(["--auth", "adc", "single", "--frame", "50", "--gpu", "T4"])
        plan = colab_render.build_single_plan(args)
        last_cmd = plan["commands"][-1]
        self.assertEqual(last_cmd, ["colab", "--auth=adc", "stop", "-s", "gemini-3d"])

    def test_finally_stops_session_when_exec_fails(self) -> None:
        recorded = []

        def fake_runner(cmd):
            recorded.append(cmd)
            if "exec" in cmd:
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0)

        args = colab_render.build_parser().parse_args(["--auth", "adc", "single", "--frame", "50"])
        with self.assertRaises(subprocess.CalledProcessError):
            colab_render.execute_single(args, runner=fake_runner)

        self.assertIn(["colab", "--auth=adc", "stop", "-s", "gemini-3d"], recorded)

    def test_single_plan_prepares_job_dir_before_upload_and_sets_timeout(self) -> None:
        args = colab_render.build_parser().parse_args(["--auth", "adc", "single", "--frame", "50", "--gpu", "T4"])
        commands = colab_render.build_single_plan(args)["commands"]
        first_exec_idx = next(i for i, cmd in enumerate(commands) if "exec" in cmd)
        first_upload_idx = next(i for i, cmd in enumerate(commands) if "upload" in cmd)
        self.assertLess(first_exec_idx, first_upload_idx)
        worker_cmds = [cmd for cmd in commands if str(colab_render.WORKER_SCRIPT) in cmd]
        self.assertEqual(len(worker_cmds), 1)
        self.assertIn("--timeout", worker_cmds[0])
        self.assertEqual(worker_cmds[0][worker_cmds[0].index("--timeout") + 1], "0")

    def test_render_plan_prepares_job_dir_before_upload_and_sets_timeout(self) -> None:
        args = colab_render.build_parser().parse_args(["--auth", "adc", "render", "--start", "1", "--end", "120", "--chunk", "60", "--gpu", "L4"])
        commands = colab_render.build_render_plan(args)["commands"]
        first_exec_idx = next(i for i, cmd in enumerate(commands) if "exec" in cmd)
        first_upload_idx = next(i for i, cmd in enumerate(commands) if "upload" in cmd)
        self.assertLess(first_exec_idx, first_upload_idx)
        worker_cmds = [cmd for cmd in commands if str(colab_render.WORKER_SCRIPT) in cmd]
        self.assertEqual(len(worker_cmds), 2)
        for cmd in worker_cmds:
            self.assertIn("--timeout", cmd)
            self.assertEqual(cmd[cmd.index("--timeout") + 1], "0")


class TestWorkerHelpers(unittest.TestCase):
    def test_blender_download_url(self) -> None:
        url = colab_blender_worker.resolve_blender_download_url("4.5.3")
        self.assertEqual(
            url,
            "https://download.blender.org/release/Blender4.5/blender-4.5.3-linux-x64.tar.xz",
        )

    def test_estimate_sequence_seconds(self) -> None:
        self.assertEqual(colab_blender_worker.estimate_sequence_seconds(12.0, 4, 120), 360.0)
        self.assertEqual(colab_blender_worker.estimate_sequence_seconds(12.0, 0, 120), 0.0)

    def test_build_blender_command(self) -> None:
        cmd = colab_blender_worker.build_blender_command(
            blender_bin="/content/tools/blender/blender",
            scene_script=Path("/content/scene/build.py"),
            render_pass="wireframe",
            out_dir=Path("/content/out"),
            samples=32,
            width=1920,
            height=1080,
            frame=50,
        )
        self.assertIn("--factory-startup", cmd)
        self.assertIn("--frame", cmd)
        self.assertEqual(cmd[cmd.index("--frame") + 1], "50")


class TestEncodeMp4(unittest.TestCase):
    def test_ffmpeg_uses_no_overwrite(self) -> None:
        cmd = encode_mp4.build_ffmpeg_command(Path("renders/frames"), "frame_%04d.png", Path("renders/out.mp4"), fps=24)
        self.assertIn("-n", cmd)
        self.assertNotIn("-y", cmd)

    def test_verify_ffprobe_payload(self) -> None:
        valid = {
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "r_frame_rate": "24/1", "nb_frames": "120"},
                {"codec_type": "audio", "sample_rate": "48000", "channels": 2},
            ]
        }
        ok, errs = encode_mp4.verify_ffprobe_payload(valid, expected_fps=24, expected_frames=120, require_audio=True)
        self.assertTrue(ok, errs)

        bad = {
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv444p", "r_frame_rate": "30/1", "nb_frames": "119"},
                {"codec_type": "audio", "sample_rate": "44100", "channels": 1},
            ]
        }
        ok, errs = encode_mp4.verify_ffprobe_payload(bad, expected_fps=24, expected_frames=120, require_audio=True)
        self.assertFalse(ok)
        self.assertGreaterEqual(len(errs), 4)


class TestBallScene(unittest.TestCase):
    def test_physics_progression_and_contacts(self) -> None:
        ball = _load_ball_scene()
        xs = [ball.ball_state_at_frame(f)["x"] for f in range(1, 121)]
        self.assertTrue(all(xs[i] <= xs[i + 1] for i in range(len(xs) - 1)))
        events = ball.contact_events(120)
        self.assertGreaterEqual(len(events), 4)
        hit_frame = events[0][0]
        self.assertGreater(ball.ball_state_at_frame(hit_frame)["contact_impulse"], 0.0)

    def test_breakdown_schedule(self) -> None:
        ball = _load_ball_scene()
        self.assertEqual(ball.pass_for_breakdown_frame(10)["primary"], "clay")
        self.assertEqual(ball.pass_for_breakdown_frame(30)["secondary"], "wireframe")
        self.assertEqual(ball.pass_for_breakdown_frame(50)["primary"], "wireframe")
        self.assertEqual(ball.pass_for_breakdown_frame(80)["primary"], "materials")
        self.assertEqual(ball.pass_for_breakdown_frame(115)["primary"], "final")

    def test_final_frame_settles_inside_frame(self) -> None:
        ball = _load_ball_scene()
        state = ball.ball_state_at_frame(120)
        self.assertEqual(state["z"], ball.BALL_RADIUS)
        self.assertEqual(state["contact_impulse"], 0.0)
        self.assertLessEqual(state["x"], 2.65)
        self.assertEqual(state["scale_xy"], 1.0)
        self.assertEqual(state["scale_z"], 1.0)

    def test_generate_stereo_48k_wav(self) -> None:
        ball = _load_ball_scene()
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "audio.wav"
            ball.generate_bounce_audio(wav_path, total_frames=120, fps=24, sample_rate=48000)
            self.assertTrue(wav_path.is_file())
            with wave.open(str(wav_path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 2)
                self.assertEqual(wf.getframerate(), 48000)
                self.assertEqual(wf.getnframes(), 240000)

    def test_setup_cycles_configures_gpu_denoiser(self) -> None:
        import types

        ball = _load_ball_scene()

        def make_fake_bpy(available_type: str):
            cycles = types.SimpleNamespace(
                samples=0,
                use_denoising=False,
                use_animated_seed=False,
                device="",
                denoiser="",
                denoising_input_passes="",
                denoising_use_gpu=False,
            )
            image_settings = types.SimpleNamespace(file_format="", color_mode="", compression=0)
            render = types.SimpleNamespace(
                engine="",
                resolution_x=0,
                resolution_y=0,
                resolution_percentage=0,
                fps=0,
                image_settings=image_settings,
            )
            scene = types.SimpleNamespace(cycles=cycles, render=render)
            prefs = types.SimpleNamespace(compute_device_type="", devices=[])

            def get_devices():
                if prefs.compute_device_type == available_type:
                    prefs.devices = [types.SimpleNamespace(type=available_type, use=False)]
                else:
                    prefs.devices = []

            prefs.get_devices = get_devices
            bpy_mod = types.SimpleNamespace(
                context=types.SimpleNamespace(
                    scene=scene,
                    preferences=types.SimpleNamespace(addons={"cycles": types.SimpleNamespace(preferences=prefs)}),
                )
            )
            return bpy_mod, scene

        optix_bpy, optix_scene = make_fake_bpy("OPTIX")
        dev_optix = ball._setup_cycles(optix_bpy, samples=32, width=1920, height=1080)
        self.assertEqual(dev_optix, "OPTIX")
        self.assertEqual(optix_scene.cycles.denoiser, "OPENIMAGEDENOISE")
        self.assertEqual(optix_scene.cycles.denoising_input_passes, "RGB_ALBEDO_NORMAL")
        self.assertTrue(optix_scene.cycles.denoising_use_gpu)
        self.assertTrue(optix_scene.cycles.use_animated_seed)
        self.assertEqual(optix_scene.render.image_settings.color_mode, "RGB")
        self.assertEqual(optix_scene.render.image_settings.compression, 85)

        cuda_bpy, cuda_scene = make_fake_bpy("CUDA")
        dev_cuda = ball._setup_cycles(cuda_bpy, samples=64, width=1920, height=1080)
        self.assertEqual(dev_cuda, "CUDA")
        self.assertEqual(cuda_scene.cycles.denoiser, "OPENIMAGEDENOISE")
        self.assertEqual(cuda_scene.cycles.denoising_input_passes, "RGB_ALBEDO_NORMAL")
        self.assertTrue(cuda_scene.cycles.denoising_use_gpu)

        cpu_bpy, cpu_scene = make_fake_bpy("NONE")
        dev_cpu = ball._setup_cycles(cpu_bpy, samples=32, width=1920, height=1080)
        self.assertEqual(dev_cpu, "CPU")
        self.assertEqual(cpu_scene.cycles.denoiser, "OPENIMAGEDENOISE")
        self.assertFalse(cpu_scene.cycles.denoising_use_gpu)

    def test_no_step_or_floor_penetration_and_origin_icosphere(self) -> None:
        import math

        ball = _load_ball_scene()
        tol = 0.005
        for f in range(1, ball.TOTAL_FRAMES_DEFAULT + 1):
            s = ball.ball_state_at_frame(f)
            r_xy = ball.BALL_RADIUS * s["scale_xy"]
            r_z = ball.BALL_RADIUS * s["scale_z"]
            self.assertGreaterEqual(s["z"] - r_z, -tol, f"floor penetration at frame {f}: {s}")
            for idx, (x0, x1, top_z) in enumerate(ball.STEPS[:3]):
                cx = max(x0, min(s["x"], x1))
                cz = max(0.0, min(s["z"], top_z))
                dist_e = math.sqrt(((s["x"] - cx) / r_xy) ** 2 + ((s["z"] - cz) / r_z) ** 2)
                self.assertGreaterEqual(
                    dist_e, 1.0 - tol, f"step {idx} penetration at frame {f}: dist_e={dist_e:.4f}, state={s}"
                )

        source = (ROOT / "examples" / "first-shot" / "build_ball_scene.py").read_text(encoding="utf-8")
        self.assertIn(
            "primitive_ico_sphere_add(subdivisions=3, radius=BALL_RADIUS, location=(0.0, 0.0, 0.0))",
            source,
        )
        self.assertIn("transform_apply(", source)
        for line in source.splitlines():
            if "transform_apply(" in line:
                self.assertIn("location=False", line, f"transform_apply missing location=False: {line}")


class TestStudioCheck(unittest.TestCase):
    def test_frame_sequence_gap_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for i in range(1, 5):
                (d / f"frame_{i:04d}.png").write_bytes(b"png")
            ok, errs = studio_check.check_frame_sequence(d, 4)
            self.assertTrue(ok, errs)

            (d / "frame_0003.png").unlink()
            ok, errs = studio_check.check_frame_sequence(d, 4)
            self.assertFalse(ok)
            self.assertTrue(any("frame_0003.png" in e for e in errs))

    def test_repo_hygiene(self) -> None:
        ok, errs = studio_check.check_repo_hygiene(ROOT)
        self.assertTrue(ok, f"repo hygiene errors: {errs}")


class TestGdriveCache(unittest.TestCase):
    def test_sha256_and_sidecar_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.bin"
            p.write_bytes(b"hello-gemini-3d")
            sidecar, digest = gdrive_cache.write_sha256_sidecar(p)
            self.assertEqual(digest, gdrive_cache.sha256_file(p))
            ok, expected, actual = gdrive_cache.verify_sha256_sidecar(p, sidecar)
            self.assertTrue(ok)
            self.assertEqual(expected, actual)

            p.write_bytes(b"tampered")
            ok_bad, _, _ = gdrive_cache.verify_sha256_sidecar(p, sidecar)
            self.assertFalse(ok_bad)

    def test_ensure_folder_path_reuses_and_creates(self) -> None:
        import json

        calls = []

        def fake_runner(cmd):
            calls.append(cmd)
            if cmd[:3] == ["gdrive", "readonly", "ls"]:
                raise AssertionError(f"Unexpected unbounded/folder ls during path resolution: {cmd}")
            if cmd[:3] == ["gdrive", "readonly", "search"]:
                name = cmd[cmd.index("--name-exact") + 1]
                parent = cmd[cmd.index("--parent-id") + 1]
                if name == "gemini-3d-studio" and parent == "root":
                    data = [{"id": "root1", "name": "gemini-3d-studio", "mimeType": gdrive_cache.FOLDER_MIME}]
                else:
                    data = []
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(data), stderr="")
            if cmd[:3] == ["gdrive", "mutate", "mkdir"]:
                name = cmd[3]
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"id": f"id_{name}"}), stderr="")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        leaf = gdrive_cache.ensure_folder_path(["gemini-3d-studio", "cache", "blender"], runner=fake_runner)
        self.assertEqual(leaf, "id_blender")
        search_calls = [c for c in calls if c[:3] == ["gdrive", "readonly", "search"]]
        self.assertEqual(len(search_calls), 3)
        self.assertEqual(search_calls[0][search_calls[0].index("--parent-id") + 1], "root")
        self.assertEqual(search_calls[1][search_calls[1].index("--parent-id") + 1], "root1")
        mkdir_names = [c[3] for c in calls if c[:3] == ["gdrive", "mutate", "mkdir"]]
        self.assertEqual(mkdir_names, ["cache", "blender"])

    def test_list_folder_refuses_empty_folder_id(self) -> None:
        with self.assertRaises(ValueError):
            gdrive_cache.list_folder("")
        with self.assertRaises(ValueError):
            gdrive_cache.list_folder(None)  # type: ignore[arg-type]

    def test_status_captures_stderr_auth_and_uses_scoped_search(self) -> None:
        import io
        import json
        from contextlib import redirect_stdout

        calls = []

        def fake_runner(cmd):
            calls.append(cmd)
            if cmd == ["gdrive", "auth", "status"]:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout="", stderr="Authentication Status: Logged in\n"
                )
            if cmd[:3] == ["gdrive", "readonly", "search"]:
                name = cmd[cmd.index("--name-exact") + 1]
                parent = cmd[cmd.index("--parent-id") + 1]
                if name == "gemini-3d-studio" and parent == "root":
                    data = [{"id": "root1", "name": "gemini-3d-studio", "mimeType": gdrive_cache.FOLDER_MIME}]
                elif name == "blender" and parent == "cache1":
                    data = [{"id": "bl1", "name": "blender", "mimeType": gdrive_cache.FOLDER_MIME}]
                else:
                    data = []
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(data), stderr="")
            if cmd[:3] == ["gdrive", "readonly", "ls"]:
                self.assertGreater(len(cmd), 4, f"ls missing folder_id: {cmd}")
                folder_id = cmd[3]
                if folder_id == "root1":
                    data = [
                        {"id": "cache1", "name": "cache", "mimeType": gdrive_cache.FOLDER_MIME},
                        {"id": "shot1", "name": "first-shot", "mimeType": gdrive_cache.FOLDER_MIME},
                    ]
                elif folder_id == "bl1":
                    data = [{"id": "tar1", "name": "blender-4.5.3-linux-x64.tar.xz"}]
                else:
                    data = []
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(data), stderr="")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = gdrive_cache.main(["status"], runner=fake_runner)
        self.assertEqual(rc, 0)
        report = json.loads(buf.getvalue())
        self.assertIn("Logged in", report["auth"])
        self.assertEqual(report["root_id"], "root1")
        self.assertEqual([x["name"] for x in report["blender_cache"]], ["blender-4.5.3-linux-x64.tar.xz"])
        self.assertEqual([x["name"] for x in report["shots"]], ["first-shot"])
        for cmd in calls:
            if cmd[:3] == ["gdrive", "readonly", "ls"]:
                self.assertNotIn(cmd[3], ("--json", "--max"))

    def test_upsert_file_upload_vs_update_and_skip(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "final_v1.mp4"
            f.write_bytes(b"mp4data")

            def fake_runner(cmd):
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"id": "new_id"}), stderr="")

            up = gdrive_cache.upsert_file(f, "folder1", existing_items=[], runner=fake_runner)
            self.assertEqual(up["action"], "uploaded")
            self.assertEqual(up["id"], "new_id")

            existing = [{"id": "old_id", "name": "final_v1.mp4"}]
            upd = gdrive_cache.upsert_file(f, "folder1", existing_items=existing, runner=fake_runner)
            self.assertEqual(upd["action"], "updated")
            self.assertEqual(upd["id"], "old_id")

            sk = gdrive_cache.upsert_file(f, "folder1", existing_items=existing, skip_existing=True, runner=fake_runner)
            self.assertEqual(sk["action"], "skipped")
            self.assertEqual(sk["id"], "old_id")

    def test_retry_on_rate_limit(self) -> None:
        attempts = {"n": 0}
        sleeps = []

        def flaky(cmd):
            attempts["n"] += 1
            if attempts["n"] < 2:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Error 403: rateLimitExceeded")
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

        proc = gdrive_cache.run_gdrive(["readonly", "ls", "--json"], runner=flaky, retries=2, base_delay=0.1, sleep_fn=sleeps.append)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(sleeps, [0.1])

    def test_pack_and_extract_archive_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            frames = base / "frames"
            frames.mkdir()
            (frames / "frame_0001.png").write_bytes(b"png1")
            audio = base / "master.wav"
            audio.write_bytes(b"wavdata")
            arch = base / "shot_v1_frames_audio.tar.gz"
            meta = gdrive_cache.pack_shot_archive(arch, frames_dir=frames, audio_path=audio)
            self.assertEqual(meta["contents"], {"frames": 1, "audio": "master.wav"})
            self.assertEqual(meta["sha256"], gdrive_cache.sha256_file(arch))

            dest = base / "out"
            extracted = gdrive_cache.extract_archive_safe(arch, dest, overwrite=False)
            self.assertIn("frames/frame_0001.png", extracted)
            with self.assertRaises(FileExistsError):
                gdrive_cache.extract_archive_safe(arch, dest, overwrite=False)
            gdrive_cache.extract_archive_safe(arch, dest, overwrite=True)

            evil = base / "evil.tar.gz"
            import tarfile, io
            with tarfile.open(evil, "w:gz") as tf:
                info = tarfile.TarInfo(name="../escape.txt")
                payload = b"nope"
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
            with self.assertRaises(ValueError):
                gdrive_cache.extract_archive_safe(evil, dest, overwrite=True)

    def test_extract_archive_safe_internal_symlinks_and_exec_bit(self) -> None:
        import io
        import os
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            arch = base / "blender_like.tar.gz"
            with tarfile.open(arch, "w:gz") as tf:
                bin_info = tarfile.TarInfo(name="bin/blender")
                bin_data = b"#!/bin/sh\necho ok\n"
                bin_info.size = len(bin_data)
                bin_info.mode = 0o755
                tf.addfile(bin_info, io.BytesIO(bin_data))

                lib_info = tarfile.TarInfo(name="lib/a.so.1")
                lib_data = b"libdata"
                lib_info.size = len(lib_data)
                lib_info.mode = 0o644
                tf.addfile(lib_info, io.BytesIO(lib_data))

                sym_info = tarfile.TarInfo(name="lib/a.so")
                sym_info.type = tarfile.SYMTYPE
                sym_info.linkname = "a.so.1"
                tf.addfile(sym_info)

            dest = base / "dist"
            with self.assertRaises(ValueError):
                gdrive_cache.extract_archive_safe(arch, dest, allow_internal_links=False)

            extracted = gdrive_cache.extract_archive_safe(arch, dest, allow_internal_links=True)
            self.assertIn("bin/blender", extracted)
            self.assertIn("lib/a.so", extracted)
            self.assertNotEqual(os.stat(dest / "bin" / "blender").st_mode & 0o111, 0)
            self.assertTrue((dest / "lib" / "a.so").is_symlink())
            self.assertEqual(os.readlink(dest / "lib" / "a.so"), "a.so.1")

            escape = base / "escape_link.tar.gz"
            with tarfile.open(escape, "w:gz") as tf:
                bad = tarfile.TarInfo(name="lib/bad.so")
                bad.type = tarfile.SYMTYPE
                bad.linkname = "../../outside"
                tf.addfile(bad)
            with self.assertRaises(ValueError):
                gdrive_cache.extract_archive_safe(escape, base / "dist2", allow_internal_links=True)

    def test_dry_run_subcommands(self) -> None:
        import io
        from contextlib import redirect_stdout

        for argv in (
            ["--dry-run", "status"],
            ["--dry-run", "sync-blender", "--version", "4.5.3"],
            ["--dry-run", "restore-blender", "--version", "4.5.3"],
            ["--dry-run", "push-shot", "--shot", "demo", "--mp4", "renders/demo/final_v1.mp4"],
            ["--dry-run", "pull-shot", "--shot", "demo", "--list"],
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = gdrive_cache.main(argv)
            self.assertEqual(rc, 0, argv)
            self.assertIn("mode", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
