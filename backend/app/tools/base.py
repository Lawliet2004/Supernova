"""Tool plugin contract.

A tool is a class with a name, a description, a strict Pydantic input model and an output
model. The registry (not the tool) is responsible for validation, timeouts, retries and error
shaping, so a tool's ``run`` only ever receives fully validated arguments.

Rules every input model must follow (enforced by tests):
* ``extra="forbid"``: unknown arguments are rejected, not silently ignored.
* Every field has a description (the LLM reads these).
* Required fields have no default; a tool with required fields can never run on ``{}``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

import httpx
from pydantic import BaseModel, ConfigDict


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolError(Exception):
    """A failure the model/user should see, with a stable machine-readable code."""

    code = "tool_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class TransientToolError(ToolError):
    """A failure worth retrying (network blip, upstream 5xx, rate limit)."""

    code = "upstream_unavailable"


Caller = Literal["agent", "ui"]


@dataclass
class ToolContext:
    http: httpx.AsyncClient
    user_agent: str
    conversation_id: str | None = None
    caller: Caller = "ui"
    client_ip: str | None = None
    # Owner of any data the tool reads or writes (tasks, verified domains). "local" when the
    # deployment has no per-user accounts.
    user_id: str = "local"
    # Optional services; tools that need one raise ToolError("unavailable") when missing.
    db: Any = None  # app.db.Database
    search: Any = None  # app.tools.search.SearchProvider
    security: Any = None  # app.security_lab.SecurityService
    extras: dict[str, Any] = field(default_factory=dict)

    def need(self, name: str) -> Any:
        dep = getattr(self, name, None)
        if dep is None:
            raise ToolError(f"This tool is not available on this server ({name} not "
                            "configured).", code="unavailable")
        return dep


class Tool[InT: ToolInput, OutT: ToolOutput](ABC):
    name: ClassVar[str]
    description: ClassVar[str]
    input_model: ClassVar[type[ToolInput]]
    output_model: ClassVar[type[ToolOutput]]
    timeout_s: ClassVar[float] = 10.0
    max_retries: ClassVar[int] = 0  # retries apply only to TransientToolError
    category: ClassVar[str] = "general"
    # "agent": the model may call it (and the UI). "ui": only the UI, e.g. tools whose
    # inputs are secrets (passwords, tokens) or that need an explicit human confirmation.
    exposure: ClassVar[Literal["agent", "ui"]] = "agent"

    @abstractmethod
    async def run(self, args: InT, ctx: ToolContext) -> OutT: ...

    @classmethod
    def json_schema(cls) -> dict[str, Any]:
        schema = _inline_refs(cls.input_model.model_json_schema())
        _strip_titles(schema)
        schema.setdefault("properties", {})
        schema.setdefault("required", [])
        schema["additionalProperties"] = False
        return schema

    @classmethod
    def openai_spec(cls) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": cls.name,
                "description": cls.description,
                "parameters": cls.json_schema(),
            },
        }


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace local ``$ref``s with their ``$defs`` so every provider sees a flat schema."""
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = dict(defs[ref.split("/")[-1]])
                extra = {k: v for k, v in node.items() if k != "$ref"}
                return walk({**target, **extra})
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    result: dict[str, Any] = walk(schema)
    return result


def _strip_titles(node: Any) -> None:
    if isinstance(node, dict):
        node.pop("title", None)
        for key, value in node.items():
            # "properties" maps field names to schemas; a field may legitimately be named
            # "title", so only strip titles inside the schemas, not the keys themselves.
            if key == "properties" and isinstance(value, dict):
                for sub in value.values():
                    _strip_titles(sub)
            else:
                _strip_titles(value)
    elif isinstance(node, list):
        for item in node:
            _strip_titles(item)
