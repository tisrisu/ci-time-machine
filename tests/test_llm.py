"""The model adapter, against a server on this machine that answers as told."""

import json
import socket
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from ctm import llm
from ctm.llm import MODELS, Budget, BudgetSpent, Model, Stopped, ask

PROMPT = [{"role": "user", "content": "Write a test."}]
KEY = "not-a-real-key"


def reply(text: str | None = "def test_a(): pass", tokens: int = 10) -> dict[str, Any]:
    return {
        "model": "fake-1",
        "choices": [{"finish_reason": "stop", "message": {"content": text}}],
        "usage": {"prompt_tokens": tokens, "completion_tokens": tokens},
    }


class Server(HTTPServer):
    """Gives the prepared answers in turn: (status, headers, body)."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.answers: list[tuple[int, dict[str, str], object]] = []
        self.seen: list[tuple[str | None, dict[str, Any]]] = []

    @property
    def model(self) -> Model:
        address = f"http://127.0.0.1:{self.server_port}/v1"
        return Model("fake", address, "FAKE_KEY", "max_tokens", 100, {"temperature": 0})


class Handler(BaseHTTPRequestHandler):
    server: Server  # pyright: ignore[reportIncompatibleVariableOverride]

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.headers.get("Authorization"), body))
        status, headers, answer = self.server.answers.pop(0)
        data = answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    monkeypatch.setenv("FAKE_KEY", KEY)
    with Server() as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr("ctm.llm.time.sleep", slept.append)
    return slept


def test_an_answer_is_stored_and_not_asked_for_again(server: Server, tmp_path: Path) -> None:
    server.answers = [(200, {}, reply())]
    first = ask(server.model, PROMPT, "bug1", 1, tmp_path)
    assert (first["text"], first["finish"], first["tokens_in"]) == (
        "def test_a(): pass",
        "stop",
        10,
    )
    assert first["messages"] == PROMPT
    assert ask(server.model, PROMPT, "bug1", 1, tmp_path) == first
    assert server.seen == [
        (
            f"Bearer {KEY}",
            {"model": "fake", "messages": PROMPT, "max_tokens": 100, "temperature": 0},
        )
    ]


def test_everything_that_matters_is_part_of_the_name(server: Server, tmp_path: Path) -> None:
    model = server.model
    asked = [
        (model, PROMPT, "bug1", 1),
        (model, PROMPT, "bug2", 1),
        (model, PROMPT, "bug1", 2),
        (model, [{"role": "user", "content": "Other"}], "bug1", 1),
        (replace(model, settings={"temperature": 1}), PROMPT, "bug1", 1),
        (replace(model, name="other"), PROMPT, "bug1", 1),
    ]
    server.answers = [(200, {}, reply(str(i))) for i in range(len(asked))]
    texts = [ask(m, messages, bug, n, tmp_path)["text"] for m, messages, bug, n in asked]
    assert texts == [str(i) for i in range(len(asked))]


def test_the_key_is_never_stored_or_shown(server: Server, tmp_path: Path) -> None:
    server.answers = [
        (200, {}, reply()),
        (401, {}, {"error": {"message": f"bad key {KEY} of org_01ab"}}),
    ]
    ask(server.model, PROMPT, "bug1", 1, tmp_path)
    with pytest.raises(Stopped) as error:
        ask(server.model, PROMPT, "bug2", 1, tmp_path)
    assert "401" in str(error.value) and "bad key" in str(error.value)
    assert "org_01ab" not in str(error.value)
    assert KEY not in str(error.value) and KEY not in repr(server.model)
    assert all(KEY not in f.read_text() for f in tmp_path.rglob("*.json"))


def test_no_key_no_request(server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FAKE_KEY")
    with pytest.raises(Stopped, match="FAKE_KEY is not set"):
        ask(server.model, PROMPT, "bug1", 1, tmp_path)
    monkeypatch.setenv("FAKE_KEY", "")  # what GitHub passes for a secret that does not exist
    with pytest.raises(Stopped, match="FAKE_KEY is not set"):
        ask(server.model, PROMPT, "bug1", 1, tmp_path)
    assert server.seen == []


def test_a_model_without_a_key_gets_none(server: Server, tmp_path: Path) -> None:
    server.answers = [(200, {}, reply())]
    ask(replace(server.model, key_name=None), PROMPT, "bug1", 1, tmp_path)
    assert server.seen[0][0] is None


@pytest.mark.parametrize(
    "bad",
    [
        (500, {}, "oops"),
        (200, {}, "<html>"),
        (200, {}, {"choices": []}),
        (200, {}, {**reply(), "usage": None}),
        (429, {"retry-after": "7"}, {}),
        (429, {"retry-after": "soon"}, {}),
        (429, {}, {}),
    ],
)
def test_passing_trouble_is_tried_again(
    server: Server, tmp_path: Path, sleeps: list[float], bad: tuple[int, dict[str, str], object]
) -> None:
    server.answers = [bad, (200, {}, reply())]
    assert ask(server.model, PROMPT, "bug1", 1, tmp_path)["text"] == "def test_a(): pass"
    assert len(sleeps) == 1
    assert sleeps == [7 if bad[1].get("retry-after") == "7" else 5]


def test_lasting_trouble_stops_without_an_answer(server: Server, tmp_path: Path) -> None:
    server.answers = [(503, {}, "")] * 3
    with pytest.raises(Stopped, match="503"):
        ask(server.model, PROMPT, "bug1", 1, tmp_path)
    assert list(tmp_path.rglob("*.json")) == []


def test_no_server_and_no_reply_in_time(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(Stopped, match="no answer"):
        ask(replace(server.model, address="http://127.0.0.1:1/v1"), PROMPT, "b", 1, tmp_path)
    monkeypatch.setattr(llm, "PATIENCE", 0.2)
    with socket.create_server(("127.0.0.1", 0)) as silent:  # takes the request, says nothing
        address = f"http://127.0.0.1:{silent.getsockname()[1]}/v1"
        with pytest.raises(Stopped, match="timed out"):
            ask(replace(server.model, address=address), PROMPT, "b", 1, tmp_path)


def test_a_long_wait_means_the_day_is_over(server: Server, tmp_path: Path) -> None:
    server.answers = [(429, {"retry-after": "3600"}, {})]
    with pytest.raises(BudgetSpent):
        ask(server.model, PROMPT, "bug1", 1, tmp_path)
    assert len(server.seen) == 1


def test_an_answer_without_text_counts(server: Server, tmp_path: Path) -> None:
    # The model used up its limit on thinking. That was a try.
    server.answers = [(200, {}, reply(None))]
    assert ask(server.model, PROMPT, "bug1", 1, tmp_path)["text"] == ""


def test_the_key_does_not_follow_a_redirect(server: Server, tmp_path: Path) -> None:
    with Server() as other:
        threading.Thread(target=other.serve_forever, daemon=True).start()
        server.answers = [(302, {"Location": other.model.address}, "")]
        with pytest.raises(Stopped, match="302"):
            ask(server.model, PROMPT, "bug1", 1, tmp_path)
        assert other.seen == []
        other.shutdown()


@pytest.mark.parametrize("budget", [Budget(requests=2), Budget(tokens=140)])
def test_the_budget_of_a_day(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, budget: Budget
) -> None:
    model = replace(server.model, budget=budget)
    server.answers = [(200, {}, reply(tokens=20))] * 3
    ask(model, PROMPT, "bug1", 1, tmp_path)
    ask(model, PROMPT, "bug2", 1, tmp_path) if budget.requests else None
    with pytest.raises(BudgetSpent):
        ask(model, PROMPT, "bug3", 1, tmp_path)
    asked = len(server.seen)
    ask(model, PROMPT, "bug1", 1, tmp_path)  # what is stored costs nothing
    assert len(server.seen) == asked

    tomorrow = datetime.now(UTC) + timedelta(days=1, minutes=1)
    monkeypatch.setattr(llm, "now", lambda: tomorrow)
    ask(model, PROMPT, "bug3", 1, tmp_path)
    assert len(server.seen) == asked + 1


def test_the_budget_is_per_model(server: Server, tmp_path: Path) -> None:
    model = replace(server.model, budget=Budget(requests=1))
    server.answers = [(200, {}, reply())] * 2
    ask(model, PROMPT, "bug1", 1, tmp_path)
    ask(replace(model, name="other"), PROMPT, "bug1", 1, tmp_path)


def test_pause_between_requests(server: Server, tmp_path: Path, sleeps: list[float]) -> None:
    model = replace(server.model, budget=Budget(pause=60))
    server.answers = [(200, {}, reply())] * 2
    ask(model, PROMPT, "bug1", 1, tmp_path)
    assert sleeps == []
    ask(model, PROMPT, "bug2", 1, tmp_path)
    assert len(sleeps) == 1 and 50 < sleeps[0] <= 60


def test_the_two_models() -> None:
    assert MODELS["hosted"].address.startswith("https://")
    assert MODELS["hosted"].key_name and MODELS["hosted"].budget.requests
    assert MODELS["small"].address.startswith("http://127.0.0.1:")
    assert MODELS["small"].key_name is None
