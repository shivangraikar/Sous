"""Per-user, in-process state machine.

Hackathon-grade — fine for a single FastAPI worker. For multi-worker, swap the
dict for HydraDB or Redis without changing the call sites.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Stage(str, Enum):
    NEW = "new"
    ONBOARDED = "onboarded"
    AWAITING_PICK = "awaiting_pick"
    COOKING = "cooking"


@dataclass
class UserState:
    stage: Stage = Stage.NEW
    last_suggestions: list[dict[str, Any]] = field(default_factory=list)
    active_recipe: dict[str, Any] | None = None


_states: dict[str, UserState] = {}


def get(phone: str) -> UserState:
    st = _states.get(phone)
    if st is None:
        st = UserState()
        _states[phone] = st
    return st


def set_stage(phone: str, stage: Stage) -> None:
    get(phone).stage = stage


def all_phones() -> list[str]:
    return list(_states.keys())
