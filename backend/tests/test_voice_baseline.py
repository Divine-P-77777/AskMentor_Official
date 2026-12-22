"""
Baseline tests for AskMentor Live Voice latency and Hinglish language transitions.

Run offline with pytest (no external API keys or network required):
    backend\\venv\\Scripts\\python.exe -m pytest backend/tests/test_voice_baseline.py -v -s
"""
import asyncio
import json
import os
import sys
import time
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

# Ensure repository root is importable (`import backend...`)
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend.main import app
from backend.voice.event_types import ClientEvent, ServerEvent
from backend.voice.language_detector import detect_language
from backend.voice.streaming import process_voice_turn


# ── Curated Baseline Prompt Dataset ───────────────────────────────────────────

LANGUAGE_DATASET = [
    # (text, expected_lang, category)
    ("How should I prepare for backend system design interviews?", "en", "english"),
    ("Can you review the projects section on my resume?", "en", "english"),
    ("What is the difference between indexing and caching in Postgres?", "en", "english"),
    ("मैं डेटा स्ट्रक्चर और एल्गोरिदम की तैयारी कैसे शुरू करूँ?", "hi", "hindi_devanagari"),
    ("क्या आप मुझे इंटर्नशिप के लिए रिज्यूमे टिप्स बता सकते हैं?", "hi", "hindi_devanagari"),
    ("सिस्टम डिज़ाइन सीखने का सबसे अच्छा तरीका क्या है?", "hi", "hindi_devanagari"),
    ("bhai DSA ke liye kaunsa roadmap follow karu?", "hi", "hinglish_roman"),
    ("yaar mera interview kal hai, thoda confidence nahi aa raha", "hi", "hinglish_roman"),
    ("sir backend me FastAPI aur Django me kya choose karna chahiye?", "hi", "hinglish_roman"),
]


class TestLanguageDetectionBaseline:
    """Measure baseline speed and accuracy of `detect_language` across EN/HI/Hinglish."""

    def test_english_and_devanagari_detection_and_speed(self):
        latencies_ms = []
        en_correct = 0
        hi_dev_correct = 0
        hinglish_correct = 0

        en_cases = [row for row in LANGUAGE_DATASET if row[2] == "english"]
        hi_dev_cases = [row for row in LANGUAGE_DATASET if row[2] == "hindi_devanagari"]
        hinglish_cases = [row for row in LANGUAGE_DATASET if row[2] == "hinglish_roman"]

        for text, expected, category in LANGUAGE_DATASET:
            t0 = time.perf_counter()
            predicted = detect_language(text)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            if category == "english" and predicted == expected:
                en_correct += 1
            elif category == "hindi_devanagari" and predicted == expected:
                hi_dev_correct += 1
            elif category == "hinglish_roman" and predicted == expected:
                hinglish_correct += 1

        cold_start_ms = latencies_ms[0]
        warm_max_ms = max(latencies_ms[1:]) if len(latencies_ms) > 1 else cold_start_ms

        report = {
            "english_acc": round(en_correct / len(en_cases), 3),
            "devanagari_hi_acc": round(hi_dev_correct / len(hi_dev_cases), 3),
            "roman_hinglish_acc": round(hinglish_correct / len(hinglish_cases), 3),
            "cold_start_ms": round(cold_start_ms, 3),
            "warm_max_ms": round(warm_max_ms, 3),
        }
        print(f"\n[Baseline Language Detection] {json.dumps(report)}")

        # Pure English & Devanagari Hindi must be 100% accurate and warm lookups fast
        assert en_correct == len(en_cases)
        assert hi_dev_correct == len(hi_dev_cases)
        assert warm_max_ms < 100.0


class TestVoicePipelineBaseline:
    """Verify per-stage instrumentation and document current full-text TTS buffering."""

    def test_stage_timings_and_buffering_baseline(self):
        async def _run():
            sent_events: list[dict] = []

            async def fake_send_json(session_id: str, payload: dict) -> bool:
                sent_events.append(payload)
                return True

            async def fake_rag(bot_id: str, query: str, top_k: int = 5, token: str | None = None):
                await asyncio.sleep(0.025)  # 25ms simulated pgvector retrieval
                return [{"content": "Focus on trees, graphs, and sliding window patterns."}]

            async def fake_llm_stream(system_prompt: str, history: list, user_text: str):
                tokens = ["Start ", "with ", "arrays ", "and ", "hash ", "maps ", "first."]
                for i, tok in enumerate(tokens):
                    await asyncio.sleep(0.03 if i == 0 else 0.02)  # ~30ms TTFT, ~150ms total
                    yield tok

            class FakeStreamResponse:
                status_code = 200

                async def aread(self):
                    return b""

                def raise_for_status(self):
                    return None

                async def aiter_bytes(self, chunk_size: int = 4096):
                    await asyncio.sleep(0.04)  # 40ms simulated TTS first byte
                    yield b"FAKE_MP3_CHUNK_1"
                    await asyncio.sleep(0.01)
                    yield b"FAKE_MP3_CHUNK_2"

            class FakeStreamCtx:
                async def __aenter__(self):
                    return FakeStreamResponse()

                async def __aexit__(self, exc_type, exc, tb):
                    return False

            class FakeAsyncClient:
                def __init__(self, *args, **kwargs):
                    pass

                async def __aenter__(self):
                    return self

                async def __aexit__(self, exc_type, exc, tb):
                    return False

                def stream(self, *args, **kwargs):
                    return FakeStreamCtx()

            metrics: dict = {}

            with (
                patch("backend.voice.streaming.retrieve_similar_chunks", side_effect=fake_rag),
                patch("backend.voice.streaming.get_cache", new=AsyncMock(return_value={"name": "Mentor", "persona_config": {}})),
                patch("backend.voice.streaming.set_cache", new=AsyncMock()),
                patch("backend.voice.streaming.invalidate_cache", new=AsyncMock()),
                patch("backend.voice.streaming.save_message", new=AsyncMock()),
                patch("backend.voice.streaming.update_session_field", new=AsyncMock()),
                patch("backend.voice.streaming._build_llm_stream", side_effect=fake_llm_stream),
                patch("backend.voice.streaming.manager.send_json", side_effect=fake_send_json),
                patch("backend.voice.streaming.manager.is_cancelled", return_value=False),
                patch("backend.voice.tts.settings.ELEVENLABS_API_KEY", "test-key"),
                patch("backend.voice.tts.httpx.AsyncClient", FakeAsyncClient),
            ):
                updated_lang = await process_voice_turn(
                    session_id="sess-baseline-001",
                    user_text="How should I start DSA?",
                    language="en",
                    voice_gender="female",
                    bot_id="bot-12345678",
                    user_id="user-1234",
                    chat_history=[],
                    metrics_out=metrics,
                )

            print(f"\n[Baseline Pipeline Metrics] {json.dumps(metrics)}")

            assert updated_lang == "en"
            for key in (
                "lang_detect_ms",
                "rag_ms",
                "prompt_ms",
                "llm_ttft_ms",
                "llm_total_ms",
                "tts_ttfb_ms",
                "tts_total_ms",
                "server_ttfa_ms",
                "turn_total_ms",
            ):
                assert metrics[key] is not None and metrics[key] >= 0

            # Because _stream_elevenlabs currently buffers the entire LLM iterator first,
            # TTS time-to-first-byte includes the full LLM generation time.
            assert metrics["tts_ttfb_ms"] >= metrics["llm_total_ms"]
            assert metrics["server_ttfa_ms"] >= metrics["rag_ms"] + metrics["llm_total_ms"]
            assert metrics["audio_chunks"] == 2
            assert any(e["type"] == ServerEvent.SPEAKING_DONE for e in sent_events)

        asyncio.run(_run())


class TestLiveWebSocketBaseline:
    """Measure client-observed WebSocket TTFA and multi-turn language transitions."""

    def test_websocket_turns_and_language_transition(self):
        async def fake_verify_token(creds):
            return {"sub": "user-ws-1"}

        async def fake_get_bot(bot_id: str, token: str | None = None):
            return {
                "id": bot_id,
                "owner_id": "user-ws-1",
                "is_free": True,
                "name": "Test Mentor",
                "persona_config": {"voice_gender": "female"},
            }

        async def fake_rag(bot_id: str, query: str, top_k: int = 5, token: str | None = None):
            await asyncio.sleep(0.01)
            return [{"content": "Relevant study note."}]

        async def fake_llm_stream(system_prompt: str, history: list, user_text: str):
            yield "Here is a short answer."

        async def fake_stream_tts(text_iter, language: str, voice_gender: str):
            async for _ in text_iter:
                pass
            fmt = "wav" if language == "hi" else "mp3"

            async def _gen():
                await asyncio.sleep(0.01)
                yield b"AUDIO_BYTES"

            return _gen(), fmt

        async def fake_get_cache(key: str):
            if key.startswith("bot_config:"):
                return {"id": "bot-1", "owner_id": "user-ws-1", "is_free": True, "name": "Test Mentor", "persona_config": {}}
            return []

        with (
            patch("backend.api.routers.live.verify_supabase_token", side_effect=fake_verify_token),
            patch("backend.api.routers.live.get_bot_by_id", side_effect=fake_get_bot),
            patch("backend.api.routers.live.get_cache", side_effect=fake_get_cache),
            patch("backend.api.routers.live.set_cache", new=AsyncMock()),
            patch("backend.api.routers.live.invalidate_cache", new=AsyncMock()),
            patch("backend.api.routers.live.get_recent_messages", new=AsyncMock(return_value=[])),
            patch("backend.api.routers.live.save_message", new=AsyncMock()),
            patch("backend.voice.streaming.get_cache", side_effect=fake_get_cache),
            patch("backend.voice.streaming.set_cache", new=AsyncMock()),
            patch("backend.voice.streaming.invalidate_cache", new=AsyncMock()),
            patch("backend.voice.streaming.save_message", new=AsyncMock()),
            patch("backend.voice.streaming.update_session_field", new=AsyncMock()),
            patch("backend.voice.streaming.retrieve_similar_chunks", side_effect=fake_rag),
            patch("backend.voice.streaming._build_llm_stream", side_effect=fake_llm_stream),
            patch("backend.voice.streaming.stream_tts", side_effect=fake_stream_tts),
        ):
            client = TestClient(app)
            turns = [
                ("Explain binary search briefly.", "en", "mp3"),
                ("बाइनरी सर्च को हिंदी में समझाओ।", "hi", "wav"),
                ("Now give one coding problem.", "en", "mp3"),
            ]
            turn_results = []

            with client.websocket_connect("/api/live/ws/test-session-123?token=dummy") as ws:
                ws.send_json({
                    "type": ClientEvent.CONFIG,
                    "language": "en",
                    "voice_gender": "female",
                    "bot_id": "bot-1",
                })

                for prompt_text, expected_lang, expected_fmt in turns:
                    t0 = time.perf_counter()
                    ws.send_json({"type": ClientEvent.USER_TEXT, "text": prompt_text})

                    ttfa_ms = None
                    received_events = []
                    audio_fmt = None
                    switched_to = None

                    while True:
                        msg = ws.receive_json()
                        received_events.append(msg["type"])
                        if msg["type"] == ServerEvent.LANGUAGE_SWITCH:
                            switched_to = msg["language"]
                        elif msg["type"] == ServerEvent.AUDIO_STREAM:
                            if ttfa_ms is None:
                                ttfa_ms = (time.perf_counter() - t0) * 1000.0
                            audio_fmt = msg.get("format")
                        elif msg["type"] == ServerEvent.SPEAKING_DONE:
                            break

                    total_ms = (time.perf_counter() - t0) * 1000.0
                    turn_results.append({
                        "expected_lang": expected_lang,
                        "switched_to": switched_to,
                        "audio_fmt": audio_fmt,
                        "ws_ttfa_ms": round(ttfa_ms or 0.0, 2),
                        "ws_total_ms": round(total_ms, 2),
                    })
                    assert audio_fmt == expected_fmt
                    assert ServerEvent.AI_TRANSCRIPT in received_events

                ws.send_json({"type": ClientEvent.SESSION_END})

            print(f"\n[Baseline WS Multi-Turn] {json.dumps(turn_results)}")
            assert turn_results[1]["switched_to"] == "hi"
