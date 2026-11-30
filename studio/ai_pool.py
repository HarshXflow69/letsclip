"""Independent credentials, quota cooldowns and bounded AI failover."""
import copy
import hashlib
import io
import json
import math
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager

import httpx
from PIL import Image, ImageDraw

from . import ai

_lock = threading.RLock()
_health = {}
_groups = {}
_busy = set()
_last = {}
_state_loaded = False
FREE_CLOUDFLARE = {
    "@cf/meta/llama-3.1-8b-instruct-fp8-fast", "@cf/meta/llama-3.2-3b-instruct",
    "@cf/meta/llama-3.2-11b-vision-instruct", "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "@cf/google/gemma-3-12b-it", "@cf/openai/gpt-oss-20b",
}


def settings():
    return ai._from_dashboard().get("pool", {})


def _load_state():
    global _state_loaded
    with _lock:
        if _state_loaded:
            return
        try:
            value = json.loads((ai.config.DATA_DIR / "ai-router-state.json").read_text(encoding="utf-8"))
            now = time.time()
            _groups.update({k: float(v) for k, v in value.get("groups", {}).items()
                            if isinstance(v, (float, int)) and now < v <= now + 86400})
            for rid, state in value.get("health", {}).items():
                if not isinstance(state, dict):
                    continue
                until = state.get("until", 0)
                recent = max([test.get("at", 0) for test in state.get("tests", {}).values()
                              if isinstance(test, dict)] + [state.get("last_success_at", 0)])
                if isinstance(until, (int, float)) and (now < until <= now + 86400 or now - 30 * 86400 <= recent <= now):
                    if until <= now:
                        state.update(until=0, status="ready", message="")
                    _health[rid] = state
        except (OSError, ValueError, TypeError):
            pass
        _state_loaded = True


def _store_state():
    with _lock:
        destination = ai.config.DATA_DIR / "ai-router-state.json"
        temporary = destination.with_name("ai-state-" + uuid.uuid4().hex + ".tmp")
        now = time.time()
        value = {"groups": {k: v for k, v in _groups.items() if v > now},
                 "health": dict(_health)}
        try:
            temporary.write_text(json.dumps(value), encoding="utf-8")
            temporary.replace(destination)
        except OSError:
            # In-memory cooldowns still protect the active session if the drive becomes unavailable.
            pass
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def enabled():
    return settings().get("enabled", False) is True


def _scope(route):
    group = route.get("quota_group") or hashlib.sha256(route["key"].encode()).hexdigest()[:16]
    return route["provider"] + ":" + group


def _allowed(route):
    if not route.get("enabled") or not route.get("free_access"):
        return False
    if route["provider"] == "openrouter":
        return route["model"] == "openrouter/free" or route["model"].endswith(":free")
    if route["provider"] == "cloudflare":
        return route["model"] in FREE_CLOUDFLARE
    return True


def ready():
    return any(_allowed(route) for route in settings().get("routes", []))


def public():
    _load_state()
    pool = settings()
    rows = []
    now = time.time()
    with _lock:
        for route in pool.get("routes", []):
            state = dict(_health.get(route["id"], {}))
            until = max(state.get("until", 0), _groups.get(_scope(route), 0))
            rows.append({**{k: v for k, v in route.items() if k != "key"},
                         "has_key": bool(route["key"]), "key_hint": route["key"][-4:] if route["key"] else "",
                         "cooldown_seconds": max(0, math.ceil(until - now)),
                         "status": "busy" if route["id"] in _busy else
                                   "disabled" if not _allowed(route) else
                                   "cooldown" if until > now else
                                   "ready" if state.get("status") == "failed" else state.get("status", "ready"),
                         "message": state.get("message", "") if until > now else "",
                         "last_test": copy.deepcopy(state.get("last_test")),
                         "tests": copy.deepcopy(state.get("tests", {})),
                         "last_success_at": state.get("last_success_at"),
                         "last_latency_ms": state.get("last_latency_ms"),
                         "last_error": copy.deepcopy(state.get("last_error"))})
        last = dict(_last)
    return {"enabled": pool.get("enabled", False), "routes": rows, "last": last}


def save(body):
    _load_state()
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise ValueError("Automatic switching must be on or off.")
    rows = body.get("routes")
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError("Add up to 32 AI connections.")
    with ai._lock:
        data = copy.deepcopy(ai._from_dashboard())
        old = {row["id"]: row for row in data.get("pool", {}).get("routes", [])}
        routes, identifiers = [], set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Each AI connection must be an object.")
            rid = row.get("id") or uuid.uuid4().hex[:16]
            if not isinstance(rid, str) or not re.fullmatch(r"[\w-]{1,60}", rid) or rid in identifiers:
                raise ValueError("Each connection needs its own id.")
            identifiers.add(rid)
            provider = row.get("provider")
            if provider not in ai.PROVIDERS:
                raise ValueError("Choose a supported provider.")
            model = str(row.get("model") or "").strip()
            if not re.fullmatch(r"[\w.\-:/@]{1,120}", model):
                raise ValueError("Enter a valid model id for every connection.")
            key = row.get("key")
            previous = old.get(rid, {})
            if key is None or key == "":
                key = previous.get("key", "") if previous.get("provider") == provider else ""
            if not isinstance(key, str) or len(key) > 512 or "\n" in key or "\r" in key:
                raise ValueError("The API key is invalid.")
            key = key.strip()
            if not key and provider not in ai.NO_KEY:
                raise ValueError("Paste a key for every cloud connection.")
            account = str(row.get("account_id") or "").strip()
            address = str(row.get("base_url") or "").strip().rstrip("/")
            if provider == "cloudflare":
                if not re.fullmatch(r"[a-fA-F0-9]{32}", account):
                    raise ValueError("Cloudflare needs its 32-character Account ID.")
                address = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1"
            elif provider != "custom":
                address = ai.PROVIDERS[provider][1]
            if not re.fullmatch(r"https?://[^\s?#]+", address):
                raise ValueError("Enter a valid API address.")
            for name in ("enabled", "vision", "free_access"):
                if not isinstance(row.get(name, False), bool):
                    raise ValueError(f"{name} must be on or off.")
            route = {"id": rid, "provider": provider, "model": model, "key": key, "base_url": address,
                     "name": str(row.get("name") or ai.PROVIDERS[provider][0])[:80],
                     "quota_group": str(row.get("quota_group") or "")[:80], "account_id": account,
                     "enabled": row.get("enabled", True), "vision": row.get("vision", False),
                     "free_access": row.get("free_access", False)}
            if route["enabled"] and not _allowed(route):
                raise ValueError("Confirm free access and select a free model. Cloudflare accepts the listed free models only.")
            routes.append(route)
        if body["enabled"] and not any(_allowed(route) for route in routes):
            raise ValueError("Add an enabled free connection before switching on automatic routing.")
        data["pool"] = {"enabled": body["enabled"], "routes": routes}
        f = ai._file()
        tmp = f.with_name("ai-" + uuid.uuid4().hex + ".tmp")
        try:
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(f)
        finally:
            tmp.unlink(missing_ok=True)
        ai._saved["at"] = None
        with _lock:
            for route in routes:
                if old.get(route["id"]) != route:
                    _health.pop(route["id"], None)
            for rid in set(_health) - identifiers:
                _health.pop(rid, None)
        _store_state()
    return public()


def import_current():
    current = ai.current()
    if not current["models"]:
        raise ValueError("Save a primary AI configuration first.")
    pool = public()
    rows = pool["routes"]
    for model in current["models"]:
        if any(row["provider"] == current["provider"] and row["model"] == model for row in rows):
            continue
        rows.append({"provider": current["provider"], "model": model, "key": current["key"],
                     "base_url": ai.base_url(), "name": "Existing " + ai.label(), "enabled": False,
                     "free_access": False, "vision": False})
    return save({"enabled": pool["enabled"], "routes": rows})


@contextmanager
def connection(route, deadline=None):
    token = ai._route.set({"provider": route["provider"], "models": [route["model"]],
                           "base_url": route["base_url"], "key": route["key"]})
    stop = ai._deadline.set(deadline)
    try:
        yield
    finally:
        ai._deadline.reset(stop)
        ai._route.reset(token)


def _valid(value, schema):
    kind = schema.get("type", "").upper()
    if kind == "ARRAY":
        return isinstance(value, list) and len(value) <= 1000 and all(_valid(item, schema.get("items", {})) for item in value)
    if kind == "OBJECT":
        return (isinstance(value, dict) and all(k in value for k in schema.get("required", []))
                and all(_valid(v, schema["properties"][k]) for k, v in value.items() if k in schema.get("properties", {})))
    if kind in ("NUMBER", "INTEGER"):
        return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
                and (kind != "INTEGER" or value == int(value)))
    if kind == "STRING":
        return isinstance(value, str)
    if kind == "BOOLEAN":
        return isinstance(value, bool)
    return True


def _failure(route, error):
    text = str(error).lower()
    status = getattr(error, "status", 0)
    if not status:
        match = re.search(r"http (\d{3})", text)
        status = int(match[1]) if match else 0
    seconds, message, reason = 30, "Request failed; trying another connection.", "request_failed"
    if status in (401, 403):
        seconds, message = 86400, "Key rejected. Replace it or check its permissions."
        reason = "key_rejected"
    elif status == 429 or any(term in text for term in ("quota", "exhausted", "rate limit")):
        seconds = max(60, getattr(error, "retry_after", 0))
        if any(term in text for term in ("per day", "perday", "daily", "credit", "billing")):
            seconds = max(seconds, 3600)
        message = "Provider quota reached. This quota group is cooling down."
        reason = "quota_reached"
        with _lock:
            _groups[_scope(route)] = time.time() + seconds
    elif status == 404:
        seconds, message = 3600, "Model unavailable. Check the model id."
        reason = "model_unavailable"
    elif isinstance(error, httpx.TimeoutException):
        message = "Provider timed out."
        reason = "timeout"
    elif status == 400:
        message, reason = "Provider rejected the request format or model capability.", "request_rejected"
    elif status >= 500:
        message, reason = "Provider is temporarily unavailable.", "provider_unavailable"
    elif isinstance(error, (ValueError, KeyError, TypeError)):
        message = "The model returned an invalid response."
        reason = "invalid_response"
    retry_after = max(0, min(float(getattr(error, "retry_after", 0) or 0), 86400))
    with _lock:
        state = _health.setdefault(route["id"], {})
        state.update(until=time.time() + min(seconds, 86400), status="failed", message=message,
                     last_error={"at": time.time(), "reason": reason, "message": message,
                                 "http_status": status or None, "retry_after_seconds": retry_after})
    _store_state()
    return message


def _record_test(route, kind, started, ok):
    with _lock:
        state = _health.setdefault(route["id"], {})
        diagnostic = {"at": time.time(), "kind": kind, "ok": ok,
                      "latency_ms": max(0, round((time.monotonic() - started) * 1000))}
        if not ok:
            diagnostic.update(copy.deepcopy(state.get("last_error", {})))
        state.setdefault("tests", {})[kind] = diagnostic
        state["last_test"] = diagnostic
    _store_state()


def _run(prompt, schema=None, image=None, timeout=None, only=None, test_kind=None):
    _load_state()
    routes = copy.deepcopy(settings().get("routes", []))
    deadline = time.monotonic() + max(1, min(float(timeout or 45), 180))
    errors = []
    for route in routes:
        if only and route["id"] != only:
            continue
        if not _allowed(route) or (image is not None and not route["vision"]):
            continue
        now = time.time()
        with _lock:
            health = _health.get(route["id"], {})
            blocked = max(health.get("until", 0), _groups.get(_scope(route), 0))
            if not only and (blocked > now or route["id"] in _busy):
                continue
            if route["id"] in _busy:
                continue
            _busy.add(route["id"])
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            with _lock:
                _busy.discard(route["id"])
            break
        attempt = min(remaining, 18 if not only else remaining)
        started = time.monotonic()
        try:
            with connection(route, time.monotonic() + attempt):
                if image is None:
                    out, sent, wrote = ai.call(route["model"], prompt, schema, attempt)
                    if not _valid(out, schema):
                        raise ValueError("The response did not match the schema.")
                else:
                    out, sent, wrote = ai._see_one(prompt, image, attempt)
                    if not out or re.match(r"(?i)^\s*(sorry|i cannot|i can't|unable to)", out):
                        raise ValueError("The visual model did not answer.")
                    if test_kind == "image" and not (re.search(r"\bred\b", out, re.I) and re.search(r"\bsquare\b", out, re.I)):
                        raise ValueError("The image test did not identify the expected shape and color.")
            with _lock:
                state = _health.setdefault(route["id"], {})
                state.update(status="ready", until=0, message="", last_success_at=time.time(),
                             last_latency_ms=max(0, round((time.monotonic() - started) * 1000)))
                if only:
                    _groups.pop(_scope(route), None)
                _last.update(id=route["id"], name=route["name"], provider=route["provider"],
                             model=route["model"], at=time.time(), fallbacks=len(errors))
            _store_state()
            if test_kind:
                _record_test(route, test_kind, started, True)
            if not test_kind:
                from . import usage
                usage.record(sent, wrote, usage.purpose(), model=route["model"], provider=route["provider"])
            ai.clear_problem()
            return out, sent, wrote, route["model"]
        except Exception as error:
            message = _failure(route, error)
            if not test_kind:
                from . import usage
                usage.record(0, 0, usage.purpose(), model=route["model"], provider=route["provider"], status="failed", error=message)
            errors.append(route["name"] + ": " + message)
            if test_kind:
                _record_test(route, test_kind, started, False)
        finally:
            with _lock:
                _busy.discard(route["id"])
    message = "No AI connection answered. " + (" ".join(errors[-3:]) if errors else
              "Connections are disabled, busy, cooling down, or do not support this task.")
    ai.problem.update(text=message, at=time.time())
    raise ai.AIError(message)


def chat(prompt, schema, timeout=None):
    out, sent, wrote, model = _run(prompt, schema=schema, timeout=timeout)
    return out, model, sent, wrote


def vision(prompt, image, timeout=None):
    out, sent, wrote, _model = _run(prompt, image=image, timeout=timeout)
    return out, sent, wrote


def test(route_id=None, kind="text"):
    if kind not in ("text", "image"):
        raise ValueError("Choose a text or image connection test.")
    route = next((row for row in settings().get("routes", []) if row["id"] == route_id), None) if route_id else None
    if route_id and route is None:
        raise ValueError("No such AI connection.")
    if route is not None and not _allowed(route):
        raise ValueError("Enable this connection and confirm free access before testing.")
    if kind == "image" and route is not None and not route.get("vision"):
        raise ValueError("Enable Model accepts images for a model with vision support before testing images.")
    started = time.monotonic()
    schema = {"type": "ARRAY", "items": {"type": "STRING"}}
    image = None
    prompt = 'Return a JSON array containing the single string "ok".'
    if kind == "image":
        with Image.new("RGB", (128, 128), "white") as picture:
            ImageDraw.Draw(picture).rectangle((32, 32, 96, 96), fill="red")
            buffer = io.BytesIO()
            picture.save(buffer, format="JPEG", quality=85)
            image = buffer.getvalue()
        prompt = "Name the color and geometric shape at the center of this image. Answer in at most six English words."
    out, sent, wrote, model = _run(prompt, schema=schema, image=image, timeout=30, only=route_id, test_kind=kind)
    answer = str(out)
    for configured in settings().get("routes", []):
        if configured.get("key"):
            answer = answer.replace(configured["key"], "<key>")
    return {"ok": True, "model": model, "tokens": sent + wrote, "answer": answer[:80],
            "test_type": kind, "latency_ms": max(0, round((time.monotonic() - started) * 1000))}
