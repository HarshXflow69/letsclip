"""Check output ratios and preserve both edges when fitting a landscape source."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")


def main(data):
    os.environ.update(PEAKCUT_DATA=data, DATABASE_URL="")
    from studio import jobs, media, render
    directory = Path(data)
    source = directory / "edges.mp4"
    media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=lime:s=320x180:r=10:d=1",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
               "-vf", "drawbox=x=0:y=0:w=64:h=180:color=red:t=fill,drawbox=x=256:y=0:w=64:h=180:color=blue:t=fill",
               "-c:v", "libx264", "-c:a", "aac", "-shortest", str(source)])
    render.install_fonts()
    for ratio, expected in [("9:16", (1080, 1920)), ("16:9", (1920, 1080)),
                            ("1:1", (1080, 1080)), ("4:5", (1080, 1350)), ("original", (320, 180))]:
        clip = {"start": 0, "end": 1, "aspect_ratio": ratio, "layout": "fit", "captions": False,
                "hook": "", "preserve_audio": True}
        name = ratio.replace(":", "-")
        result = render.render_clip(source, directory / "clips", name, clip, [], 320, 180)
        file = directory / "clips" / result["file"]
        info = media.probe(file)
        assert (info["width"], info["height"]) == expected, (ratio, info)
        pixels = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(file), "-frames:v", "1", "-vf", "scale=160:90",
             "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, check=True).stdout
        frame = np.frombuffer(pixels, dtype=np.uint8).reshape(90, 160, 3)
        red, blue = frame[45, 8], frame[45, 151]
        assert int(red[0]) > int(red[2]) + 80 and int(blue[2]) > int(blue[0]) + 80, (ratio, red, blue)
        print(f"PASS {ratio} exports {expected[0]}x{expected[1]} and keeps both source edges")
    try:
        jobs.clean_options({"aspect_ratio": "0:0"})
    except ValueError:
        print("PASS invalid ratios are rejected")
    else:
        raise AssertionError("Invalid ratio accepted")
    assert render.output_size("original", 3840, 2160) == (1920, 1080)
    assert render.geometry(1920, 1080, "blur") == ("blur", 608, 466, 1444)
    print("PASS original ratio is bounded and existing vertical layout stays compatible")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-ratio-") as data:
        main(data)
