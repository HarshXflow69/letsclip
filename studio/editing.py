"""Validated edit decisions and bounded preview assets for a clip's source."""
import hashlib
import json
import math
import subprocess
import threading
from pathlib import Path

import numpy as np

from . import media

_preview_slots = threading.BoundedSemaphore(2)


def ranges(value, start, end):
    if value is None or value == []:
        return []
    if not isinstance(value, list) or len(value) > 16:
        raise ValueError("Use up to 16 kept segments.")
    result = []
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Each segment needs a start and end.")
        if any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in pair):
            raise ValueError("Segment timestamps must be finite numbers.")
        a, b = map(float, pair)
        if a < start - 0.01 or b > end + 0.01 or b - a < 0.1:
            raise ValueError("Keep segments within the clip's start and end, at least 0.1 seconds long.")
        if any(a < old_b and b > old_a for old_a, old_b in result):
            raise ValueError("Kept segments must not overlap.")
        result.append([round(a, 3), round(b, 3)])
    return result


def source(job, clip):
    path = Path(clip.get("src") or job.get("source_path") or job.get("source", {}).get("path") or "")
    if not path.is_file():
        raise FileNotFoundError("The original source is unavailable for editing.")
    offset = float(clip.get("src_offset", 0))
    info = media.probe(path)
    lo = max(offset, clip["start"] - 8)
    hi = min(offset + info["duration"], clip["end"] + 8)
    if hi <= lo or hi - lo > 210:
        raise ValueError("The source preview must be within 210 seconds.")
    return path, offset, lo, hi


def preview(job, clip):
    path, offset, lo, hi = source(job, clip)
    key = hashlib.sha256(f'{path.stat().st_size}:{path.stat().st_mtime_ns}:{lo}:{hi}'.encode()).hexdigest()[:12]
    name = f"edit-{clip['id']}-{key}"
    folder = Path(job["dir"]) / "clips"
    folder.mkdir(exist_ok=True)
    destination = folder / (name + ".mp4")
    data_path = folder / (name + ".json")
    if data_path.is_file() and destination.is_file():
        return json.loads(data_path.read_text(encoding="utf-8"))
    if not _preview_slots.acquire(blocking=False):
        raise ValueError("Two source previews are being prepared. Try again shortly.")
    temporary = folder / (name + ".partial.mp4")
    try:
        # Duplicate calls for the same clip are serialized by the caller.
        # Output seeking also handles live MPEG-TS pieces with non-zero packet timestamps.
        media.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(path),
                   "-ss", str(lo - offset), "-t", str(hi - lo),
                   "-map", "0:v:0", "-map", "0:a:0", "-vf", "scale=640:-2", "-r", "15",
                   "-c:v", "libx264", "-preset", "ultrafast", "-crf", "27", "-c:a", "aac",
                   "-movflags", "+faststart", str(temporary)], timeout=150)
        destination_size = temporary.stat().st_size
        temporary.replace(destination)
        audio = subprocess.run(["ffmpeg", "-v", "error", "-i", str(destination), "-vn", "-ac", "1",
                                "-ar", "1000", "-f", "f32le", "-"], capture_output=True, timeout=25,
                               creationflags=media.NO_WINDOW, check=True).stdout
        values = np.frombuffer(audio, dtype=np.float32)
        peaks = [round(float(np.max(np.abs(part))), 4) if len(part) else 0
                 for part in np.array_split(values, 160)]
        result = {"file": destination.name, "start": lo, "end": hi, "peaks": peaks,
                  "bytes": destination_size}
        data_path.write_text(json.dumps(result), encoding="utf-8")
        return result
    finally:
        temporary.unlink(missing_ok=True)
        _preview_slots.release()
