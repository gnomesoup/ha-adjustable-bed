"""Coordinator-owned Sleep Number comfort countdown state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Module = Literal["core_climate", "foot_warmer"]
# Existing Fuzion picker values: half an hour, then whole hours.
THERMAL_TIMER_DURATIONS = (30, *range(60, 601, 60))
FOOTWARMING_TIMER_DURATIONS = (30, *range(60, 361, 60))


def comfort_timer_durations(module: Module) -> tuple[int, ...]:
    """Return writable values, independent of the displayed countdown."""
    if module == "core_climate":
        return (0, *THERMAL_TIMER_DURATIONS)
    return FOOTWARMING_TIMER_DURATIONS


def nearest_comfort_duration(module: Module, minutes: int) -> int:
    """Round to a verified positive duration, preferring the shorter one on ties."""
    durations = (duration for duration in comfort_timer_durations(module) if duration > 0)
    return min(durations, key=lambda duration: (abs(duration - minutes), duration))


@dataclass(slots=True)
class ComfortModuleState:
    """One side/module observation and optional staged duration."""

    mode: str = "off"
    remaining_minutes: int = 0
    observed_at: float | None = None
    staged_minutes: int | None = None


class SleepNumberComfortRuntime:
    """Keep comfort timer observations independent of controller lifetimes.

    ``observe`` anchors an estimate to a successful BLE observation or write.
    Failed reads must not call it. Staged values are deliberately not overwritten
    by an off observation and are in-memory only, so a process restart never
    restores a guessed countdown.
    """

    def __init__(self) -> None:
        self._states = {
            (side, module): ComfortModuleState()
            for side in ("left", "right")
            for module in ("core_climate", "foot_warmer")
        }

    def _state(self, side: str, module: Module) -> ComfortModuleState:
        if side not in ("left", "right"):
            raise ValueError(f"Unsupported Sleep Number side: {side}")
        return self._states[(side, module)]

    def snapshot(self, side: str, module: Module, now: float) -> ComfortModuleState:
        """Return a detached state snapshot with locally estimated remaining time."""
        state = self._state(side, module)
        remaining = self.estimated_remaining(side, module, now)
        return ComfortModuleState(state.mode, remaining, state.observed_at, state.staged_minutes)

    def observe(
        self, side: str, module: Module, *, mode: str, remaining_minutes: int, now: float
    ) -> None:
        """Accept a successful readback or acknowledged write."""
        state = self._state(side, module)
        if remaining_minutes < 0:
            raise ValueError("Remaining time cannot be negative")
        state.mode = mode
        state.remaining_minutes = remaining_minutes
        state.observed_at = now
        if mode != "off":
            state.staged_minutes = None

    def stage(self, side: str, module: Module, minutes: int | None) -> None:
        """Stage a duration while off, or clear it with ``None``."""
        if minutes is not None and minutes < 0:
            raise ValueError("Staged duration cannot be negative")
        self._state(side, module).staged_minutes = minutes

    def estimated_remaining(self, side: str, module: Module, now: float) -> int:
        """Estimate a running countdown without mutating observation or mode."""
        state = self._state(side, module)
        if state.mode == "off" or state.observed_at is None:
            return 0
        elapsed = max(0.0, now - state.observed_at)
        return max(0, state.remaining_minutes - int(elapsed // 60))

    def clear(self) -> None:
        """Clear transient estimates during runtime unload."""
        for state in self._states.values():
            state.mode = "off"
            state.remaining_minutes = 0
            state.observed_at = None
            state.staged_minutes = None
