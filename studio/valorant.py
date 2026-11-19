"""Find round banners and likely multikills from local Valorant recordings."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from . import media

FPS = 2
BATCH_SECONDS = 90
MAX_SCAN_SECONDS = 600
OCR_SCRIPT = Path(__file__).with_name("valorant_ocr.ps1")
# Stretch the game's tall condensed lettering horizontally and invert the white text.
BANNER_FILTER = "scale=1600:900,crop=210:74:695:143,scale=315:50,format=gray,negate"
FEED_FILTER = "scale=1280:720,crop=330:110:950:49,scale=990:330"


def _feed_colors(frame, x1, y, x2):
    row = frame[max(0, y - 12):y + 13]
    left = row[:, max(0, x1 - 52):x1 + 53]
    right = row[:, max(0, x2 - 52):x2 + 53]
    if not left.size or not right.size:
        return False
    r, g, b = left.transpose(2, 0, 1)
    teal = (g - r >= 18) & (b - r >= 10)
    r, g, b = right.transpose(2, 0, 1)
    red = (r - g >= 35) & (r - b >= 25)
    return np.mean(teal) >= 0.18 and np.mean(red) >= 0.18


def _read_banners(path, start, duration, powershell, script):
    with tempfile.TemporaryDirectory(prefix="pk-hud-") as folder:
        # The OCR engine reads the three-letter banner with a tight crop and the longer one with a margin.
        filters = (f"[0:v]fps={FPS}:start_time=0,split[banner][feed];"
                   f"[banner]{BANNER_FILTER},split[tight][margin];"
                   f"[margin]pad=355:90:20:20:white[padded];[feed]{FEED_FILTER}[kills]")
        media.run(["ffmpeg", "-hide_banner", "-v", "error", "-threads", "4", "-ss", str(start),
                   "-t", str(duration), "-i", str(path), "-filter_complex_threads", "2", "-filter_complex", filters,
                   "-map", "[tight]", "-q:v", "3", str(Path(folder) / "tight-%05d.jpg"),
                   "-map", "[padded]", "-q:v", "3", str(Path(folder) / "padded-%05d.jpg"),
                   "-map", "[kills]", "-q:v", "3", str(Path(folder) / "feed-%05d.jpg")], timeout=150)
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "PEAKCUT_OCR_DIR": folder}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", creationflags=media.NO_WINDOW, timeout=90, check=True)
        seen, feed = set(), set()
        frame_name, frame = "", None
        for line in result.stdout.splitlines():
            match = re.fullmatch(r"(?:tight|padded)-(\d+) (ACE|CLUTCH)", line.strip())
            if match:
                at = start + (int(match[1]) - 1) / FPS
                if start <= at < start + duration:
                    seen.add((at, match[2]))
                continue
            match = re.fullmatch(r"(feed-(\d+)) (\d+) (\d+) (\d+) (\w+) (\w+)", line.strip())
            if not match:
                continue
            name, index, x1, y, x2, killer, victim = match.groups()
            at = start + (int(index) - 1) / FPS
            if not start <= at < start + duration:
                continue
            if frame_name != name:
                with Image.open(Path(folder) / f"{name}.jpg") as picture:
                    frame = np.asarray(picture.convert("RGB"), dtype=np.int16)
                frame_name = name
            if _feed_colors(frame, int(x1), int(y), int(x2)):
                feed.add((at, killer.casefold(), victim.casefold()))
        return sorted(seen), sorted(feed)


def _confirm_banners(readings):
    """Require two neighboring readings, then keep one timestamp per banner."""
    events, previous = [], {}
    for at, label in sorted(set(readings)):
        last = previous.get(label)
        previous[label] = at
        if last is None or at - last > 1.5:
            continue
        if any(event_label == label and abs(at - event_time) < 10 for event_time, event_label in events):
            continue
        events.append((last, label))
    return events


def _feed_streaks(readings):
    sightings = {}
    for at, killer, victim in sorted(set(readings)):
        known = sightings.setdefault(killer, [])
        # A row persists and moves down as new rows arrive. Count the victim once per streak.
        if any(at - prior < 24 and victim[:4] == name[:4] for prior, name in known):
            continue
        known.append((at, victim))
    streaks = []
    for kills in sightings.values():
        group = []
        for at, _victim in kills:
            if group and (at - group[-1] > 12 or at - group[0] > 22):
                if len(group) >= 3:
                    streaks.append((group[0], group[-1], min(len(group), 5)))
                group = []
            group.append(at)
        if len(group) >= 3:
            streaks.append((group[0], group[-1], min(len(group), 5)))
    return sorted(streaks)


def _scan(path, start, end):
    powershell = shutil.which("powershell.exe") if os.name == "nt" else None
    if not powershell:
        return [], [], "Windows English OCR is needed to scan the Valorant HUD."
    if end - start > MAX_SCAN_SECONDS:
        return [], [], "Choose a range of ten minutes or less to scan the Valorant HUD."
    script = OCR_SCRIPT.read_text(encoding="utf-8")
    readings, feed = [], []
    while start < end:
        duration = min(BATCH_SECONDS, end - start)
        try:
            banners, kills = _read_banners(path, start, duration, powershell, script)
            readings.extend(banners)
            feed.extend(kills)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return [], [], "PeakCut could not read the Valorant HUD locally."
        start += duration
    return _confirm_banners(readings), _feed_streaks(feed), ""


def find_cuts(path, start, end, shortest, longest, count):
    banners, streaks, note = _scan(path, start, end)
    cuts = suggested_cuts(banners, start, end, shortest, longest, count)
    for first, last, kills in sorted(streaks, key=lambda streak: (-streak[2], streak[0])):
        if len(cuts) >= count:
            break
        finish = min(end, max(last + 4, start + shortest))
        begin = max(start, min(first - 4, finish - shortest), finish - longest)
        if begin > first or finish <= last or any(begin < cut["end"] and finish > cut["start"] for cut in cuts):
            continue
        label = f"{kills}K FEED"
        cuts.append({"start": round(begin, 2), "end": round(finish, 2), "hud_time": round(first, 2),
                     "hud_banner": label, "title": f"Valorant {kills}K kill-feed streak", "score": 0,
                     "description": "", "hook": "", "hashtags": ["Valorant"],
                     "reason": f"The kill feed shows {kills} eliminations by the same player."})
    return sorted(cuts, key=lambda cut: cut["start"]), note


def suggested_cuts(events, start, end, shortest, longest, count):
    cuts = []
    for at, label in sorted(events, key=lambda item: (item[1] != "CLUTCH", item[0])):
        finish = min(end, max(at + 4, start + shortest))
        begin = max(start, finish - longest)
        if finish - begin < min(shortest, end - start):
            continue
        if any(begin < cut["end"] and finish > cut["start"] for cut in cuts):
            continue
        cuts.append({"start": round(begin, 2), "end": round(finish, 2), "hud_time": round(at, 2),
                     "hud_banner": label, "title": f"Valorant {label}", "score": 0, "description": "",
                     "hook": "", "hashtags": ["Valorant"], "reason": f"{label} round-end banner detected."})
        if len(cuts) == count:
            break
    return sorted(cuts, key=lambda cut: cut["start"])
