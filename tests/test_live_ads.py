"""Ad detection pauses requests, resumes cleanly and excludes ad ranges from clip candidates."""
import os
import sys
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")


def main(folder):
    os.environ.update(PEAKCUT_DATA=folder, PEAKCUT_ACCOUNTS="0", DATABASE_URL="",
                      PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0",
                      PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765")
    from studio import adbreak, auth, brain, creators, ctx, db, jobs, live, server, transcribe

    try:
        assert adbreak.is_ad_text("Commercial break in progress")
        assert adbreak.is_ad_text("Streamer is taking an ad break, stick around")
        assert not adbreak.is_ad_text("Let's break through their defense")
        assert not adbreak.is_ad_text("Ad Astra gameplay")
        state = adbreak.Breaks()
        state.observe(20, 26, True)
        assert state.overlaps(40, 60), "An ongoing break extends beyond the last sampled frame"
        state.observe(26, 32, False)
        assert state.snapshot()["paused"]
        state.observe(26, 32, False)
        assert state.snapshot()["paused"], "A repeated frame must not count as a second clean check"
        state.observe(38, 44, False)
        assert not state.snapshot()["paused"] and state.snapshot()["ranges"] == [[14, 26]]
        assert state.overlaps(22, 30) and not state.overlaps(30, 35)
        state.observe(50, 56, True)
        state.last_ok -= adbreak.STALE_SECONDS + 1
        assert not state.snapshot()["paused"] and "stale" in state.snapshot()["note"]
        print("PASS explicit-slate matching, two-frame resume and stale-detector recovery")

        with TestClient(server.app, base_url="http://127.0.0.1:8765") as client:
            with ctx.as_user(auth.local_user().id):
                owner = creators.create({"name": "Ad handling test"})
                job = jobs.create({"type": "live", "name": "Test stream"}, {}, creator=owner["id"],
                                  enqueue=False, kind="live")
                job["status"] = "done"
                session = live.Session(job, owner)
                session.samples = live.SR * 60
                session.ad_breaks.observe(20, 26, True)
                with patch.object(brain, "judge_transcript") as judge, patch.object(brain, "judge_signals") as signals:
                    session._ask_ai()
                    session._ai_check()
                    assert not judge.called and not signals.called
                session.pending = bytearray(live.SR * 2 * 8)
                with patch.object(transcribe, "transcribe") as speech:
                    assert session._transcribe_step() and not speech.called
                    assert not session.pending and session.t_done == 8
                with patch.object(brain, "describe") as describe:
                    session.t_done = 60
                    session.manual = [{"start": 16, "end": 22}]
                    session._manual_step()
                    assert not session.manual and not describe.called
                session._add_clip({"start": 16, "end": 22})
                assert not job["clips"]
                session._publish()
                assert job["live"]["ad_break"] and job["ad_breaks"]
                print("PASS no AI or transcription requests during ads, no ad clips, live status published")

                session.ad_breaks.observe(26, 32, False)
                session.ad_breaks.observe(38, 44, False)
                session.t_done = 60
                session.words = [{"s": i, "e": i + 0.1, "w": "gameplay"} for i in range(10, 60)]
                with patch.object(brain, "judge_transcript", return_value=([], 0)) as judge:
                    session._ai_check()
                    assert judge.called
                    assert all(word["s"] > 26 for word in judge.call_args.args[0])
                session.samples = live.SR * 30
                try:
                    session.clip_last(15)
                    raise AssertionError("Manual last-15s must reject the earlier ad interval")
                except ValueError:
                    pass
                session.settings["skip_ad_breaks"] = False
                session.clip_last(15)
                assert len(session.manual) == 1
                print("PASS AI resumes with clean transcript, manual cut guard and Creator override")
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-ad-test-") as folder:
        main(folder)
