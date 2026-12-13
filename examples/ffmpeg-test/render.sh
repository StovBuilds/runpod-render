#!/usr/bin/env bash
# Renders a 5 second 1080p test clip with ffmpeg on the pod. Output: out/video.mp4
set -euo pipefail
mkdir -p out
echo "cores on this machine: $(nproc)"
ffmpeg -hide_banner -loglevel warning -y -f lavfi -i "testsrc2=size=1920x1080:rate=30:duration=5" \
  -c:v libx264 -preset medium -pix_fmt yuv420p out/video.mp4
ls -l out/video.mp4
