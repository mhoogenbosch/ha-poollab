# Changelog

## 3.0.0

New implementation, written from scratch from the manufacturer's Bluetooth API documentation and a
functional specification, under the MIT license. An existing configuration, its entities and their
history are kept: domain, unique IDs, options and attributes are the same.

- Reads the PoolLab 1.0 locally over Bluetooth, through an adapter or a proxy. No cloud, no account.
- Reads at startup when the device is on, and whenever you press *Fetch now*.
- A sensor per measurement type, with range, target range and time of the measurement.
- Combined chlorine and shock advice.
- Buttons to set the clock, change the contrast, restart, sleep and erase the memory; a choice of unit.
- Everything stays available while the device is off.
- Names and texts in English and Dutch.
