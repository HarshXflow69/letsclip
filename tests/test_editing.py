"""Actual media sequence edits, caption timing, preview cache and request ownership."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")


def main(root):
    base = "http://127.0.0.1:8765"
    os.environ.update(PEAKCUT_DATA=root, PEAKCUT_ACCOUNTS="0", DATABASE_URL="",
                      PEAKCUT_PUBLIC_URL=base, PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0")
    from studio import auth, ctx, db, editing, jobs, media, render, server
    try:
        with TestClient(server.app, base_url=base, headers={"Origin":base}) as client:
            with ctx.as_user(auth.local_user().id):
                source = Path(root) / "source.mp4"
                media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=6",
                           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6",
                           "-c:v", "libx264", "-c:a", "aac", str(source)])
                job = jobs.create({"type":"file", "name":"Editing fixture", "path":str(source)}, {}, enqueue=False)
                job.update(status="done", source_path=str(source), width=160, height=90, duration=6)
                clip = {"id":"cut01", "start":0, "end":6, "title":"Fixture", "description":"", "hashtags":[],
                        "hook":"", "score":0, "style":"clean", "layout":"fit", "captions":True, "version":1, "status":"done"}
                words = [{"s":0.2,"e":0.6,"w":"first"}, {"s":4.2,"e":4.6,"w":"last"}]
                job["clips"]=[clip]
                (Path(job["dir"])/"words.json").write_text(json.dumps(words), encoding="utf-8")
                jobs.save(job)
                assert editing.ranges([[4,6],[0,2]],0,6)==[[4,6],[0,2]]
                for invalid in ([[0,3],[2,4]], [[-1,2]], [[0,float("nan")]], [[0,7]]):
                    try: editing.ranges(invalid,0,6); raise AssertionError("Invalid ranges accepted")
                    except ValueError: pass
            url=f"/api/jobs/{job['id']}/clips/cut01"
            response=client.get(url+"/editing")
            assert response.status_code==200,response.text
            preview=response.json()
            assert len(preview["peaks"])==160
            assert client.get(f"/media/{job['id']}/{preview['file']}").status_code==200
            assert client.get(url+"/editing").json()==preview
            with ctx.as_user(auth.local_user().id):
                transport = Path(root) / "live-piece.ts"
                media.run(["ffmpeg", "-v", "error", "-i", str(source), "-c", "copy", "-output_ts_offset", "30", str(transport)])
                transport_clip = {**clip, "id":"transport", "src":str(transport), "src_offset":100,
                                  "start":101, "end":104}
                transport_preview = editing.preview(job, transport_clip)
                assert 5.8 < media.probe(Path(job["dir"])/"clips"/transport_preview["file"])["duration"] < 6.3
                assert transport_preview["start"]==100 and len(transport_preview["peaks"])==160
            with patch.object(jobs._q,"put"):
                bad=client.post(url+"/render",json={"keep_ranges":[[0,4],[2,6]]})
                assert bad.status_code==400 and clip["status"]=="done"
                changed=client.post(url+"/render",json={"keep_ranges":[[4,6],[0,2]],"crop_x":0.2,"crop_y":0.7,"audio_normalize":True})
                assert changed.status_code==200,changed.text
            with ctx.as_user(auth.local_user().id), patch.object(jobs,"_caption_words",return_value=words):
                jobs.render_one(job,clip,words)
                assert clip["status"]=="done",clip
                assert 3.95<media.probe(Path(job["dir"])/"clips"/clip["file"])["duration"]<4.15
                assert clip["edited_duration"]==4
                ass=(Path(job["dir"])/"clips"/"cut01.ass").read_text(encoding="utf-8")
                assert "last" in ass.lower() and "first" in ass.lower()
                with patch.object(jobs._q,"put"):
                    jobs.request_render(job["id"],clip["id"],{"keep_ranges":[]})
                assert not clip["keep_ranges"]
            print("PASS ordered sequence, real render, caption retiming, MP4 and timestamp-offset TS source waveform/cache, invalid ranges")
            clip["status"]="done"
            owner=job["user"];job["user"]="other-user"
            assert client.get(url+"/editing").status_code==404
            assert client.post(url+"/render",json={"keep_ranges":[]}).status_code==404
            job["user"]=owner
            print("PASS editing endpoints preserve job ownership")
    finally:
        db.engine.dispose()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="lc-edit-") as root:
        main(root)
