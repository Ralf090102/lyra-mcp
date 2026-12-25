"""`lyra serve` with the real server and a call that is still running."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.unit.test_cli import INTERRUPT, LYRA, Waiting, environment
from tests.unit.test_process import exists, wait_for


@pytest.mark.parametrize("ending", ["interrupt", "end of the session"])
def test_no_worker_is_left_after_serve(tmp_path: Path, ending: str) -> None:
    waiting = Waiting(tmp_path)
    process = subprocess.Popen(
        [LYRA, "serve", "--home", str(waiting.home)],
        env=environment(tmp_path / "unused"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
    )
    assert process.stdin and process.stdout

    def send(**message: object) -> None:
        assert process.stdin
        process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        process.stdin.flush()

    client = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}
    send(id=1, method="initialize", params=client)
    assert "serverInfo" in process.stdout.readline()
    send(method="notifications/initialized")
    call = {"project": "demo", "stage": "find", "input": {"query": "q"}}
    send(id=2, method="tools/call", params={"name": "run_stage", "arguments": call})
    wait_for(lambda: waiting.pids.exists() and waiting.pids.read_text(encoding="utf-8").endswith("."), 30)
    assert all(map(exists, waiting.workers()))
    if ending == "interrupt":
        process.send_signal(INTERRUPT)  # stdin stays open
    else:
        process.stdin.close()
    code = process.wait(50)
    err = process.stderr.read() if process.stderr else ""
    assert (code, err) == (130 if ending == "interrupt" else 0, "")
    assert not any(map(exists, waiting.workers()))
