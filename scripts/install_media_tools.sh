#!/usr/bin/env bash
# Installs FFmpeg and the caption fonts on an Ubuntu runner. A package mirror sometimes hangs,
# so every attempt has a time limit.
set -uo pipefail

options=(-qq -o Acquire::Retries=2 -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20
  -o DPkg::Lock::Timeout=60)
for attempt in 1 2 3; do
  if sudo timeout --kill-after=10 90 apt-get "${options[@]}" update &&
    sudo DEBIAN_FRONTEND=noninteractive timeout --kill-after=10 180 apt-get "${options[@]}" install -y \
      --no-install-recommends ffmpeg fonts-montserrat fonts-noto-core; then
    exit 0
  fi
  echo "Attempt $attempt failed" >&2
  sudo dpkg --configure -a
  sleep 5
done
exit 1
