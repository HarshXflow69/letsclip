"""Platform drafts persist without rendering, use only cut speech, and respect ownership."""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")


def main(data):
    base = "http://127.0.0.1:8765"
    os.environ.update(PEAKCUT_DATA=data, PEAKCUT_ACCOUNTS="0", DATABASE_URL="",
                      PEAKCUT_PUBLIC_URL=base, PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0")
    from studio import auth, brain, ctx, db, jobs, post_text, server
    answer = {"youtube": {"title": "A closer look at the GTA 6 trailer", "description": "A reaction to the trailer. #GTA6",
                           "keywords": ["GTA 6 trailer"]},
              "instagram": {"title": "That trailer detail", "caption": "A small detail caught his attention. #GTA6",
                            "keywords": ["GTA 6 reaction"]}}
    with TestClient(server.app, base_url=base, headers={"Origin": base}) as client:
        with ctx.as_user(auth.local_user().id):
            job = jobs.create({"type": "file", "name": "GTA 6 early access"}, {}, enqueue=False)
            clip = {"id": "draft", "start": 10, "end": 20, "status": "done", "title": "Old title",
                    "description": "Original", "hook": "ORIGINAL", "captions": False, "version": 3}
            job.update(status="done", clips=[clip], uploader="Test Streamer")
            path = Path(job["dir"]) / "words.json"
            path.write_text(json.dumps([{"s": 1, "w": "OUTSIDE_BEFORE"},
                                        {"s": 12, "w": "The GTA 6 trailer looks detailed."},
                                        {"s": 20, "w": "OUTSIDE_AFTER"}]), encoding="utf-8")
            jobs.save(job)
        url = f"/api/jobs/{job['id']}/clips/draft/post-text"
        with patch.object(brain, "ask_ai", return_value=(answer, "test", 20)) as ask, patch.object(jobs, "request_render") as render:
            result = client.post(url + "/generate", json={"language": "hinglish", "context": "Trailer reaction"})
            assert result.status_code == 200, result.text
            draft = result.json()
            assert draft["youtube"] != draft["instagram"] and draft["span"] == [10, 20]
            prompt = ask.call_args.args[0]
            assert "GTA 6-focused" in prompt and "Roman letters" in prompt
            assert "OUTSIDE_BEFORE" not in prompt and "OUTSIDE_AFTER" not in prompt
            assert "GTA 6 early access" not in prompt and "Old title" not in prompt
            assert "Test Streamer" not in prompt
            assert draft["youtube"]["description"].endswith("Source: Test Streamer")
            assert draft["instagram"]["caption"].endswith("Source: Test Streamer")
            assert '"source_title_unverified"' not in prompt and '"existing_title_unverified"' not in prompt
            assert not render.called and clip["version"] == 3 and clip["hook"] == "ORIGINAL" and not clip["captions"]
            assert client.get(f"/api/jobs/{job['id']}").json()["clips"][0]["post_text"] == draft
            saved = json.loads((Path(job["dir"]) / "job.json").read_text(encoding="utf-8"))
            assert saved["clips"][0]["post_text"] == draft
            print("PASS clip-only evidence, GTA 6 rules, platform separation, disk persistence and no video changes")
            draft["instagram"]["caption"] = "My edited caption"
            assert client.put(url, json=draft).status_code == 200
            assert clip["post_text"]["instagram"]["caption"] == "My edited caption" and not render.called
            assert client.put(url, json={"youtube": answer["youtube"]}).status_code == 400
            too_long = copy.deepcopy(answer); too_long["youtube"]["title"] = "x" * 101
            assert client.put(url, json=too_long).status_code == 400
            assert client.post(url + "/generate", json={"language": "bad"}).status_code == 400
            assert client.post(url + "/generate", json={"context": "x" * 1001}).status_code == 400
            print("PASS independent manual edits and validation")
        previous = copy.deepcopy(clip["post_text"])
        with patch.object(brain, "ask_ai", side_effect=RuntimeError("provider unavailable")):
            assert client.post(url + "/generate", json={}).status_code == 502
            assert clip["post_text"] == previous
        path.unlink()
        with patch.object(brain, "ask_ai", return_value=(answer, "test", 20)) as ask:
            assert client.post(url + "/generate", json={}).status_code == 400 and not ask.called
            assert client.post(url + "/generate", json={"context": "GTA 6 trailer reaction"}).status_code == 200
        print("PASS no invented fallback on failures or missing speech; context supports silent cuts")
        def changed(*args, **kwargs):
            clip["start"] = 11
            return answer, "test", 20
        with patch.object(brain, "ask_ai", side_effect=changed):
            before = copy.deepcopy(clip["post_text"])
            assert client.post(url + "/generate", json={"context": "GTA 6 trailer reaction"}).status_code == 409
            assert clip["post_text"] == before
        clip["status"] = "rendering"
        assert client.put(url, json=answer).status_code == 409
        clip["status"] = "done"
        owner = job["user"]; job["user"] = "someone-else"
        assert client.post(url + "/generate", json={}).status_code == 404
        assert client.put(url, json=answer).status_code == 404
        job["user"] = owner
        assert client.post(url.replace("draft/", "missing/") + "/generate", json={}).status_code == 404
        print("PASS concurrent trim protection, busy clips and ownership")
        with patch.object(brain, "ask_ai", return_value=(answer, "test", 20)):
            assert client.post(url + "/generate", json={"context": "Unidentified game"}).status_code == 400
        print("PASS unsupported GTA 6 claims from old headlines are rejected")
    db.engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-post-text-") as data:
        main(data)
