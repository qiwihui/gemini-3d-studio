---
name: colab-operator
description: Operate Google Colab GPU/CPU sessions via the google-colab-cli tool for remote 3D rendering and compute.
---

# Colab CLI operator

Operate Google Colab sessions via `colab` (installed from `google-colab-cli`).

## Mental model

- A session is a live Jupyter kernel on a rented VM. `colab new -s <name>` allocates a billable VM and `colab stop -s <name>` releases it.
- Kernel state persists across `colab exec` calls in the same session.
- Default working directory on the remote VM is `/content`. Prefer explicit paths under `/content/...`.
- Always pass `-s <name>` so parallel or resumed calls target the exact runtime.

## Authentication

The global `--auth` flag defaults to `oauth2` and must appear before the subcommand.

- Headless / agent mode (`--auth=adc`):
  ```bash
  gcloud auth application-default login \
      --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
  ```
  All four scopes are required. Missing `colaboratory` or `userinfo.email` causes 401 errors from the Colab backend.
- Interactive mode (`--auth=oauth2`): run `colab --auth=oauth2 sessions` once in an interactive terminal to complete browser sign-in.
- Verify auth with `colab --auth=adc whoami` or `colab --auth=adc sessions`.
- Do not run `colab auth` to fix a CLI 401/403. `colab auth` injects VM-side GCP credentials inside the kernel and requires a TTY.

## Verified commands

```bash
# Provision a runtime (supported GPU values: T4, L4, G4, A100, H100)
colab --auth=adc new -s gemini-3d --gpu T4

# Inspect sessions and compute-unit balance
colab --auth=adc sessions
colab --auth=adc status -s gemini-3d
colab --auth=adc usage

# File transfer (single file per call; pack directories as tar.gz)
colab --auth=adc upload -s gemini-3d local_bundle.tar.gz /content/gemini_3d_job/scene_bundle.tar.gz
colab --auth=adc download -s gemini-3d /content/gemini_3d_job/output.tar.gz output.tar.gz

# Execute a local Python script on the remote kernel
colab --auth=adc exec -s gemini-3d -f scripts/colab_blender_worker.py

# Release the VM when done
colab --auth=adc stop -s gemini-3d
```

## Gotchas

- An unrecognized `--gpu` value silently falls back to `A100` in `colab`. Only pass `T4`, `L4`, `G4`, `A100`, or `H100`.
- A `400` response on `colab new` with a GPU usually means the account lacks quota or entitlement for that GPU. Fall back to `T4` or CPU.
- `colab upload` and `colab download` transfer single files. Pack multi-file scenes or PNG output sequences into a `.tar.gz` archive before transfer.
- Never run `colab repl`, `colab auth`, `colab drivemount`, or bare `colab ssh` from an unattended agent. All four expect a TTY or allocate an unrecorded session.
- Always run `colab stop -s <name>` in a `finally` block or immediately after downloading outputs so idle GPUs stop burning compute units.
- To isolate parallel agent runs, pass `--config /tmp/agent-colab.json` before the subcommand.
