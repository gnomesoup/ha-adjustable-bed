# Sleep Number Fuzion idle refresh for v5

This patch lets Home Assistant catch up when the SleepIQ app or physical remote changes
the bed. It applies to Fuzion beds, including Climate 360, and does not change Sleep
Number MCR. It reuses the existing Bluetooth reads. The [comfort controls
guide][comfort] explains how the new selectors and timer numbers use those readings.

## Configure it

Open the integration's **Configure** menu, then **Change settings**:

- **Refresh bed state while idle** is on by default for Fuzion. An explicit off setting
  is preserved. Linak still refreshes only positions.
- Set **Bluetooth connection** to **Stay connected for a while**. **Release right after
  each command** intentionally disables idle polling. **Always stay connected** also
  permits polling, but the bed's single Bluetooth connection can block the SleepIQ app.
- Turning **Read bed position** off skips idle position reads without disabling climate
  or footwarming readback.

## What to expect

Home Assistant checks supported climate and footwarming modes, presets and remaining run
times, plus measured positions if enabled. It uses the existing entities and reads each
supported side on a shared Bluetooth address. Firmness, lighting and occupancy are not
part of this refresh.

A pass is scheduled about every five minutes. Bluetooth setup, a busy receiver or a long
**Seconds to stay connected** setting can make updates take longer. An existing
connection keeps its original idle deadline. A connection opened only for a Fuzion poll
normally releases about one second after the read finishes.

## Verify on your bed

Back up Home Assistant before replacing the integration. This port is based on v5.0.1,
which requires Home Assistant 2026.11.0 or newer. See the
[v5 breaking changes](../V5_BREAKING_CHANGES.md) before upgrading from v4.

Change the climate or footwarming setting in SleepIQ, then close the app so it releases
Bluetooth. Without sending a Home Assistant command or restarting, wait for the next
idle check and look for the new setting. To check paired position feedback, move each
side separately with the remote and confirm that Home Assistant updates only the side
that moved. The v5 port has automated coverage but has not been tested on a physical
bed.

[comfort]: sleep-number-comfort-controls.md
