"""Idle readback uses the v5 query and paired link ownership paths."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.sleep_number.controller import SleepNumberController
from custom_components.adjustable_bed.const import (
    BED_TYPE_LINAK,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_NUMBER_MCR,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_PAIR_ID,
    CONF_PASSIVE_POSITION_RECONCILIATION,
    CONNECTION_MODE_ALWAYS,
    CONNECTION_MODE_IDLE,
    CONNECTION_MODE_RELEASE,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
)
from tests.conftest import TEST_ADDRESS, make_controller_mock


def _entry(hass, address=TEST_ADDRESS, **overrides):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: address,
            CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER,
            CONF_DISABLE_ANGLE_SENSING: False,
            CONF_CONNECTION_MODE: CONNECTION_MODE_IDLE,
            CONF_PAIR_ID: "idle-refresh-pair",
            **overrides,
        },
    )
    entry.add_to_hass(hass)
    return entry


def _serve_readback(controller, inner, *, chamber="dual"):
    controller._system_config = {
        "chamber_type": chamber,
        "articulation_enable_flag": "yes",
        "left_head_actuator": "yes",
        "left_foot_actuator": "yes",
        "right_head_actuator": "yes",
        "right_foot_actuator": "yes",
    }
    controller._notify_callback = inner._handle_position_update
    controller._heidi_states[SIDE_LEFT].present = chamber == "dual"
    controller._frosty_states[SIDE_RIGHT].present = True
    controller._footwarming_states[SIDE_LEFT].present = chamber == "dual"

    async def send(command, side, *args, **kwargs):
        match command:
            case "THMG":
                return ["heating_push_low", "21"]
            case "CLMG":
                return ["cooling_pull_high", "9"]
            case "FWTG":
                return ["medium", "12", "30"]
            case "ACTG":
                return [str({SIDE_LEFT: (17, 28), SIDE_RIGHT: (63, 74)}[side][args[0] == "foot"])]
        raise AssertionError(f"Unexpected passive read {command}")

    controller._send_bamkey_command = AsyncMock(side_effect=send)
    return controller._send_bamkey_command


@pytest.mark.parametrize("angle_sensing", [True, False])
@pytest.mark.parametrize("shared_link", [True, False])
async def test_live_readback_preserves_idle_deadline(
    hass, mock_bleak_client, angle_sensing, shared_link
):
    entry = _entry(hass, **{CONF_DISABLE_ANGLE_SENSING: not angle_sensing})
    inner = AdjustableBedCoordinator(hass, entry)
    pair = SingleAddressPairedCoordinator(hass, entry, inner) if shared_link else None
    controller = SleepNumberController(inner)
    send = _serve_readback(controller, inner)
    inner._controller = controller
    inner._client = mock_bleak_client
    inner._link_ready = True
    inner._reset_disconnect_timer()
    timer = inner._disconnect_timer
    deadline = inner._idle_deadline
    inner._refresh_passive_position_reconciliation_schedule()

    with patch.object(inner, "async_ensure_connected", new=AsyncMock()) as connect:
        await inner.async_reconcile_positions()
        connect.assert_not_awaited()

    assert inner._disconnect_timer is timer
    assert inner._idle_deadline == deadline
    assert inner.controller_state["thermal_mode_left"] == "heating_push_low"
    assert inner.controller_state["thermal_preset_right"] == "high"
    assert inner.controller_state["thermal_remaining_time_minutes_left"] == 21
    assert inner.controller_state["footwarming_level_left"] == "medium"
    assert inner.controller_state["footwarming_remaining_time_minutes_left"] == 12
    positions = [call.args[1] for call in send.await_args_list if call.args[0] == "ACTG"]
    if not angle_sensing:
        assert not positions
    elif pair is not None:
        assert positions == [SIDE_LEFT, SIDE_LEFT, SIDE_RIGHT, SIDE_RIGHT]
        assert pair.children[SIDE_LEFT].position_data == {"back": 17.0, "legs": 28.0}
        assert pair.children[SIDE_RIGHT].position_data == {"back": 63.0, "legs": 74.0}
    else:
        assert positions == [SIDE_LEFT, SIDE_LEFT]
        assert inner.position_data == {"back": 17.0, "legs": 28.0}


async def test_cold_shared_link_uses_one_poll_and_skips_reconnect_hydration(
    hass, mock_coordinator_connected, mock_bleak_client
):
    entry = _entry(hass)
    inner = AdjustableBedCoordinator(hass, entry)
    pair = SingleAddressPairedCoordinator(hass, entry, inner)
    queries = []

    async def seed(controller):
        queries.append(_serve_readback(controller, inner))

    with (
        patch.object(SleepNumberController, "query_config", seed),
        patch.object(inner, "_async_record_verified_bond", AsyncMock(return_value=True)),
        patch.object(inner, "_should_refresh_readable_light_state", return_value=False),
    ):
        await pair.async_connect()
        if pair._single_position_hydration_task is not None:
            await pair._single_position_hydration_task
        scheduled = inner._passive_position_reconciliation_task
        assert scheduled is not None
        assert inner._passive_position_reconciliation_interval_s == 300
        await pair.async_disconnect("idle_timeout")
        assert not inner.is_connected
        mock_bleak_client.is_connected = True

        before = hass.loop.time()
        await inner.async_reconcile_positions()

    assert len(queries) == 2  # Initial connection and one idle reconnect.
    assert [call.args[0] for call in queries[1].await_args_list] == [
        "THMG", "FWTG", "CLMG", "ACTG", "ACTG", "ACTG", "ACTG"
    ]
    assert inner._passive_position_reconciliation_task is scheduled
    assert inner._position_hydration_task is None
    assert pair._single_position_hydration_task is None
    assert inner._idle_deadline is not None
    assert before < inner._idle_deadline <= hass.loop.time() + 1
    await pair.async_shutdown()


async def test_partial_shared_link_position_failure_keeps_last_known_state(hass):
    entry = _entry(hass)
    inner = AdjustableBedCoordinator(hass, entry)
    pair = SingleAddressPairedCoordinator(hass, entry, inner)
    controller = SleepNumberController(inner)
    readback = _serve_readback(controller, inner)
    send = readback.side_effect

    for name, value in (("right_back", 10), ("right_legs", 20)):
        inner._handle_position_update(name, value)

    async def fail_right(command, side, *args, **kwargs):
        if command == "ACTG" and side == SIDE_RIGHT:
            raise ConnectionError("no right-side reply")
        return await send(command, side, *args, **kwargs)

    readback.side_effect = fail_right
    with pytest.raises(ConnectionError, match="no right-side reply"):
        await controller.async_refresh_passive_state()
    assert pair.children[SIDE_LEFT].position_data == {"back": 17.0, "legs": 28.0}
    assert pair.children[SIDE_RIGHT].position_data == {"back": 10.0, "legs": 20.0}
    await pair.async_shutdown()


async def test_two_address_refresh_uses_the_configured_wire_side(hass, mock_bleak_client):
    left = AdjustableBedCoordinator(hass, _entry(hass))
    right = AdjustableBedCoordinator(hass, _entry(hass, address="AA:BB:CC:DD:EE:01"))
    pair = PairedBedCoordinator(hass, left.entry, {SIDE_LEFT: left, SIDE_RIGHT: right})
    controller = SleepNumberController(right)
    send = _serve_readback(controller, right)
    right._controller = controller
    right._client = mock_bleak_client
    right._link_ready = True
    right._refresh_passive_position_reconciliation_schedule()

    await right.async_reconcile_positions()
    assert right.position_data == {"back": 17.0, "legs": 28.0}
    assert [call.args[1] for call in send.await_args_list if call.args[0] == "ACTG"] == [
        SIDE_LEFT, SIDE_LEFT
    ]
    assert not left.position_data
    await pair.async_shutdown()


async def test_rejected_cold_poll_does_not_take_over_a_new_live_timer(hass, mock_bleak_client):
    inner = AdjustableBedCoordinator(hass, _entry(hass))
    inner._passive_position_reconciliation_interval_s = 300
    inner._passive_state_refresh_supported = True
    query = inner.async_execute_controller_query
    timer = None

    async def intervening_connect(*args, **kwargs):
        nonlocal timer
        inner._client = mock_bleak_client
        inner._controller = make_controller_mock()
        inner._link_ready = True
        inner._position_connection_generation += 1
        inner._reset_disconnect_timer()
        timer = inner._disconnect_timer
        await query(*args, **kwargs)

    with patch.object(inner, "async_execute_controller_query", intervening_connect):
        await inner.async_reconcile_positions()
    assert timer is not None
    assert inner._disconnect_timer is timer


@pytest.mark.parametrize("mode", [PAIR_CONNECTION_MODE_CONCURRENT, PAIR_CONNECTION_MODE_SEQUENTIAL])
async def test_pair_arbitrates_poll_and_gives_commands_priority(hass, mock_bleak_client, mode):
    entry = _entry(hass)
    left = AdjustableBedCoordinator(hass, entry)
    right = AdjustableBedCoordinator(hass, _entry(hass, address="AA:BB:CC:DD:EE:01"))
    pair = PairedBedCoordinator(hass, entry, {SIDE_LEFT: left, SIDE_RIGHT: right}, connection_mode=mode)
    read_started = asyncio.Event()

    async def wait_for_preemption():
        read_started.set()
        await asyncio.Future()

    left._controller = make_controller_mock(
        passive_state_refresh_interval=300.0,
        async_refresh_passive_state=AsyncMock(side_effect=wait_for_preemption),
    )
    left._client = mock_bleak_client
    left._link_ready = True
    left._refresh_passive_position_reconciliation_schedule()
    right._passive_position_reconciliation_interval_s = 300
    if mode == PAIR_CONNECTION_MODE_SEQUENTIAL:
        with patch.object(right, "async_execute_controller_query", new=AsyncMock()) as query:
            await right.async_reconcile_positions()
            query.assert_not_awaited()  # Polling never evicts the connected left receiver.

    task = asyncio.create_task(left.async_reconcile_positions())
    async with asyncio.timeout(3):
        await read_started.wait()
        child = right if mode == PAIR_CONNECTION_MODE_SEQUENTIAL else left
        side = SIDE_RIGHT if child is right else SIDE_LEFT
        topology = pair._topology
        with patch.object(topology, "_run_cycle" if child is right else "run", new=AsyncMock()):
            await pair.async_execute_controller_command(AsyncMock(), side=side, cancel_running=False)
        await task  # Admission cancels the read, not the periodic scheduler.
    assert not pair._active_passive_reads
    assert not left._passive_position_reconciliation_task.done()


@pytest.mark.parametrize(
    ("bed_type", "mode", "toggle", "angle_disabled", "expected"),
    [
        (BED_TYPE_SLEEP_NUMBER, CONNECTION_MODE_IDLE, None, True, 300),
        (BED_TYPE_SLEEP_NUMBER, CONNECTION_MODE_ALWAYS, None, False, 300),
        (BED_TYPE_SLEEP_NUMBER, CONNECTION_MODE_IDLE, False, False, None),
        (BED_TYPE_SLEEP_NUMBER, CONNECTION_MODE_RELEASE, True, False, None),
        (BED_TYPE_SLEEP_NUMBER_MCR, CONNECTION_MODE_IDLE, None, False, None),
        (BED_TYPE_LINAK, CONNECTION_MODE_IDLE, None, False, 120),
        (BED_TYPE_LINAK, CONNECTION_MODE_IDLE, None, True, None),
    ],
)
async def test_idle_refresh_defaults_and_overrides(hass, bed_type, mode, toggle, angle_disabled, expected):
    options = {CONF_PASSIVE_POSITION_RECONCILIATION: toggle} if toggle is not None else {}
    inner = AdjustableBedCoordinator(
        hass,
        _entry(hass, **{
            CONF_BED_TYPE: bed_type,
            CONF_CONNECTION_MODE: mode,
            CONF_DISABLE_ANGLE_SENSING: angle_disabled,
            **options,
        }),
    )
    inner._controller = (
        SleepNumberController(inner) if bed_type == BED_TYPE_SLEEP_NUMBER
        else make_controller_mock(passive_position_reconciliation_interval=120.0)
    )
    inner._refresh_passive_position_reconciliation_schedule()
    assert inner._passive_position_reconciliation_interval_s == expected
