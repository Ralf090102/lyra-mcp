# 11 Orion as it is now

The user agreed on 2026-12-31 that this account may run Orion for v4, **always on a copy of its index**. WiQAS stays with the owner's account.

1. **Never on its own data.** A copy of Orion's data folder goes to a temporary folder, and `ORION_VECTORSTORE_PERSIST_DIRECTORY` and `ORION_DATA_DIR` point there, as environment of the stages in a manifest in a temporary `LYRA_HOME`. The user's own `~/.lyra` is read, for its questions, and not written.
2. **`examples/orion/orion.toml`:** `k = 20`; without `wider`, which is Orion's default now; a pipeline `answer` of retrieve, rerank and generate; and variants for the cutoffs -5 and -8. The rerank step keeps up to five passages, as Orion's API and chat page do.
3. **Its hook `answer(query, documents, prompt="chat")`** goes the way of Orion's own generator with documents that it is given: prepare, build the prompt, ask the model. `prompt` is `chat`, `api`, or `chat_says_so`, a chat prompt with a stricter sentence about what isn't in the documents. It returns the answer and `given`: the passages with their source lines, as they stand in the prompt. It opens no session and writes no history. No documents: what Orion does then, for each prompt.
4. An apology in place of an error raises, as before.
5. **The outside check:** for all 108 questions, the messages that the hook sends for `chat` and `api` equal those that Orion's own `generate_chat_response` and `generate_rag_response` send, letter by letter. The model is replaced by one that writes down what it gets, so Ollama isn't needed. **And `given` is all of it:** taking its texts out of the message leaves the template, the question and what stands between two passages, and nothing else.
6. **`scripts/oracle.py`** knows the new settings, the cutoffs, and up to five passages.
7. **`tests/integration/test_live_orion.py`** uses such a copy, and skips with a reason if Orion or Ollama isn't there. WiQAS's live tests are untouched.
8. **`CLAUDE.md`:** the live tests of Orion may be run by either account, on a copy. WiQAS's stay with the owner.
9. `examples/orion/orion-api.toml` still works with Orion's API as it is now, looked at in Orion's code; the API isn't started.

**May touch:** `examples/orion/`, `scripts/oracle.py`, `tests/integration/test_live_orion.py`, `CLAUDE.md`, `specs/v4/evidence/`

**Must not touch:** `src/`, `examples/wiqas/`, `tests/integration/test_live_wiqas.py`, and anything in Orion's repo or data
