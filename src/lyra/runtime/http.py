"""Run a stage against a RAG that answers over HTTP."""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from typing import Any
from urllib.parse import quote, quote_plus, urljoin, urlsplit

from lyra.errors import InputError, ShapeError, StageFailed, StageTimeout
from lyra.manifest import Manifest, Stage
from lyra.models import Mapping, StageDescription, StageOutput
from lyra.runtime.connector import State
from lyra.worker import shape

SHOWN = 2000  # characters of an error reply that are passed on
LONGEST_S = 1e6  # a longer limit overflows the waits, and means the same
VARIABLE = re.compile(r"\$\{([^}]*)\}")


# --- headers, and keeping their values out of messages --------------------------------------------------------


def _spellings(value: str) -> set[str]:
    """How a service may write a value when it sends it back."""
    escaped = {json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
    escaped |= {text.replace("/", "\\/") for text in escaped}
    encoded = {quote(value, safe=""), quote(value), quote_plus(value)}
    return {value, repr(value)[1:-1], repr(value.encode())[2:-1], *escaped, *encoded}


class _Scrubber:
    """Replaces header values in whatever came from the service. Scrub first, cut to length afterwards."""

    def __init__(self, secrets: set[str]) -> None:
        spelled = {text for secret in secrets for value in (secret, secret.strip()) for text in _spellings(value)}
        ordered = sorted(spelled - {""}, key=len, reverse=True)
        self.pattern = re.compile("|".join(map(re.escape, ordered)), re.IGNORECASE) if ordered else None

    def text(self, text: str) -> str:
        return self.pattern.sub("***", text) if self.pattern else text

    def value(self, value: Any, depth: int = 0) -> Any:
        """A parsed reply with every key, string and number scrubbed."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value if self.text(str(value)) == str(value) else "***"
        if depth > 2 * shape.MAX_DEPTH:  # deeper than any message shows
            return "..."
        if isinstance(value, dict):
            return {self.text(key): self.value(item, depth + 1) for key, item in value.items()}
        if isinstance(value, list):
            return [self.value(item, depth + 1) for item in value]
        return value


def _headers(stage: Stage) -> tuple[dict[str, str], _Scrubber]:
    headers = {"Content-Type": "application/json"}
    secrets: set[str] = set()
    for name, written in stage.headers.items():
        missing = [variable for variable in VARIABLE.findall(written) if variable not in os.environ]
        if missing:
            raise InputError(
                f"stage {stage.name!r}: header {name!r} needs the environment variable {missing[0]}, which isn't set"
            )
        value = VARIABLE.sub(lambda match: os.environ[match[1]], written)
        # http.client would quote a value it refuses in its own error.
        if any(character in "\r\n\0" or ord(character) > 255 for character in value):
            raise InputError(
                f"stage {stage.name!r}: header {name!r} can't be sent: "
                "its value holds a line break or a character outside Latin-1"
            )
        secrets.add(value)
        secrets.update(os.environ[variable] for variable in VARIABLE.findall(written))
        if name.lower() in ("authorization", "proxy-authorization"):
            secrets.add(value.partition(" ")[2])  # the token, without "Bearer"
        headers[name.capitalize()] = value
    return headers, _Scrubber(secrets)


# --- the exchange ---------------------------------------------------------------------------------------------


@dataclass
class _Reply:
    status: int
    reason: str
    headers: Message
    body: bytes


def _is_loopback(host: str) -> bool:
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:  # another name
        return False


class _Exchange:
    """One request and its reply, on a thread of its own so that one deadline covers all of it.

    A socket timeout bounds each read, not their sum, so a reply that trickles in would never end. The caller
    waits for the whole exchange instead (name lookup and TLS included) and shuts the socket down when it gives up.
    """

    def __init__(self, request: urllib.request.Request, limit: float) -> None:
        self.request = request
        # A backstop only: the caller's deadline always comes first, so this never decides which error it is.
        self.socket_timeout = limit + 1
        self.done = threading.Event()
        self.abandoned = False
        self.socket: socket.socket | None = None
        self.reply: _Reply | None = None
        self.failure: tuple[str, str, bool] | None = None  # type, text, whether it had connected

    def connection(self, base: type[http.client.HTTPConnection]) -> Callable[..., http.client.HTTPConnection]:
        """`base`, telling this exchange which socket to shut down."""
        exchange = self

        class Watched(base):  # type: ignore[valid-type, misc]
            def connect(self) -> None:
                super().connect()
                exchange.socket = self.sock
                if exchange.abandoned:
                    raise OSError("abandoned")  # nothing is sent after the caller has given up

        return Watched

    def run(self) -> None:
        exchange = self

        class Plain(urllib.request.HTTPHandler):
            def http_open(self, request: urllib.request.Request) -> http.client.HTTPResponse:
                return self.do_open(exchange.connection(http.client.HTTPConnection), request)

        class Secure(urllib.request.HTTPSHandler):
            def https_open(self, request: urllib.request.Request) -> http.client.HTTPResponse:
                return self.do_open(exchange.connection(http.client.HTTPSConnection), request)

        try:
            # Only these handlers: without the error and redirect processors every status is an ordinary reply,
            # so a header can't follow a redirect to another host.
            opener = urllib.request.OpenerDirector()
            # A proxy can't reach this machine's loopback, so the environment's settings don't apply to it.
            local = _is_loopback(urlsplit(self.request.full_url).hostname or "")
            for handler in (urllib.request.ProxyHandler({} if local else None), Plain(), Secure()):
                opener.add_handler(handler)
            with opener.open(self.request, timeout=self.socket_timeout) as response:
                self.reply = _Reply(response.status, response.reason, response.headers, response.read())
        except Exception as error:  # noqa: BLE001 - handed to the caller, who turns it into a Lyra error
            cause = error.reason if isinstance(error, urllib.error.URLError) else error
            self.failure = (type(cause).__name__, str(cause), self.socket is not None)
        finally:
            self.done.set()

    def abandon(self) -> None:
        self.abandoned = True
        if self.socket is not None:
            with contextlib.suppress(OSError):
                self.socket.shutdown(socket.SHUT_RDWR)


def _send(request: urllib.request.Request, url: str, limit: float, scrub: _Scrubber) -> _Reply:
    limit = min(limit, LONGEST_S)
    started = time.perf_counter()
    exchange = _Exchange(request, limit)
    threading.Thread(target=exchange.run, name="lyra-http", daemon=True).start()
    try:
        finished = exchange.done.wait(limit)
    finally:
        if not exchange.done.is_set():
            exchange.abandon()
    if not finished:
        raise StageTimeout(0.0, time.perf_counter() - started)
    if exchange.reply is not None:
        return exchange.reply
    assert exchange.failure is not None
    kind, reason, connected = exchange.failure
    reason = scrub.text(reason)
    if connected:
        raise StageFailed("call", kind, f"the service at {url} gave no complete reply: {reason}")
    raise StageFailed("call", kind, f"the service isn't reachable at {url}: {reason}")


# --- reading the reply ----------------------------------------------------------------------------------------


def _check_status(reply: _Reply, url: str, scrub: _Scrubber) -> None:
    if 200 <= reply.status < 300:
        return
    what = f"{url} answered {reply.status} {scrub.text(reply.reason)}"
    if 300 <= reply.status < 400:
        location = reply.headers.get("Location")
        where = urlsplit(urljoin(url, location)).netloc.rpartition("@")[2] if location else "nowhere"
        raise StageFailed("call", "Redirect", f"{what}, a redirect to {scrub.text(where)}. Redirects aren't followed")
    body = scrub.text(reply.body.decode("utf-8", "replace"))[:SHOWN] if reply.status >= 400 else ""
    raise StageFailed("call", "HTTPError", what, body)


def _parse(reply: _Reply, url: str, scrub: _Scrubber) -> Any:
    try:
        return json.loads(reply.body)
    except (ValueError, RecursionError):
        text = scrub.text(reply.body.decode("utf-8", "replace"))[: shape.EXCERPT]
    # Raised out here so that the parser's error, which holds the whole body, isn't chained to it.
    raise ShapeError(f"the reply of {url} isn't JSON: {text!r}")


Shaped = tuple[dict[str, Any], dict[str, str | None], list[str]]


def _shape(kind: str, result: Any, mapping: Mapping, detect: bool) -> Shaped | shape.ShapeMismatch:
    try:
        used, warnings = shape.detect(kind, result, mapping.model_dump()) if detect else (mapping.model_dump(), [])
        data, more = shape.apply(kind, result, used)
    except shape.ShapeMismatch as mismatch:
        return mismatch
    return data, used, warnings + more


def _read(kind: str, result: Any, mapping: Mapping, detect: bool, scrub: _Scrubber) -> Shaped:
    shaped = _shape(kind, result, mapping, detect)
    if not isinstance(shaped, shape.ShapeMismatch) and not shaped[2]:
        return shaped
    # A message or warning quotes the reply, cut short, so it has to be made from a scrubbed reply.
    clean = _shape(kind, scrub.value(result), mapping, detect)
    if not isinstance(shaped, shape.ShapeMismatch):
        warnings = [scrub.text(str(clean))] if isinstance(clean, shape.ShapeMismatch) else clean[2]
        return shaped[0], shaped[1], warnings
    if isinstance(clean, shape.ShapeMismatch):
        raise ShapeError(str(clean), clean.field, clean.path, clean.found)
    raise ShapeError(f"the reply holds no usable {shaped.field}", shaped.field)


class HttpConnector:
    def __init__(self, manifest: Manifest) -> None:
        self.manifest = manifest
        self._warm: set[str] = set()

    def describe(self, stage: Stage) -> StageDescription:
        """A service doesn't say what it takes, so anything may be passed."""
        return StageDescription(params=[], accepts_extra=True)

    def call(
        self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping, detect: bool
    ) -> StageOutput:
        assert stage.url is not None
        cold = stage.name not in self._warm
        unmapped = sorted(set(input) - set(stage.input))
        if unmapped:
            raise InputError(f"stage {stage.name!r} maps no {', '.join(map(repr, unmapped))}, so it can't be passed")
        try:
            body = json.dumps({stage.input[name]: value for name, value in input.items()} | args, allow_nan=False)
        except (TypeError, ValueError):
            body = None
        if body is None:
            raise InputError(f"stage {stage.name!r}: the inputs and args have to be JSON values")

        parts = urlsplit(stage.url)
        url = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()  # for messages
        headers, scrub = _headers(stage)
        request = urllib.request.Request(stage.url, body.encode(), headers, method="POST")
        started = time.perf_counter()
        reply = _send(request, url, stage.cold_timeout_s if cold else stage.timeout_s, scrub)
        seconds = time.perf_counter() - started
        _check_status(reply, url, scrub)
        data, used, warnings = _read(stage.kind, _parse(reply, url, scrub), mapping, detect, scrub)
        self._warm.add(stage.name)
        return StageOutput.model_validate(
            {**data, "mapping": used, "seconds": seconds, "cold": cold, "warnings": warnings}
        )

    def state(self) -> State:
        return "running"

    def worker_id(self) -> int | None:
        return 0

    def stop(self, *, after_current_call: bool = False) -> bool:
        """There is no process of Lyra's to end."""
        return False
