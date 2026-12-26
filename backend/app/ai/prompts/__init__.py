"""Versioned prompts. A released version is never edited: add `_v2` and switch the version
in params.yaml."""

from functools import lru_cache
from pathlib import Path

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from app.ai.params import params

_SEPARATOR = "---human---"


@lru_cache
def _load(name: str, version: str) -> tuple[str, str]:
    text = (Path(__file__).parent / f"{name}_{version}.md").read_text(encoding="utf-8")
    system, separator, human = text.partition(_SEPARATOR)
    if not separator:
        raise ValueError(f"Prompt {name}_{version} has no '{_SEPARATOR}' line")
    return system.strip(), human.strip()


def prompt_id(name: str) -> str:
    return f"{name}_{params.plans.prompt_versions[name]}"


def render(name: str, **values: object) -> list[BaseMessage]:
    """The system and human messages for a prompt, with the placeholders filled in."""
    system, human = _load(name, params.plans.prompt_versions[name])
    return [SystemMessage(content=system), HumanMessage(content=human.format(**values).strip())]
