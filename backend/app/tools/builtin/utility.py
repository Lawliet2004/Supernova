"""Local utility tools: current time and a safe calculator."""

from __future__ import annotations

import ast
import math
import operator
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from app.tools.base import Tool, ToolContext, ToolError, ToolInput, ToolOutput


# ------------------------------------------------------------------------------ time
class CurrentTimeInput(ToolInput):
    timezone: str = Field(
        default="UTC", max_length=64,
        description="IANA time zone, e.g. 'Asia/Kolkata' or 'Europe/London'. Defaults to UTC.",
    )


class CurrentTimeOutput(ToolOutput):
    timezone: str
    iso: str
    date: str
    time: str
    weekday: str


class CurrentTimeTool(Tool[CurrentTimeInput, CurrentTimeOutput]):
    name = "get_current_time"
    description = "Get the current date and time in a given IANA time zone."
    input_model = CurrentTimeInput
    output_model = CurrentTimeOutput
    timeout_s = 2.0

    async def run(self, args: CurrentTimeInput, ctx: ToolContext) -> CurrentTimeOutput:
        try:
            tz = ZoneInfo(args.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ToolError(f"Unknown time zone '{args.timezone}'. Use an IANA name like "
                            "'America/New_York'.", code="invalid_arguments") from exc
        now = datetime.now(tz)
        return CurrentTimeOutput(timezone=args.timezone, iso=now.isoformat(timespec="seconds"),
                                 date=now.date().isoformat(), time=now.strftime("%H:%M"),
                                 weekday=now.strftime("%A"))


# ------------------------------------------------------------------------ calculator
_BIN: dict[type[ast.operator], Any] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY: dict[type[ast.unaryop], Any] = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS: dict[str, Any] = {
    "sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "abs": abs,
    "round": lambda x, nd=0: round(x, int(nd)),
    "min": min, "max": max, "floor": math.floor, "ceil": math.ceil,
}
_CONSTS = {"pi": math.pi, "e": math.e}
_MAX_MAGNITUDE = 1e100


def safe_eval(expr: str) -> float:
    """Evaluate arithmetic without ``eval``. Only numbers, operators and whitelisted calls."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ToolError("Expression is not valid arithmetic.", code="invalid_arguments") from exc

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            assert isinstance(node.value, int | float)
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in _CONSTS:
            return _CONSTS[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1e10):
                raise ToolError("Exponent too large.", code="out_of_range")
            result = _BIN[type(node.op)](left, right)
        elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            result = _UNARY[type(node.op)](ev(node.operand))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id in _FUNCS and not node.keywords and len(node.args) <= 4):
            result = _FUNCS[node.func.id](*[ev(a) for a in node.args])
        else:
            raise ToolError("Only numbers, + - * / // % **, parentheses and "
                            f"{', '.join(sorted(_FUNCS))} are allowed.", code="invalid_arguments")
        if isinstance(result, complex) or abs(result) > _MAX_MAGNITUDE:
            raise ToolError("Result is out of range.", code="out_of_range")
        return float(result)

    try:
        return ev(tree)
    except ZeroDivisionError as exc:
        raise ToolError("Division by zero.", code="invalid_arguments") from exc
    except (ValueError, OverflowError) as exc:
        raise ToolError(f"Math error: {exc}", code="invalid_arguments") from exc
    except TypeError as exc:
        raise ToolError("Wrong number of arguments to a function.",
                        code="invalid_arguments") from exc


class CalculatorInput(ToolInput):
    expression: str = Field(
        min_length=1, max_length=200,
        description="Arithmetic expression, e.g. '(1200 * 12) / 0.8' or 'sqrt(2) * pi'.",
    )


class CalculatorOutput(ToolOutput):
    expression: str
    result: float


class CalculatorTool(Tool[CalculatorInput, CalculatorOutput]):
    name = "calculator"
    description = ("Evaluate an arithmetic expression exactly. Use for any non-trivial math "
                   "instead of computing in your head.")
    input_model = CalculatorInput
    output_model = CalculatorOutput
    timeout_s = 2.0

    async def run(self, args: CalculatorInput, ctx: ToolContext) -> CalculatorOutput:
        return CalculatorOutput(expression=args.expression, result=safe_eval(args.expression))
