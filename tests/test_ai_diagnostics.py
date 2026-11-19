"""Text and image diagnostics use separate evidence and persist safe test history."""
import base64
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
    from studio import ai, ai_pool

    def route(rid, vision=False):
        return {"id": rid, "name": rid, "provider": "groq", "model": "test-model",
                "key": "private-test-secret-" + rid, "enabled": True,
                "free_access": True, "vision": vision}

    ai_pool.save({"enabled": True, "routes": [route("words"), route("picture", True), route("backup", True)]})
    response = httpx.Response(200, json={"choices": [{"message": {"content": '{"items":["ok"]}'}}],
                                         "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
    with patch.object(ai.httpx, "post", return_value=response):
        result = ai_pool.test("words")
    assert result["ok"] and result["tokens"] == 8 and result["test_type"] == "text"
    assert result["latency_ms"] >= 0
    rows = ai_pool.public()["routes"]
    assert rows[0]["tests"]["text"]["ok"] and "image" not in rows[0]["tests"]
    print("PASS text diagnostics retain compatibility and do not claim image support")

    def image_reply(url, json=None, **kwargs):
        content = json["messages"][0]["content"]
        assert isinstance(content, list)
        image_url = next(item["image_url"]["url"] for item in content if item["type"] == "image_url")
        with Image.open(io.BytesIO(base64.b64decode(image_url.split(",", 1)[1]))) as image:
            assert image.size == (128, 128)
            red, green, blue = image.getpixel((64, 64))
            assert red > 200 and green < 50 and blue < 50
        return httpx.Response(200, json={"choices": [{"message": {"content": "A red square."}}],
                                         "usage": {"prompt_tokens": 8, "completion_tokens": 4}})

    with patch.object(ai.httpx, "post", side_effect=image_reply) as network:
        result = ai_pool.test("picture", kind="image")
        assert result["ok"] and result["test_type"] == "image" and result["tokens"] == 12
        assert network.call_count == 1
        try:
            ai_pool.test("words", kind="image")
            raise AssertionError("A text-only connection cannot pass an image test")
        except ValueError:
            pass
        assert network.call_count == 1
    print("PASS image request includes a generated fixture and checks actual visual recognition")

    echo = httpx.Response(200, json={"choices": [{"message": {"content": "Red square private-test-secret-picture"}}]})
    with patch.object(ai.httpx, "post", return_value=echo):
        assert "private-test-secret" not in ai_pool.test("picture", kind="image")["answer"]

    rejected = httpx.Response(404, json={"error": "private-test-secret-picture unavailable model"})
    with patch.object(ai.httpx, "post", return_value=rejected) as network:
        try:
            ai_pool.test("picture", kind="image")
            raise AssertionError("An unavailable route must fail its own test")
        except ai.AIError:
            pass
        assert network.call_count == 1, "Per-connection tests must not silently try the backup"
    picture = ai_pool.public()["routes"][1]
    assert picture["last_test"]["ok"] is False
    assert picture["last_test"]["reason"] == "model_unavailable"
    assert picture["last_test"]["http_status"] == 404
    assert picture["cooldown_seconds"] > 3500
    assert "private-test-secret" not in json.dumps(ai_pool.public())
    assert "private-test-secret" not in (Path(folder) / "ai-router-state.json").read_text(encoding="utf-8")
    print("PASS failure explains the cause and cooldown without exposing provider credentials")

    with patch.object(ai.httpx, "post", side_effect=image_reply):
        ai_pool.test("picture", kind="image")
    # Simulate a process restart. Successful image history must remain, without restoring old cooldowns.
    ai_pool._state_loaded = False
    ai_pool._health.clear()
    ai_pool._groups.clear()
    rows = ai_pool.public()["routes"]
    assert rows[1]["status"] == "ready" and rows[1]["cooldown_seconds"] == 0
    assert rows[1]["tests"]["image"]["ok"] and rows[0]["tests"]["text"]["ok"]
    assert rows[1]["last_success_at"] and rows[1]["last_latency_ms"] >= 0
    print("PASS successful tests survive restart while cleared cooldowns stay cleared")

    wrong = httpx.Response(200, json={"choices": [{"message": {"content": "A green circle."}}]})
    with patch.object(ai.httpx, "post", return_value=wrong):
        try:
            ai_pool.test("picture", kind="image")
            raise AssertionError("A nonempty but wrong image answer must fail")
        except ai.AIError:
            pass
    assert ai_pool.public()["routes"][1]["last_test"]["reason"] == "invalid_response"
    # A changed connection loses diagnostics for its old model, also after a restart.
    rows = ai_pool.public()["routes"]
    rows[1]["model"] = "replacement-model"
    ai_pool.save({"enabled": True, "routes": rows})
    ai_pool._state_loaded = False
    ai_pool._health.clear()
    ai_pool._groups.clear()
    picture = ai_pool.public()["routes"][1]
    assert picture["last_test"] is None and picture["cooldown_seconds"] == 0
    print("PASS incorrect visual answers fail and edited connections discard outdated diagnostics")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="pk-diagnostics-") as folder:
        main(folder)
