"""Thin wrappers around FFmpeg and FFprobe."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


def ensure_ffmpeg() -> None:
    """Checks for FFmpeg, and finds a WinGet installation that is not on PATH."""
    if not shutil.which("ffmpeg"):
        packages = Path(os.getenv("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        for folder in packages.glob("Gyan.FFmpeg*/**/bin") if packages.exists() else ():
            os.environ["PATH"] += os.pathsep + str(folder)
            break
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise RuntimeError(f"Not installed or not on PATH: {', '.join(missing)}")


def run(cmd: list[str], *, cwd: Path | None = None, timeout: int = 1800) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            cwd=cwd, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} failed ({result.returncode}): {result.stderr[-2000:]}")
    return result


def ffmpeg(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "warning", *args], cwd=cwd)


def probe(path: Path) -> dict[str, Any]:
    result = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], timeout=60)
    return json.loads(result.stdout)


def media_duration(path: Path) -> float:
    return float(probe(path)["format"]["duration"])
