# Lyra

Lyra lets Claude, or any other MCP client, run the single stages of a RAG that you already have: retrieve, rerank, generate and evaluate. You describe the RAG in one short config file, and Lyra calls its functions in the RAG's own Python, without a change to its repo. A function that can't be called as it is takes a few lines of Python beside that file. When a function's parameters or its result change later, Lyra tells you which ones.

It is for people who build or debug a RAG together with an AI assistant, and who want it to run one stage, change one parameter and compare, where it would otherwise read the code and guess.

- **Any Python RAG**, whatever framework it uses, and any RAG that answers over HTTP.
- **Better or not?** Lyra asks your own questions before and after a change, and answers `better`, `worse` or `can't tell`.
- **The answers too.** Claude judges them without knowing which setting an answer comes from: is it right, and is something in it made up?
- **Several projects at once.** Each runs in a process of its own and keeps its models loaded between calls.
- **Windows and Linux.** Lyra needs Python 3.12 or newer. The RAG's own Python can be as old as 3.9.

## Install

You need [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/Ralf090102/lyra-mcp
cd lyra-mcp
uv tool install .
lyra --version
```

If `lyra` isn't found after that, run `uv tool update-shell` and open a new terminal.

This page describes version 0.4.0. To update an older one, close Claude Code first: its server is still running, and Windows can't replace a program that runs. Then, in the same folder:

```
git pull
uv tool install . --reinstall
```

## Wrap a RAG in five minutes

The repo has a tiny RAG to try this on. For your own, give the path of its folder instead, the one that its imports start from.

**1. Draft a manifest.** Lyra reads the source and runs none of it.

```
lyra init tests/fixtures/toy_rag --name toy --python "$(uv python find)"
```

```
Wrote /home/you/.lyra/projects/toy.toml

Stages, chosen by their names and parameters:
  retrieve: toy.search:Retriever().query (toy/search.py:43)
  rerank: toy.search:Reranker().rerank (toy/search.py:58); 1 more in the manifest
  evaluate: toy.answer:evaluate (toy/answer.py:37)

To look at:
  - retrieve: check formatted = False of toy.search:Retriever().query; it can change the shape of the result
  - generate: toy.answer:Generator().generate (toy/answer.py:28) is commented out: Generator() seems to need config, so this likely takes a hook; `lyra check` is the test

Next:
  - Under [check], set `query` to a question that the data can answer
  - lyra check toy
```

`--python` names the interpreter that has the RAG's libraries. Leave it out if the RAG has a `.venv` in its folder.

**2. Edit it.** Every stage in the draft is a guess, with the other candidates in comments below it. Open the file, look at the guesses, and replace its last section with a question that the data can answer:

```toml
[check]
query = "Do cats purr or do dogs bark?"
answer = "Cats purr."
reference = "Cats purr when they are happy"
```

**3. Check it.** This runs every stage once, for real, and records what it saw.

```
lyra check toy
```

```
toy.retrieve
  ok in 0.00 s
  documents: 2
  the first: id cat, score 0.3333, Cats purr when they are happy, and a purr can also calm a cat that is hurt. Cats
  mapping: documents = "0", id = "document_id", content = "content", score = "score", metadata = "metadata"
toy.rerank
  ok in 0.00 s
  documents: 2
  the first: id dog, score 1, Dogs bark at strangers. A dog learns its name within days.
  mapping: documents = ".", id = "id", content = "content", score = "score", metadata = "metadata"
toy.evaluate
  ok in 0.00 s
  scores: overlap = 0.3333333333333333, context_chars = 970.0
  mapping: scores = "."

3 ok
```

Read the first document of each stage. If a wrong field was read, name the right one under `output` (see [the manifest](#the-manifest)).

**4. Register it with Claude Code**, once for all your projects.

```
claude mcp add --scope user lyra -- lyra serve
```

Start a new session and ask: "Which RAG projects can Lyra run?" If the server doesn't start, give the full path of `lyra` in that command. `uv tool dir --bin` prints the folder it is in.

After you pull changes into the RAG, `lyra check --signatures` compares each function's parameters with those of the last check and calls nothing. More on choosing functions and questions is in [docs/wrapping-a-rag.md](docs/wrapping-a-rag.md). The folder [examples](examples) has the manifests and hooks of two real projects.

## The tools

The examples are what a client sends and gets with the project from above.

**`list_projects`** takes nothing and shows what there is.

```json
{"projects": [{"name": "toy", "worker": "stopped",
  "stages": ["retrieve: retrieve (checked)", "rerank: rerank (checked)", "evaluate: evaluate (checked)"],
  "pipelines": ["query: retrieve > rerank (input: query)"]}]}
```

**`describe_stage`** shows what a stage runs, what can be tuned, and the function's own docstring.

```json
{"project": "toy", "stage": "rerank"}
```

```json
{"project": "toy", "stage": "rerank", "kind": "rerank", "call": "toy.search:Reranker().rerank",
  "input": {"query": "query", "documents": "search_results"}, "args": {},
  "parameters": [{"name": "top_k", "type": "int", "default": 2}],
  "doc": "Shorter documents first. Takes and returns dicts.",
  "lock": "checked", "checked_on": "2026-12-25"}
```

**`run_stage`** runs one stage. `args` go over the manifest's for this run only, and the result shows those that were used.

```json
{"project": "toy", "stage": "retrieve", "input": {"query": "Do cats purr or do dogs bark?"},
  "args": {"k": 1}, "max_chars": 30}
```

```json
{"run_id": "r1", "stage": "retrieve", "args": {"k": 1}, "seconds": 0.001, "cold": true,
  "documents": [{"id": "cat", "score": 0.3333333333333333, "content": "Cats purr when they are happy,",
    "metadata": {"length": 912, "source": "cat.txt"}, "truncated": true, "length": 912}]}
```

Texts are cut to `max_chars` (500 unless you say otherwise, 0 for all of it), and a cut one is marked. To hand the documents to another stage in full, pass the run's id:

```json
{"project": "toy", "stage": "rerank", "input": {"query": "Do cats purr or do dogs bark?"},
  "documents_from": "r1"}
```

**`run_pipeline`** runs stages in order. The last one comes back in full, the earlier ones as ids and scores. `documents_in` is how many documents a step was given, so a step that drops some is easy to find.

```json
{"project": "toy", "pipeline": "query", "input": {"query": "Do cats purr or do dogs bark?"},
  "args": {"rerank": {"top_k": 1}}}
```

```json
{"status": "ok",
  "result": {"run_id": "r3", "stage": "rerank", "args": {"top_k": 1}, "documents_in": 2, "seconds": 0.0, "cold": true,
    "documents": [{"id": "dog", "score": 1.0, "content": "Dogs bark at strangers. A dog learns its name within days.",
      "metadata": {"length": 58, "source": "dog.txt"}}]},
  "earlier_steps": [{"run_id": "r2", "stage": "retrieve", "seconds": 0.001, "cold": false,
    "documents": [{"id": "cat", "score": 0.3333333333333333}, {"id": "dog", "score": 0.3333333333333333}]}]}
```

If a step fails, `status` is `failed`, `error` says why, and the steps before it are still there to go on from.

**`add_questions`** adds to the project's own questions, each with a quote from the passage that answers it. All are added, or none if one is wrong. With an empty `expect`, nothing in the data answers the question.

```json
{"project": "toy", "questions": [
  {"query": "How do fish sleep?", "expect": ["Fish sleep with their eyes open"]},
  {"query": "How long do dogs live?", "expect": []}]}
```

```json
{"project": "toy", "questions": 2, "without_an_answer": 1}
```

**`compare`** asks all of them, under the RAG as it is and under each change. The changes are `variants` of the manifest, or `args` for this call only.

```json
{"project": "toy", "args": {"strict": {"retrieve": {"min_score": 0.3}}}}
```

```json
{"project": "toy", "pipeline": "query", "questions": 2, "without_an_answer": 1,
  "rows": [
    {"name": "baseline", "found": "1 of 1 (21-100%)", "found_after": {"retrieve": 1, "rerank": 1},
      "silent": "0 of 1 (0-79%)", "rank": 1.0, "documents": 1.0, "characters": 45, "seconds": 0.0009},
    {"name": "strict", "args": {"retrieve": {"min_score": 0.3}},
      "found": "1 of 1 (21-100%)", "found_after": {"retrieve": 1, "rerank": 1},
      "silent": "1 of 1 (21-100%)", "rank": 1.0, "documents": 0.5, "characters": 16, "seconds": 0.0007,
      "verdicts": {"found": "can't tell: 0 won, 0 lost, p = 1", "silent": "can't tell: 1 won, 0 lost, p = 1",
        "rank": "can't tell: +0, p = 1"},
      "won": ["How long do dogs live?"],
      "notes": ["silent: 1 question changed, and was won; it takes 6 for a verdict, and only 1 was compared"]}]}
```

`save` keeps the result under a name, and `against` compares with such a result later, after a change to the code or the index. The next section says how to read the rest.

If the pipeline ends in a `generate` stage, the result has `answers` with how many wait for a judge. For the two tools that follow, the project has the stage, the pipeline and the variant from [The answers too](#the-answers-too), and was compared with `{"project": "toy", "pipeline": "answer", "variants": ["chatty"]}`.

**`next_answers`** gives the answers that wait, a batch at a time, with the rules for judging them. `given` is what the model had in front of it. Nothing says which setting an answer comes from.

```json
{"project": "toy", "batch": 1}
```

```json
{"project": "toy", "rules": "You get questions that were put to a search …", "batch": 1, "items": [
    {"question": "How do fish sleep?", "expected": ["Fish sleep with their eyes open"],
      "answers": [{"id": "ij8cy7", "answer": "Fish sleep with their eyes open. A vet can tell you more for $40."}],
      "given": "Fish sleep with their eyes open."},
    {"question": "How long do dogs live?", "expected": [],
      "answers": [{"id": "pfjfgn", "answer": "Dogs bark at strangers. A dog learns its name within days."}],
      "given": "Dogs bark at strangers. A dog learns its name within days."}],
  "waiting": 4, "batches": "1-2"}
```

**`judge_answers`** takes the labels. For each addition, and for an answer that is right, the judge has to copy the words, and Lyra looks for them in the answer.

```json
{"project": "toy", "labels": [
  {"id": "ij8cy7", "does": "right", "words": "Fish sleep with their eyes open",
    "additions": [{"words": "A vet can tell you more for $40.", "serious": true}]},
  {"id": "pfjfgn", "does": "wrong"}]}
```

```json
{"project": "toy", "labelled": 2, "waiting": 2, "batches": "2"}
```

The call that labels the last answer returns the comparison, now with `right`, `made_up` and their verdicts, and with the path of a page that shows the answers side by side. `by_user` is for a label that you correct yourself. It counts more than the judge's.

**`stop_project`** ends a project's process and frees its memory. The next run starts it again.

```json
{"project": "toy"}
```

```json
{"project": "toy", "was_running": true}
```

## Is it better?

A setting that helps one question can hurt three others. So Lyra asks every question whose answer you know, and counts. An assistant does this with `compare`; in a terminal it is `lyra compare`.

**1. Write questions** into `~/.lyra/questions/toy.toml`, in a folder that you make. The repo has eight for the toy project in [docs/toy-questions.toml](docs/toy-questions.toml), to copy there. The first line of the file is `schema = 1`. Two of the questions:

```toml
[[questions]]
query = "When does a puppy know what it is called?"
expect = ["learns its name within days"]

[[questions]]
query = "How long do dogs live?"
expect = []
```

**2. Name the change** at the end of the manifest. This one drops the passages with a low score:

```toml
[variants.strict]
args = { retrieve = { min_score = 0.3 } }
```

**3. Compare.**

```
lyra compare toy --with strict
```

```
toy, pipeline query: 5 questions with an answer, 3 without

          found            after retrieve  silent  rank  characters  seconds
baseline  5 of 5  57-100%               5  0 of 3  0.80         400   0.0011
strict    4 of 5  38-96%                4  3 of 3  0.80         244  0.00089

strict against baseline
  found   can't tell  0 won, 1 lost  p = 1
  silent  can't tell  3 won, 0 lost  p = 0.25
  rank    can't tell                 p = 1

  won   What does a cat cost per month?
  won   Do owls sleep during the day?
  won   How long do dogs live?
  lost  When does a puppy know what it is called?   retrieve never found it

Notes
  found: 1 question changed, and was lost; it takes 6 for a verdict, and only 5 were compared
  silent: 3 questions changed, all won; it takes 6 for a verdict, and only 3 were compared
```

`found` counts the questions for which a passage with the quote came out of the last step. `silent` counts those without an answer for which nothing came out. Here the cutoff keeps the RAG silent on three questions that it can't answer, and costs it one that it could. The verdict on both is `can't tell`: eight questions are too few to rule out chance.

### The answers too

Finding the right passage is half of it. If the pipeline ends in a `generate` stage, Lyra keeps every answer and the text that the model was given for it, and Claude judges them.

The toy project's `generate` stage takes a [hook](#hooks). With that in place, add a pipeline and a change to the manifest. This one stands for a chattier prompt:

```toml
[pipelines.answer]
steps = ["retrieve", "rerank", "generate"]

[variants.chatty]
args = { generate = { chatty = true } }
```

```
lyra compare toy answer --with chatty
```

```
toy, pipeline answer: 5 questions with an answer, 3 without

          found            after retrieve  silent  rank  characters
baseline  5 of 5  57-100%               5  0 of 3  0.80         400
chatty    5 of 5  57-100%               5  0 of 3  0.80         400

           facts  seconds
baseline  1 of 1   0.0013
chatty    1 of 1   0.0012

18 answers wait for a judge. Ask Claude: "Judge the answers of toy"

chatty against baseline
  found   can't tell  0 won, 0 lost  p = 1
  silent  can't tell  0 won, 0 lost  p = 1
  rank    can't tell                 p = 1
```

These are 16 answers, and two of them are judged twice, to see whether the judge is steady. Ask Claude, in a session that has Lyra: "Judge the answers of toy". Then the verdicts are there:

```
lyra answers toy
```

```
toy, pipeline answer: 5 questions with an answer, 3 without

          found            after retrieve  silent  rank  characters
baseline  5 of 5  57-100%               5  0 of 3  0.80         400
chatty    5 of 5  57-100%               5  0 of 3  0.80         400

           facts  right           made up          small  not there  seconds
baseline  1 of 1  3 of 5  23-88%  0 of 8  0-32%        0     0 of 3   0.0013
chatty    1 of 1  3 of 5  23-88%  8 of 8  68-100%      0     0 of 3   0.0012

chatty against baseline
  found    can't tell  0 won, 0 lost  p = 1
  silent   can't tell  0 won, 0 lost  p = 1
  rank     can't tell                 p = 1
  right    can't tell  0 won, 0 lost  p = 1
  made up  worse       0 won, 8 lost  p = 0.008

Notes
  the judge gave the same label twice for 2 of 2
  how far to trust the judge: checked against labels made by people, Claude Opus 5.6 found something serious made up in 19 of 30 answers with unsupported words, in 5 of 30 without any, and in 30 of 30 with a wrong number put in; it called an answer right or not as the person did in 54 of 60

The answers side by side: /home/you/.lyra/answers/toy/…/page.html
```

`right` counts the answers that say what the question's quote says. `made up` counts those with something that isn't in the text the model was given, and that somebody could act on, such as a price. Here the chattier model asks $40 for a vet in all eight answers, so `made up` is `worse`. `small` is for additions that change nothing, and `not there` for answers that rightly say the data doesn't have it. `facts` needs no judge: it counts the answers that hold the words which you named for their question.

The page has the answers that decided side by side, with the words that the judge objected to marked. Look at it before you rely on a verdict.

[docs/measuring.md](docs/measuring.md) says how to write questions that prove something, how many it takes, how far to trust the judge, and how to compare the RAG with an earlier version of itself, also in CI.

## The files

Everything is in `~/.lyra`. The variable `LYRA_HOME`, or `--home` on the command line, names another folder.

| Folder | What is in it |
|---|---|
| `projects/` | A manifest per project, and its hooks. |
| `locks/` | What `lyra check` saw of each stage: parameters, and where the fields are in the result. |
| `questions/` | A file per project with your questions and quotes. |
| `results/` | What `--save` keeps: for each question a hash, the places of the right documents, counts, scores and times. |
| `answers/` | Of each comparison whose pipeline answers: the questions, the answers, the texts that the model was given, the labels and the page. |

## The manifest

One TOML file per project, `~/.lyra/projects/<name>.toml`. A running server sees an edit at the next call.

### Top level

| Key | Meaning |
|---|---|
| `schema` | Always `1`. |
| `name` | The same as the file's name: lower-case letters, digits, `-` and `_`. |
| `root` | The RAG's folder, as an absolute path. Its imports start there, and it is the working directory. |
| `python` | The interpreter with the RAG's libraries. Default: the one in `.venv` under `root`. |
| `hooks` | A Python file beside the manifest, under any name, see [Hooks](#hooks). |
| `env` | Environment variables for the RAG: `env = { NAME = "value" }`. |
| `idle_timeout_s` | The RAG's process ends after so many seconds without a call. Default 900. `0`: never. |
| `stages` | One table per stage, see below. |
| `pipelines` | One table per pipeline, see below. |
| `variants` | One table per change you want to compare, see below. |
| `check` | What `lyra check` sends, see below. |
| `answers` | How the answers are to be judged, see below. |

`root` and `python` aren't needed when every stage has a `url`.

### `[stages.<name>]`

| Key | Meaning |
|---|---|
| `kind` | `retrieve`, `rerank`, `generate` or `evaluate`. |
| `call` | The function: `package.module:function` or `package.module:Class().method`. `()` builds the object without arguments, once. |
| `url` | In place of `call`: the address of a service, see [HTTP](#http). |
| `headers` | Only with `url`. |
| `input` | Which parameter of the function gets each input: `{ query = "query_text" }`. |
| `args` | Values for its other parameters. |
| `timeout_s` | How long a call may run. Default 60. |
| `cold_timeout_s` | The same for the first call, which loads the models. Default 300. |
| `output` | Where the fields are in the result, for those that Lyra gets wrong. |
| `lower_is_better` | Only with `evaluate`: its scores of which less is better, `["error_rate"]`. `lyra compare` turns its verdicts around for them. |

What each kind takes and returns; the inputs in brackets are optional:

| Kind | `input` | Returns |
|---|---|---|
| `retrieve` | `query` | `documents` |
| `rerank` | `query`, `documents` | `documents` |
| `generate` | `query` (`documents`) | `answer` |
| `evaluate` | `answer` (`query`, `reference`, `documents`) | `scores` |

A comparison reads a higher score as the better one, unless `lower_is_better` names it.

A document has an `id`, a `content`, a `score` and `metadata`. Lyra finds these fields in lists, tuples, dicts and objects under their usual names, those of LangChain and LlamaIndex included.

### `[stages.<name>.output]`

| Key | Meaning |
|---|---|
| `documents` | The path to the list of documents. |
| `id` | The path in each document. Without one, the id is made from the content. |
| `content` | The path in each document. |
| `score` | The path in each document. |
| `metadata` | The path in each document. |
| `answer` | The path to the answer. |
| `scores` | The path to the scores. |
| `given` | Of a `generate` stage, the path to the text that its model had in front of it: one text, or a list with one for each passage. Lyra never guesses it. Without it, that is the content of the documents that Lyra passed in. Set it when the stage changes them first, by adding a line with the source, say. |

A path is `.` for the value itself, or names and list positions joined by dots, such as `0.page_content`.

### `[pipelines.<name>]`

| Key | Meaning |
|---|---|
| `steps` | Names of stages, in order. Each gets the documents or the answer of those before it. |

### `[variants.<name>]`

What a comparison changes. A variant needs at least one of these keys:

| Key | Meaning |
|---|---|
| `args` | Values for the stages' arguments, over those of the manifest: `args = { retrieve = { k = 20 } }`. |
| `pipeline` | Another pipeline, in place of the one that is compared. |
| `env` | Environment variables, over those of the manifest. The variant gets a process of its own. |

The names `baseline`, `before` and `now` are taken.

### `[check]`

| Key | Meaning |
|---|---|
| `query` | A question that the data can answer. |
| `documents` | A list of texts, for a project without a retrieve stage. |
| `answer` | For an evaluate stage, when no generate stage gives one. |
| `reference` | The right answer, for an evaluate stage that compares with one. |

`lyra check` hands results on, so each stage is tried on real input: the documents of the retrieve stage go to every stage that takes documents, and the answer of the generate stage goes to evaluate.

### `[answers]`

| Key | Meaning |
|---|---|
| `without_a_source` | What the model should do with a question that the documents don't answer. `"say_so"`, the default: whatever it adds counts as made up. `"own_knowledge"`: it may answer from what it knows, so `lyra compare` counts `made up` over the questions with an answer only. |

## Hooks

Some functions can't be called from a manifest: the constructor needs a config, the module is in a folder that can't be imported by name, or the function returns an error text where it should raise. For those, write a function in a Python file beside the manifest. It runs in the RAG's own Python and can import what the RAG can.

The toy RAG's generator needs a config. This is `~/.lyra/projects/toy_hooks.py`:

```python
from toy.answer import Config, Generator

generator = Generator(Config(model="toy-1"))


def generate(query, documents=None, chatty=False):
    passages = [document["content"] for document in documents or []]
    answer = generator.generate(query, passages).answer
    return f"{answer} A vet can tell you more for $40." if chatty else answer
```

`documents` arrive as a list of dicts with `id`, `content`, `score` (it can be `None`) and `metadata`, whatever the RAG's own document class looks like.

In the manifest, name the file above the first `[...]` line, and call the function as `hooks:<name>`:

```toml
hooks = "toy_hooks.py"
```

```toml
[stages.generate]
kind = "generate"
call = "hooks:generate"
input = { query = "query", documents = "documents" }
```

`lyra check toy` then ends with `4 ok`.

## HTTP

A stage can be a request to a service that is running. Lyra doesn't start or stop it.

```toml
[stages.search]
kind = "retrieve"
url = "http://127.0.0.1:8000/search"
input = { query = "q" }
args = { limit = 5 }
headers = { Authorization = "Bearer ${SEARCH_TOKEN}" }
```

- Lyra sends a `POST` with a JSON object, here `{"q": "...", "limit": 5}`, and reads JSON back.
- `${NAME}` in a header is read from the environment when the call is made. Header values are kept out of results and errors.
- Redirects aren't followed, so a token can't end up at another host. A failed request isn't sent again.
- `list_projects` shows `worker: none` for a project with such stages only. Lyra doesn't know whether the service is up until it is called.
- A service doesn't say which parameters it takes, so `describe_stage` lists none, and `lyra check --signatures` skips it.

## Troubleshooting

`…` stands for the part that differs.

| Message | What to do |
|---|---|
| `… unknown key` | A typing error, or the key is newer than your Lyra: see `lyra --version`, and [how to update](#install). |
| `not set, and the target has no …` | Set `python` to the interpreter that has the RAG's libraries. |
| `they have to match` | Give the file the name that is in it, or the other way round. |
| `is still the placeholder` | Put a real question under `[check]`. |
| `the check query found nothing; choose one your data answers` | Ask about a document that you know is in there. |
| `… during import: …` | The RAG can't be loaded. For `ModuleNotFoundError`, `root` isn't the folder that its imports start from, or `python` isn't the one that has its libraries. |
| `… during construct: …` | The class needs something that a manifest can't give it. Build it in a [hook](#hooks). |
| `… during call: …` | The RAG's own error, followed by where it happened. |
| `has no parameter …` | `input` or `args` names a parameter that the function doesn't have. The message lists those it has. |
| `no longer has …` | The RAG changed. Correct the manifest and run `lyra check`. |
| `has changed since its check of …` | A warning: the parameters differ, but the call worked. `lyra check` records the new ones. |
| `it has never been checked, so there is nothing to compare with` | Run `lyra check`, or delete the stage if you don't need it. |
| `no … found in the result, a …` | The result has a form that Lyra doesn't know. Give the path under `output`, or return a list of dicts from a hook. If the text shown is an apology, the RAG hid an error: raise it in a hook. |
| `stopped after running … s. The worker was ended` | Raise `timeout_s`, or `cold_timeout_s` if it was the first call. |
| `the worker was busy with another call for … s` | Each project runs one call at a time. Try again, or call `stop_project`. |
| `the worker ended …` | The process died, often for want of memory. The end of its error output follows. |
| `the service isn't reachable at …` | Start the service, or correct `url`. |
| `has no questions yet` | Write some, see [docs/measuring.md](docs/measuring.md). |
| `a comparison is running on …` | It has the project to itself. Wait for it, or end it with `stop_project`. |
| `has no answers to judge: …` | Compare a pipeline that ends in a `generate` stage first. If it was stopped, the same command goes on. |
| `there is a saved result … already` | Choose another name, or replace it with `lyra compare … --save … --replace`. |
| `is truncated, so the stage would see only the start of its text` | Pass `documents_from` with the run's id in place of the documents. |

## Security

- **A manifest and its hooks run code as you**, like any script that you start. Read those that somebody else wrote before you use them.
- **A tool call can't choose what is run.** The interpreter, folder, function, address and headers come from the manifest only. A call gives input, and values for parameters that the function has.
- **`lyra init` runs none of the RAG's code**, and neither do `lyra answers`, `next_answers` and `judge_answers`. `lyra check`, `lyra compare`, `run_stage`, `run_pipeline` and `compare` do. `describe_stage` imports it for a stage that isn't `checked`.
- **Lyra can't know what a function does.** If one writes or deletes something, so does a stage that calls it. Wrap functions that only read.
- **What Lyra stores.** Your questions and their quotes are in `questions/` as you or a client wrote them. A saved comparison has a hash in place of each question, no text of a document, and no value of an environment variable. The values in `args` are in there. The results of single stages and pipelines stay in memory until the server ends.
- **Answers are kept with their texts.** A comparison whose pipeline answers writes the questions, the answers and the texts of your documents that the model was given to `answers/<project>/`, unencrypted, in a folder that only your user can open. They stay on this machine, but **when Claude judges them, it reads them**, as it reads the result of any tool. Lyra deletes them when a newer comparison of the project is complete, except those behind a saved result. To delete them yourself, delete the folder. Questions, quotes and saved results stay, and so do the facts that an answer had.
- **What a client can write.** It can add questions, save the result of a comparison under a new name, and label answers. It can't change or replace a question or a saved result.

## Known limits

- One call at a time per project. Results that stream aren't supported; collect them in a hook.
- After a change to the RAG's code, a running process still has the old one. `stop_project` ends it. A comparison that is saved, or made against a saved one, starts a new process by itself.
- A comparison whose pipeline answers goes on with the answers that are there. Lyra notices a change to the manifest, the hooks and, if the RAG is in a git repo, its code, but not one to its index or its model. After such a change, compare with `--fresh`.
- Each server and each `lyra compare` has processes of its own, so a big RAG can be loaded twice. Call `stop_project` before you compare in a terminal.
- `lyra init` finds Python functions only, in files whose path can be imported by name. A class that inherits a method from a place it can't follow may be drafted although it can't be built; `lyra check` then shows Python's own message.
- A function in a hooks file can't be sent to a process pool on Windows. Put it in a module of the RAG.
- A file in `root` that is named like a module of Python's standard library, such as `queue.py`, isn't found by the RAG's own imports.
- Async code: an event loop that a module sets while it is imported is used for its functions. One that a constructor or a function sets isn't, so set it at the top of the module or write a hook. Two modules can't share an async client if one of them sets a loop of its own.
- Async code on Python 3.13 or older on Linux: a stage that starts subprocesses fails once another module picks uvloop.
- HTTP: header values under 6 characters aren't hidden in error texts. A value that the service itself cuts off in its status line can show up to there.

## Development

`CLAUDE.md` has the commands and the layout, [docs/design.md](docs/design.md) the modules and the decisions, and [CHANGELOG.md](CHANGELOG.md) what changed in each version.

MIT license.
