# 05 Drafting a manifest from a repo

The library behind `lyra init`. The command line is 08.

## Behaviour
1. `draft(root, name=None, python=None) -> Draft` reads the repo's Python files as text and parses them with `ast`. It never imports or runs target code.
2. Files: `git ls-files '*.py'` when the root is a git repo, otherwise a walk that skips hidden folders, virtual environments, `node_modules`, `site-packages`, `build` and `dist`. Tests, docs, examples and migrations folders are skipped. Files over 1 MB or with syntax errors are skipped and counted.
3. Candidates are module-level functions and public methods of module-level classes, those under a top-level `if` or `try` included (but not what an import skips: `if TYPE_CHECKING`, `if __name__ == "__main__"`), ranked per kind:
   - *name*: retrieve: `retrieve`, `query`, `search`, `similarity_search*`, `invoke`; rerank: `rerank*`; generate: `generate*`, `answer`, `ask`; evaluate: `evaluate*`, `score*`. Exact names rank above prefixes.
   - *class name* containing `Retriev`, `Rerank`, `Generat` or `Evaluat` for its own kind ranks up. A path holding the kind's word ranks up.
   - *first parameter* named `query`, `question`, `query_text`, `text`, `input` or `str_or_query_bundle` ranks up; a function with no such parameter isn't a retrieve or generate candidate. A rerank candidate needs a second parameter for documents (`documents`, `search_results`, `results`, `nodes`, `docs`, `passages`); one annotated as holding dicts ranks above one that takes the target's own class, since Lyra sends dicts. An evaluate candidate needs a parameter for the answer (`answer`, `response`, `prediction`). A candidate that lacks a parameter for any required input of its kind is dropped.
   - *constructor*: a class that can be built with no arguments ranks above one that can't.
4. The draft is TOML text that `load_manifest` accepts whenever at least one stage is active (see 5) and the target's Python exists (`python` given, or `root/.venv`); without one, `notes` says to pass `--python`. With no active stage, `notes` says that the manifest won't load yet. The best candidate per kind is an active stage; the others follow as comments with file and line: the next three with what is guessed about them, then the rest by name, up to 50 in all. `args` holds nothing, and a comment lists the parameters that could go there with their defaults.
5. A best candidate whose class needs constructor arguments is written as a commented stage that names the class and those arguments and says it needs a hook.
6. Parameters that could trip the result shape, named `formatted`, `return_*`, `include_*`, `as_*` or `stream`, are pointed out in a comment beside the stage.
7. `retrieve` and `rerank` both found: a `query` pipeline is added. `[check] query` is a placeholder the check refuses, so nobody records a meaningless question.
8. `Draft` holds `manifest`, `notes` (what was skipped, what needs a decision) and `candidates`.

## Decisions
- Ranking is a fixed table with a test per rule. A wrong first guess is acceptable; a guess that hides the runner-up isn't.
- What the draft says about constructors is worded as a guess ("seems to need"), and names `lyra check` as the test. Every other candidate stays listed, whatever the guess.
- A class with an abstract method left ranks below one without, as it can't be built.
- Import paths are relative to the root. Files whose path isn't made of identifiers are skipped and noted.
- No hook files and no `src`-layout detection (backlog): neither current target needs them, and the README shows both by hand.

- Known limit: where a base class can't be followed (`from x import *`, a `src` layout), a class that inherits an abstract method can be the first choice. A concrete class that writes the method is listed under it; one that only inherits it isn't drafted. `lyra check` fails with Python's own message.

## Non-goals
Finding HTTP routes, JavaScript or TypeScript repos, choosing argument values.

**May touch:** `src/lyra/scan.py`, `tests/unit/test_scan.py`, `tests/fixtures/scan_repos/`

**Must not touch:** `src/lyra/manifest.py`, `src/lyra/models.py`, `pyproject.toml`
