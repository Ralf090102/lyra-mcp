"""Call Orion's or WiQAS's own functions directly, and compare with what Lyra returned.

Run it with the target's own Python, in the target's folder. It uses nothing of Lyra's.

One query. The file is JSON:
{"query": text, "retrieve": {"args": {...}, "documents": [...]}, "rerank": {"args": {...}, "documents": [...]}}

    cd <target> && .venv/Scripts/python <this file> lyra.json

Exit 0: the same documents in the same order, with scores within 1e-6. Exit 1: not. Exit 2: nothing was compared.

A comparison, for Orion only: what `lyra compare orion query --with minus_5 --with minus_8 --json` printed, and the
question set. `--k` changes the direct call and compares the baseline only, to see that a difference is noticed.

    cd <target> && .venv/Scripts/python <this file> comparison.json questions.toml [--k 2]

Exit 0: for each question the same ranks after both steps and as many documents at the end, and so the same totals.
Exit 1 and 2 as above. It names a question by its number in the set, so what it prints holds no text of it.

What the model was asked, for Orion only, with the question set. The file is JSON, with an entry for each question:
{"chat": [{"messages": [...] or null, "given": [...], "answer": text}, ...], "api": [...]}

    cd <target> && .venv/Scripts/python <this file> asked.json questions.toml --prompts

Orion's chat and its API answer the same questions with their own search, and in place of the model there is a function
that writes down what it gets. Exit 0: the same messages, letter by letter, and `given` is all that they hold of the
documents. Exit 1 and 2 as above.
"""

import argparse
import contextlib
import json
import os
import re
import sys
import tomllib
import unicodedata
from collections.abc import Callable
from typing import Any

Document = tuple[str, float, str]
Arguments = dict[str, Any]

# The settings of the comparison, written down here once more: an argument that Lyra loses on the way shows.
# What `retrieve` gets, what `rerank` gets, and the cutoff if it isn't Orion's own.
ROWS: dict[str, tuple[Arguments, Arguments, float | None]] = {
    "baseline": ({"k": 20, "enable_reranking": False}, {"top_k": 5}, None),
    "minus_5": ({"k": 20, "enable_reranking": False}, {"top_k": 5}, -5.0),
    "minus_8": ({"k": 20, "enable_reranking": False}, {"top_k": 5}, -8.0),
}
# What Orion's chat and its API write before the passages.
HEADERS = {"chat": "Relevant information from knowledge base:\n", "api": "Context:\n"}

sys.path.insert(0, os.getcwd())


def target(cutoff: float | None = None) -> Callable[[str, Arguments, Arguments], list[list[Document]]]:
    """Asks the target's own classes, and gives both results as (id, score, text)."""
    from src.retrieval import retriever  # type: ignore[import-not-found]
    from src.retrieval.reranker import RerankerManager  # type: ignore[import-not-found]

    make = getattr(retriever, "OrionRetriever", None) or retriever.WiQASRetriever
    finder, ranker = make(), RerankerManager()
    if cutoff is not None:
        ranker.reranker_config.score_threshold = cutoff

    def ask(query: str, retrieve_args: Arguments, rerank_args: Arguments) -> list[list[Document]]:
        found = finder.query(query, **retrieve_args)
        if isinstance(found, tuple):  # Orion returns its timing too
            found = found[0]
        given = [{"id": r.document_id, "content": r.content, "metadata": r.metadata, "score": r.score} for r in found]
        ranked = ranker.rerank_search_results(query, given, **rerank_args)
        return [[(d["id"], float(d["score"]), d["content"]) for d in documents] for documents in (given, ranked)]

    return ask


def differences(stage: str, ours: list[Document], theirs: list[Document]) -> list[str]:
    if [one[0] for one in ours] != [one[0] for one in theirs]:
        return [f"{stage}: Lyra has {[one[0] for one in ours]}, the target {[one[0] for one in theirs]}"]
    told = []
    for (name, score, text), (_, expected, same) in zip(ours, theirs, strict=True):
        if abs(score - expected) > 1e-6:
            told.append(f"{stage}: {name} has the score {score} in Lyra and {expected} in the target")
        if text != same:
            told.append(f"{stage}: {name} has another text")
    return told


def one_query(lyra: dict[str, Any]) -> int:
    rerank_args = dict(lyra["rerank"]["args"])
    cutoff = rerank_args.pop("cutoff", None)  # Orion's reranker has no such parameter, but the example's hook does
    with contextlib.redirect_stdout(sys.stderr):
        results = target(cutoff)(lyra["query"], lyra["retrieve"]["args"], rerank_args)
    told = []
    for stage, theirs in zip(("retrieve", "rerank"), results, strict=True):
        ours = [(d["id"], d["score"], d["content"]) for d in lyra[stage]["documents"]]
        if not theirs:
            print(f"{stage}: the target returned nothing")
            return 2
        told += differences(stage, ours, theirs)
        print(f"{stage}: {len(theirs)} documents, the first one {theirs[0][0]} with {theirs[0][1]:.6f}")
    print("\n".join(told) or "the same")
    return 1 if told else 0


def letters(text: str) -> str:
    """A text without what may differ between a quote and the index: capitals, spaces, punctuation."""
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())


def first_right(quotes: list[str], documents: list[Document]) -> int | None:
    """The place, from 1, of the first document that holds one of the quotes."""
    for place, (_, _, text) in enumerate(documents, 1):
        if any(letters(quote) in letters(text) for quote in quotes):
            return place
    return None


def comparison(lyra: dict[str, Any], questions: list[dict[str, Any]], k: int | None) -> int:
    rows = {row["name"]: row for row in lyra["rows"]}
    if set(rows) != set(ROWS):
        print(f"the comparison has the rows {sorted(rows)}, and {sorted(ROWS)} are known here")
        return 2
    told = []
    for name, (retrieve_args, rerank_args, cutoff) in ROWS.items():
        if k is not None and name != "baseline":
            continue
        row, seen = rows[name], list(rows[name]["results"].values())  # in the order of the set
        if len(seen) != len(questions):
            print(f"{name}: Lyra has results for {len(seen)} questions, and the set has {len(questions)}")
            return 2
        if k is not None:
            retrieve_args = retrieve_args | {"k": k}
        ranks: list[int | None] = []
        silent: list[bool] = []
        with contextlib.redirect_stdout(sys.stderr):
            ask = target(cutoff)
            answers = [ask(question["query"], retrieve_args, rerank_args) for question in questions]
        for number, (question, answer, ours) in enumerate(zip(questions, answers, seen, strict=True), 1):
            theirs = [first_right(question["expect"], documents) for documents in answer]
            if question["expect"]:
                ranks.append(theirs[-1])
            else:
                silent.append(not answer[-1])
            if (list(ours["ranks"].values()), ours["documents"]) != (theirs, len(answer[-1])):
                told.append(
                    f"{name}: question {number}: Lyra has the ranks {list(ours['ranks'].values())} and "
                    f"{ours['documents']} documents, the target {theirs} and {len(answer[-1])}"
                )
        found = sum(one is not None for one in ranks)
        rank = sum(1 / one for one in ranks if one) / max(len(ranks), 1)
        print(f"{name}: {found} of {len(ranks)} found, {sum(silent)} of {len(silent)} silent, rank {rank:.6f}")
        # Lyra leaves a total out if the set has no question for it.
        ours_found, ours_silent = ((row[one] or {"count": 0})["count"] for one in ("found", "silent"))
        if (ours_found, ours_silent, round(row["rank"] or 0, 6)) != (found, sum(silent), round(rank, 6)):
            told.append(f"{name}: Lyra has {ours_found} found, {ours_silent} silent, rank {row['rank'] or 0:.6f}")
    print("\n".join(told) or "the same")
    return 1 if told else 0


def prompts(lyra: dict[str, list[dict[str, Any]]], questions: list[dict[str, Any]]) -> int:
    from src.generation.generate import AnswerGenerator  # type: ignore[import-not-found]
    from src.utilities.utils import ensure_config  # type: ignore[import-not-found]

    if set(lyra) != set(HEADERS) or any(len(asked) != len(questions) for asked in lyra.values()):
        print(f"there has to be an entry for each of the {len(questions)} questions under {sorted(HEADERS)}")
        return 2
    own, sent = AnswerGenerator(ensure_config()), []

    def write_down(messages: list[dict[str, str]], **_settings: Any) -> dict[str, Any]:
        sent.append(messages)
        return {"message": {"content": "Written down."}}

    own.llm_client.generate = write_down
    ask = {"chat": own.generate_chat_response, "api": own.generate_rag_response}
    told = []
    for name, header in HEADERS.items():
        same = passages = 0
        for number, (question, ours) in enumerate(zip(questions, lyra[name], strict=True), 1):
            query = question["query"]
            sent.clear()
            with contextlib.redirect_stdout(sys.stderr):
                result = ask[name](query)
            if error := result.metadata.get("error") or result.metadata.get("rag_retrieval_error"):
                print(f"{name}: question {number}: Orion itself failed: {error}")
                return 2
            theirs = sent[0] if sent else None
            wrong = []
            if ours["messages"] != theirs:
                wrong.append("the model gets another message")
            if theirs is None and ours["answer"] != result.answer:
                wrong.append("without the model, the answer is another one")
            given = "\n\n".join(ours["given"])
            whole = f"{header}{given}\n\nQuestion: {query}" if given else query
            if theirs is not None and theirs[-1] != {"role": "user", "content": whole}:
                wrong.append("`given` isn't what the message holds of the documents")
            if theirs is None and given:
                wrong.append("`given` has a text, and the model was given none")
            told += [f"{name}: question {number}: {one}" for one in wrong]
            same += not wrong
            passages += len(ours["given"])
        print(f"{name}: {same} of {len(questions)} the same, with {passages} passages")
    print("\n".join(told) or "the same")
    return 1 if told else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Compares what Lyra returned with a direct call of the target.")
    parser.add_argument("lyra", help="what Lyra returned, as JSON")
    parser.add_argument("questions", nargs="?", help="the question set of a comparison")
    parser.add_argument("--k", type=int, help="another k for the direct call of the baseline")
    parser.add_argument("--prompts", action="store_true", help="compare what the model was asked")
    args = parser.parse_args()
    with open(args.lyra, encoding="utf-8") as file:
        lyra = json.load(file)
    if args.questions is None:
        if args.k is not None or args.prompts:
            parser.error("--k and --prompts go with a question set")
        return one_query(lyra)
    with open(args.questions, "rb") as file:
        questions = tomllib.load(file)["questions"]
    return prompts(lyra, questions) if args.prompts else comparison(lyra, questions, args.k)


if __name__ == "__main__":
    try:
        code = main()
    except Exception:  # noqa: BLE001 - whatever stops the direct call, nothing was compared
        import traceback

        traceback.print_exc()
        code = 2
    sys.stdout.flush()
    os._exit(code)  # past the target's threads
