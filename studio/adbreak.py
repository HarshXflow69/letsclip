"""Recognize explicit commercial-break slates locally and track excluded stream ranges."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import media

INTERVAL = 12
STALE_SECONDS = 60


def is_ad_text(text):
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return bool(re.search(r"\bcommercial break (?:is )?in progress\b|\btaking an ad break\b|"
                          r"\badvertisement (?:in progress|break)\b|\bad break (?:in progress|ends in)\b", text))


def read_slate(path):
    powershell = shutil.which("powershell.exe") if os.name == "nt" else None
    if not powershell:
        raise RuntimeError("Live ad detection needs Windows English OCR.")
    script = Path(__file__).with_name("valorant_ocr.ps1").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="pk-ad-") as folder:
        media.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ss", "0.5",
                   "-frames:v", "1", "-vf", "scale=1280:-2,format=yuvj420p", "-threads", "1",
                   "-q:v", "3", str(Path(folder) / "slate.jpg")], timeout=8)
        if not (Path(folder) / "slate.jpg").exists():
            raise RuntimeError("The latest stream frame could not be read.")
        result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                env={**os.environ, "PEAKCUT_OCR_MODE": "adbreak", "PEAKCUT_OCR_DIR": folder},
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                creationflags=media.NO_WINDOW, timeout=15)
        if result.returncode:
            raise RuntimeError("Live ad detection needs a working Windows English OCR engine.")
        return is_ad_text(result.stdout[:12000])


class Breaks:
    def __init__(self):
        self.lock = threading.RLock()
        self.ranges = []
        self.opened = None
        self.clear_since = None
        self.last_end = -1.0
        self.last_ok = time.monotonic()
        self.note = ""

    def observe(self, start, end, advert):
        with self.lock:
            if end <= self.last_end:
                return
            self.last_end, self.last_ok, self.note = end, time.monotonic(), ""
            if advert:
                if self.opened is None:
                    self.opened = max(0.0, start - 6)
                self.clear_since = None
            elif self.opened is not None:
                if self.clear_since is None:
                    self.clear_since = start
                else:
                    self.ranges.append([self.opened, self.clear_since])
                    self.ranges = self.ranges[-4096:]
                    self.opened, self.clear_since = None, None

    def snapshot(self):
        with self.lock:
            if self.opened is not None and time.monotonic() - self.last_ok > STALE_SECONDS:
                self.ranges.append([self.opened, self.last_end + INTERVAL])
                self.opened, self.clear_since = None, None
                self.note = "Ad detection is stale. AI checks resumed."
            ranges = list(self.ranges)
            if self.opened is not None:
                ranges.append([self.opened, max(self.last_end, self.opened)])
            return {"paused": self.opened is not None, "ranges": ranges, "note": self.note}

    def overlaps(self, start, end):
        state = self.snapshot()
        if state["paused"] and end > state["ranges"][-1][0]:
            return True
        return any(start < b and end > a for a, b in state["ranges"])
