"""Verify exact cuts and the Valorant preview-to-caption workflow."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")


def main(root):
    base = "http://127.0.0.1:8765"
    os.environ.update(PEAKCUT_DATA=str(root), PEAKCUT_ACCOUNTS="0", DATABASE_URL="",
                      PEAKCUT_PUBLIC_URL=base, PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0")
    from studio import ai, brain, media, posting, server, transcribe, valorant

    source = root / "fixture.mp4"
    media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x90:r=25:d=1",
               "-f", "lavfi", "-i", "color=blue:s=160x90:r=25:d=3",
               "-f", "lavfi", "-i", "anullsrc", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
               "-map", "[v]", "-map", "2:a", "-t", "4", "-c:v", "libx264", "-c:a", "aac", str(source)])
    payload = source.read_bytes()
    body = {"name": source.name, "size": len(payload)}

    def wait_for_job(client, job_id, predicate):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            job = client.get(f"/api/jobs/{job_id}").json()
            if predicate(job):
                return job
            time.sleep(0.2)
        raise AssertionError("The job did not finish")

    def submit(client, options):
        upload = client.post("/api/upload/start", json=dict(body, options=options))
        assert upload.status_code == 200, upload.text
        upload_id = upload.json()["id"]
        assert client.put(f"/api/upload/{upload_id}/0", content=payload).status_code == 200
        finished = client.post(f"/api/upload/{upload_id}/finish")
        assert finished.status_code == 200, finished.text
        return wait_for_job(client, finished.json()["id"], lambda job: job["status"] in ("done", "error"))

    with (TestClient(server.app, base_url=base, headers={"Origin": base}) as client,
          patch.object(ai, "call", side_effect=AssertionError("Unexpected AI call")) as ai_call,
          patch.object(transcribe, "transcribe", return_value=[{"w": "test", "s": 0.1, "e": 0.5}]) as speech):
        assert "Cut this range" in client.get("/app").text
        options = {"exact_cut": True, "range_start": 1, "range_end": 3, "captions": False}
        for invalid in ({"exact_cut": True}, dict(options, range_end=1)):
            result = client.post("/api/upload/start", json=dict(body, options=invalid))
            assert result.status_code == 400, result.text
        invalid_job = submit(client, dict(options, range_end=10))
        assert invalid_job["status"] == "error" and "within the video" in invalid_job["error"], invalid_job
        print("PASS rejects missing, reversed and out-of-bounds timestamps")

        job = submit(client, options)
        assert job["status"] == "done" and len(job["clips"]) == 1, job
        clip = job["clips"][0]
        assert (clip["start"], clip["end"], clip["score"]) == (1, 3, 0), clip
        assert not ai_call.called and not speech.called
        response = client.get(f"/media/{job['id']}/{clip['file']}")
        assert response.status_code == 200
        output = root / "download.mp4"
        output.write_bytes(response.content)
        assert abs(media.probe(output)["duration"] - 2) < 0.08
        frame = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(output), "-frames:v", "1",
             "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
            check=True, capture_output=True).stdout
        assert len(frame) == 3 and frame[2] > frame[0] + 50, frame
        print("PASS exports only the requested two seconds without an AI or speech call")

        response = client.post(f"/api/jobs/{job['id']}/clips/{clip['id']}/render",
                               json={"aspect_ratio": "16:9", "layout": "fit"})
        assert response.status_code == 200, response.text
        job = wait_for_job(client, job["id"], lambda current: current["clips"][0]["version"] == 2)
        changed = job["clips"][0]
        assert (changed["output_width"], changed["output_height"]) == (1920, 1080)
        assert changed["aspect_ratio"] == "16:9" and changed["layout"] == "fit"
        print("PASS the clip editor can change the saved ratio and full-frame layout")

        job = submit(client, dict(options, captions=True))
        assert job["status"] == "done", job
        assert not ai_call.called and speech.call_count == 1
        assert abs(len(speech.call_args.args[0]) / 16000 - 2) < 0.08
        ass = next(root.glob("users/*/jobs/" + job["id"] + "/clips/*.ass")).read_text(encoding="utf-8")
        assert "Dialogue:" in ass and "TEST" in ass.upper(), ass
        print("PASS generates captions from the selected audio without a provider call")

        words = [{"w": "test", "s": i * 0.35, "e": i * 0.35 + 0.2} for i in range(8)]
        candidate = {"start": 0, "end": 4, "title": "Clutch preview", "score": 90,
                     "hook": "", "description": "", "hashtags": []}
        speech.return_value = words
        with (patch.object(transcribe, "model_ready", return_value=True),
              patch.object(brain, "find_clips", return_value=([candidate], {"model": "test-model"})) as find,
              patch.object(brain, "english_captions", side_effect=lambda raw, *_args, **_kwargs: raw) as captions):
            assert "Valorant Studio" in client.get("/app/valorant").text
            job = submit(client, {"valorant_review": True, "captions": True})
            assert job["status"] == "done" and len(job["clips"]) == 1, job
            clip = job["clips"][0]
            assert find.call_args.kwargs["game"] == "valorant"
            assert clip["captions"] is False and not captions.called
            assert client.get(f"/media/{job['id']}/{clip['file']}").status_code == 200
            directory = next(root.glob("users/*/jobs/" + job["id"] + "/clips"))
            subtitle = directory / (clip["id"] + ".ass")
            assert "Dialogue:" not in subtitle.read_text(encoding="utf-8")
            print("PASS Valorant drafts render a playable preview with captions off")

            response = client.post(f"/api/jobs/{job['id']}/clips/{clip['id']}/render",
                                   json={"captions": True, "start": 0.5, "end": 3.5})
            assert response.status_code == 200, response.text
            job = wait_for_job(client, job["id"], lambda current: current["clips"][0]["version"] == 2)
            clip = job["clips"][0]
            assert clip["status"] == "done" and clip["captions"] is True
            assert (clip["start"], clip["end"]) == (0.5, 3.5)
            assert captions.called and "Dialogue:" in subtitle.read_text(encoding="utf-8")
            print("PASS selected trim and captions render together after review")

            find.reset_mock()
            captions.reset_mock()
            candidate.pop("fixed_words", None)
            candidate.pop("fixed_for", None)
            assert "GTA Studio" in client.get("/app/gta").text
            job = submit(client, {"gta_review": True, "captions": True})
            assert job["status"] == "done" and len(job["clips"]) == 1, job
            clip = job["clips"][0]
            assert find.call_args.kwargs["game"] == "GTA 6"
            assert clip["captions"] is False and not captions.called
            response = client.post(f"/api/jobs/{job['id']}/clips/{clip['id']}/render",
                                   json={"captions": True, "start": 0.5, "end": 3.5})
            assert response.status_code == 200, response.text
            job = wait_for_job(client, job["id"], lambda current: current["clips"][0]["version"] == 2)
            assert job["clips"][0]["status"] == "done" and captions.called
            print("PASS GTA uses the existing picker and supports captioning after preview")

        with patch.object(posting.creators, "get") as creator:
            posting.on_clip_ready({"options": {"valorant_review": True}}, candidate)
            posting.on_clip_ready({"options": {"gta_review": True}}, candidate)
            assert not creator.called
        print("PASS Valorant review cuts bypass automatic posting")

        readings = [(0.5, "ACE"), (2, "CLUTCH"), (2.5, "CLUTCH"), (2.5, "CLUTCH"), (3, "CLUTCH")]
        assert valorant._confirm_banners(readings) == [(2, "CLUTCH")]
        with (patch.object(valorant, "_scan", return_value=([(2, "CLUTCH")], [], "")),
              patch.object(brain, "find_clips", side_effect=AssertionError("Unexpected transcript AI")) as find):
            speech.reset_mock()
            job = submit(client, {"valorant_review": True})
            assert job["status"] == "done" and len(job["clips"]) == 1, job
            clip = job["clips"][0]
            assert (clip["hud_banner"], clip["hud_time"], clip["captions"]) == ("CLUTCH", 2, False)
            assert not find.called and not speech.called
            assert client.get(f"/media/{job['id']}/{clip['file']}").status_code == 200
            response = client.post(f"/api/jobs/{job['id']}/clips/{clip['id']}/render",
                                   json={"captions": True, "start": 1, "end": 4})
            assert response.status_code == 200, response.text
            job = wait_for_job(client, job["id"], lambda current: current["clips"][0]["version"] == 2)
            assert job["clips"][0]["status"] == "done" and speech.call_count == 1 and not ai_call.called
        print("PASS confirmed banners make a local draft that can be trimmed and captioned afterward")

        feed = [(0.5, "jett", "omen"), (1, "jett", "omen"), (1.5, "jett", "sage"), (2.5, "jett", "raze")]
        assert valorant._feed_streaks(feed) == [(0.5, 2.5, 3)]
        speech.return_value = []
        with (patch.object(transcribe, "model_ready", return_value=True),
              patch.object(valorant, "_scan", return_value=([], [], "")) as scan):
            job = submit(client, {"valorant_review": True})
            assert job["status"] == "done" and not job["clips"]
            scan.return_value = ([], [(0.5, 2.5, 3)], "")
            retry = f"/api/jobs/{job['id']}/scan-again"
            assert client.post(retry, json={}).status_code == 200
            assert client.post(retry, json={}).status_code == 409
            job = wait_for_job(client, job["id"], lambda current: current["status"] in ("done", "error"))
            assert job["status"] == "done" and job["clips"][0]["hud_banner"] == "3K FEED", job
        print("PASS a saved empty upload can be rescanned for a kill-feed streak")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-cut-") as tmp:
        try:
            main(Path(tmp))
        finally:
            if "studio.db" in sys.modules:
                sys.modules["studio.db"].engine.dispose()
