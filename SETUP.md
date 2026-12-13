# Setup guide for Claude Code

Paste this into Claude Code:

> Set up https://github.com/StovBuilds/runpod-render in this project. Follow its SETUP.md.

---

Instructions for Claude Code. Work through these steps in order and tell the user what you are doing.

1. **Get the tool.** Clone `https://github.com/StovBuilds/runpod-render` into the project (for example `tools/runpod-render`), or copy the single file `runpod-render.py` and make it executable.
2. **Check the requirements.** Run `python3 --version`, `rsync --version` and `ssh -V`. If one is missing, tell the user how to install it for their system and stop until it is there. Nothing else is needed: the tool uses only the Python standard library.
3. **SSH key.** Check for `~/.ssh/id_ed25519.pub`. If it does not exist, create one with `ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519`. Never print or upload the private key. (If the user prefers another key, pass `--pubkey <file>` later.)
4. **RunPod API key. The user does this, not you.** Ask them to create a key in the RunPod console (Settings, API Keys), then set it in their own shell, for example `export RUNPOD_API_KEY=...` in their shell profile. Do not ask them to paste the key into this chat. Never write it to a file in the project and never commit it. Check only that it is set, without printing it: `test -n "$RUNPOD_API_KEY" && echo set`. They also need a little credit on the RunPod account.
5. **Run the example.** This costs about a cent. Tell the user that before you run it:
   ```
   ./runpod-render.py run examples/ffmpeg-test --pull out/video.mp4 \
     --setup "apt-get update -qq && apt-get install -y -qq ffmpeg >/dev/null" \
     -- bash render.sh
   ```
   Expect a timing breakdown and a cost at the end, and `examples/ffmpeg-test/out/video.mp4` on disk.
6. **Confirm the pod is gone.** Run `./runpod-render.py list`. It must say there are no `runpod-render-` pods. If one is listed, run `./runpod-render.py cleanup` and check again. If it still will not delete, tell the user the pod id and send them to https://www.runpod.io/console/pods.
7. **Report back.** Tell the user the timings and cost the run printed, and show how to run their own job: `./runpod-render.py run <jobdir> --pull <output path> -- <command>`.

Rules: never print, log or commit the API key. Only delete pods through `cleanup` (it only touches pods named `runpod-render-*`).
