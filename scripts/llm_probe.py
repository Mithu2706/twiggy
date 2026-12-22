"""Send one tool-calling request to the configured language model and show what came back.

Use it when the chat says "The assistant is unavailable": it prints the HTTP status, how
long the call took and the provider's own error message, so you do not have to guess.
The API key is never printed (and is scrubbed from anything the provider echoes back).

Usage:
    python scripts/llm_probe.py                 # the same prompt and tools as a real chat turn
    python scripts/llm_probe.py --small         # a tiny request, to compare speed
    python scripts/llm_probe.py --timeout 120   # wait longer than the app does

Reads LLM_BASE_URL, LLM_API_KEY and LLM_MODEL from .env, like the app does.
Common causes: HTTP 404 = model name retired or misspelt (change LLM_MODEL), 401/403 = key
not accepted, 429 = rate limit, 503 = provider overloaded, "no answer" = the provider accepted
the request and never replied (the app waits LLM_TIMEOUT_SECONDS, then asks again).
"""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so `app` imports work

import httpx  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from app import config  # noqa: E402
from app.agent.genie import SYSTEM_PROMPT  # noqa: E402
from app.agent.tools import model_tool_specs  # noqa: E402

QUESTION = "order something spicy under 300, no peanuts, I am vegetarian"


def scrub(text: str, secret: str) -> str:
    return text.replace(secret, "[redacted]") if secret else text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--small", action="store_true", help="tiny request: one message, one tool")
    parser.add_argument("--timeout", type=float, default=None, help="seconds to wait (default: what the app uses)")
    args = parser.parse_args()
    args.timeout = args.timeout or config.llm_timeout()

    base_url, key, model = config.llm_base_url(), config.llm_api_key(), config.llm_model()
    missing = [n for n, v in (("LLM_BASE_URL", base_url), ("LLM_API_KEY", key), ("LLM_MODEL", model)) if not v]
    if missing:
        print(f"Not configured: {', '.join(missing)} missing from .env")
        return 2

    if args.small:
        messages = [{"role": "user", "content": QUESTION}]
        tools = model_tool_specs()[:1]
    else:
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": QUESTION}]
        tools = model_tool_specs()
    body = {"model": model, "messages": messages, "tools": tools, "temperature": 0.2}

    print(f"endpoint: {base_url.rstrip('/')}/chat/completions")
    print(f"model:    {model}")
    print(f"request:  {'small' if args.small else 'full'} ({len(tools)} tools), timeout {args.timeout:g}s")

    started = time.monotonic()
    try:
        response = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions",
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=args.timeout,
        )
    except httpx.HTTPError as error:
        print(f"status:   none ({type(error).__name__}: no answer within {time.monotonic() - started:.1f}s)")
        print(f"detail:   {scrub(str(error), key) or '(no message)'}")
        return 1
    elapsed = time.monotonic() - started

    print(f"status:   HTTP {response.status_code} in {elapsed:.1f}s")
    retry_after = response.headers.get("retry-after")
    if retry_after:
        print(f"retry-after: {retry_after}")
    if response.status_code != 200:
        print(f"provider message: {scrub(response.text, key)[:600]}")
        return 1
    try:
        message = response.json()["choices"][0]["message"]
    except (KeyError, IndexError, ValueError):
        print("answer:   HTTP 200 but not in the expected shape")
        return 1
    calls = [call["function"]["name"] for call in message.get("tool_calls") or []]
    print(f"answer:   tool calls {calls}" if calls else f"answer:   text, {len(message.get('content') or '')} characters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
