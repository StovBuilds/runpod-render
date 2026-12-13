# runpod-render

Rent a big CPU computer for a few minutes, run one job on it, throw it away. A single-file, stdlib-only Python 3 CLI for the [RunPod](https://www.runpod.io) API. by StovBuilds.

```
./runpod-render.py run ./myjob --pull out/video.mp4 -- bash render.sh
```

What happens:

1. Creates a 32 vCPU CPU pod (Secure cloud), trying the `cpu3c`, `cpu5c`, `cpu3g`, `cpu5g` flavours in order, and retrying for a while if nothing is in stock.
2. Waits for SSH. If SSH never comes up it deletes that pod and tries a fresh one (max 3).
3. `rsync`s your job folder up, runs your command there (output streams live), `rsync`s the paths you asked for back.
4. **Deletes the pod and checks it is really gone.** Then prints a timing breakdown and the cost.

## Why

Rendering video, frames or anything CPU-heavy on a 32 core machine is much faster than on a laptop or a small server, and RunPod bills by the second. A job that takes 3 minutes costs pennies. The catch is the bill if you forget to turn it off, so the delete is the part that matters here:

- the delete runs in a `finally` block, so it happens when your job fails
- it also runs on Ctrl-C and `SIGTERM`
- a hard `--max-runtime` (default 1 hour) deletes the pod even if something hangs
- deletion is confirmed (`DELETE`, then `GET` must return 404). If it cannot be confirmed, you get a loud warning with the pod id and the dashboard link

## Quick start

You need `python3`, `rsync`, `ssh`, an SSH key (`~/.ssh/id_ed25519.pub`), and a RunPod API key.

```bash
export RUNPOD_API_KEY=...        # create one in the RunPod console; never commit it

./runpod-render.py run examples/ffmpeg-test --pull out/video.mp4 \
    --setup "apt-get update -qq && apt-get install -y -qq ffmpeg >/dev/null" \
    -- bash render.sh

./runpod-render.py list          # should say: no runpod-render- pods
```

The example renders a 5 second 1080p test clip on the pod and copies `out/video.mp4` back. Your job is anything you can run from a shell inside a folder: put the files in a directory, pass the command after `--`.

## Commands

| Command | What it does |
| --- | --- |
| `run <jobdir> [--pull REL ...] [options] -- <command>` | create pod, run, pull, delete |
| `list [--all]` | pods named `runpod-render-*` (`--all` shows every pod on the account, read only) |
| `cleanup` | delete every pod named `runpod-render-*` (never touches other pods) |

Options for `run`: `--setup CMD`, `--vcpu N` (32), `--image IMAGE`, `--disk GB` (40), `--pubkey FILE`, `--max-runtime SEC` (3600), `--ssh-timeout SEC` (420), `--stock-timeout SEC` (600). Env: `RUNPOD_API_KEY` (required), `RUNPOD_RENDER_VCPU`, `RUNPOD_RENDER_IMAGE`, `RUNPOD_API_URL`.

The default image is `mcr.microsoft.com/playwright:v1.63.0-noble` (Chromium and Node included), handy for headless browser rendering. Use any Debian/Ubuntu based image: the pod installs `openssh-server` and `rsync` itself at start-up. Install anything else with `--setup`.

## Cost example

Example only, prices change: a 32 vCPU CPU pod was about $0.96 per hour when this was written. A 3 minute job is about 5 cents. The example job above takes well under a minute of pod time, around a cent. The tool prints hours x the hourly price from the create response at the end of every run.

## Safety notes

- The API key is read from `RUNPOD_API_KEY` only. It is never read from a file, never printed, never sent anywhere except the RunPod API.
- Your job folder is copied to a machine you rent. Do not put secrets in it that you would not put on a rented server. It is deleted with the pod.
- The tool only ever lists and deletes pods whose name starts with `runpod-render-`.
- After a run, `./runpod-render.py list` is a cheap way to confirm nothing is left. Check the [RunPod console](https://www.runpod.io/console/pods) now and then too.
- `kill -9` cannot be caught. If you do that, run `cleanup`.
- API note: this uses the RunPod API at `https://api.runpod.io/v2` (override with `RUNPOD_API_URL`).

## Licence

MIT. See `LICENSE`.
