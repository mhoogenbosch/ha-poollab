# PoolLab Local: functional specification

This is about the PoolLab 1.0. What is different for the PoolLab 2.0 is in [SPEC-2.0.md](SPEC-2.0.md).

Describes what the integration does, not how the code is written. Sources: the manufacturer's
"PoolLab 1.0 Bluetooth API, Interface Documentation" version 2 (https://poollab.org/static/api/BLE.pdf,
below: "API doc"), the user manual, and our own measurements on a real PoolLab 1.0.

**Origin.** Version 3.0.0 was written from the API doc and this specification, without consulting the code
of existing PoolLab integrations. The specification itself was written with knowledge of how the earlier
version of this integration behaved. It describes that behaviour where existing installations depend on it,
such as unique IDs, options and attributes, so that they can upgrade and keep their history.

## 1. Purpose and scope

- Home Assistant custom integration for the PoolLab 1.0 water tester (Water-i.d. GmbH) over Bluetooth LE.
  Local only: no cloud, no account.
- Domain `poollab_local`, name "PoolLab Local", MIT license, category `water.pools_spas`.
- The device is off most of the time, stays on for about 300 s, and accepts one connection at a time
  (shared with the maker's LabCOM app). So there is no polling: it is read when asked.

## 2. Compatibility (existing installations must keep their history)

- Config entry: version 1, unique ID = the Bluetooth address in upper case with colons,
  `entry.data = {"address": <address>}`, title "PoolLab" or the advertised name.
- Options: `{"targets": {<key>: [low, high]}}`, keys in section 9. May be missing or empty.
  A stored range that is not two finite numbers with the first below the second gives the default for that key.
- Device registry: identifier `(poollab_local, <address>)`, connection `(bluetooth, <address>)`,
  name "PoolLab", manufacturer "Water-i.d.", model from the OEM table, sw_version = firmware number.
- Entity unique IDs and translation keys exactly as in section 6. Attribute keys and values too.

## 3. Protocol

Taken from the API doc; it is leading for framing and layouts. In short:

- Service `a7ee04a9-507b-4910-a528-b619d5501924`; CommandMOSI (write) `91bfa536-3036-4901-8813-3635fced7b90`;
  CommandMISO (read) `2ff18b59-195d-4ee1-b78c-0cbde3eff9c2`; MISO_Signal (notify) `c2296c06-c7e0-4657-b42e-c8330826454c`.
- Never pair or bond. Enable notifications at every connection.
- Exchange: write `AB`, 16-bit command ID, parameters (little-endian). The whole frame is at most 128 bytes;
  send short frames (7 bytes is enough), unused bytes are zero. Then wait for a notification (its content means nothing); read the 250-byte response.
- RESET_DEVICE and SLEEP_DEVICE give no response and drop the connection. A write error or a lost
  connection right after sending them is expected and counts as success. Failing to connect does not.
- 0x000A returns the unit mode in B1. 0x000B (set) returns B1 = 0x00, so its response holds no usable
  result code. The mode read back is the one in use, which is the old one until the device restarts (see below).
- A response does not tell which command it answers. After a timeout the answer can still come and would be
  taken for that of the next command, so nothing more is sent on that connection.
- SET_TIME and RESET_MEASURES: result code 0x02 means refused: a translated error and no read afterwards.
- Any other code than 0x01 and 0x02 is not documented, so the outcome is unknown. It is logged as a warning with
  the code, the read that follows is done to show the real state, and the user gets an error that says
  the outcome is unknown, not that nothing changed.
- Contrast up/down: result code 0x02 means "already at the limit". That is a normal outcome, not an error.
  Only 0x02 means this; an undocumented code is treated as above, but without a read, which does not tell the contrast.
- A response that is too short or lacks the preamble is a failed read.

Facts the API doc does not state, found on hardware:

- The device has no time zone. Its "Unix time" is **local wall-clock time encoded as if it were UTC**.
  Convert with the Home Assistant time zone in both directions (reading and SET_TIME), DST included.
- Times can hold garbage. A device time or record time before 2015-01-01 or more than 366 days after now
  is "unknown". It must never abort a read.
- The hour that occurs twice in autumn: records take the first occurrence; clock drift takes the one nearest to now.
- Overrange results carry the value `0.0`, just like underrange. The number means nothing.
- Records can hold a non-finite float. Skip those.

Seen on one PoolLab 1.0 with firmware 80, through ESPHome proxies (2026-12-31, version 3.0.0). The shared
connection of 3.0.1 (section 4) was seen to work with SET_TIME on the same device; the second attempt has not been
needed on a device yet. Weak batteries may have played a part:

- SET_UNIT is answered, but GET_PPM_MGL and the display keep the old unit, also on later connections. After
  RESET_DEVICE both have the new one. The same in both directions. Switching off and on was not tested.
- After RESET_DEVICE the clock was back at about the moment of the last SET_TIME (about 7.5 minutes; seen at both restarts).
- After RESET_DEVICE a measurement of about a minute old was gone: the count went from 13 to 12, and the next
  measurement got the same result ID (seen once).
- An operation seconds after the previous one can fail after connecting, with `Bluetooth GATT Error ... error=133`
  (seen twice). Trying again seconds later worked.

## 4. Reading

- A read = connect, GET_INFO, GET_MEASURES for the stored results, GET_PPM_MGL, disconnect.
  GET_PPM_MGL comes last, because after a timeout nothing more can be sent. A read after an action
  uses the same connection, provided that the action got a normal answer.
- Number of half cells to fetch: ceil(count / 8), at most 32, none when the count is 0. (The API doc's
  `1 + count / 8` reads one empty half too many at multiples of 8; this is deliberate.)
- What the device does beyond 256 results is not documented; the cap of 32 half cells is all we do.
- A record is empty when all 16 bytes are zero.
- A failure of GET_PPM_MGL alone does not fail the read; the unit is then unknown for this read.
- A second attempt, once, on a new connection after a pause of 2 s, for every operation:
  - after a failure before the first command was written on that connection (connecting, notifications);
  - after a radio error while only reading is left to do: a read, or the read after an action. Not after a
    timeout or an invalid answer, because those are no passing radio problem.
  - Never for an action whose write was started: the device may have carried it out.
  - Not when the device is no longer seen, or when the time limit leaves no room.
  - The first failure goes to the debug log only.
- When only the read after an action fails, the action did succeed: a WARNING, no error for the user.
- Never more than one connection. Overlapping requests wait their turn.
- Always disconnect, also after an error or cancellation.
- Time limits: 20 s per command, 5 s for GET_PPM_MGL, 45 s and two attempts for connecting, 90 s for a whole
  operation, both attempts and the read after an action included. A read gets 5 s more per half cell, up to 240 s in all. Disconnecting may take another 10 s.
  On a timeout: an error, no hanging task. When less than 5 s is left after the last result, GET_PPM_MGL is
  skipped and the unit is unknown, so that the limit never costs results that were already read.
- No automatic interval. Reads happen (a) at startup, only when the device is advertising at that
  moment; otherwise skip silently (debug log), (b) with the *Fetch now* button, (c) after *Set clock*,
  *Unit* and *Erase memory* succeed, over the same connection.
- Setup must succeed when the device is off, without an error in the log and without a retry loop.
- A failed read keeps the previous data and logs one WARNING, no ERROR and no traceback. The text tells
  "not seen by any Bluetooth adapter or proxy" apart from "connected, but no answer". Mind that
  `DataUpdateCoordinator` logs a first failed refresh at ERROR; do not send read failures through it.
- A type that is absent from a successful read (for instance after *Erase memory*) keeps its last value
  and attributes.

### From records to values

Per measurement type, take the newest record. Newest goes by result ID, within one read only: a is newer
than b when (a - b) mod 65536 < 32768. Never compare with IDs from an earlier read, since erasing resets the counter.

- `ok` (0): usable value, stored unrounded.
- `under_range` (1): not used as a value. Kept as "skipped reading".
- `over_range` (2): value becomes the top of the measuring range (section 8) and is marked as a minimum.
  Without a known range: skipped.
- Unknown status: skipped, reported as `unknown`.

So each type can have a value (newest usable) and a skipped reading (newest unusable). A skipped reading
is only shown when it is newer than the value, by the same rule, or when there is no value.

## 5. Setup and options

- Discovery by service UUID, or local name `PoolLab*`; one confirmation step.
- Manual: pick from the discovered, not yet configured devices. None found: abort with an explanation
  (switch it on, bring it in range, it turns off after about 5 minutes).
- Options: minimum and maximum per parameter in section 9. Minimum must be below maximum, with an error
  at that field, keeping what the user typed. Saving reloads the entry. Emptying is not possible.

## 6. Entities

All entities have `has_entity_name`. Names in English and Dutch from translation files; UI texts too.
"Diag" = diagnostic category. "Off" = disabled by default. `<a>` = address.

**Every entity is always available**, buttons and select included, whatever the last read did. An automation
presses *Fetch now* after the device was off for days; that must work.

### Buttons

| Key | Unique ID | Name (en / nl) | Notes |
|---|---|---|---|
| fetch_now | `<a>_refresh_button` | Fetch now / Nu ophalen | read; a failure is logged, the press itself does not raise |
| set_clock | `<a>_set_time_button` | Set clock / Klok gelijkzetten | SET_TIME, then read. Config category |
| sleep | `<a>_sleep_button` | Sleep / Slaapstand | Config category |
| restart | `<a>_restart_button` | Restart / Herstarten | device class restart. Config category. Can lose the latest result and set the clock back (section 3), so the README says to fetch first and set the clock afterwards |
| contrast_up | `<a>_contrast_up` | Contrast up / Contrast omhoog | Config category |
| contrast_down | `<a>_contrast_down` | Contrast down / Contrast omlaag | Config category |
| erase_memory | `<a>_erase_memory` | Erase memory / Geheugen wissen | Off, config category, cannot be undone |

Buttons other than fetch_now raise a translated error for the user when they fail. `str()` of that error is the
translated text as well, since that is what the API of Home Assistant returns; the technical detail is logged,
as one WARNING per failure.

### Select

`unit_mode`, `<a>_unit_mode`, Unit / Eenheid, options `ppm` and `mg/L`, config category. Unknown until read.
Only the display of the device changes; sensors always use ppm.

The state is the unit that the device reports. After a choice the tested device kept the old unit until it restarted
(section 3). That is no error. Attribute `unit_after_restart`: the chosen unit, as long as the device does not
report it; left out otherwise. It is gone as soon as a read reports that unit, or when the unit in use is
chosen again. It is not kept across a restart of Home Assistant. The integration never restarts the device by itself.

### Sensors

| Key | Unique ID | Name (en / nl) | Details |
|---|---|---|---|
| battery | `<a>_battery` | Battery / Batterij | %, battery, measurement, diag, restored |
| last_measurement | `<a>_last_measurement` | Last measurement / Laatste meting | timestamp of the newest usable or skipped record with a known time, restored |
| signal_strength | `<a>_signal_strength` | Signal strength / Signaalsterkte | dBm, device class signal_strength, measurement, diag, live; unknown out of range. Attribute `received_via` |
| via_proxy | `<a>_proxy` | Via proxy / Via proxy | diag, live, text: name of the adapter or proxy; keeps the last known one. Attributes `in_range`, and when in range `rssi`, `source_id` |
| stored_results | `<a>_result_count` | Stored measurements / Opgeslagen metingen | measurement, diag, restored. Attributes `maximum` (256), `memory_full` |
| clock_drift | `<a>_clock_drift` | Clock drift / Klokafwijking | s, device minus Home Assistant at the moment the answer to GET_INFO is ready, diag |
| lcd_contrast | `<a>_contrast` | LCD contrast / LCD-contrast | diag, off, last level returned by a contrast step (18 to 38), updated right after that step |
| combined_chlorine | `<a>_combined_chlorine` | Combined chlorine / Gebonden chloor | ppm, measurement, 2 decimals, section 7 |
| measure_`<type>` | `<a>_measure_<type>` | section 8 | see below |

The data of the session (the last read, the last contrast level, the last known name for *Via proxy*, and whether
the last read succeeded) outlives a reload of the entry, for instance after saving the options. It is gone after
a restart of Home Assistant and when the entry is removed.

"Restored" = after a restart the last value comes back until the next read. Read it from the last state and its
attributes, so an upgrade from an earlier version works too. "Live" = follows Bluetooth reception, not the last read;
refresh every 30 s, not at every advertisement (the device sends up to 50 per second).

**Measurement sensors.** One per type ever seen. Created at the first read that contains the type (also
when it was only ever skipped: state unknown), and present again after a restart, also with the device off.
State class measurement, display precision from section 8, unit ppm. pH types: device class `ph`, no unit.
Unknown type numbers: "Unknown type <n>", ppm, 2 decimals. Restored: value, `status`, `measure_id`, `measured_at`,
`value_is_minimum` and `skipped_*`, also when the state itself is unknown. A last state that is not
a finite number gives no value. `range_*` and `ideal_*` are worked out
again from the current options.

| Attribute | Content |
|---|---|
| `status` | `ok` or `over_range`, of the value shown |
| `measure_id` | result ID |
| `measured_at` | ISO time with offset; left out when unknown |
| `value_is_minimum` | `true`, only when clamped |
| `range_min`, `range_max` | measuring range, when known |
| `ideal_low`, `ideal_high` | target range, when there is one |
| `ideal_range_status` | `low`, `ok`, `high` (bounds are ok), compared at the resolution of the test. When clamped: `high` if the minimum is already above the target, otherwise left out |
| `skipped_reading`, `skipped_reading_at` | `under_range`, `over_range` or `unknown`, and its time |

### Binary sensors

- `reachable`, `<a>_reachable`, Reachable / Bereikbaar, connectivity, diag, live: does Home Assistant hear the
  device now (connectable)? Attributes `last_read_successful`, and when heard `rssi`, `received_via`.
  Starts as `last_read_successful: false` after a restart, until a read succeeds.
- `shock_needed`, `<a>_shock_needed`, Shock treatment needed / Shockbehandeling nodig, problem, section 7.

## 7. Combined chlorine and shock advice

Combined = total (type 1) minus free (type 8). Below zero becomes 0.0 (measurement noise).
Only when both have a value, neither is clamped, both times are known, they are at most 15 minutes apart,
and neither type has a skipped reading that is newer than its value.

The result and the values in attributes are rounded to 2 decimals, the resolution of the test.

- Sensor attributes: `free_chlorine`, `total_chlorine`, `ideal_high` (0.5), `ideal_range_status` (`ok`/`high`),
  `measured_at` (of total). Without a pair: state unknown and `reason_unavailable`, a short English text. A newer skipped
  reading has its own: "the latest free chlorine measurement gave no usable value" (or "total").
- Shock needed: on when combined > 0.5, off otherwise, **unknown without a pair** (never off: "I cannot tell"
  is not "no"). It stays available after a failed read.
- Its attributes: `combined_chlorine` (2 decimals), `free_chlorine`, `threshold`, `advice` (English sentence). Advice covers:
  shock; no shock but free chlorine below the user's minimum target, so add chlorine; nothing needed; cannot tell.

Both follow data from the current session only (section 6); they are not restored after a restart.

## 8. Measurement types

Names, units, decimals and ranges from the API doc, pages 21 and 22, all 48 types (4 does not exist).
The Dutch names are our own. Deviations, where the user manual wins over the API doc:

- Type 1, total chlorine: 0 to 8.00 (manual p. 32; the API doc's 0.60 cannot be right).
- Type 10, total alkalinity: 0 to 200 (manual p. 22; API doc: 300).

Spell pH as "pH" throughout, and "Isothiazolinone".

OEM names from page 23 (IDs 0 to 16); unknown IDs and INTERNAL show as "PoolLab 1.0".

## 9. Target ranges

| Key | Type | Default |
|---|---|---|
| free_chlorine | 8 | 1.0 to 3.0 |
| total_chlorine | 1 | 1.0 to 3.0 |
| bromine | 6 | 2.0 to 4.0 |
| ph | 9 | 7.0 to 7.4 |
| alkalinity | 10 | 80 to 120 |
| cyanuric_acid | 11 | 30 to 50 |
| hardness | 35 | 200 to 400 |

Other types have no target.

## 10. Quality

- Current Home Assistant practice: `entry.runtime_data`, full type hints, translated names and exceptions,
  icons via `icons.json`, manifest with `integration_type: device`. No code without a user.
- Icons per entity, with other icons for on and off on the binary sensors; pH types an own icon.
- Manifest: version 3.1.0b1, dependency `bluetooth_adapters`, minimum Home Assistant 2026.3 (in `hacs.json`).
- `brand/`, `images/` and `docs/CHLORINE_CHEMISTRY.md` are original work of this project.
- Protocol parsing, time conversion and the choice of values are pure functions without Home Assistant imports.
- Tests with pytest and `pytest-homeassistant-custom-component`: byte-exact frames from the API doc, every rule
  in sections 3, 4 and 7, both flows, all entities, restart with the device off, upgrade from an existing
  registry with the unique IDs above, timeouts, simultaneous button presses.
- GitHub workflows: HACS, hassfest, ruff, mypy, and pytest on the minimum and a recent version of Home Assistant.
- README in English, with everything a user needs, and a CHANGELOG.
