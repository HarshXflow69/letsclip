"""Exercise archive assembly and reuse with real FFmpeg media and an isolated API."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")


def main(folder):
    base = "http://127.0.0.1:8765"
    os.environ.update(PEAKCUT_DATA=folder, PEAKCUT_ACCOUNTS="0", DATABASE_URL="",
                      PEAKCUT_PUBLIC_URL=base, PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0")
    from studio import auth, brain, creators, ctx, db, jobs, live, media, render, server, transcribe

    try:
        with TestClient(server.app, base_url=base, headers={"Origin": base}) as client:
            with ctx.as_user(auth.local_user().id):
                creator = creators.create({"name": "Archive test", "keep_recording": True, "live_auto_edit": True})
                job = jobs.create({"type": "live", "name": "Recorded stream", "url": "https://www.twitch.tv/test"},
                                  {}, enqueue=False, creator=creator["id"], kind="live")
                job.update(status="done", keep_recording=True, recording_height=1080)
                session = live.Session(job, creator)
                media.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30",
                           "-f", "lavfi", "-i", "aevalsrc=if(between(t\\,2\\,5)+between(t\\,7\\,10)\\,0\\,0.2*sin(440*2*PI*t)):s=48000",
                           "-t", "12", "-c:v", "libx264", "-preset", "ultrafast", "-g", "60", "-c:a", "aac",
                           "-f", "segment", "-segment_time", "2", "-reset_timestamps", "1",
                           "-segment_list", "p01.csv", "p01_%05d.ts"], cwd=session.buf)
                session.part = 1
                session.seg_clock = 0.0
                session.settings = {**creator, "buffer_min": 0.05}
                session._scan_segments()
                assert len(session.segments) >= 5
                assert session.segments[0][0].exists(), "Archive capture pruned its oldest segment"
                session._finish_buffer()
                archive = jobs.recording_file(job)
                assert archive is not None and 11.8 < media.probe(archive)["duration"] < 12.5
                assert not list(session.buf.glob("*.ts"))
                print("PASS full recording keeps old segments and saves a playable archive")

                scratch = Path(folder) / "pace"
                scratch.mkdir()
                words = [{"w": "before", "s": 1.0, "e": 1.5}, {"w": "middle", "s": 6.0, "e": 6.5},
                         {"w": "after", "s": 10.8, "e": 11.4}]
                result = render._shorten_pauses(scratch, archive, 0, 12, words)
                assert result, "The quiet intervals must shorten the clip"
                paced, shifted, length = result
                assert 8.3 <= length < 9.3 and abs(media.probe(paced)["duration"] - length) < 0.2
                assert [w["w"] for w in shifted] == ["before", "middle", "after"]
                assert shifted[1]["s"] < 6 and shifted[2]["s"] < 9
                assert not render._keep_spans([(2, 5)], 12, [{"s": 3, "e": 3.2}], 0)
                output = render.render_clip(archive, scratch, "final", {"start": 0, "end": 12, "auto_edit": True,
                                            "captions": True, "layout": "fit"}, words, 320, 180)
                assert output["removed_pause_seconds"] >= 2.7
                info = media.probe(scratch / output["file"])
                assert (info["width"], info["height"]) == (1080, 1920)
                assert "after" in (scratch / "final.ass").read_text(encoding="utf-8").lower()
                with patch.object(jobs, "submit_live"):
                    session._add_clip({"judges": {"words": 93}, "start": 0, "end": 12})
                    session._add_clip({"start": 0, "end": 12})
                    assert session.job["clips"][0]["auto_edit"] and session.job["clips"][0]["captions"]
                    assert "auto_edit" not in session.job["clips"][1]
                session.job["clips"].clear()
                jobs.save(job)
                print("PASS two quiet gaps removed with real media, captions retimed, speech and manual cuts kept")

            jid = job["id"]
            assert client.get(f"/media/{jid}/recording.mkv", headers={"Range": "bytes=0-31"}).status_code == 206
            url = f"/api/jobs/{jid}/recording/cuts"
            assert client.post(url, json={"exact_cut": True, "range_start": 0, "range_end": 20}).status_code == 400

            def wait_for_cut(response):
                assert response.status_code == 200, response.text
                child = response.json()
                assert child["recording_id"] == jid
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline:
                    child = client.get(f"/api/jobs/{child['id']}").json()
                    if child["status"] in ("done", "error"):
                        break
                    time.sleep(0.1)
                assert child["status"] == "done" and len(child["clips"]) == 1, child
                return child

            exact = wait_for_cut(client.post(url, json={"exact_cut": True, "range_start": 2,
                                                       "range_end": 4, "captions": False}))
            cut = exact["clips"][0]
            assert (cut["start"], cut["end"]) == (2, 4)
            spoken = [{"w": "word", "s": i / 3, "e": i / 3 + 0.2} for i in range(9)]
            picked = {"start": 1, "end": 7, "title": "Selected highlight", "description": "", "hook": "",
                      "hashtags": [], "score": 90}
            with (patch.object(transcribe, "model_ready", return_value=True),
                  patch.object(transcribe, "transcribe", return_value=spoken),
                  patch.object(brain, "find_clips", return_value=([picked], {"model": "test"})) as find):
                ai = wait_for_cut(client.post(url, json={"captions": False}))
                assert find.called and ai["clips"][0]["title"] == "Selected highlight"
            with ctx.as_user(auth.local_user().id):
                # A cut job remains editable after the archive's directory is gone.
                child_source = Path(jobs.get(exact["id"])["source"]["path"])
                assert jobs.recording_file(job).samefile(child_source)
            deleted = client.delete(f"/api/jobs/{jid}")
            assert deleted.status_code==200, deleted.text
            assert child_source.is_file() and media.probe(child_source)["duration"]>11.8
            with ctx.as_user(auth.local_user().id):
                child_job=jobs.get(exact["id"])
                with patch.object(jobs, "_caption_words", return_value=[]):
                    jobs.render_one(child_job, child_job["clips"][0], [])
                assert child_job["clips"][0]["status"]=="done"
            print("PASS deleting an isolated parent archive preserves its cut source and real rerender")
            print("PASS API downloads the archive and makes exact and AI cuts without re-uploading")
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-live-archive-") as folder:
        main(folder)
