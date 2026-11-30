# Sleep Number Fuzion comfort controls

The Adjustable Bed integration uses Bluetooth to expose Core Climate and Foot Warmer
controls for Sleep Number Fuzion. They use the same Home Assistant entity types as
SleepIQ, but do not require the cloud integration. Controls appear only for supported
modules and sides. Sleep Number MCR is unchanged.

- **Core Climate** is a selector for Off and the available heating and cooling levels.
  Cooling-only hardware does not offer heating. Heidi also offers Boost, a separate
  high-cooling mode (`cooling_push_high`), not the regular High cooling setting
  (`cooling_pull_high`). Boost uses the same Core Climate Timer.
- **Foot Warmer** is a selector for Off, Low, Medium, and High.
- **Core Climate Timer** and **Foot Warmer Timer** are number sliders in minutes.
  Editing a running timer changes its remaining duration. Editing a timer while Off
  prepares the next run without turning the module on.

The countdown updates once a minute using the last successful read or acknowledged
write. A tick does not open Bluetooth. The next successful read corrects the countdown
if the setting changed in SleepIQ or on the remote. At estimated zero, the selector
keeps the last reported mode until a read or an acknowledged Off command confirms it.
See [idle refresh][idle-refresh] to enable syncing after external changes.

Timer sliders still report the exact remaining minutes. The sliders adjust in 30-minute
steps, but Bluetooth accepts the existing presets: 30 or 60 minutes, then whole hours up
to 10 hours for Core Climate and 6 hours for Foot Warmer. A slider edit rounds to the
nearest supported duration, with ties rounded down. Selecting 0 on Core Climate turns it
off or clears a staged duration. When you change levels during a run, the remaining time
rounds to the nearest supported positive duration the same way. For example, 29 minutes
becomes 30 and 45 becomes 30. This may shorten or extend the run. If the bed reports
zero remaining, a level change won't restart it; set a new timer first.

## Upgrade and rollback

The old Fuzion `climate` entities and timer `select` entities are replaced by new
`select` and `number` entities. No re-pairing is needed. Home Assistant Repairs can flag
automations and scripts that reference a retired entity. Update those references,
dashboard cards with hard-coded IDs, and any conditions that check the old states.

Use `select.select_option` for the mode and `number.set_value` for the timer. For
example, a Core Climate automation that used the `heat` HVAC mode and the `medium`
preset should now select `heating_medium`. Use the entity IDs shown on the device page;
paired Comfort controls have distinct IDs for each supported side.

Back up Home Assistant before upgrading. To roll back after entity replacement, restore
that backup along with the previous integration version. Reinstalling the older files
alone does not restore retired registry entries or references.

[idle-refresh]: sleep-number-idle-refresh.md
