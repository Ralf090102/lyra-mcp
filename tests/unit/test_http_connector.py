"""The HTTP connector against a real server on a loopback port."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import socket
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from lyra.errors import InputError, LyraError, ShapeError, StageFailed, StageTimeout
from lyra.manifest import Manifest, Stage
from lyra.models import Mapping, StageOutput
from lyra.runtime import http as http_connector
from lyra.runtime.http import HttpConnector

Reply = Callable[[BaseHTTPRequestHandler], None]


def answer(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> Reply:
    """A reply with a body: bytes and text as they are, anything else as JSON."""
    raw = body if isinstance(body, bytes) else body.encode() if isinstance(body, str) else json.dumps(body).encode()

    def reply(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(status)
        for name, value in (headers or {}).items():
            handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    return reply


class Service:
    """A server whose next reply the test chooses, and which remembers what it was sent."""

    def __init__(self) -> None:
        self.reply: Reply = answer([])
        self.requests: list[tuple[str, str, dict[str, str], Any]] = []
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                # A followed redirect arrives as a GET without a body, and has to be recorded too.
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length)) if length else None
                headers = {name.lower(): value for name, value in self.headers.items()}
                service.requests.append((self.command, self.path, headers, body))
                service.reply(self)

            do_GET = do_POST

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/query"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def start() -> Iterator[Callable[[], Service]]:
    services: list[Service] = []

    def make() -> Service:
        services.append(Service())
        return services[-1]

    yield make
    for service in services:
        service.close()


@pytest.fixture
def service(start: Callable[[], Service]) -> Service:
    return start()


def stage(url: str, kind: str = "retrieve", **settings: Any) -> Stage:
    settings.setdefault("input", {"query": "query_text"})
    return Stage.model_validate({"name": "search", "kind": kind, "url": url, **settings})


def connect() -> HttpConnector:
    return HttpConnector(Manifest(name="svc", path=Path("svc.toml"), stages={}))


def run(
    target: Stage, connector: HttpConnector | None = None, args: dict[str, Any] | None = None, detect: bool = True
) -> StageOutput:
    connector = connector or connect()
    return connector.call(target, {"query": "cats"}, args or {}, target.output, detect)


# --- the exchange ---------------------------------------------------------------------------------------------


def test_posts_the_mapped_inputs_and_args_as_json(service: Service) -> None:
    run(stage(service.url), args={"k": 5})
    method, path, headers, body = service.requests[0]
    assert (method, path, body) == ("POST", "/api/query", {"query_text": "cats", "k": 5})
    assert headers["content-type"] == "application/json"


# Shaped like Orion's /api/query reply; the real service is checked by ticket 10.
ORION_REPLY = {
    "query": "cats",
    "results": [
        {"content": "Cats purr.", "score": 0.799, "metadata": {"source": "a.md"}},
        {"content": "Dogs bark.", "score": 0.41, "metadata": {"source": "b.md"}},
    ],
    "total_results": 2,
}


def test_a_reply_without_ids_becomes_documents_with_stable_derived_ids(service: Service) -> None:
    service.reply = answer(ORION_REPLY)
    first, second = run(stage(service.url)), run(stage(service.url))
    assert first.documents is not None
    assert [(d.content, d.score, d.metadata) for d in first.documents] == [
        ("Cats purr.", 0.799, {"source": "a.md"}),
        ("Dogs bark.", 0.41, {"source": "b.md"}),
    ]
    assert first.documents[0].id == hashlib.sha256(b"Cats purr.").hexdigest()[:16]
    assert first.documents == second.documents
    assert (first.mapping.documents, first.mapping.content, first.mapping.id) == ("results", "content", None)


def test_without_detect_the_given_mapping_is_used_as_it_is(service: Service) -> None:
    service.reply = answer({"hits": [{"body": "x", "score": 1}]})
    target = stage(service.url, output=Mapping(documents="hits", content="body"))
    output = run(target, detect=False)
    assert output.documents is not None and output.documents[0].score is None


def test_what_a_services_model_was_given_arrives_as_it_was(service: Service) -> None:
    texts = ["[Von: Käse.pdf]\r\nCats purr.\n\n", "日本語 \u2028 end"]
    target = stage(service.url, "generate", output=Mapping(given="sent.context"))
    service.reply = answer({"answer": "yes", "sent": {"context": texts}})
    output = run(target)
    assert (output.answer, output.given, output.mapping.given) == ("yes", texts, "sent.context")
    assert run(stage(service.url, "generate")).given is None
    service.reply = answer({"answer": "yes", "sent": {"context": {"text": "Cats purr."}}})
    with pytest.raises(ShapeError, match=r"output\.given at 'sent\.context' is of type dict") as caught:
        run(target)
    assert (caught.value.field, caught.value.path) == ("given", "sent.context")


# --- the connector's life -------------------------------------------------------------------------------------


def test_a_service_takes_any_argument_and_is_always_running(service: Service) -> None:
    connector = connect()
    description = connector.describe(stage(service.url))
    assert (description.params, description.accepts_extra) == ([], True)
    before = connector.worker_id()
    assert connector.stop() is False and connector.stop() is False
    assert connector.state() == "running" and connector.worker_id() == before is not None
    assert not service.requests


def test_a_stage_is_cold_until_a_call_of_it_succeeds(service: Service) -> None:
    connector = connect()
    search, other = stage(service.url), stage(service.url).model_copy(update={"name": "other"})
    connector.describe(search)
    service.reply = answer("busy", status=503)
    with pytest.raises(StageFailed):
        connector.call(search, {"query": "cats"}, {}, search.output, True)
    service.reply = answer([])
    assert [run(search, connector).cold, run(search, connector).cold, run(other, connector).cold] == [True, False, True]


def test_a_stage_with_a_new_address_is_cold_again(service: Service, start: Callable[[], Service]) -> None:
    """The connector outlives an edit of the manifest, and the other service still has its models to load."""
    connector, other = connect(), start()
    assert [run(stage(url), connector).cold for url in (service.url, other.url, service.url)] == [True, True, False]


# --- failures -------------------------------------------------------------------------------------------------


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.mark.parametrize("url", [f"http://127.0.0.1:{closed_port()}/api", "http://no-such-host.invalid/api"])
def test_a_service_that_cant_be_reached_is_named(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(StageFailed) as failure:
        run(stage(url))
    assert failure.value.phase == "call"
    assert f"isn't reachable at {url}" in str(failure.value)


def test_a_reply_that_is_cut_off_is_a_failed_call(service: Service) -> None:
    def cut(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(b"[1, 2")

    service.reply = cut
    with pytest.raises(StageFailed, match="no complete reply"):
        run(stage(service.url))
    service.reply = lambda handler: None
    with pytest.raises(StageFailed, match="no complete reply"):
        run(stage(service.url))


FASTAPI_422 = {"detail": [{"type": "missing", "loc": ["body", "query"], "msg": "Field required"}]}


@pytest.mark.parametrize(("status", "body"), [(422, FASTAPI_422), (500, "Internal Server Error"), (401, "no")])
def test_an_error_status_carries_the_status_and_the_body(service: Service, status: int, body: Any) -> None:
    service.reply = answer(body, status=status)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url))
    assert failure.value.phase == "call"
    assert str(status) in str(failure.value)
    assert (body if isinstance(body, str) else "Field required") in str(failure.value)


def test_an_error_body_is_cut_at_2000_characters(service: Service) -> None:
    service.reply = answer("a" * 2000 + "TAIL", status=500)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url))
    assert failure.value.detail == "a" * 2000


@pytest.mark.parametrize(
    "body",
    ["<!doctype html><title>Sign in</title>", "", b"\xff\x00garbage", "[" * 100_000],
    ids=["html", "empty", "bytes", "deep"],
)
def test_a_body_that_isnt_json_is_a_shape_error(service: Service, body: str | bytes) -> None:
    service.reply = answer(body)
    with pytest.raises(ShapeError, match="isn't JSON"):
        run(stage(service.url))


def test_json_of_the_wrong_shape_is_a_shape_error_with_what_was_there(service: Service) -> None:
    service.reply = answer({"message": "index not built"})
    with pytest.raises(ShapeError) as failure:
        run(stage(service.url))
    assert failure.value.field == "documents" and failure.value.found == ["message"]
    assert "index not built" in str(failure.value)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_refused_and_its_target_gets_nothing(start: Callable[[], Service], status: int) -> None:
    first, second = start(), start()
    first.reply = answer("", status=status, headers={"Location": second.url})
    with pytest.raises(StageFailed) as failure:
        run(stage(first.url, headers={"Authorization": "Bearer abc"}))
    assert str(status) in str(failure.value)
    assert f"127.0.0.1:{second.server.server_port}" in str(failure.value)
    assert second.requests == []


def test_a_caller_cant_pass_an_input_the_stage_doesnt_map(service: Service) -> None:
    target = stage(service.url)
    with pytest.raises(InputError, match="documents"):
        connect().call(target, {"query": "q", "documents": []}, {}, target.output, True)
    with pytest.raises(InputError, match="JSON"):
        run(target, args={"k": float("nan")})
    assert service.requests == []


# --- the time limit -------------------------------------------------------------------------------------------


def trickle(hung_up: threading.Event, head: bytes, piece: bytes) -> Reply:
    """Send `head`, then one `piece` every 50 ms until the client goes away, for 5 s at most."""

    def reply(handler: BaseHTTPRequestHandler) -> None:
        try:
            handler.wfile.write(head)
            for _ in range(100):
                time.sleep(0.05)
                handler.wfile.write(piece)
        except OSError:
            hung_up.set()

    return reply


SLOW = {
    "body": (b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n", b"["),
    "chunks": (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", b"1\r\n \r\n"),
    "status line": (b"", b"H"),
    "headers": (b"HTTP/1.1 200 OK\r\n", b"a: b\r\n"),
}


@pytest.mark.parametrize("part", SLOW)
def test_a_reply_that_trickles_in_ends_at_the_limit_and_is_hung_up_on(service: Service, part: str) -> None:
    hung_up = threading.Event()
    service.reply = trickle(hung_up, *SLOW[part])
    started = time.perf_counter()
    with pytest.raises(StageTimeout) as failure:
        run(stage(service.url, cold_timeout_s=0.5))
    assert 0.49 < time.perf_counter() - started < 1.5  # a wait may end a clock tick early
    assert failure.value.ran_s > 0.49 and failure.value.waited_s == 0
    assert hung_up.wait(2)


def late(seconds: float) -> Reply:
    def reply(handler: BaseHTTPRequestHandler) -> None:
        time.sleep(seconds)
        with contextlib.suppress(OSError):
            answer([])(handler)

    return reply


def test_the_limit_is_the_cold_one_until_a_call_succeeds(service: Service) -> None:
    connector = connect()
    service.reply = late(0.3)
    with pytest.raises(StageTimeout):
        run(stage(service.url, cold_timeout_s=0.1, timeout_s=5), connector)
    patient = stage(service.url, cold_timeout_s=5, timeout_s=0.1)
    assert run(patient, connector).cold
    with pytest.raises(StageTimeout):
        run(patient, connector)


def test_a_service_that_never_starts_tls_ends_at_the_limit() -> None:
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        started = time.perf_counter()
        with pytest.raises(StageTimeout):
            run(stage(f"https://127.0.0.1:{silent.getsockname()[1]}/", cold_timeout_s=0.3))
        assert time.perf_counter() - started < 1.5


def test_a_huge_limit_is_accepted(service: Service) -> None:
    assert run(stage(service.url, cold_timeout_s=float("inf"))).documents == []


# --- headers and their secrets --------------------------------------------------------------------------------

SECRET = "s3cret-value"
AUTH = {"Authorization": "Bearer ${ORION_TOKEN}"}


def said(error: BaseException | None) -> str:
    """Every text an exception and its whole chain carry, suppressed context included."""
    if error is None:
        return ""
    own = f"{error}\n{error!r}\n{error.args!r}\n{vars(error)!r}\n"
    return own + said(error.__cause__) + said(error.__context__)


def raw(data: bytes) -> Reply:
    return lambda handler: handler.wfile.write(data) and None


ECHOES: dict[str, Reply] = {
    "401 body": answer({"detail": f"bad token Bearer {SECRET}"}, status=401),
    "token alone": answer(f"bad token {SECRET.upper()}", status=401),
    "cut at 2000": answer("a" * 1995 + SECRET, status=500),
    "not json": answer(f"<p>{SECRET}</p>"),
    "not json, cut at 500": answer("a" * 495 + SECRET),
    "wrong shape": answer({"message": f"Bearer {SECRET}", SECRET: 1}),
    "wrong shape, cut at 500": answer("a" * 495 + SECRET),
    "wrong shape, as json string": answer(json.dumps("a" * 480 + SECRET)),
    "redirect host": answer("", status=302, headers={"Location": f"http://{SECRET}.example/x"}),
    "reason phrase": raw(f"HTTP/1.1 500 {SECRET}\r\nContent-Length: 0\r\n\r\n".encode()),
    "bad status line": raw(f"{SECRET}\r\n\r\n".encode()),
    "bad chunk": raw(f"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n{SECRET}\r\n".encode()),
}


def test_the_environment_fills_a_header_at_call_time(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    target = stage(service.url, headers={**AUTH, "X-Plain": "as is", "Content-Type": "application/vnd+json"})
    monkeypatch.setenv("ORION_TOKEN", SECRET)
    run(target)
    sent = service.requests[0][2]
    assert sent["authorization"] == f"Bearer {SECRET}"
    assert (sent["x-plain"], sent["content-type"]) == ("as is", "application/vnd+json")


@pytest.mark.parametrize("echo", ECHOES)
def test_an_echoed_header_value_is_in_no_error_or_log(
    service: Service,
    echo: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    recwarn: pytest.WarningsRecorder,
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("ORION_TOKEN", SECRET)
    service.reply = ECHOES[echo]
    with pytest.raises(LyraError) as failure:
        run(stage(service.url, headers=AUTH))
    assert service.requests[0][2]["authorization"] == f"Bearer {SECRET}"
    heard = said(failure.value) + caplog.text + "".join(capfd.readouterr()) + str([w.message for w in recwarn])
    assert "s3cr" not in heard.lower()


def test_a_value_written_into_the_manifest_is_hidden_too(service: Service) -> None:
    service.reply = answer("no such key: k-12345, sent X-Key pa55 word", status=403)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"Authorization": "Token k-12345", "X-Key": "pa55 word"}))
    assert "k-12345" not in said(failure.value) and "pa55" not in said(failure.value)
    assert "no such key: ***" in failure.value.detail


def test_two_values_that_run_into_each_other_are_both_hidden(service: Service) -> None:
    service.reply = answer("got abcdefghijkl-mnop.", status=403)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-A": "abcdefghij", "X-B": "efghijkl-mnop"}))
    assert "got ***." in failure.value.detail


AWKWARD = 'p@ss "w0rd"\\x/+ y'


@pytest.mark.parametrize(
    "form",
    [
        AWKWARD,
        json.dumps(AWKWARD)[1:-1],
        json.dumps(AWKWARD)[1:-1].replace("/", "\\/"),
        urllib.parse.quote(AWKWARD, safe=""),
        urllib.parse.quote(AWKWARD).lower(),
        urllib.parse.quote_plus(AWKWARD),
        repr(AWKWARD.encode())[2:-1],
    ],
    ids=["plain", "json", "json-slash", "percent", "percent-lower", "form", "repr"],
)
def test_an_echo_in_another_spelling_is_hidden(service: Service, form: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORION_TOKEN", AWKWARD)
    service.reply = answer(f"got [{form}]", status=401)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-Token": "${ORION_TOKEN}"}))
    assert failure.value.detail == "got [***]"


def test_a_warning_doesnt_repeat_a_header_value(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORION_TOKEN", SECRET)
    service.reply = answer({"answer": "yes", "sources": [{"text": "a"}, {"oops": "x" * 450 + SECRET}]})
    output = run(stage(service.url, kind="generate", headers=AUTH))
    assert output.answer == "yes" and output.documents is None
    assert "could not be read" in output.warnings[0]
    assert "s3cr" not in str(output.warnings)


def test_an_unset_variable_is_named_and_nothing_is_sent(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORION_TOKEN", SECRET)
    monkeypatch.delenv("ORION_USER", raising=False)
    with pytest.raises(InputError) as failure:
        run(stage(service.url, headers={**AUTH, "X-User": "${ORION_USER}"}))
    assert "ORION_USER" in str(failure.value) and "'search'" in str(failure.value)
    assert SECRET not in said(failure.value) and not service.requests


@pytest.mark.parametrize("value", [f"{SECRET}\n", f"{SECRET}\r\nX-Evil: 1", f"{SECRET}-\u20ac"])
def test_a_value_that_cant_be_sent_isnt_quoted(service: Service, value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORION_TOKEN", value)
    with pytest.raises(InputError, match="Authorization") as failure:
        run(stage(service.url, headers=AUTH))
    assert "s3cr" not in said(failure.value) and not service.requests


# --- proxies and edges ----------------------------------------------------------------------------------------


def use_proxy(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, url)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_a_loopback_service_is_called_without_the_proxy(
    service: Service, host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_proxy(f"http://127.0.0.1:{closed_port()}", monkeypatch)
    assert run(stage(service.url.replace("127.0.0.1", host))).documents == []
    assert service.requests[0][1] == "/api/query"


def test_another_host_is_called_through_the_proxy(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    use_proxy(f"http://127.0.0.1:{service.server.server_port}", monkeypatch)
    run(stage("http://rag.invalid/api/query"))
    assert service.requests[0][1] == "http://rag.invalid/api/query"


def test_an_ipv6_loopback_service(monkeypatch: pytest.MonkeyPatch) -> None:
    class V6(ThreadingHTTPServer):
        address_family = socket.AF_INET6

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            answer(["a"])(self)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    try:
        server = V6(("::1", 0), Handler)
    except OSError:
        pytest.skip("no IPv6 loopback here")
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        use_proxy(f"http://127.0.0.1:{closed_port()}", monkeypatch)
        output = run(stage(f"http://[::1]:{server.server_port}/api"))
    finally:
        server.shutdown()
        server.server_close()
    assert output.documents is not None and output.documents[0].content == "a"


def test_a_trailing_slash_is_sent_as_written(service: Service) -> None:
    run(stage(service.url + "/"))
    assert service.requests[0][1] == "/api/query/"


def test_an_empty_list_is_no_documents_and_says_the_shape_is_unproven(service: Service) -> None:
    output = run(stage(service.url))
    assert output.documents == [] and "unproven" in output.warnings[0]
    assert output.seconds > 0 and output.waited == 0


def test_a_5_mb_reply_arrives_whole(service: Service) -> None:
    service.reply = answer([{"text": "x" * 5_000_000}])
    output = run(stage(service.url))
    assert output.documents is not None and len(output.documents[0].content) == 5_000_000


def test_calls_from_several_threads_each_get_their_own_reply(service: Service) -> None:
    class PerRequest(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            time.sleep(0.02)
            answer([body["query_text"]])(self)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    service.server.RequestHandlerClass = PerRequest
    connector, target = connect(), stage(service.url)

    def ask(number: int) -> str:
        output = connector.call(target, {"query": f"q{number}"}, {}, target.output, True)
        assert output.documents is not None
        return output.documents[0].content

    with ThreadPoolExecutor(5) as pool:
        assert list(pool.map(ask, range(10))) == [f"q{number}" for number in range(10)]


# --- found by review ------------------------------------------------------------------------------------------


def test_a_services_timeout_doesnt_talk_about_a_worker(service: Service) -> None:
    service.reply = late(0.3)
    with pytest.raises(StageTimeout) as failure:
        run(stage(service.url, cold_timeout_s=0.1))
    assert "service may still be working" in str(failure.value) and "worker" not in str(failure.value)


def refused(service: Service, status: int, location: str, value: str = SECRET) -> StageFailed:
    service.reply = answer("", status=status, headers={"Location": location})
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"Authorization": f"Bearer {value}"}))
    return failure.value


@pytest.mark.parametrize("location", [f"http://[{SECRET}]/x", "http://[abc/x"], ids=["echo", "unclosed"])
def test_a_redirect_to_an_unreadable_address_is_still_a_redirect(service: Service, location: str) -> None:
    failure = refused(service, 302, location)
    assert failure.type == "Redirect" and "302" in str(failure) and "can't be read" in str(failure)
    assert "s3cr" not in said(failure)


@pytest.mark.parametrize("value", ["front-half/back-half", "front-half@back-half"])
def test_a_value_echoed_as_the_redirect_host_leaves_no_part_behind(service: Service, value: str) -> None:
    failure = refused(service, 302, f"http://{value}/x", value)
    assert "half" not in said(failure) and "a redirect to ***" in str(failure)


def test_a_relative_redirect_names_this_host(service: Service) -> None:
    failure = refused(service, 307, "/elsewhere")
    assert f"a redirect to 127.0.0.1:{service.server.server_port}" in str(failure)


@pytest.mark.parametrize("status", [300, 304, 305])
def test_another_status_is_reported_as_itself(service: Service, status: int) -> None:
    service.reply = answer("", status=status, headers={"Location": "http://elsewhere.example/"})
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url))
    assert failure.value.type == "HTTPError" and str(status) in str(failure.value)
    assert "redirect" not in str(failure.value).lower()


def cut_short(head: str, sent: str) -> Reply:
    return raw(f"HTTP/1.1 500 Internal Server Error\r\n{head}\r\n\r\n{sent}".encode())


@pytest.mark.parametrize(
    ("head", "sent"),
    [("Content-Length: 100", "disk full"), ("Transfer-Encoding: chunked", "9\r\ndisk full\r\nzz\r\n")],
    ids=["length", "chunked"],
)
def test_an_error_status_with_a_cut_off_body_is_still_reported(service: Service, head: str, sent: str) -> None:
    service.reply = cut_short(head, sent)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url))
    assert failure.value.type == "HTTPError" and "500" in str(failure.value)
    assert failure.value.detail == "disk full"


def test_a_value_the_cut_off_body_ends_in_the_middle_of_is_hidden(service: Service) -> None:
    service.reply = cut_short("Content-Length: 100", f"bad token {SECRET[:8]}")
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-Token": SECRET}))
    assert failure.value.detail == "bad token ***"


TWO_DOCS = {"results": [{"content": "a", "score": 1}, {"content": "b"}]}
SCORE_WARNING = ["score at 'score' is missing in 1 of 2 documents"]


@pytest.mark.parametrize("value", ["en", "content", "results"])
def test_a_header_value_that_is_also_a_word_of_the_reply_leaves_warnings_true(service: Service, value: str) -> None:
    service.reply = answer(TWO_DOCS)
    output = run(stage(service.url, headers={"Accept-Language": value}))
    assert output.documents is not None and len(output.documents) == 2
    assert len(output.warnings) == 1 and "is missing in 1 of 2 documents" in output.warnings[0]
    if value == "en":
        assert output.warnings == SCORE_WARNING


def test_a_value_shorter_than_6_characters_isnt_hidden(service: Service) -> None:
    service.reply = answer("language en-GB of 12345 unknown", status=400)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"Accept-Language": "en", "X-Page": "12345"}))
    assert failure.value.detail == "language en-GB of 12345 unknown"


def test_warnings_that_cant_be_rebuilt_are_the_real_ones(service: Service) -> None:
    deep: Any = TWO_DOCS["results"]
    for _ in range(20):  # deeper than the scrubbed copy goes
        deep = {"a": deep}
    service.reply = answer(deep)
    path = ".".join(["a"] * 20)
    target = stage(
        service.url, headers={"X-Token": SECRET}, output=Mapping(documents=path, content="content", score="score")
    )
    assert run(target, detect=False).warnings == SCORE_WARNING


def test_a_warning_whose_sources_a_rebuild_could_read_quotes_nothing(service: Service) -> None:
    number = 123456789
    service.reply = answer({"answer": "yes", "sources": [{"text": "a"}, {"text": number}]})
    output = run(stage(service.url, kind="generate", headers={"X-Key": str(number)}))
    assert output.documents is None and output.warnings == ["the answer's sources could not be read"]


def test_a_value_used_as_a_key_is_not_half_quoted(service: Service) -> None:
    service.reply = answer({"answer": "yes", "sources": [{"text": "a"}, {"x" * 470: 1, SECRET: 2}]})
    output = run(stage(service.url, kind="generate", headers={"X-Token": SECRET}))
    assert "could not be read" in output.warnings[0] and "s3cr" not in output.warnings[0]


@pytest.mark.parametrize(
    ("value", "form"),
    [
        ("key<<v>>&", r"key\u003c\u003cv\u003e\u003e\u0026"),
        ('a&b "<c>"', r"a\u0026b \"\u003cc\u003e\""),
        ("a&b <c>d", "a&amp;b &lt;c&gt;d"),
        ("\"qq\" 'ss'", "&quot;qq&quot; &#x27;ss&#x27;"),
        ("\"qq\" 'ss'", "&#34;qq&#34; &#39;ss&#39;"),
    ],
    ids=["go", "go-quoted", "html", "html-quotes", "go-html-quotes"],
)
def test_go_and_html_escaping_are_hidden(service: Service, value: str, form: str) -> None:
    service.reply = answer(f"got [{form}]", status=401)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-Token": value}))
    assert failure.value.detail == "got [***]"


@pytest.mark.parametrize(
    ("header", "value", "echo"),
    [
        ("X-Auth", "ApiKey tok-abc999", "tok-abc999"),
        ("Cookie", "theme=dark; session=abcd1234efgh; x=1", "abcd1234efgh"),
        ("X-Keys", "first-key-0001,second-key-0002", "second-key-0002"),
        ("Authorization", "Bearer ab12cd7", "ab12cd7"),
    ],
    ids=["apikey", "cookie", "list", "short-token"],
)
def test_a_part_of_a_value_is_hidden_on_its_own(service: Service, header: str, value: str, echo: str) -> None:
    service.reply = answer(f"rejected {echo}.", status=401)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={header: value}))
    assert failure.value.detail == "rejected ***."


# --- a value sent in one encoding and read in another ---------------------------------------------------------

ACCENTED = "s3cr\xe9t-v\xe4lue-\xfc"


def reread(data: bytes) -> list[str]:
    return [data.decode("utf-8", "replace"), data.decode("latin-1")]


def written() -> dict[str, bytes]:
    """The bytes a service may send back for a header it got as Latin-1."""
    sent = ACCENTED.encode("latin-1")
    held = {"as-latin1": sent.decode("latin-1"), "as-utf8": sent.decode("utf-8", "replace")}
    return {
        f"{how}, {code}": text.encode(code, "replace") for how, text in held.items() for code in ("latin-1", "utf-8")
    }


def leaked(text: str) -> bool:
    """Whether any readable piece of the accented value is in a text."""
    return any(piece in text.lower() for piece in ("s3cr", "lue-"))


@pytest.mark.parametrize("sent_back", written())
@pytest.mark.parametrize("where", ["body", "not json", "json", "reason", "redirect", "status line"])
def test_an_accented_value_is_hidden_however_it_comes_back(
    service: Service, sent_back: str, where: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    echo = written()[sent_back]
    replies = {
        "body": raw(b"HTTP/1.1 401 No\r\n\r\n[" + echo + b"]"),
        "not json": raw(b"HTTP/1.1 200 OK\r\n\r\n<p>" + echo),
        "json": raw(b'HTTP/1.1 200 OK\r\n\r\n{"message": "' + echo + b'"}'),
        "reason": raw(b"HTTP/1.1 500 [" + echo + b"]\r\nContent-Length: 0\r\n\r\n"),
        "redirect": raw(b"HTTP/1.1 302 Found\r\nLocation: http://" + echo + b"/x\r\nContent-Length: 0\r\n\r\n"),
        "status line": raw(echo + b"\r\n\r\n"),
    }
    service.reply = replies[where]
    monkeypatch.setenv("ORION_TOKEN", ACCENTED)
    with pytest.raises(LyraError) as failure:
        run(stage(service.url, headers={"X-Token": "${ORION_TOKEN}"}))
    assert service.requests[0][2]["x-token"] == ACCENTED
    assert not leaked(said(failure.value)), str(failure.value)


@pytest.mark.parametrize("code", ["latin-1", "utf-8"])
def test_a_percent_encoded_accented_value_is_hidden(service: Service, code: str) -> None:
    service.reply = answer(f"got [{urllib.parse.quote_from_bytes(ACCENTED.encode(code), safe='')}]", status=401)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-Token": ACCENTED}))
    assert failure.value.detail == "got [***]"


# --- a value that the end of a reply breaks off ---------------------------------------------------------------

TWO_PARTS = "headpart-one;tail56-and-more"
OVERLAPPING = "abc12345;zz;abc12345"


@pytest.mark.parametrize(
    ("value", "sent", "shown"),
    [
        (TWO_PARTS, "x headpart-one;tail56", "x ***"),
        (OVERLAPPING, f"x {OVERLAPPING}", "x ***"),
        (ACCENTED, "x s3cr\xe9t-v\xc3", "x ***"),
    ],
    ids=["after-a-whole-part", "starts-like-it-ends", "inside-a-character"],
)
def test_a_value_the_reply_breaks_off_in_leaves_no_tail(service: Service, value: str, sent: str, shown: str) -> None:
    body = sent.encode() if value != ACCENTED else b"x " + ACCENTED.encode()[:10]
    service.reply = raw(b"HTTP/1.1 500 No\r\nContent-Length: 500\r\n\r\n" + body)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-Token": value}))
    assert failure.value.detail == shown


# --- the work of scrubbing ------------------------------------------------------------------------------------

HUGE = "lorem ipsum s3cret " * 270_000  # 5 MB


@pytest.mark.parametrize(
    ("body", "status", "error"),
    [(HUGE, 500, StageFailed), (HUGE, 200, ShapeError), ({"message": HUGE}, 200, ShapeError)],
    ids=["error-status", "not-json", "wrong-shape"],
)
def test_a_5_mb_reply_in_an_error_is_not_all_scrubbed(
    service: Service, body: Any, status: int, error: type[LyraError], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counts the text the scrubber is handed, which a timer on a shared CI machine can't bound tightly."""
    handled: list[int] = []
    scrub = http_connector._Scrubber.text

    def counting(self: Any, text: str, *rest: Any) -> str:
        handled.append(len(text))
        return scrub(self, text, *rest)

    monkeypatch.setattr(http_connector._Scrubber, "text", counting)
    service.reply = answer(body, status=status)
    headers = {"X-Token": ACCENTED, "Cookie": "a=first-value-01; b=second-value-02; c=third-value-03"}
    with pytest.raises(error):
        run(stage(service.url, headers=headers))
    assert 0 < sum(handled) < 100_000


def test_a_value_beyond_the_shown_length_cant_move_into_it_unscrubbed(service: Service) -> None:
    service.reply = answer(f"{SECRET} " * 1000, status=500)
    with pytest.raises(StageFailed) as failure:
        run(stage(service.url, headers={"X-Token": SECRET}))
    assert set(failure.value.detail.split()) == {"***"}


# --- what is Lyra's own wording -------------------------------------------------------------------------------


def test_the_names_a_shape_goes_by_stay_in_the_message(service: Service) -> None:
    service.reply = answer({"results": "index not built"})
    with pytest.raises(ShapeError) as failure:
        run(stage(service.url, headers={"X-Field": "results"}))
    assert failure.value.found == ["results"]
    assert "'results': 'index not built'" in str(failure.value)


@pytest.mark.parametrize("value", ["missing", "documents"])
def test_a_header_value_that_is_a_word_of_lyras_leaves_its_warnings_alone(service: Service, value: str) -> None:
    service.reply = answer(TWO_DOCS)
    assert run(stage(service.url, headers={"X-Mode": value})).warnings == SCORE_WARNING


def test_a_header_value_that_is_a_word_of_lyras_leaves_its_errors_alone(service: Service) -> None:
    service.reply = answer({"message": "the result is empty"})
    with pytest.raises(ShapeError) as failure:
        run(stage(service.url, headers={"X-Mode": "result"}))
    assert str(failure.value).startswith("no documents found in the result, a dict: ")
    assert "the *** is empty" in str(failure.value)
