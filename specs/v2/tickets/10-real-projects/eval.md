# 10 Eval

- **Claude-runs, owner's account:** `lyra check orion` exits 0 with "What is Drylab 3.0 and when will it launch?". The first document's score is near 0.799 and the reranked one near 8.85, as v1 recorded.
- **Claude-runs, owner's account:** `lyra check wiqas` exits 0 with "ano ang bayanihan?"; v1 recorded 0.589 and 0.980.
- **Claude-runs, owner's account:** the oracle comparison passes for retrieve and rerank on both. It is shown failing once with `k` changed on one side.
- **Claude-runs, owner's account:** with Orion's API started by its own documented command, `lyra check orion-api` exits 0, and its documents' text matches an earlier `retrieve` with the same settings. The API is stopped afterwards.
- **Claude-runs, owner's account:** `answer_and_score` on WiQAS returns an answer and an `answer_similarity` between 0 and 1.
- **Claude-runs, owner's account:** with a model name that isn't installed, `generate` fails on both targets with the target's own error text, and `lyra check` exits 1.
- **Claude-runs:** each manifest is at most 40 lines without comments, each hooks file at most 40, and `git diff --stat v2/build -- src` is empty for this ticket.
- **User-checks:** none.

If generate or evaluate can't run because a model is missing, the check stays open, and the board says which model.

Done when both checks and the oracle pass.
