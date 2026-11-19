"""Credential isolation, free routing, shared cooldowns and API ownership."""
import json
import os
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")


def main(data):
    base = "http://127.0.0.1:8765"
    os.environ.update(PEAKCUT_DATA=data, DATABASE_URL="", PEAKCUT_ACCOUNTS="0",
                      PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0", PEAKCUT_PUBLIC_URL=base)
    from studio import ai, ai_pool, auth, brain, ctx, db, server
    schema = {"type": "ARRAY", "items": {"type": "STRING"}}

    def row(rid, provider="groq", **extra):
        return {"id": rid, "provider": provider, "model": "openai/gpt-oss-20b",
                "name": rid, "key": "test-secret-value-" + rid, "enabled": True,
                "vision": False, "free_access": True, **extra}

    def configure(rows):
        ai_pool._health.clear()
        ai_pool._groups.clear()
        ai_pool.save({"enabled": True, "routes": rows})

    class Reply:
        def __init__(self, status=200, value=None):
            self.status_code = status
            self.headers = {"retry-after": "90"}
            self.value = value if value is not None else {
                "choices": [{"message": {"content": '{"items":["ok"]}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
            self.text = json.dumps(self.value)

        def json(self):
            return self.value

    seen = []

    def fallback(url, json=None, headers=None, timeout=None):
        seen.append((url, headers, timeout))
        if headers.get("Authorization") == "Bearer test-secret-value-first":
            return Reply(429, {"error": "daily quota reached"})
        return Reply()

    try:
        with TestClient(server.app, base_url=base, headers={"Origin": base}) as client:
            configure([row("first", quota_group="account-a"),
                       row("same", quota_group="account-a"), row("backup", "nvidia")])
            with patch.object(ai.httpx, "post", side_effect=fallback):
                with ctx.as_user(auth.local_user().id):
                    result, model, tokens = brain.ask_ai("Select a clip", schema)
                    assert result == ["ok"] and tokens == 12
                assert len(seen) == 2 and "nvidia" in seen[-1][0], seen
                assert seen[0][1]["Authorization"] != seen[1][1]["Authorization"]
                assert all(call[2] <= 18 for call in seen)
                result = client.get("/api/ai").json()
                assert result["pool"]["routes"][0]["cooldown_seconds"] >= 3500
                assert result["pool"]["routes"][1]["cooldown_seconds"] >= 3500
                assert result["pool"]["last"]["id"] == "backup"
                assert "test-secret-value" not in json.dumps(result)
                seen.clear()
                ai_pool.chat("Again", schema)
                assert len(seen) == 1 and "nvidia" in seen[0][0]
            print("PASS quota failover skips shared keys, isolates credentials and exposes no secrets")

            rows = ai_pool.public()["routes"]
            for record in rows:
                record.pop("key", None)
            client.put("/api/ai/pool", json={"enabled": True, "routes": rows}).raise_for_status()
            assert ai_pool.settings()["routes"][0]["key"] == "test-secret-value-first"
            ai_pool._state_loaded = False
            ai_pool._groups.clear()
            ai_pool._health.clear()
            assert ai_pool.public()["routes"][0]["cooldown_seconds"] > 0
            ai.save("ollama", ["local-test"], new_key="")
            assert len(ai_pool.settings()["routes"]) == 3
            print("PASS key preservation, legacy settings and cooldowns survive reload")

            configure([row("bad"), row("good", "nvidia")])
            def malformed(url, **kwargs):
                if "groq" in url:
                    return Reply(value={"choices": [{"message": {"content": '{"items":"wrong"}'}}]})
                return Reply(value={"choices": [{"message": {"content": '{"items":[]}'}}]})
            with patch.object(ai.httpx, "post", side_effect=malformed) as network:
                assert ai_pool.chat("Test", schema)[0] == []
                assert network.call_count == 2
            print("PASS malformed answers fail over while a valid empty answer is accepted")

            configure([row("text"), row("pictures", "nvidia", vision=True)])
            with patch.object(ai.httpx, "post", return_value=Reply(value={
                    "choices": [{"message": {"content": "no webcam"}}]})) as network:
                assert ai.see("Find webcam", b"image")[0] == "no webcam"
                assert network.call_count == 1 and "nvidia" in network.call_args.args[0]
            print("PASS image requests use only image-enabled connections")

            configure([row("a"), row("b", "nvidia")])
            barrier = threading.Barrier(2)
            def isolated(model, prompt, schema, timeout):
                before = ai.current()
                barrier.wait(timeout=5)
                after = ai.current()
                assert before == after
                return [before["key"]], 1, 1
            with patch.object(ai, "call", side_effect=isolated):
                with ThreadPoolExecutor(2) as workers:
                    tasks = [workers.submit(ai_pool.chat, "Test", schema) for _ in range(2)]
                    answers = {task.result(timeout=10)[0][0] for task in tasks}
                assert answers == {"test-secret-value-a", "test-secret-value-b"}
            print("PASS concurrent live jobs keep each provider key and endpoint isolated")

            rejected = client.put("/api/ai/pool", json={"enabled": True, "routes": [
                row("paid", "openrouter", model="paid/model")]})
            assert rejected.status_code == 400
            rejected = client.put("/api/ai/pool", json={"enabled": True, "routes": [
                row("cf", "cloudflare", model="@cf/deepseek-ai/deepseek-v4-pro-0813", account_id="a" * 32)]})
            assert rejected.status_code == 400
            configure([row("cf", "cloudflare", model="@cf/meta/llama-3.1-8b-instruct-fp8-fast",
                           account_id="a" * 32)])
            with patch.object(ai.httpx, "post", return_value=Reply()) as network:
                ai_pool.chat("Test", schema)
                assert network.call_args.args[0] == f"https://api.cloudflare.com/client/v4/accounts/{'a' * 32}/ai/v1/chat/completions"
            print("PASS paid OpenRouter and Cloudflare models are rejected and account-scoped requests work")

            configure([row("unauthorized"), row("fallback", "nvidia")])
            def rejected_key(url, **kwargs):
                return Reply(401, {"error": "bad key"}) if "groq" in url else Reply()
            with patch.object(ai.httpx, "post", side_effect=rejected_key) as network:
                ai_pool.chat("Test", schema)
                assert network.call_count == 2
                assert ai_pool.public()["routes"][0]["cooldown_seconds"] > 86000
            print("PASS rejected keys leave recording free to use another provider")
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-pool-") as data:
        main(data)
