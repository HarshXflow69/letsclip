"""Post queue: decides when each finished clip goes to which account, posts it, and tracks views."""
import re
import secrets
import threading
import time
from pathlib import Path

import json

from . import accounts, alerts, config, creators, ctx, jobs, live

_lock = threading.RLock()
_FILE = config.DATA_DIR / "posts.json"
try:
    _posts: list = json.loads(_FILE.read_text(encoding="utf-8")) if _FILE.exists() else []
except ValueError:
    _posts = []


def _mine() -> list:
    u = ctx.uid()
    return [p for p in _posts if p.get("user") == u]
OPEN = ("scheduled", "posting")


def _save():
    with _lock:
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_posts, indent=1), encoding="utf-8")
        tmp.replace(_FILE)


def forget(uid: str):
    """Drop everything queued or recorded for a deleted account, so nothing is posted or retried for it any more."""
    with _lock:
        for p in _posts:
            if p.get("user") == uid:
                p["status"] = "deleted"          # the posting loop may be holding this one already: it then skips it
        _posts[:] = [p for p in _posts if p.get("user") != uid]
        _save()


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _mirror(p):
    """Copy the post's state onto its clip so the clip card can show it."""
    job = jobs.get(p["job"])
    clip = next((c for c in job["clips"] if c["id"] == p["clip"]), None) if job else None
    if clip is not None:
        clip.setdefault("posts", {})[p["id"]] = {k: p.get(k) for k in ("account_name", "platform", "status", "url", "due_at", "error")}
        jobs.save(job)


UPLOAD_LIMIT_MESSAGE = "YouTube reported a channel upload limit. Automatic attempts are deferred for 24 hours; Retry once now can check earlier. This is an app cooldown, not a confirmed YouTube reset time. Your clip is saved."


def _upload_cooldown(account_id):
    return max((p.get("retry_after", 0) for p in _mine()
                if p["account"] == account_id and p.get("error_reason") == "uploadLimitExceeded"), default=0)


def _defer_for_upload_limit(p):
    if p.pop("manual_retry_once", False):
        p["manual_retry_active"] = True
        return False
    until = _upload_cooldown(p["account"])
    if until <= time.time():
        return False
    p.update(status="scheduled", due_at=max(p["due_at"], until), error=UPLOAD_LIMIT_MESSAGE)
    _save()
    _mirror(p)
    return True


def _next_slot(account_id, gap_min, cap):
    """Earliest time that respects the gap between posts and the daily cap for this account."""
    mine = [p for p in _mine() if p["account"] == account_id and p["status"] in OPEN + ("posted",)]
    t = max(time.time(), max((p.get("posted_at") or p["due_at"] for p in mine), default=0) + gap_min * 60)
    for _ in range(30):
        if sum(1 for p in mine if _day(p.get("posted_at") or p["due_at"]) == _day(t)) < cap:
            break
        lt = time.localtime(t + 86400)
        t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 9, 0, 0, 0, 0, -1))  # 9:00 next day
    return t


def enqueue(job, clip, account_ids, now=False) -> list:
    c = creators.get(job["creator"]) or creators.DEFAULTS
    made = []
    with _lock:
        for aid in account_ids:
            acc = accounts.get(aid)
            if not acc:
                continue
            if any(p["job"] == job["id"] and p["clip"] == clip["id"] and p["account"] == aid
                   and p["status"] in OPEN + ("posted",) for p in _mine()):
                continue  # never post the same clip to the same account twice
            due = max(_upload_cooldown(aid), time.time() if now else _next_slot(aid, c["post_gap_min"], c["daily_cap"]))
            p = {"id": secrets.token_hex(8), "user": ctx.uid(), "job": job["id"], "clip": clip["id"], "creator": job["creator"],
                 "account": aid, "account_name": acc["name"], "platform": acc["platform"], "status": "scheduled",
                 "due_at": due, "created": time.time(), "title": clip.get("title") or clip.get("hook") or "Clip",
                 "score": clip.get("score", 0), "tries": 0, "url": "", "remote_id": "", "error": None, "views": None}
            _posts.append(p)
            made.append(p)
        _save()
    for p in made:
        _mirror(p)
    return made


def on_clip_ready(job, clip):
    """Called once when a clip first finishes rendering."""
    options = job.get("options", {})
    if options.get("valorant_review") or options.get("gta_review"):
        return
    c = creators.get(job["creator"])
    if not c or not c["autopost"] or not c["accounts"]:
        return
    if clip.get("score", 0) < c["post_min_score"]:
        return  # includes hand-made clips (score 0): those wait for you to press Post
    made = enqueue(job, clip, c["accounts"])
    if made:
        creators.log(c["id"], f"Queued for {len(made)} account(s): {clip.get('title') or clip.get('hook')}")


def _caption(clip, creator):
    tags = " ".join("#" + h for h in clip.get("hashtags", []))
    return "\n\n".join(x for x in (clip.get("description", ""), tags, creator.get("post_footer", "")) if x)


def _platform_copy(clip, creator, platform):
    from .post_text import caption_with_hashtags
    drafts = clip.get("post_text") or {}
    span = drafts.get("span")
    if span and list(span) != [clip.get("start"), clip.get("end")]:
        raise ValueError("The cut changed. Generate or save updated platform post text before posting.")
    draft = drafts.get(platform) or {}
    title = draft.get("title") or clip.get("title") or clip.get("hook") or "Clip"
    field = "description" if platform == "youtube" else "caption"
    text = draft.get(field) or clip.get("description", "")
    footer = creator.get("post_footer", "")
    if footer:
        text += "\n\n" + footer
    keywords = draft.get("keywords") or []
    tags = clip.get("hashtags") or []
    text = caption_with_hashtags(text, keywords, tags, platform)
    return title, text, [tag.lstrip("#") for tag in re.findall(r"#\w+", text)]


def _post(p):
    manual_attempt = p.pop("manual_retry_active", False)
    job = jobs.get(p["job"])
    clip = next((c for c in job["clips"] if c["id"] == p["clip"]), None) if job else None
    acc = accounts.get(p["account"])
    try:
        if not clip or clip.get("status") != "done":
            raise RuntimeError("The clip no longer exists or is not finished.")
        if not acc:
            raise RuntimeError("That account was disconnected.")
        path = Path(job["dir"]) / "clips" / clip["file"]
        creator = creators.get(job["creator"]) or dict(creators.DEFAULTS, name="clips")
        title, cap = clip.get("title") or clip.get("hook") or "Clip", _caption(clip, creator)
        if acc["platform"] == "youtube":
            title, cap, tags = _platform_copy(clip, creator, "youtube")
            rid, url = accounts.youtube_upload(acc, path, title, cap, tags, creator["privacy"])
        elif acc["platform"] == "instagram":
            title, cap, _tags = _platform_copy(clip, creator, "instagram")
            rid, url = accounts.instagram_upload(acc, path, cap, job["id"])
        elif acc["platform"] == "tiktok":
            rid, url = accounts.tiktok_upload(acc, path, f"{title}\n\n{cap}", creator["privacy"])
        else:
            raise RuntimeError("That kind of account is no longer supported.")
        p.update(status="posted", posted_at=time.time(), remote_id=rid, url=url, error=None)
        if manual_attempt:
            for prior in _mine():
                if prior["account"] == p["account"] and prior.get("error_reason") == "uploadLimitExceeded":
                    prior["retry_after"] = 0
                    if prior["status"] == "failed":
                        prior["error"] = "Previous attempt hit YouTube's limit. A later upload succeeded; this saved clip can be retried."
                    _mirror(prior)
        creators.log(p["creator"], f"Posted to {acc['name']}: {title}")
    except Exception as e:  # noqa: BLE001
        p["tries"] += 1
        if p.get("platform") == "youtube" and "uploadLimitExceeded" in str(e):
            already_notified = _upload_cooldown(p["account"]) > time.time()
            p.update(status="failed", error=UPLOAD_LIMIT_MESSAGE, error_reason="uploadLimitExceeded",
                     retry_after=time.time() + 86400)
            creators.log(p["creator"], f"YouTube upload limit on {p['account_name']}; retry after 24 hours.")
            if not already_notified:
                alerts.notify(f"YouTube upload limit on {p['account_name']}. Uploads paused for 24 hours. Your clips are saved.", kind="post")
            _save()
            _mirror(p)
            return
        p["error"] = str(e)[-300:]
        if not manual_attempt and p["tries"] < 3 and clip and acc:
            p.update(status="scheduled", due_at=time.time() + 600)  # try again in 10 minutes
        else:
            p["status"] = "failed"
            creators.log(p["creator"], f"Post failed on {p['account_name']}: {p['error']}")
            alerts.notify(f"post failed on {p['account_name']} ({p['title']}): {p['error'][:200]}", kind="post")
    _save()
    _mirror(p)


def _run():
    while True:
        time.sleep(15)
        due = [p for p in list(_posts) if p["status"] == "scheduled" and p["due_at"] <= time.time() and p.get("user")]
        for p in due:
            try:
                with ctx.as_user(p["user"]):
                    if accounts.settings()["paused"]:
                        continue
                    with _lock:
                        if p["status"] != "scheduled":
                            continue
                        if _defer_for_upload_limit(p):
                            continue
                        p["status"] = "posting"
                        _save()
                    _post(p)
            except Exception:  # noqa: BLE001
                pass


def _stats_for(recent):
    for aid in {p["account"] for p in recent if p["platform"] == "youtube"}:
        acc = accounts.get(aid)
        if acc:
            views = accounts.youtube_views(acc, [p["remote_id"] for p in recent if p["account"] == aid])
            for p in recent:
                if p["account"] == aid and p["remote_id"] in views:
                    p["views"] = views[p["remote_id"]]
    for p in recent:
        acc = accounts.get(p["account"]) if p["platform"] == "instagram" else None
        if acc:
            v = accounts.instagram_views(acc, p["remote_id"])
            if v is not None:
                p["views"] = v


def _stats():
    while True:
        for uid in {p.get("user") for p in _posts if p.get("user")}:
            try:
                with ctx.as_user(uid):
                    _stats_for([p for p in _mine() if p["status"] == "posted" and time.time() - p["posted_at"] < 14 * 86400])
            except Exception:  # noqa: BLE001
                pass
        _save()
        time.sleep(1800)


def cancel(pid):
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] != "scheduled":
            raise ValueError("Only posts that are still waiting can be cancelled.")
        p["status"] = "cancelled"
        _save()
    _mirror(p)


def retry_once(pid):
    """Explicit one-shot upload probe; does not disable the account's automatic cooldown."""
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p.get("platform") != "youtube" or p["status"] not in ("failed", "scheduled"):
            raise ValueError("Choose a waiting or failed YouTube post.")
        if accounts.settings()["paused"]:
            raise ValueError("Posting is paused. Resume posting before retrying.")
        others = [q for q in _mine() if q["account"] == p["account"]]
        last = max((q.get("manual_retry_at", 0) for q in others), default=0)
        if last and time.time() - last < 300:
            raise ValueError("Wait five minutes between manual checks for this channel.")
        if any(q["id"] != pid and q["job"] == p["job"] and q["clip"] == p["clip"]
               and q["status"] in OPEN + ("posted",) for q in others):
            raise ValueError("Another copy of this clip is queued, uploading or posted. Use its queue entry instead.")
        if p.get("manual_retry_once"):
            raise ValueError("A manual attempt is already queued.")
        p.update(status="scheduled", due_at=time.time(), manual_retry_once=True,
                 manual_retry_at=time.time(), error=None)
        _save()
    _mirror(p)


def retry(pid):
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] not in ("failed", "cancelled"):
            raise ValueError("Only failed or cancelled posts can be retried.")
        if _upload_cooldown(p["account"]) > time.time():
            raise ValueError(UPLOAD_LIMIT_MESSAGE)
        p.update(status="scheduled", due_at=time.time(), tries=0, error=None)
        _save()
    _mirror(p)


def overview() -> dict:
    today = _day(time.time())
    _posts = _mine()  # everything below is about the signed-in user only
    rows = []
    all_cs, all_js = creators.all_creators(), jobs.list_jobs()
    for c in all_cs:
        js = [j for j in all_js if j["creator"] == c["id"]]
        clips = [k for j in js for k in j["clips"] if k.get("status") == "done"]
        ps = [p for p in _posts if p["creator"] == c["id"]]
        views = sum(p["views"] or 0 for p in ps)
        rows.append({
            "id": c["id"], "name": c["name"],
            "state": "recording" if live.active_for(c["id"]) else "waiting" if c["auto_watch"] and c["channel"] else "idle",
            "autopost": c["autopost"] and bool(c["accounts"]),
            "clips_today": sum(1 for k in clips if _day(k.get("made_at", 0)) == today), "clips_total": len(clips),
            "posted_today": sum(1 for p in ps if p["status"] == "posted" and _day(p["posted_at"]) == today),
            "posted_total": sum(1 for p in ps if p["status"] == "posted"),
            "queued": sum(1 for p in ps if p["status"] in OPEN), "failed": sum(1 for p in ps if p["status"] == "failed"),
            "views": views, "earnings": round(views / 1000 * c["rate_per_1k"], 2)})
    names = {c["id"]: c["name"] for c in all_cs}
    queue = sorted((p for p in _posts if p["status"] in OPEN), key=lambda p: p["due_at"])
    done = sorted((p for p in _posts if p["status"] in ("posted", "failed")), key=lambda p: -(p.get("posted_at") or p["due_at"]))[:15]
    show = [{**{k: v for k, v in p.items() if k != "user"}, "creator_name": names.get(p["creator"], "")} for p in queue + done]
    # last 14 days, oldest first, for the home graph
    days = [_day(time.time() - 86400 * i) for i in range(13, -1, -1)]
    made, posted, views = {d: 0 for d in days}, {d: 0 for d in days}, {d: 0 for d in days}
    for j in all_js:
        for k in j["clips"]:
            d = _day(k.get("made_at") or j["created"])
            if k.get("status") == "done" and d in made:
                made[d] += 1
    for p in _posts:
        if p["status"] == "posted" and _day(p["posted_at"]) in posted:
            posted[_day(p["posted_at"])] += 1
            views[_day(p["posted_at"])] += p["views"] or 0
    daily = [{"day": d, "clips": made[d], "posted": posted[d], "views": views[d]} for d in days]
    return {"paused": accounts.settings()["paused"], "creators": rows, "posts": show, "daily": daily,
            "alerts": alerts.configured(), "recording": len(live.active_mine())}


def digest_text() -> str:
    o = overview()
    lines = ["PeakCut daily summary"]
    for r in o["creators"]:
        lines.append(f"- {r['name']}: {r['state']}, {r['clips_today']} clips today, {r['posted_today']} posted today, "
                     f"{r['queued']} waiting, {r['failed']} failed, {r['views']} views")
    if not o["creators"]:
        lines.append("No creators set up yet.")
    if o["paused"]:
        lines.append("Posting is paused.")
    return "\n".join(lines)


def start():
    with _lock:
        for p in _posts:
            if p.get("error_reason") == "uploadLimitExceeded" and p["status"] == "failed" and p.get("retry_after", 0) > time.time():
                p["error"] = UPLOAD_LIMIT_MESSAGE
                if p.get("user"):
                    with ctx.as_user(p["user"]):
                        _mirror(p)
            if (p.get("platform") == "youtube" and not p.get("error_reason")
                    and ("uploadLimitExceeded" in str(p.get("error"))
                         or "exceeded the number of videos" in str(p.get("error")))):
                p.update(status="failed", error=UPLOAD_LIMIT_MESSAGE, error_reason="uploadLimitExceeded",
                         retry_after=time.time() + 86400)
                if p.get("user"):
                    with ctx.as_user(p["user"]):
                        _mirror(p)
            if p["status"] == "posting":  # interrupted mid-upload last time
                p.update(status="failed", error="The studio closed during this upload. Check the account, then retry.")
        _save()
    jobs.on_clip_ready.append(on_clip_ready)
    threading.Thread(target=_run, daemon=True).start()
    threading.Thread(target=_stats, daemon=True).start()
    threading.Thread(target=alerts.digest_loop, args=(digest_text,), daemon=True).start()
    threading.Thread(target=alerts.keep_awake_loop,
                     args=(lambda: bool(live.active()) or any(p["status"] in OPEN for p in _posts),), daemon=True).start()
