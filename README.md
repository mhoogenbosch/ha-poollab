<p align="center">
  <img src="images/banner.svg" alt="PoolLab Local — local Bluetooth integration for Home Assistant" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Marketplace-custom%20repository-41BDF5?style=flat-square" alt="Marketplace custom repository">
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.3%2B-41BDF5?style=flat-square" alt="Home Assistant 2026.3+">
  <img src="https://img.shields.io/badge/connection-100%25%20local-16A34A?style=flat-square" alt="100% local">
  <img src="https://img.shields.io/badge/device-PoolLab%201.0-0EA5E9?style=flat-square" alt="PoolLab 1.0">
</p>

Reads the **PoolLab 1.0** water tester by Water-i.d. directly over Bluetooth LE and
exposes every measured parameter as a sensor in Home Assistant. No cloud, no account,
no app that has to sync first.

> [!NOTE]
> Version 3.0.0 is written from scratch and replaces
> [ha-poollab-local](https://github.com/mhoogenbosch/ha-poollab-local). Coming from there? See
> [Moving from ha-poollab-local](#moving).
>
> Tested with one real PoolLab 1.0 (firmware 80), through ESPHome Bluetooth proxies. Not tested on a real device:
> a full memory, erasing the memory, and two things that are new in 3.0.1: the second attempt after a failed connection,
> and an action and the read that follows sharing one connection. Does something not work with yours? Please [open an issue](https://github.com/mhoogenbosch/ha-poollab/issues).

---

**Contents:** [🏠 Why local?](#why) · [📋 Requirements](#requirements) · [📦 Installation](#installation) · [🚀 Usage](#usage) · [🔋 Saving battery](#battery) · [🩺 Troubleshooting](#troubleshooting) · [⚙️ How it works](#how-it-works) · [✅ Tests](#tests) · [🚧 Limitations](#limitations) · [📄 License and credits](#license)

<a id="why"></a>

## 🏠 Why local?

The existing PoolLab integrations for Home Assistant —
[dala318/python_poollab](https://github.com/dala318/python_poollab) and
[stefanh12/Poollab](https://github.com/stefanh12/Poollab) — fetch their data from
`labcom.cloud`. That means syncing with the LabCOM app before Home Assistant sees
anything, and your readings leave your house.

This integration talks to the device directly. The manufacturer
[publishes the protocol itself](https://poollab.org/static/api/BLE.pdf) (Water-i.d. GmbH,
version 2), so no reverse engineering is involved.

| | Cloud integrations | **PoolLab Local** |
|---|---|---|
| Connection | Internet → labcom.cloud | Bluetooth LE, direct |
| Account required | Yes, with an API token | No |
| App sync first | Yes | No |
| Works without internet | No | Yes |
| Readings leave your home | Yes | No |

---

<a id="requirements"></a>

## 📋 Requirements

- Home Assistant **2026.3** or newer with the Bluetooth integration enabled
- Bluetooth reception within range of the device: an adapter in the Home Assistant host,
  or an **ESPHome Bluetooth proxy**. That proxy must allow active connections:

  ```yaml
  esp32_ble_tracker:
    scan_parameters:
      active: true
  bluetooth_proxy:
    active: true      # required — passive listening is not enough
  ```

  The protocol is a command/response exchange, so a real GATT connection is needed.

---

<a id="installation"></a>

## 📦 Installation

<a id="marketplace"></a>

### 🛒 From the Marketplace (recommended)

1. Settings → Marketplace → **Add from link** (upper right). The Marketplace asks you to connect GitHub for this.
2. Enter `https://github.com/mhoogenbosch/ha-poollab` and select **Add**
3. Open **PoolLab Local** and install it
4. **Restart Home Assistant** (required for new integrations)
5. Switch the PoolLab on within range of a proxy → it shows up under
   **Settings → Devices & Services** as a discovered device. Confirming is all it takes;
   there is nothing to fill in.

If it does not appear on its own, use **Add integration → PoolLab Local** and pick the
device from the list.

The [Marketplace](https://www.home-assistant.io/integrations/marketplace/) is part of Home Assistant since 2026.11 and replaces HACS. On an
older version: HACS → ⋮ → Custom repositories, with the same address as *Integration*.

<a id="manual"></a>

### 🛠️ Manual

Copy `custom_components/poollab_local` into the `custom_components` folder of your Home
Assistant configuration and restart.

<a id="moving"></a>

### 🚚 Moving from ha-poollab-local

Both use the same integration name (`poollab_local`), and the Marketplace allows only one repository per
name. It also refuses to remove an integration that is still set up. So the old one goes first:

1. Make a backup, and note your target ranges if you changed them.
2. **Settings → Devices & Services → PoolLab Local**: delete the entry.
3. Marketplace: remove ha-poollab-local, then add this repository and install it as described above.
4. Restart Home Assistant.
5. Switch the PoolLab on, add it again, and press **Fetch now**.

Do this in one go. Home Assistant remembers removed entities for 30 days and gives them their old entity IDs
back, so history, dashboards and automations carry on. Only the target ranges have to be set again. A
measurement sensor returns once the device sends a reading of that type, so do not erase its memory first.

What is different from 2.4.4: measurement names are translated (Dutch: *Vrij chloor*), the shock advice
uses your own minimum for free chlorine and becomes unknown when the latest chlorine test failed, a value
over range no longer gets a verdict unless it is certain, *Last measurement* also counts failed
measurements, a button that fails says so, and the setup texts are in English and Dutch only.

---

<a id="usage"></a>

## 🚀 Usage

The PoolLab powers itself off after roughly **300 seconds** and accepts only **one BLE
connection at a time**. So the workflow is:

1. Take your measurement on the device as usual
2. Press **Fetch now** in Home Assistant within that window
3. A sensor appears for each measured parameter, holding the latest value

There is deliberately **no background polling**. It would only generate Bluetooth traffic
for a device that is switched on a few times a week, and clash with the LabCOM app. To read
automatically after a measurement, see the [automation examples](#automations).

<a id="entities"></a>

### 🧩 Entities

| Entity | Type | Description |
|---|---|---|
| `button.poollab_fetch_now` | button | Connect now and pull the stored measurements |
| `button.poollab_set_clock` | button | Sync the device clock with Home Assistant |
| `button.poollab_sleep` | button | Put the device into deep sleep (saves battery) |
| `button.poollab_restart` | button | Restart the device — **fetch first and set the clock afterwards**, see [below](#restart) |
| `button.poollab_contrast_up` / `_down` | button | LCD contrast one step (range 18–38) |
| `button.poollab_erase_memory` | button | Wipe all measurements — **disabled by default**, irreversible |
| `select.poollab_unit` | select | Device display in ppm or mg/L; on the tested device (firmware 80) only after a [restart](#restart) |
| `sensor.poollab_<parameter>` | sensor | One per measured parameter (pH, free chlorine, …) |
| `sensor.poollab_combined_chlorine` | sensor | Chloramines, derived as total − free chlorine |
| `sensor.poollab_last_measurement` | sensor | Timestamp of the most recent measurement |
| `binary_sensor.poollab_shock_treatment_needed` | binary | Does the pool need shocking? (`problem` class) |
| `binary_sensor.poollab_reachable` | diagnostic | Does Home Assistant see the device right now? |
| `sensor.poollab_via_proxy` | diagnostic | Which adapter or Bluetooth proxy hears the device |
| `sensor.poollab_signal_strength` | diagnostic | RSSI of the last advertisement, in dBm |
| `sensor.poollab_stored_measurements` | diagnostic | Measurements held in device memory (max 256) |
| `sensor.poollab_clock_drift` | diagnostic | Device clock versus Home Assistant, in seconds |
| `sensor.poollab_battery` | diagnostic | Battery level in percent |
| `sensor.poollab_lcd_contrast` | diagnostic | Last known contrast level — **disabled by default** |

Measurement sensors are created the first time that parameter is measured and persist
afterwards. Values survive a Home Assistant restart. The entity IDs in this table are the English
ones: with Home Assistant in Dutch, a new installation gets Dutch IDs (`sensor.poollab_vrij_chloor`).

<a id="restart"></a>

### 🔄 Changing the unit and restarting

The PoolLab this was tested with (firmware 80) accepts another unit at once, but uses it only after it restarts.
Other firmware may differ. Until the device uses the new unit, **Unit** keeps showing
what the device reports, and its attribute `unit_after_restart` holds your choice. The integration does not
restart the device by itself, because of what a restart did on the one device this was tested with:

- a measurement taken about a minute earlier was gone from its memory (seen once);
- its clock went back by several minutes, to about the moment it was last set (seen both times).

Weak batteries may have played a part. To be safe:

1. Press **Fetch now**, so that Home Assistant has your latest measurement
2. Press **Restart**
3. When the device is back, press **Set clock**. That also reads the device, so **Unit** shows the new unit

Only a restart with this button was tested, not switching the device off and on.

<a id="reachable"></a>

### 📡 Knowing whether the device is reachable

The PoolLab is switched off most of the time, so a failed read is usually not a fault.
**`binary_sensor.poollab_reachable`** shows live whether Home Assistant hears the device
advertising — handy for deciding whether pressing **Fetch now** is worth it. Its attributes
tell the rest: `received_via` (which adapter or proxy), `rssi`, and `last_read_successful`.

`sensor.poollab_signal_strength` exposes that RSSI as its own value, and
`sensor.poollab_via_proxy` names the adapter. In a multi-proxy setup that changes over
time: if reads keep going over a weak route, a proxy closer to the pool is the fix. Signal
strength is cleared once the device is out of range; the proxy name is kept, because
knowing where it was last heard stays useful.

`sensor.poollab_clock_drift` shows how far the device clock has wandered. The device
timestamps its own measurements, so when this grows, press **Set clock**.

> [!NOTE]
> The PoolLab has no time zone setting and keeps **local wall-clock time**, so its "unix
> time" is really local time expressed as if it were UTC. The integration converts both
> ways using your Home Assistant time zone. Read naively, every measurement would sit one
> or two hours in the future depending on daylight saving.

<a id="attributes"></a>

### 🏷️ Attributes on each measurement sensor

| Attribute | Meaning |
|---|---|
| `measured_at` | When the measurement was taken on the device |
| `status` | `ok` or `over_range`, as reported by the device for the value shown |
| `measure_id` | Sequence number of the measurement on the device |
| `ideal_low` / `ideal_high` | Your target range for this parameter |
| `ideal_range_status` | `low`, `ok` or `high`; left out when the real value is not known |
| `skipped_reading` | A more recent reading was not used as the value, and why: `under_range`, `over_range` or `unknown` |
| `skipped_reading_at` | When that skipped reading was taken |
| `value_is_minimum` | The value is the top of the measuring range; the real value is at least this |
| `range_min` / `range_max` | What the device can measure for this parameter |

The measuring range comes from the official documentation and explains why a reading falls
outside it: pH, for instance, is only measured between **6.50 and 8.40**, so a failed pH
test inevitably lands below range.

<a id="combined-chlorine"></a>

### 🧪 Combined chlorine

Free and total chlorine are measured; **combined chlorine** — the chloramines that cause
the "chlorine smell" and stinging eyes — is derived as total minus free. That is the value
telling you whether the pool needs shocking (target: below 0.5 ppm).

The sensor stays empty when subtracting would be meaningless: only one of the two measured,
readings more than 15 minutes apart, either one out of range, or a newer test of either that failed. It reports
`reason_unavailable` when it declines. See **[docs/CHLORINE_CHEMISTRY.md](docs/CHLORINE_CHEMISTRY.md)**
for what the numbers mean and how chlorine interacts with pH and stabiliser.

**`binary_sensor.poollab_shock_treatment_needed`** turns that into a straight answer, using device
class `problem` so it reads as a warning. Its `advice` attribute spells out what to do —
and when free chlorine is below your own minimum it says so even if no shocking is needed,
because "no shocking needed" alone would be misleading in that case.

It stays **`unknown` rather than `off`** whenever combined chlorine cannot be determined.
"No shock needed" and "I cannot tell" are different answers, and only one of them is safe
to act on.

<a id="out-of-range"></a>

### 📏 Out-of-range readings

The device reports value `0.0` for **both** underrange and overrange — the reading simply
did not fit its scale, so that number means nothing. Taking it at face value is actively
wrong: a total alkalinity above 200 ppm would show as `0.0` and be judged "low", the exact
opposite of reality.

- **Underrange** (e.g. measuring without a reagent tablet) is skipped; the last valid
  reading stays, and `skipped_reading` records what happened.
- **Overrange** is clamped to the top of the measuring range and flagged with
  `value_is_minimum`, so it reads as "at least this". It is judged `high` when that minimum is already above
  your target range. Otherwise `ideal_range_status` is left out, because the real value is not known.

To get the real number, dilute: 5 ml sample plus 5 ml distilled water, measure again and
multiply by 2. Dilution does not work for pH.

<a id="measurement-order"></a>

### 🔢 Measurement order

Each parameter needs its **own fresh 10 ml sample and its own ZERO** (taken without
reagent) before the tablet goes in. The one exception is **total chlorine, which is
measured straight after free chlorine without emptying the cuvette** — the DPD 3 tablet
joins the already dissolved DPD 1, and combined chlorine is total minus free. Note that
free chlorine must be read **within one minute** of the tablet dissolving, or the values
drift upward.

<a id="target-ranges"></a>

### 🎯 Adjusting target ranges

Target ranges drive the `ideal_low`, `ideal_high` and `ideal_range_status` attributes and
the shock advice. Set them in the UI: **Settings → Devices & Services → PoolLab Local →
Configure**. You get a minimum and maximum per parameter:

| Parameter | Default |
|---|---|
| Free chlorine | 1.0 – 3.0 ppm |
| Total chlorine | 1.0 – 3.0 ppm |
| Bromine | 2.0 – 4.0 ppm |
| pH | 7.0 – 7.4 |
| Total alkalinity | 80 – 120 ppm |
| Cyanuric acid | 30 – 50 ppm |
| Total hardness | 200 – 400 ppm |

Changing them reloads the integration, so the sensors pick the new values up immediately.
The defaults are common guidance figures for a private chlorine outdoor pool — adapt them
to your own water (salt water, bromine, spa).

Other parameters have no target range.

<a id="automations"></a>

### 🤖 Automation examples

Alert when a new pH measurement is outside the target range. The trigger is the measurement number, so a
failed test or a restart does not send the old value again:

```yaml
automation:
  - alias: "Pool - pH out of range"
    triggers:
      - trigger: state
        entity_id: sensor.poollab_ph
        attribute: measure_id
    conditions:
      - condition: template
        value_template: >
          {{ trigger.from_state is not none and trigger.from_state.state != 'unavailable' }}
      - condition: template
        value_template: >
          {{ state_attr('sensor.poollab_ph', 'ideal_range_status') in ['low', 'high'] }}
    actions:
      - action: notify.mobile_app_phone
        data:
          title: "Pool pH"
          message: >
            pH is {{ states('sensor.poollab_ph') | float | round(2) }}
            ({{ state_attr('sensor.poollab_ph', 'ideal_range_status') }}).
```

Read the device automatically after a measurement, so you do not have to press the button:

```yaml
automation:
  - alias: "Pool - fetch after a measurement"
    triggers:
      - trigger: state
        entity_id: binary_sensor.poollab_reachable
        to: "on"
        for: "00:02:00"
    actions:
      - action: button.press
        target:
          entity_id: button.poollab_fetch_now
```

The two-minute delay is the point: the device stays on for about five minutes, and you need
part of that to zero the cuvette and take the reading. Firing the moment it powers up would
fetch the *previous* measurement. This is also why a fixed polling interval is not offered
— the device is switched off almost all the time, so polling mostly produces failed
attempts, costs battery on the ones that connect, and can occupy the single BLE connection
the LabCOM app needs. Reacting to the device appearing is the useful moment.

Remind yourself when no test has been done for a week:

```yaml
automation:
  - alias: "Pool - no water test for a week"
    triggers:
      - trigger: template
        value_template: >
          {{ has_value('sensor.poollab_last_measurement')
             and now() - states('sensor.poollab_last_measurement') | as_datetime
             > timedelta(days=7) }}
    actions:
      - action: notify.mobile_app_phone
        data:
          message: "No pool water test for a week."
```

---

<a id="battery"></a>

## 🔋 Saving battery

After a read the device stays on for another ~300 seconds before switching itself off.
Press **Sleep** and it goes into deep sleep immediately — under 20 µA, typically 8.5 µA.
That is the same state as holding the power button, and the internal clock keeps running.

---

<a id="troubleshooting"></a>

## 🩺 Troubleshooting

Enable verbose logging first:

```yaml
logger:
  logs:
    custom_components.poollab_local: debug
```

Check `binary_sensor.poollab_reachable` before anything else: if it is off, Home Assistant
simply cannot see the device and reading is pointless.

| Symptom | Cause and fix |
|---|---|
| The log says the PoolLab was not seen by any Bluetooth adapter or proxy | The device is off or out of range. Switch it on; it powers down again after ~300 s. |
| The log says the PoolLab is seen, but connecting failed | Usually the **LabCOM app** holds the only BLE connection, or the device was just switched off. Close the app, bring the device closer and retry. |
| The log says it connected but got no valid answer | The device may sit in a measurement screen or menu. Return to the home screen and retry. |
| A button says the outcome is unknown | The device gave an answer its documentation does not describe. Check on the device whether the command was carried out. |
| No measurement sensors, only battery | Device memory is empty. Take a measurement and press **Fetch now**. |
| A sensor stays empty after a measurement | Check `skipped_reading`: `under_range` means the measurement itself was invalid (no reagent tablet). |
| `measured_at` is wrong | The device clock has drifted, or went back at a restart. Press **Set clock**. |
| **Unit** goes back to the old unit | The tested PoolLab (firmware 80) used a new unit only after it restarted. See [Changing the unit and restarting](#restart). |
| The latest measurement is gone after a restart | Seen on a real device. **Fetch now** before you restart; what Home Assistant has read stays. |

---

<a id="how-it-works"></a>

## ⚙️ How it works

The device exposes its own GATT service (`PoolLabSvc`,
`A7EE04A9-507B-4910-A528-B619D5501924`) with three characteristics:

| Characteristic | UUID | Role |
|---|---|---|
| `CommandMOSI` | `91BFA536-…` | write command (≤128 bytes) |
| `CommandMISO` | `2FF18B59-…` | read response (always 250 bytes) |
| `MISO_Signal` | `C2296C06-…` | notify: "response ready" |

One exchange goes like this: connect without pairing, enable notifications on
`MISO_Signal`, write the command to `CommandMOSI` (preamble `0xAB` + 16-bit command ID +
parameters), wait for the notification, then read the answer from `CommandMISO`. All
multi-byte values are little-endian.

The integration sends `GET_INFO` (battery, stored measurement count, clock), `GET_MEASURES` for as many
results as are stored, and `GET_PPM_MGL` (unit) last. Memory holds 16 cells of 16 measurements,
read half a cell (8) at a time; each record is 16 bytes carrying a sequence number, parameter type,
status, timestamp and an IEEE-754 float.

Every command in the API is exposed. Note that `RESET_DEVICE` and `SLEEP_DEVICE` produce
**no response** — the device kills its radio immediately — so they bypass the normal
command routine that waits for a notification.

A connection sometimes fails, for instance right after the previous one. The integration then tries once more, but
only when nothing was sent yet or when it is just reading. A command that may have arrived is never sent twice.

---

<a id="tests"></a>

## ✅ Tests

```bash
pip install -r requirements_test.txt
pytest
```

The tests build frames byte by byte from the manufacturer's document and run the integration in a real
Home Assistant core with a simulated device: reading, out-of-range results, clocks and time zones, lost
connections, and restarts with the device off. No hardware needed.
[docs/SPEC.md](docs/SPEC.md) describes the behaviour the code is written from.

---

<a id="limitations"></a>

## 🚧 Limitations

- The LabCOM app cannot connect while Home Assistant is reading.
- **Firmware cannot be updated over Bluetooth.** The API has no command for it; that goes
  exclusively through the LabCOM app, which uses a separate bootloader.

---

<a id="license"></a>

## 📄 License and credits

Released under the [MIT License](LICENSE).

Thanks to [mf76130](https://github.com/mf76130/ha-poollab-local), whose PoolLab integration was the starting
point of the earlier ha-poollab-local, and to [kenavn](https://github.com/kenavn/esphome-poollab) for a readable
transcription of the protocol documentation. This repository contains no code from either.

PoolLab is a product of Water-i.d. GmbH, which is not involved in this integration.
