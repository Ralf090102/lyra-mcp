"""What a manifest can't say: the generator's constructor needs a config."""

from toy.answer import Config, Generator

_generators = {}


def generate(query, documents=None, model="toy-1", style="plain"):
    generator = _generators.setdefault(model, Generator(Config(model)))
    return generator.generate(query, [document["content"] for document in documents or []], style=style)
