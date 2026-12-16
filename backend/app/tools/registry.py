"""Tool registry: discovery, validation, timeouts, retries and uniform error results.

Adding a tool never requires touching this file or the agent:
* built-in tools: add a class to ``app/tools/builtin`` and list it in ``BUILTIN_TOOLS``;
* external tools: expose a ``Tool`` subclass under the ``jarvis.tools`` entry-point group
  in any installed package.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from importlib.metadata import entry_points
from typing import Any

from pydantic import BaseModel, ValidationError

from app.logging_setup import log
from app.tools.base import Caller, Tool, ToolContext, ToolError, TransientToolError

logger = logging.getLogger("jarvis.tools")

ENTRY_POINT_GROUP = "jarvis.tools"


class ToolCallError(BaseModel):
    code: str
    message: str
    details: list[dict[str, Any]] | None = None


class ToolResult(BaseModel):
    tool: str
    ok: bool
    data: dict[str, Any] | None = None
    error: ToolCallError | None = None
    duration_ms: int = 0
    attempts: int = 0

    def for_model(self) -> str:
        """Compact JSON the LLM reads as the tool message content."""
        if self.ok:
            return json.dumps({"ok": True, "data": self.data}, ensure_ascii=False, default=str)
        assert self.error is not None
        return json.dumps({"ok": False, "error": self.error.model_dump(exclude_none=True)},
                          ensure_ascii=False)


AnyTool = Tool[Any, Any]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, AnyTool] = {}

    # --- registration -----------------------------------------------------------------
    def register(self, tool: AnyTool) -> None:
        _check_tool_contract(type(tool))
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool name: {tool.name}")
        self._tools[tool.name] = tool

    def load_entry_points(self) -> None:
        for ep in entry_points(group=ENTRY_POINT_GROUP):
            try:
                cls = ep.load()
                self.register(cls())
                log(logger, logging.INFO, "plugin tool loaded", tool=cls.name, source=ep.value)
            except Exception:
                logger.exception("failed to load tool plugin %s", ep.value)

    def remove(self, name: str) -> None:
        self._tools.pop(name, None)

    def filter(self, enabled: list[str], disabled: list[str]) -> None:
        unknown = (set(enabled) | set(disabled)) - set(self._tools)
        if unknown:
            log(logger, logging.WARNING, "unknown tool names in config", names=sorted(unknown))
        if enabled:
            self._tools = {k: v for k, v in self._tools.items() if k in enabled}
        for name in disabled:
            self._tools.pop(name, None)

    # --- lookup -------------------------------------------------------------------------
    def names(self, caller: Caller = "ui") -> list[str]:
        return sorted(n for n, t in self._tools.items() if caller == "ui" or t.exposure == "agent")

    def get(self, name: str) -> AnyTool | None:
        return self._tools.get(name)

    def openai_specs(self) -> list[dict[str, Any]]:
        """Schemas offered to the model: agent-exposed tools only."""
        return [self._tools[n].openai_spec() for n in self.names("agent")]

    def describe(self, caller: Caller = "ui") -> list[dict[str, Any]]:
        return [
            {"name": t.name, "description": t.description, "category": t.category,
             "exposure": t.exposure, "input_schema": t.json_schema()}
            for t in (self._tools[n] for n in self.names(caller))
        ]

    # --- execution ----------------------------------------------------------------------
    async def execute(
        self, name: str, raw_args: str | dict[str, Any] | None, ctx: ToolContext
    ) -> ToolResult:
        start = time.perf_counter()
        tool = self._tools.get(name)
        # The model must never reach UI-only tools, even by guessing their names.
        if tool is None or (ctx.caller == "agent" and tool.exposure != "agent"):
            return _fail(name, "unknown_tool", f"No tool named '{name}'. "
                         f"Available: {', '.join(self.names(ctx.caller))}", start)

        # 1. Parse. The model sends a JSON string; empty/None means "no arguments".
        if raw_args is None or (isinstance(raw_args, str) and not raw_args.strip()):
            args_obj: Any = {}
        elif isinstance(raw_args, str):
            try:
                args_obj = json.loads(raw_args)
            except json.JSONDecodeError as exc:
                return _fail(name, "invalid_json", f"Arguments are not valid JSON: {exc.msg}",
                             start)
        else:
            args_obj = raw_args
        if not isinstance(args_obj, dict):
            return _fail(name, "invalid_arguments", "Arguments must be a JSON object.", start)

        # 2. Validate. Nothing runs unless validation passes.
        try:
            args = tool.input_model.model_validate(args_obj)
        except ValidationError as exc:
            details = [
                {"field": ".".join(str(p) for p in e["loc"]) or "(root)", "problem": e["msg"]}
                for e in exc.errors(include_url=False, include_input=False)
            ]
            missing = [d["field"] for d in details if d["problem"] == "Field required"]
            msg = (f"Missing required argument(s): {', '.join(missing)}." if missing
                   else "Invalid arguments.")
            return _fail(name, "invalid_arguments", msg + " Fix the arguments and retry, or "
                         "ask the user for the missing information.", start, details)

        # 3. Run with timeout + bounded retries on transient errors.
        attempts = 0
        while True:
            attempts += 1
            try:
                out = await asyncio.wait_for(tool.run(args, ctx), timeout=tool.timeout_s)
                validated = tool.output_model.model_validate(
                    out.model_dump() if isinstance(out, BaseModel) else out
                )
                result = ToolResult(tool=name, ok=True, data=validated.model_dump(mode="json"),
                                    duration_ms=_ms(start), attempts=attempts)
                break
            except TransientToolError as exc:
                if attempts <= tool.max_retries:
                    await asyncio.sleep(min(0.25 * 2 ** (attempts - 1), 2.0))
                    continue
                result = _fail(name, exc.code, str(exc), start, attempts=attempts)
                break
            except ToolError as exc:
                result = _fail(name, exc.code, str(exc), start, attempts=attempts)
                break
            except TimeoutError:
                result = _fail(name, "timeout", f"Tool timed out after {tool.timeout_s:g}s.",
                               start, attempts=attempts)
                break
            except ValidationError:
                logger.exception("tool %s returned output violating its schema", name)
                result = _fail(name, "internal_error", "Tool produced an invalid result.",
                               start, attempts=attempts)
                break
            except Exception:
                logger.exception("tool %s crashed", name)
                result = _fail(name, "internal_error", "The tool failed unexpectedly.", start,
                               attempts=attempts)
                break

        log(logger, logging.INFO, "tool executed", tool=name, ok=result.ok,
            error_code=result.error.code if result.error else None,
            duration_ms=result.duration_ms, attempts=result.attempts)
        return result


def _ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _fail(name: str, code: str, message: str, start: float,
          details: list[dict[str, Any]] | None = None, attempts: int = 0) -> ToolResult:
    return ToolResult(tool=name, ok=False, error=ToolCallError(code=code, message=message,
                      details=details), duration_ms=_ms(start), attempts=attempts)


def _check_tool_contract(cls: type[AnyTool]) -> None:
    for attr in ("name", "description", "input_model", "output_model"):
        if not getattr(cls, attr, None):
            raise TypeError(f"{cls.__name__} is missing '{attr}'")
    if not cls.name.replace("_", "").isalnum() or len(cls.name) > 64:
        raise TypeError(f"invalid tool name {cls.name!r}")
    if cls.input_model.model_config.get("extra") != "forbid":
        raise TypeError(f"{cls.name}: input model must forbid extra fields")
    for fname, f in cls.input_model.model_fields.items():
        if not f.description:
            raise TypeError(f"{cls.name}: field '{fname}' needs a description")
