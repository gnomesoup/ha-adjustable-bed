"""Tests for coordinator-independent Fuzion comfort countdown semantics."""

from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from homeassistant.components.number import NumberMode
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import Entity

from custom_components.adjustable_bed.beds.sleep_number.comfort import (
    SleepNumberComfortRuntime,
)
from custom_components.adjustable_bed.beds.sleep_number.controller import SleepNumberController
from custom_components.adjustable_bed.number import AdjustableBedSleepNumberComfortTimerNumber


def test_countdown_uses_monotonic_observation_and_stops_at_zero() -> None:
    runtime = SleepNumberComfortRuntime()
    runtime.observe("left", "core_climate", mode="heating_push_low", remaining_minutes=31, now=10)

    assert runtime.estimated_remaining("left", "core_climate", 10) == 31
    assert runtime.estimated_remaining("left", "core_climate", 70) == 30
    assert runtime.estimated_remaining("left", "core_climate", 10 + 31 * 60) == 0
    assert runtime.snapshot("left", "core_climate", 10 + 31 * 60).mode == "heating_push_low"


def test_off_observation_keeps_staged_duration_and_module_side_isolation() -> None:
    runtime = SleepNumberComfortRuntime()
    runtime.stage("left", "foot_warmer", 120)
    runtime.observe("left", "foot_warmer", mode="off", remaining_minutes=0, now=20)

    state = runtime.snapshot("left", "foot_warmer", 20)
    assert state.staged_minutes == 120
    assert state.mode == "off"
    assert runtime.snapshot("right", "foot_warmer", 20).staged_minutes is None
    assert runtime.snapshot("left", "core_climate", 20).staged_minutes is None


def test_failed_read_does_not_reconcile_runtime_state() -> None:
    runtime = SleepNumberComfortRuntime()
    runtime.observe("right", "core_climate", mode="cooling_pull_high", remaining_minutes=80, now=5)
    before = runtime.snapshot("right", "core_climate", 35)

    # A failed read is represented by not calling observe().
    after = runtime.snapshot("right", "core_climate", 35)
    assert after == before
    assert after.mode == "cooling_pull_high"
    assert after.remaining_minutes == 80


async def test_timer_rejects_unverified_duration_before_read_or_write() -> None:
    coordinator = MagicMock()
    coordinator.sleep_number_comfort_runtime = SleepNumberComfortRuntime()
    controller = SleepNumberController(coordinator)
    controller._heidi_states["left"].present = True
    controller.read_thermal_state_for_side = AsyncMock()

    with pytest.raises(ValueError, match="verified Sleep Number duration"):
        await controller.set_comfort_timer_for_side("core_climate", "left", 29)

    controller.read_thermal_state_for_side.assert_not_awaited()


@pytest.mark.parametrize(("remaining", "expected"), [(1, 30), (29, 30), (45, 30), (46, 60), (60, 60)])
async def test_active_core_level_edit_rounds_to_nearest_allowed_duration(remaining, expected) -> None:
    controller = SleepNumberController(MagicMock())
    controller._heidi_states["left"].present = True
    controller.read_thermal_state_for_side = AsyncMock(return_value={
        "mode": "heating_push_low", "remaining_time_minutes": remaining,
    })
    controller._send_heidi_mode_for_side = AsyncMock()

    await controller.set_comfort_mode_for_side("core_climate", "left", "heating_high")

    controller._send_heidi_mode_for_side.assert_awaited_once_with(
        "left", "heating_push_high", timer_minutes=expected
    )


async def test_core_climate_selector_rejects_boost_without_contacting_the_bed() -> None:
    controller = SleepNumberController(MagicMock())
    controller._heidi_states["left"].present = True
    controller.read_thermal_state_for_side = AsyncMock()
    controller._send_heidi_mode_for_side = AsyncMock()

    with pytest.raises(ValueError, match="Unsupported core climate mode: boost"):
        await controller.set_comfort_mode_for_side("core_climate", "left", "boost")

    controller.read_thermal_state_for_side.assert_not_awaited()
    controller._send_heidi_mode_for_side.assert_not_awaited()


async def test_active_foot_warmer_level_edit_rounds_with_its_own_duration_limit() -> None:
    controller = SleepNumberController(MagicMock())
    controller._footwarming_states["right"].present = True
    controller.read_footwarming_state_for_side = AsyncMock(return_value={
        "level": "low", "remaining_time_minutes": 390,
    })
    controller._send_footwarming_settings_for_side = AsyncMock()

    await controller.set_comfort_mode_for_side("foot_warmer", "right", "high")

    controller._send_footwarming_settings_for_side.assert_awaited_once_with(
        "right", "high", timer_minutes=360
    )


async def test_active_level_edit_does_not_restart_at_zero() -> None:
    controller = SleepNumberController(MagicMock())
    controller._heidi_states["left"].present = True
    controller.read_thermal_state_for_side = AsyncMock(return_value={
        "mode": "heating_push_low", "remaining_time_minutes": 0,
    })
    controller._send_heidi_mode_for_side = AsyncMock()

    with pytest.raises(ValueError, match="no time remaining"):
        await controller.set_comfort_mode_for_side("core_climate", "left", "heating_high")

    controller._send_heidi_mode_for_side.assert_not_awaited()


@pytest.mark.parametrize(
    ("module", "minimum", "maximum", "selected", "expected"),
    [
        ("core_climate", 0, 600, 0, 0),
        ("core_climate", 0, 600, 90, 60),
        ("foot_warmer", 30, 360, 91, 120),
        ("foot_warmer", 30, 360, 360, 360),
        ("foot_warmer", 30, 360, 0, None),
        ("core_climate", 0, 600, 630, None),
    ],
)
async def test_timer_slider_writes_supported_durations(module, minimum, maximum, selected, expected):
    runtime = MagicMock()
    runtime.controller_side = None
    controller = SleepNumberController(runtime)
    controller.set_comfort_timer_for_side = AsyncMock()

    async def execute(command):
        await command(controller)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    timer = AdjustableBedSleepNumberComfortTimerNumber(
        runtime, module, "left", f"{module}_timer", minimum, maximum
    )

    assert timer.mode == NumberMode.SLIDER
    assert timer.native_step == 30
    if expected is None:
        with pytest.raises(ServiceValidationError):
            await timer.async_set_native_value(selected)
        runtime.async_execute_controller_command.assert_not_awaited()
    else:
        await timer.async_set_native_value(selected)
        controller.set_comfort_timer_for_side.assert_awaited_once_with(module, "left", expected)


def test_number_publishes_countdown_to_zero_without_bluetooth(monkeypatch) -> None:
    runtime = MagicMock()
    runtime.sleep_number_comfort_runtime = SleepNumberComfortRuntime()
    runtime.controller_side = None
    timer = AdjustableBedSleepNumberComfortTimerNumber(
        runtime, "foot_warmer", "left", "foot_warmer_timer", 30, 360
    )
    timer.hass = MagicMock()
    timer.hass.loop.time.return_value = 100
    write_state = Mock()
    monkeypatch.setattr(Entity, "async_write_ha_state", write_state)

    runtime.sleep_number_comfort_runtime.observe(
        "left", "foot_warmer", mode="low", remaining_minutes=2, now=100
    )
    assert timer.native_value == 2
    timer._schedule_tick()
    timer.hass.loop.call_later.assert_called_once_with(60, timer._update_countdown)

    for now, remaining in ((160, 1), (220, 0)):
        timer.hass.loop.time.return_value = now
        timer._update_countdown()
        assert timer.native_value == remaining
    assert write_state.call_count == 2
    assert timer.hass.loop.call_later.call_count == 2
    assert timer._tick is None
    runtime.async_execute_controller_command.assert_not_called()
    assert runtime.sleep_number_comfort_runtime.snapshot("left", "foot_warmer", 220).mode == "low"


def test_runtime_rejects_invalid_side_and_negative_values() -> None:
    runtime = SleepNumberComfortRuntime()
    with pytest.raises(ValueError):
        runtime.snapshot("center", "core_climate", 0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        runtime.stage("left", "foot_warmer", -1)
    with pytest.raises(ValueError):
        runtime.observe("left", "core_climate", mode="off", remaining_minutes=-1, now=0)
