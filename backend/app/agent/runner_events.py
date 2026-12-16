from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentEvent:
    # public: meta | token | tool_start | tool_end | done | error
    # internal (engine -> runner only): usage | finish
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def sse(self) -> str:
        return f"event: {self.type}\ndata: {json.dumps(self.data, ensure_ascii=False)}\n\n"
