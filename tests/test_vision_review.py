"""Bounded visual evidence and post-text uncertainty checks, without cloud calls."""
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

sys.path.insert(0, ".")


def main(folder):
    os.environ.update(PEAKCUT_DATA=folder, DATABASE_URL="", PEAKCUT_ACCOUNTS="0",
                      PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0")
    from studio import ai, brain, media, post_text, vision_review

    source = Path(folder) / "sample.mp4"
    media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x180:r=15:d=3",
               "-f", "lavfi", "-i", "anullsrc", "-t", "3", "-c:v", "libx264", "-c:a", "aac", str(source)])
    picture = vision_review.contact_sheet(source, 0, 3)
    with Image.open(io.BytesIO(picture)) as image:
        assert image.size == (768, 1368)
        assert image.getpixel((380, 240))[0] > 200
    for a, b in ((-1, 2), (0, float("inf")), (2, 1), (0, 181)):
        try:
            vision_review.contact_sheet(source, a, b)
            raise AssertionError("The invalid review span was accepted")
        except ValueError:
            pass
    print("PASS real three-frame extraction and bounded input spans")

    reviewed = {"decision": "reject", "confidence": "high", "reason": "All samples show a commercial slate.",
                "observations": ["Commercial break text"], "uncertain_names": []}
    with patch.object(ai, "ready", return_value=True), patch.object(ai, "see", return_value=(json.dumps(reviewed), 10, 5)) as see, patch.object(vision_review.usage, "record"):
        result = vision_review.inspect_candidate(source, 0, 3)
        assert result["status"] == "reviewed" and result["decision"] == "reject"
        assert see.call_args.kwargs["timeout"] == 18
        reviewed["confidence"] = "low"
        see.return_value = json.dumps(reviewed), 10, 5
        assert vision_review.inspect_candidate(source, 0, 3)["decision"] == "uncertain"
        see.side_effect = httpx.ReadTimeout("timeout")
        assert vision_review.inspect_candidate(source, 0, 3)["status"] == "unavailable"
        see.side_effect = None
        see.return_value = "Not JSON", 0, 0
        assert vision_review.inspect_candidate(source, 0, 3)["decision"] == "uncertain"
    print("PASS high-confidence slate rejection, uncertain keeps, malformed output and timeout recovery")

    directory = Path(folder) / "job"
    (directory / "clips").mkdir(parents=True)
    (directory / "words.json").write_text(json.dumps([{"s": 0, "w": "The first ride is free."}]), encoding="utf-8")
    clip = {"start": 0, "end": 3, "file": "clip.mp4"}
    (directory / "clips" / "clip.mp4").write_bytes(source.read_bytes())
    job = {"dir": str(directory), "uploader": "Creator"}
    draft = {"youtube": {"title": "The first ride is free", "description": "A free ride in a game.", "keywords": []},
             "instagram": {"title": "A free ride", "caption": "The first ride is free.", "keywords": []}}
    visual = {"status": "reviewed", "decision": "keep", "observations": ["A character next to a vehicle"], "uncertain_names": ["Panervo"]}
    with patch.object(vision_review, "inspect_candidate", return_value=visual) as inspect, patch.object(brain, "ask_ai", return_value=(draft, "test", 10)) as ask:
        result = post_text.generate(job, clip)
        assert inspect.called and result["visual_review"]["status"] == "reviewed"
        assert "A character next to a vehicle" in ask.call_args.args[0]
        assert result["warnings"]
        draft["youtube"]["title"] = "Panervo app demo"
        try:
            post_text.generate(job, clip)
            raise AssertionError("The uncertain name was accepted")
        except ValueError as error:
            assert "unclear name" in str(error)
        confirmed = post_text.generate(job, clip, context="Confirmed spelling Panervo. This is an app demo.")
        assert "Panervo" in confirmed["youtube"]["title"]
        draft["youtube"]["title"] = "Scooter app demo"
        try:
            post_text.generate(job, clip)
            raise AssertionError("An unsupported app demo was accepted")
        except ValueError as error:
            assert "unsupported event" in str(error)
    print("PASS post drafts include real visual evidence, uncertainty warning and unsupported-claim rejection")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="lc-vision-") as folder:
        main(folder)
