"""
Live Voice Baseline Benchmark CLI (for thesis measurements against a running backend).

Measures real end-to-end WebSocket TTFA (Time to First Audio), total turn time,
language-switch events, and concurrent session throughput across:
  - English prompts
  - Devanagari Hindi prompts
  - Romanized Hinglish prompts
  - Multi-turn language transitions

Usage (single-user baseline with JWT):
    backend\\venv\\Scripts\\python.exe backend/tests/benchmark_voice_live.py ^
        --base-url http://localhost:8000 ^
        --bot-id <BOT_ID> ^
        --token <SUPABASE_ACCESS_TOKEN_JWT> ^
        --runs 3 ^
        --out baseline_report.json

Usage (sign in automatically with email/password from backend/.env Supabase config):
    backend\\venv\\Scripts\\python.exe backend/tests/benchmark_voice_live.py ^
        --base-url http://localhost:8000 ^
        --bot-id <BOT_ID> ^
        --email <USER_EMAIL> ^
        --password <USER_PASSWORD> ^
        --runs 3 ^
        --out baseline_report.json

Usage (concurrency baseline, e.g. 10 simultaneous voice sessions):
    backend\\venv\\Scripts\\python.exe backend/tests/benchmark_voice_live.py ^
        --base-url http://localhost:8000 ^
        --bot-id <BOT_ID> ^
        --token <SUPABASE_JWT> ^
        --concurrency 10 ^
        --runs 1
"""
import argparse
import asyncio
import csv
import json
import os
import statistics
import sys
import time
from dataclasses import asdict, dataclass

import httpx
import websockets


PROMPTS = [
    ("en_1", "english", "en", "mp3", "How should I prepare for system design interviews?"),
    ("en_2", "english", "en", "mp3", "What makes a backend resume stand out to recruiters?"),
    ("hi_dev_1", "hindi_devanagari", "hi", "wav", "मैं डीएसए की तैयारी कैसे शुरू करूँ?"),
    ("hi_dev_2", "hindi_devanagari", "hi", "wav", "इंटर्नशिप के लिए रिज्यूमे में क्या लिखना चाहिए?"),
    ("hinglish_1", "hinglish_roman", "hi", "wav", "bhai DSA ke liye kaunsa roadmap follow karu?"),
    ("hinglish_2", "hinglish_roman", "hi", "wav", "sir FastAPI aur Django me backend ke liye kya better hai?"),
    ("en_3", "english", "en", "mp3", "Give me one quick tip on database indexing."),
]


@dataclass
class TurnMeasurement:
    worker_id: int
    run_idx: int
    prompt_id: str
    category: str
    expected_lang: str
    expected_fmt: str
    ttfa_ms: float | None
    total_ms: float
    observed_fmt: str | None
    switched_to: str | None
    audio_chunks: int
    audio_bytes: int
    transcript_chars: int
    error: str | None = None


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


async def fetch_supabase_jwt(email: str, password: str) -> str:
    """Exchange email/password for a Supabase JWT using SUPABASE_URL & SUPABASE_KEY/ANON_KEY."""
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
        load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
    except Exception:
        pass

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    anon_key = os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_KEY") or ""
    if not supabase_url or not anon_key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_KEY (or SUPABASE_ANON_KEY) must be set in env or backend/.env."
        )

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"{supabase_url}/auth/v1/token?grant_type=password",
            headers={"apikey": anon_key, "Content-Type": "application/json"},
            json={"email": email, "password": password},
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Supabase login failed ({resp.status_code}): {resp.text[:300]}")
        token = resp.json().get("access_token")
        if not token:
            raise RuntimeError("Supabase login succeeded but did not return access_token.")
        return token


async def list_accessible_bots(base_url: str, token: str) -> list[dict]:
    """Return owned bots first, then public ready bots from /api/bots/explore."""
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}
    bots: list[dict] = []
    seen: set[str] = set()
    async with httpx.AsyncClient(timeout=20.0) as client:
        for path in ("/api/bots/", "/api/bots/explore"):
            try:
                resp = await client.get(f"{base}{path}", headers=headers)
                if resp.status_code == 200 and isinstance(resp.json(), list):
                    for bot in resp.json():
                        bid = str(bot.get("id", ""))
                        if bid and bid not in seen:
                            seen.add(bid)
                            bots.append(bot)
            except Exception:
                pass
    return bots


async def start_session(base_url: str, bot_id: str, token: str) -> tuple[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    base = base_url.rstrip("/")
    url = f"{base}/api/live/session/start"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(url, json={"bot_id": bot_id}, headers=headers)
        if resp.status_code >= 400:
            extra = ""
            if resp.status_code == 404:
                bots = await list_accessible_bots(base, token)
                if bots:
                    summary = [
                        {"id": b.get("id"), "name": b.get("name"), "status": b.get("status"), "is_free": b.get("is_free")}
                        for b in bots[:10]
                    ]
                    extra = f"\nAccessible bots for this account: {json.dumps(summary)}"
                else:
                    extra = "\nNo accessible bots returned by /api/bots/ or /api/bots/explore."
            raise RuntimeError(f"POST {url} failed with HTTP {resp.status_code}: {resp.text[:300]}{extra}")
        data = resp.json()
        session_id = data["session_id"]
        ws_path = data["ws_url"]

    ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
    return session_id, f"{ws_base}{ws_path}?token={token}"


async def run_worker(
    worker_id: int,
    base_url: str,
    bot_id: str,
    token: str,
    runs: int,
    timeout_s: float,
) -> list[TurnMeasurement]:
    results: list[TurnMeasurement] = []
    _, ws_url = await start_session(base_url, bot_id, token)

    async with websockets.connect(ws_url, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({
            "type": "config",
            "language": "en",
            "voice_gender": "female",
            "bot_id": bot_id,
        }))

        for run_idx in range(1, runs + 1):
            for prompt_id, category, expected_lang, expected_fmt, text in PROMPTS:
                t0 = time.perf_counter()
                await ws.send(json.dumps({"type": "user_text", "text": text}))

                ttfa_ms: float | None = None
                observed_fmt: str | None = None
                switched_to: str | None = None
                audio_chunks = 0
                audio_bytes = 0
                transcript_chars = 0
                err_msg: str | None = None

                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=timeout_s)
                    except asyncio.TimeoutError:
                        err_msg = f"Timeout after {timeout_s}s waiting for speaking_done"
                        break

                    msg = json.loads(raw)
                    mtype = msg.get("type")

                    if mtype == "language_switch":
                        switched_to = msg.get("language")
                    elif mtype == "audio_stream":
                        if ttfa_ms is None:
                            ttfa_ms = (time.perf_counter() - t0) * 1000.0
                        observed_fmt = msg.get("format")
                        audio_chunks += 1
                        audio_bytes += len(msg.get("data") or "")
                    elif mtype == "ai_transcript":
                        transcript_chars = len(msg.get("text") or "")
                    elif mtype == "error":
                        err_msg = msg.get("message", "Unknown server error")
                        break
                    elif mtype == "speaking_done":
                        break

                total_ms = (time.perf_counter() - t0) * 1000.0
                results.append(
                    TurnMeasurement(
                        worker_id=worker_id,
                        run_idx=run_idx,
                        prompt_id=prompt_id,
                        category=category,
                        expected_lang=expected_lang,
                        expected_fmt=expected_fmt,
                        ttfa_ms=round(ttfa_ms, 2) if ttfa_ms is not None else None,
                        total_ms=round(total_ms, 2),
                        observed_fmt=observed_fmt,
                        switched_to=switched_to,
                        audio_chunks=audio_chunks,
                        audio_bytes=audio_bytes,
                        transcript_chars=transcript_chars,
                        error=err_msg,
                    )
                )

        await ws.send(json.dumps({"type": "session_end"}))

    return results


def summarize(rows: list[TurnMeasurement]) -> dict:
    ok_rows = [r for r in rows if r.error is None]
    ttfas = [r.ttfa_ms for r in ok_rows if r.ttfa_ms is not None]
    totals = [r.total_ms for r in ok_rows]

    by_category: dict[str, dict] = {}
    for cat in sorted({r.category for r in rows}):
        cat_rows = [r for r in ok_rows if r.category == cat]
        cat_ttfa = [r.ttfa_ms for r in cat_rows if r.ttfa_ms is not None]
        fmt_matches = sum(1 for r in cat_rows if r.observed_fmt == r.expected_fmt)
        by_category[cat] = {
            "count": len(cat_rows),
            "ttfa_mean_ms": round(statistics.mean(cat_ttfa), 2) if cat_ttfa else None,
            "ttfa_p50_ms": percentile(cat_ttfa, 50),
            "ttfa_p95_ms": percentile(cat_ttfa, 95),
            "tts_language_match_rate": round(fmt_matches / len(cat_rows), 3) if cat_rows else None,
        }

    return {
        "total_turns": len(rows),
        "successful_turns": len(ok_rows),
        "failed_turns": len(rows) - len(ok_rows),
        "ttfa_mean_ms": round(statistics.mean(ttfas), 2) if ttfas else None,
        "ttfa_p50_ms": percentile(ttfas, 50),
        "ttfa_p95_ms": percentile(ttfas, 95),
        "ttfa_p99_ms": percentile(ttfas, 99),
        "turn_total_p50_ms": percentile(totals, 50),
        "turn_total_p95_ms": percentile(totals, 95),
        "by_category": by_category,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="AskMentor Live Voice Baseline Benchmark")
    parser.add_argument("--base-url", default=os.getenv("ASKMENTOR_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--bot-id", default=os.getenv("TARGET_BOT_ID", ""))
    parser.add_argument("--token", default=os.getenv("LOCUST_AUTH_TOKEN", ""), help="Supabase JWT access_token (starts with eyJ...)")
    parser.add_argument("--email", default="", help="Optional Supabase user email (if --token not provided)")
    parser.add_argument("--password", default="", help="Optional Supabase user password (if --token not provided)")
    parser.add_argument("--runs", type=int, default=1, help="Number of prompt-set passes per worker")
    parser.add_argument("--concurrency", type=int, default=1, help="Simultaneous WebSocket sessions")
    parser.add_argument("--timeout", type=float, default=30.0, help="Per-turn timeout in seconds")
    parser.add_argument("--out", default="", help="Optional output JSON path (also writes .csv alongside)")
    args = parser.parse_args()

    token = args.token.strip()
    if not token and args.email and args.password:
        token = await fetch_supabase_jwt(args.email, args.password)

    if not token:
        print("Error: --token (JWT) or --email/--password is required.", file=sys.stderr)
        sys.exit(2)

    bot_id = args.bot_id.strip()
    if not bot_id:
        bots = await list_accessible_bots(args.base_url, token)
        ready = [b for b in bots if b.get("status") == "ready"] or bots
        if not ready:
            print("Error: --bot-id not provided and no accessible bots found.", file=sys.stderr)
            sys.exit(2)
        bot_id = str(ready[0]["id"])
        print(f"Auto-selected bot: {ready[0].get('name')} ({bot_id})")

    if len(token.split(".")) != 3:
        print(
            "Warning: --token does not look like a JWT (expected 3 dot-separated parts starting with 'eyJ...'). "
            "Do not pass a user UUID; pass Supabase session.access_token or use --email/--password.",
            file=sys.stderr,
        )

    workers = [
        run_worker(i + 1, args.base_url, bot_id, token, args.runs, args.timeout)
        for i in range(args.concurrency)
    ]
    nested = await asyncio.gather(*workers)
    all_rows = [row for sub in nested for row in sub]
    summary = summarize(all_rows)

    print(json.dumps(summary, indent=2))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "turns": [asdict(r) for r in all_rows]}, f, indent=2, ensure_ascii=False)
        csv_path = os.path.splitext(args.out)[0] + ".csv"
        if all_rows:
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(asdict(all_rows[0]).keys()))
                writer.writeheader()
                for row in all_rows:
                    writer.writerow(asdict(row))
        print(f"Saved JSON -> {args.out} and CSV -> {csv_path}")


if __name__ == "__main__":
    asyncio.run(main())
