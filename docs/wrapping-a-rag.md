# Wrapping a RAG

`lyra init` drafts a manifest and `lyra check` proves it. Between the two, you decide which function to call and what to ask it. This page is about those decisions. Each step here has found a real mistake at least once.

You need to be able to read the target's code. For a RAG that runs as a service and whose code you can't read, write a stage with a `url` and start at step 4.

## 1. Draft

```
lyra init path/to/rag
```

This reads the source and runs none of it. Open the file it names. Every stage in it is a guess, with the other candidates listed below it.

Lyra goes by names and parameters, so it doesn't know that a method called `lookup` is a search, and it activates nothing that takes a constructor argument. If a stage is missing or commented out, find the function yourself and write the stage, with a hook where it needs one.

## 2. Pick the function

- **The documented entry point may be broken.** One project's documentation named a scoring script that raised `NameError` on every call. The one that worked was a file next to it that nobody mentioned. Look at what the project's own command line or API calls, and call the same.
- **Prefer the function that takes your question and returns the documents.** A function that also prints, formats or answers gives you less to compare.
- **Look at the arguments that change the result's type.** With `formatted=True` a retriever may return one text instead of a list. Set such an argument in `args`.
- **See whether the retriever already reranks.** If it does and you have a `rerank` stage too, turn the first one off in `args`, or you measure reranking twice.
- **See whether the generator retrieves by itself.** Then it takes a question and no documents. Don't put it behind `retrieve` in a pipeline, since it would ignore those documents. Look for a function further in that takes both. If there is none, a [hook](#a-generator-that-searches-by-itself) can put something in the place of its search.

## 3. Write a hook if the call needs one

A manifest can call a function, or build an object without arguments and call its method. For anything else, write a Python file beside the manifest and name it in `hooks`:

- the constructor needs a config,
- the module is in a folder that no import can name, such as `src/[3] scoring/`,
- the function returns an apology or an error text where it should raise.

The last one matters most. Many projects catch every error and answer "I'm sorry, something went wrong". For Lyra that is an answer, and `lyra check` passes on it. Turn it into an exception:

```python
from app.answer import Generator

generator = Generator(model="mistral:latest")


def generate(query):
    result = generator.generate(query)
    if result["answer"].startswith("[Error:"):
        raise RuntimeError(result["answer"])
    return result
```

If the text says nothing that you could look for, keep the error where it arises: put something around the model's client, as in [step 6](#6-say-what-the-model-was-given), that notes each exception before it raises it again, and look there after the call.

Hooks run inside the target's own Python, so they can import what the target can. They can't import Lyra.

**Load the models once.** All Python stages of a project run in one process, and stages whose `call` starts with the same `pkg.mod:Class()` share that object. Lyra can't see what an object builds inside itself, though. If the generator has a retriever of its own, a `retrieve` stage that calls `Retriever()` loads the embedding model a second time. With large models that alone can use up the memory. Build the generator once in the hooks file, and let the other stages use its parts:

```python
from functools import lru_cache

from app.answer import Generator


@lru_cache(maxsize=None)
def generator():
    return Generator(model="mistral:latest")
```

```toml
[stages.retrieve]
kind = "retrieve"
call = "hooks:generator().retriever.query"
```

### A generator that searches by itself

To compare what a change to the search does to the answers, the two have to be stages of their own. Give the generator a stand-in for its search, which returns the documents that Lyra passes in:

```python
from app.answer import Generator


class Found:
    """In the place of the generator's search."""

    documents = ()

    def query(self, question, k=5):
        return self.documents


generator = Generator(model="mistral:latest")
search, generator.retriever = generator.retriever, Found()


def retrieve(query, k=5):
    return search.query(query, k)


def generate(query, documents):
    generator.retriever.documents = documents
    return generator.answer(query)
```

`documents` are dicts here. If the generator needs objects of its own class, build them from the dicts, or look them up by their `id`.

## 4. Choose a question that the data answers

Put it in `[check]`. A question that you make up may find nothing, and an empty result proves nothing: `lyra check` fails on it. Look at the documents that were ingested, and ask about one of them.

## 5. Know what has to be running

Read what the function calls, not what its name suggests. A score that is computed from embeddings alone may still send a test message to a language model first. If a stage needs Ollama, a database or an API key, say so in a comment in the manifest, and put the variables it needs in `env`.

Look at what it writes, too: a cache, a history of chats. If that mustn't get into the project's own folders, most projects have a variable that moves it. Python itself writes `__pycache__` folders beside the code, unless `env` has `PYTHONDONTWRITEBYTECODE = "1"`.

## 6. Say what the model was given

Skip this until you compare answers. Then a judge looks for everything that an answer says in the text that the model had in front of it. Without more from you, Lyra takes that to be the content of the documents that it passed in. That is wrong if the generator

- adds something to each passage, such as `[Source: prices.md, page 4]`: the judge would call every page number in an answer made up,
- cuts passages, or leaves some out: the judge would take for given what the model never saw,
- retrieves by itself: then Lyra knows of no text at all, and the answers can't be judged.

Return the text as well, and name it under `output`. Take it from the message that is really sent. A second copy of the code that builds the prompt is wrong as soon as the first one changes. So put something around the model's client that remembers the message:

```python
from app.answer import Generator


class Remembering:
    """The generator's own client, which also keeps the last message."""

    def __init__(self, client):
        self.client, self.sent = client, None

    def chat(self, messages, **settings):
        self.sent = messages[-1]["content"]
        return self.client.chat(messages=messages, **settings)


generator = Generator(model="mistral:latest")
generator.client = Remembering(generator.client)


def generate(query, documents):
    result = generator.answer(query, [one["content"] for one in documents])
    before, passages = generator.client.sent.split("Context:\n", 1)
    given = passages.removesuffix(f"\n\nQuestion: {query}")
    if given == passages:
        raise RuntimeError("the message isn't built as this hook expects it")
    return {"answer": result["answer"], "given": given.split("\n\n")}
```

```toml
[stages.generate]
kind = "generate"
call = "hooks:generate"
input = { query = "query", documents = "documents" }
output = { answer = "answer", given = "given" }
```

Only the passages belong in there, with whatever stands beside them. The instructions and the question don't. A list with one text for each passage is easier to read on the page than one long text. If nothing was given, return an empty list.

**Prove it once.** `lyra check` prints how many texts were given and how the first one begins: `given: 5 texts: [Source: prices.md, page 4] The plan…`. Let the hook write the whole message to a file as well, for one question, and compare: what isn't in `given` has to be the instructions and the question.

Many a generator needs all three at once: the stand-in for its search, the client that remembers, and an error raised where it would apologise. [examples/orion/orion_hooks.py](../examples/orion/orion_hooks.py) has them together, for a real project.

## 7. Check

```
lyra check my-rag
```

Read the first document it prints for each stage. A check can pass while the wrong field is read: an `id` that is really a file name, or a `score` that is really a distance. If a field is wrong, set its path under `[stages.<name>.output]`.

The first call loads the target's models and may take minutes. If it needs more than five, raise `cold_timeout_s`. Use the seconds that `lyra check` prints and leave room.

A later call can be slow too. When memory is short, loading another model, for example in Ollama, pushes the target's models out to the page file, and the next call reads them back. In one project that call took 81 seconds instead of 3. Raise `timeout_s` for the stages that use large models, since a call that runs out of time ends the worker and the models have to load again.

## 8. Check again when the target changes

`lyra check --signatures my-rag` compares each function's parameters with what the last check saw, and doesn't call them. Run it after you pull changes. A renamed or removed parameter is reported by name. A stage that was never checked is skipped.
