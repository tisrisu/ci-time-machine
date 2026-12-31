"""Ask a language model, keep every answer, and stay inside a free plan.

Works with any server that has the usual chat completions API. Answers are files, so a run that
stops at the daily limit goes on from there the next day, and nothing is paid for twice.
"""

import contextlib
import hashlib
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ctm import __version__

TRIES = 3  # for one request, when the server has trouble
LONGEST_WAIT = 120  # seconds; a server that asks for more has reached its daily limit
PATIENCE = 1800  # seconds without a byte; the small model is slow
MAX_REPLY = 5_000_000  # bytes

Message = Mapping[str, str]
Answer = dict[str, Any]


class Stopped(RuntimeError):
    """No answer. Nothing was stored, so the next run asks again."""


class BudgetSpent(Stopped):
    """The limit for today is reached."""


@dataclass(frozen=True)
class Budget:
    """Limits over the last 24 hours, and seconds between two requests. None: no limit."""

    requests: int | None = None
    tokens: int | None = None
    pause: int = 0


@dataclass(frozen=True)
class Model:
    name: str
    address: str
    key_name: str | None  # the environment variable that holds the key
    limit_field: str
    answer_tokens: int
    settings: Mapping[str, object] = field(default_factory=dict[str, object])
    budget: Budget = Budget()


MODELS = {
    # Free plan on 2026-12-30: 100 requests and 200,000 tokens a day, 8,000 tokens a minute.
    # A prompt and its answer can come close to that, so there is one request a minute.
    "hosted": Model(
        "openai/gpt-oss-120b",
        "https://api.groq.com/openai/v1",
        "GROQ_API_KEY",
        "max_completion_tokens",
        3000,
        {"temperature": 0, "reasoning_effort": "medium"},
        Budget(requests=95, tokens=195_000, pause=61),
    ),
    # Started by the workflow on the same machine.
    "small": Model(
        "Qwen3.5-4B-Q4_K_M",
        "http://127.0.0.1:8080/v1",
        None,
        "max_tokens",
        1500,
        {"temperature": 0},
    ),
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key would go to wherever a redirect points."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def now() -> datetime:
    return datetime.now(UTC)


def _wait_for_budget(model: Model, folder: Path, messages: Sequence[Message]) -> None:
    stored = [json.loads(f.read_text(encoding="utf-8")) for f in folder.glob("*.json")]
    ages = [((now() - datetime.fromisoformat(a["asked_at"])).total_seconds(), a) for a in stored]
    today = [a for age, a in ages if age < 24 * 3600]
    budget = model.budget
    if budget.requests is not None and len(today) >= budget.requests:
        raise BudgetSpent(f"{len(today)} requests in 24 hours")
    # Rather too many than too few: a token is about four characters.
    needed = sum(len(m["content"]) for m in messages) // 3 + model.answer_tokens
    spent = sum(a["tokens_in"] + a["tokens_out"] for a in today)
    if budget.tokens is not None and spent + needed > budget.tokens:
        raise BudgetSpent(f"{spent} tokens in 24 hours")
    wait = budget.pause - min((age for age, _ in ages), default=budget.pause)
    if wait > 0:
        time.sleep(wait)


def _request(model: Model, messages: Sequence[Message]) -> Answer:
    key = os.environ.get(model.key_name, "") if model.key_name else ""
    if model.key_name and not key:
        raise Stopped(f"{model.key_name} is not set")
    headers = {"Content-Type": "application/json", "User-Agent": f"ctm/{__version__}"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = {
        "model": model.name,
        "messages": [dict(m) for m in messages],
        model.limit_field: model.answer_tokens,
        **model.settings,
    }
    request = urllib.request.Request(
        f"{model.address}/chat/completions", json.dumps(body).encode(), headers
    )
    trouble = ""
    for attempt in range(TRIES):
        wait = 5.0 * 2**attempt
        try:
            with _open(request, timeout=PATIENCE) as reply:
                data = json.loads(reply.read(MAX_REPLY))
            choice = data["choices"][0]
            return {
                "model": str(data.get("model", model.name)),
                "text": str(choice["message"]["content"] or ""),
                "finish": str(choice["finish_reason"]),
                "tokens_in": int(data["usage"]["prompt_tokens"]),
                "tokens_out": int(data["usage"]["completion_tokens"]),
            }
        except urllib.error.HTTPError as error:
            detail = error.read(500).decode("utf-8", "replace")
            # The log is public; the provider names the account in some errors.
            trouble = f"status {error.code}: {re.sub(r'org_\w+', 'org_***', detail)}"
            if key:
                trouble = trouble.replace(key, "***")
            if error.code == 429:
                with contextlib.suppress(ValueError):
                    wait = max(0.0, float(error.headers.get("retry-after") or wait))
                if wait > LONGEST_WAIT:
                    raise BudgetSpent(f"the server asks to wait {wait:.0f} s") from None
            elif error.code < 500:
                break  # asking again would not help
        except (OSError, http.client.HTTPException) as error:  # no connection, or no reply in time
            trouble = f"no answer: {error}"
        except (ValueError, LookupError, TypeError) as error:
            trouble = f"broken answer: {type(error).__name__}"
        if attempt < TRIES - 1:
            time.sleep(wait)
    raise Stopped(f"{model.name}: {trouble}")


def place(model: Model, messages: Sequence[Message], bug: str, attempt: int, store: Path) -> Path:
    """The file for the answer to exactly this question."""
    parts = [model.name, model.answer_tokens, dict(model.settings), bug, attempt]
    key = json.dumps([*parts, [dict(m) for m in messages]], sort_keys=True)
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    return store / model.name.replace("/", "_") / f"{bug}-{attempt}-{digest}.json"


def ask(model: Model, messages: Sequence[Message], bug: str, attempt: int, store: Path) -> Answer:
    """The model's answer for one try at one bug, from `store` if it is there."""
    path = place(model, messages, bug, attempt, store)
    folder = path.parent
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    _wait_for_budget(model, folder, messages)
    asked_at = now().isoformat()
    answer = {
        "bug": bug,
        "attempt": attempt,
        "asked_at": asked_at,
        **_request(model, messages),
        "messages": [dict(m) for m in messages],
    }
    folder.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(answer, indent=1), encoding="utf-8", newline="\n")
    tmp.replace(path)  # never leave half a file behind
    return answer
