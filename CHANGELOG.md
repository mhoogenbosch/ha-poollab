# Changelog

## 3.0.1 (2026-12-31)

First findings from a real PoolLab 1.0 (firmware 80), through ESPHome Bluetooth proxies.

- Choosing another unit no longer gives an error. The tested PoolLab used a new unit only after it
  restarted; until then *Unit* shows the unit in use, with your choice in the new attribute `unit_after_restart`.
- When a connection fails before anything was sent, or while reading, the integration tries once more. A command
  that may have reached the device is never sent twice.
- Setting the clock, choosing a unit and erasing the memory now use one connection, including the read that follows.
- An action that fails through the API now gives the explanation for the user instead of the technical text. The
  technical text is in the log, as one warning.
- README: what a restart does to the unit, the clock and the latest measurement.

## 3.0.0 (2026-12-31)

New implementation, written from scratch from the manufacturer's Bluetooth API documentation and a
functional specification, under the MIT license. An existing configuration, its entities and their
history are kept: domain, unique IDs, options and attributes are the same.
Tested against a simulated device, not yet with a real PoolLab.

- Reads the PoolLab 1.0 locally over Bluetooth, through an adapter or a proxy. No cloud, no account.
- Reads at startup when the device is on, and whenever you press *Fetch now*.
- A sensor per measurement type, with range, target range and time of the measurement.
- Combined chlorine and shock advice. Both are unknown when the latest free or total chlorine test failed,
  because the value from before that test may no longer be true.
- No verdict on a value over range, unless its minimum is already above the target.
- Buttons to set the clock, change the contrast, restart, sleep and erase the memory; a choice of unit.
- Everything stays available while the device is off, and the last read survives saving the options.
- Names and texts in English and Dutch.
