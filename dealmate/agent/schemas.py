"""What the model may say each turn."""
from typing import Any

from pydantic import BaseModel, Field


class Action(BaseModel):
    """One step: a tool to call, or "finish" with the conclusion in args."""
    action: str
    reason: str = ""
    args: dict[str, Any] = Field(default_factory=dict)
