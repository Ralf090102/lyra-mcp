"""An error's text is all a caller sees over MCP, so it has to hold the cause."""

from __future__ import annotations

from lyra import errors
from lyra.models import Param


def test_the_text_holds_the_whole_story() -> None:
    assert "ModuleNotFoundError: torch" in str(
        errors.WorkerError("the worker ended (exit code 1)", "ModuleNotFoundError: torch")
    )
    assert "line 7" in str(errors.StageFailed("call", "ValueError", "bad k", "line 7"))
    assert "query, reranking" in str(errors.NotFoundError("stage", "retreive", ["query", "reranking"]))
    refused = errors.ContractError("unexpected argument 'formatted'", [Param(name="k", required=False)])
    assert "formatted" in str(refused) and "accepts: k" in str(refused)


def test_a_timeout_says_whether_the_stage_ran() -> None:
    waiting, running = str(errors.StageTimeout(3.0, 0)), str(errors.StageTimeout(0, 61.0))
    assert "busy" in waiting and "nothing was run" in waiting
    assert "61.0 s" in running and "cold" in running


def test_a_timeout_of_a_service_doesnt_claim_that_a_worker_was_ended() -> None:
    text = str(errors.StageTimeout(0, 61.0, worker_ended=False))
    assert "61.0 s" in text and "may still be working" in text
    assert "worker" not in text and "cold" not in text
