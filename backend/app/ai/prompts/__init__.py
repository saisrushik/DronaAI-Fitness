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


def chat_prompt_id(role: str) -> str:
    return f"chat_{role}_{params.chat.prompt_versions[role]}"


@lru_cache
def _chat_text(role: str, version: str) -> str:
    return (Path(__file__).parent / f"chat_{role}_{version}.md").read_text(encoding="utf-8").strip()


def chat_instructions(role: str) -> str:
    """The chat assistant's instructions as they are written, before anything is filled in."""
    return _chat_text(role, params.chat.prompt_versions[role])


def chat_system(role: str, **values: object) -> str:
    """The chat assistant's instructions for a customer or a coach."""
    return _chat_text(role, params.chat.prompt_versions[role]).format(**values)


def render_version(name: str, version: str, **values: object) -> list[BaseMessage]:
    """The system and human messages of one version of a prompt, with the placeholders
    filled in. Only the human part has placeholders."""
    system, human = _load(name, version)
    return [SystemMessage(content=system), HumanMessage(content=human.format(**values).strip())]


def render(name: str, **values: object) -> list[BaseMessage]:
    """A plan prompt, in the version set in params.yaml."""
    return render_version(name, params.plans.prompt_versions[name], **values)
