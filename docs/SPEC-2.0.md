# PoolLab Local: specification for the PoolLab 2.0

Addition to [SPEC.md](SPEC.md), which stays valid for the PoolLab 1.0 and, unless stated otherwise here, for what
both devices share. Sources: the manufacturer's "PoolLab2 BLE API Reference" of January 30, 2024
(https://cdn.shopify.com/s/files/1/0549/9525/5479/files/PoolLab_2.0_Photometer_BLE_API_reference.pdf, below: "API 2"),
"PoolLab2 WSAPI Reference" (same site, below: "WSAPI") and the maker's parameter list
(https://poollab.org/v2/en/parameter-list-json, read on 2027-01-01).

**Nothing here has been seen on a real PoolLab 2.0 yet.** Points marked "check" need a tester.

## 1. Scope of the first beta (3.1.0b1)

- Read only: device info, battery voltage, measurements. The integration sends no other command than
  GET_BATTERY_VOLTAGE (0x03), GET_QUICK_INFO (0x04) and GET_MEASUREMENTS (0x21). Nothing that changes the device.
- **The PoolLab 1.0 must keep working exactly as it does.** No change in its frames, timing, entities, unique IDs,
  attributes or options. Its existing tests pass unchanged.

## 2. Recognising the model

- A device is a PoolLab 2.0 when its name starts with `PoolLab2`, or it advertises the service of section 3. Otherwise, and always when
  it advertises the service of the 1.0, it is a 1.0.
- **The address tells nothing.** API 2 says that the address of a 2.0 starts with `60:44:7A`, but that is a range of the maker:
  a real PoolLab 1.0 has such an address too.
- Found at setup and stored as `entry.data["model"] = "2.0"`. Entries for a 1.0 get no such key, so nothing changes for them.
- Version 3.0.1 could already add a PoolLab 2.0, as its name matches `PoolLab*`, but could not read it. Such an entry starts to work
  after the update, without adding it again. At every setup of an entry without the key, the first of these that applies decides:
  1. the device registry has a firmware version: it was read before, so it is a 1.0;
  2. the device is heard now, with a service or a name that tells the model: that model;
  3. the title starts with `PoolLab2`: **for now** a 2.0. It is usually the name the device advertised, but the user can have typed it;
  4. otherwise a 1.0. A 2.0 with another title that is off at startup is recognised when the entry is loaded while the device is on.
- Only a model that is certain is stored: from step 2, or for step 3 when a connection finds the service of section 3, also when that read then
  fails. At that moment the entities of the 1.0 that the 2.0 does not have are removed from the registry; `<a>_battery` stays. One line in the
  log (info), without the address. An entry from step 3 that turns out to have the service of the 1.0 goes on as a 1.0, with all its entities,
  after a reload of the entry that happens by itself.
- Manifest: add a matcher for the service UUID of section 3. `PoolLab*` already covers the name.
- When the expected service is missing after connecting: a failed read, with its own clear text in the log.

## 3. Protocol

- Service `593fae78-d97c-438d-92e4-fc082b5ec218`.
- MISO_CMD (read, 508 bytes) `0304b80f-ff49-4d59-9b7a-6c53f716c959`; MISO_SIG (notify) `4e1765d2-8517-4a6a-a8a1-39d8fcbbd40c`.
- **MOSI_CMD (write): the UUID in API 2 is misprinted**, with 13 digits in the last group
  (`79989C85-B98E-4A73-A3AA-BA95E55E5EED0`). Do not guess which digit is too many. Take the one characteristic of this
  service that can be written and is not one of the two above. None or more than one: a failed read, and the log names
  the UUIDs found. The same when MISO_CMD or MISO_SIG is missing. Log the UUID found at debug level (check).
- Never pair or bond. Enable notifications at every connection.
- A command is one byte with its code, then parameters, little-endian. No preamble. Short writes are allowed. Write with response when the
  characteristic has the property `write`, otherwise without.
- The answer is a notification of 8 bytes (the characteristic is 16 wide; accept 8 or more):
  byte 0 type, byte 1 status, then data. Unlike the 1.0, its content matters.
  - `0x40` SIMPLE: no data. `0x41` EXTENDED: up to 6 bytes of data in bytes 2 to 7.
  - `0x42` READMISO: bytes 2 and 3 are the length (at most 508); then read MISO_CMD and use that many bytes.
    Fewer bytes than that: a failed read.
- Status `0x01` is success. Others: 0x02 unknown command, 0x03 not authorized, 0x04 battery too low, 0x05 wrong parameter,
  0x06 database read-only, 0x40 upgrade active, 0x41 not in upgrade mode, 0x42 upgrade failed. Each is a failed read; the log names it.
  Battery too low and an active upgrade each get a text that tells the user what is going on.
- Any other type than the one the command should give is a failed read.
- An answer does not tell which command it belongs to. After a timeout nothing more is sent on that connection, as for the 1.0.

### GET_BATTERY_VOLTAGE (0x03), EXTENDED

Bytes 2 to 5: millivolts, unsigned 32 bits. Expected 3550 to 4600. Recommended by API 2 as the first command. It advises to
disconnect below 3700 mV, as the radio may switch off. We log that at debug level and go on: a read changes nothing, and a lost connection is
handled as any other.

### GET_QUICK_INFO (0x04), READMISO, 128 bytes

| Byte | Field |
|---|---|
| 0-1 | firmware version, shown as the plain number. A device that shows "V2.22" on its screen was reported; how that maps to this number is not known (check) |
| 2 | hardware revision |
| 3 | OEM ID (not used) |
| 4-7 | database version (not used) |
| 10-25 | serial number, 16 ASCII characters (not used) |
| 108-109 | number of measurements |
| 110-117 | clock, seconds since 1970 in UTC, 64 bits |

**Bytes 44 to 107 hold the e-mail address or name of the user's cloud account.** Do not parse, store or log them, and never
log or show a raw answer to this command, debug level included. The 508 bytes of MISO_CMD can still hold it after another command,
so everything after the announced length is dropped. The serial number is not shown either; it has no use here.

The byte positions follow the layout drawing in API 2, and add up: the account of 64 characters starts at 44, so the count is at 108.
The drawing is hard to read around bytes 104 to 120, so:
a count above 1024 is a failed read whose log line names the count only (check).

### GET_MEASUREMENTS (0x21), READMISO

Parameters: offset (32 bits) and size (32 bits), both in bytes. A record is 24 bytes, at most 1024 records, at most 480 bytes (20 records) at a time.
Ask only for the records that the count says exist; the last request is smaller when needed. No request when the count is 0.
The answer must have the length asked for.

| Byte | Field |
|---|---|
| 0 | source ID |
| 1 | status: 0 normal, 1 outside the range |
| 2-3 | parameter ID |
| 8-15 | time, seconds since 1970 in UTC, 64 bits |
| 16-19 | value, IEEE 754 32 bits |

## 4. Reading

- A read = connect, notifications, battery, quick info, measurements, disconnect.
- Rules of SPEC.md section 4 apply: one connection at a time, one second attempt under the same conditions, always disconnect,
  a failed read keeps the data and logs one WARNING, no polling, read at startup only when the device is seen.
- Time limits as for the 1.0, with 5 s more per request of 20 records, up to 360 s in all (1024 records are 52 requests).
- Times are real UTC, unlike those of the 1.0 (check). The same limits for garbage apply: before 2015-01-01 or more than 366 days ahead is unknown.
- Records have no result ID. Newest = latest known time; at equal times, the one further in the memory. A record with an unknown time is older than any with
  a known time; among those, the one further in the memory. `measure_id` is left out.
- A record of 24 zero bytes, or with parameter ID 0, is empty.
- A value that is not finite: skip.

### Outside the range

API 2 has one status for both sides. WSAPI gives 1000000.0 for over range and -1000000.0 for under range; whether Bluetooth does so too is not stated (check).

- Value >= 1000000 or <= -1000000: over or under range, whatever the status.
- Status 1 otherwise: over range when the value is above the maximum of the parameter, under range when below its minimum, and `unknown` when it is neither
  or the parameter is unknown.
- Status 0: normal. Any other status: `unknown`.

After that, over range, under range and unknown are handled as in SPEC.md ("From records to values").

## 5. Entities of the 2.0

Same unique ID patterns, names and behaviour as in SPEC.md section 6, except as follows.

- Present: button *Fetch now*; sensors *Last measurement*, *Signal strength*, *Via proxy*, *Stored measurements* (attribute `maximum` 1024),
  *Clock drift*, *Combined chlorine*, one per measured parameter; binary sensors *Reachable*, *Shock treatment needed*.
- New: `battery_voltage`, `<a>_battery_voltage`, Battery voltage / Batterijspanning, device class voltage, in V with 2 decimals, measurement, diagnostic, restored.
- *Battery*, `<a>_battery`, as on the 1.0, but estimated from the voltage, because the 2.0 reports no percentage. Linear between
  (mV, %) 3550 0; 3700 15; 3800 45; 3900 65; 4000 80; 4100 90; 4200 100, clamped below and above, rounded to the nearest 5 (halfway goes up). This curve is our own,
  for a single lithium cell; the maker publishes none.
- A voltage below 2500 or above 5000 mV is implausible: both battery sensors are then unknown and do not fall back to the restored value. The read goes on.
- Absent: *Unit*, *LCD contrast*, and all buttons except *Fetch now*.
- Measurement sensors: `<a>_measure_<parameter ID>`. The IDs (290 to 351) do not overlap with those of the 1.0. Unit mg/L instead of ppm,
  also for *Combined chlorine*. pH as for the 1.0. Unknown IDs: "Unknown type <n>".
- Device registry: model "PoolLab 2.0", name "PoolLab", sw_version = firmware number, hw_version = hardware revision.
  The OEM table of the 1.0 is not used: API 2 refers to an OEM section that it does not have.
- Options: the same keys and defaults as for the 1.0, shown in mg/L. Sensors that measure the same thing share their target:

| Key | Parameter IDs |
|---|---|
| free_chlorine | 321, 322, 351 |
| total_chlorine | 325, 326 |
| bromine | 316, 317 |
| ph | 341, 342 |
| alkalinity | 313, 290 |
| cyanuric_acid | 333 |
| hardness | 318 |

The 1.0 has one type for this, called total hardness, but 200 to 400 is common guidance for calcium hardness. Hence 318 and not 348,
although the options call it total hardness.

### Combined chlorine and shock advice

As SPEC.md section 7, from free and total of the same test: 321 with 325 (tablets), or 322 with 326 (liquid). As strict as on the 1.0: only the
test with the newest record of free or total counts, usable or skipped; at equal times the one further in the memory. When that test has no
valid pair, the result and the shock advice are unknown, with the reason of that test. Never an older pair of the other test. Free chlorine of the
chloramine test (351) plays no part. What a later read has is newer than what only an earlier read had.
The 2.0 also stores its own
result for combined chlorine (323, 324); that is an ordinary measurement sensor, named so that it does not
get the same name as *Combined chlorine*.

## 6. Texts

- The text for "no devices found", and the log line for a 2.0 that is not seen, tell that Bluetooth on the 2.0 is off after
  switching on, and is switched on by pressing the lower-right button twice; the Bluetooth symbol then turns green.
  The setup confirmation does not: a device that was discovered has its Bluetooth on.
- README: the 2.0 in the introduction, requirements, entities, a "PoolLab 2.0 (beta)" section that says what is and is not there and that it was
  not tested on a real device. How to get debug logs, and that they hold no account data.

- README: a part "Help test the PoolLab 2.0", with the steps for a tester, and what the diagnostics do and do not hold.

## 7. Parameters

Names where the same parameter exists more than once (by test method) must differ in Home Assistant: add the method, such as "pH (liquid)".
The tablet version has the plain name. Names in English and Dutch; spell "pH".

| ID | Test | Name | Short | Range | Resolution | Unit | Method | Dilutable |
|---|---|---|---|---|---|---|---|---|
| 312 | Active Oxygen (689) | Active Oxygen | ACT | 0 to 20 | 0.01 | mg/L O₂ | Tablet | False |
| 315 | Ammonia (692) | Ammonia | AMM | 0 to 1.2 | 0.01 | mg/L NH₃ | Powder Pack | False |
| 314 | Aluminium (691) | Aluminium | ALU | 0 to 0.3 | 0.01 | mg/L Al³⁺ | Tablet | False |
| 313 | Alkalinity M (690) | Alkalinity | TA | 0 to 200 | 1 | mg/L CaCO₃ | Tablet | False |
| 290 | Alkalinity M Liq (730) | Alkalinity | TA | 0 to 200 | 1 | mg/L (CaCO₃) | Liquid | True |
| 316 | Bromine (693) | Bromine | BRO | 0 to 13 | 0.01 | mg/L Br₂ | Tablet | False |
| 317 | Bromine Liq (694) | Bromine | BRO | 0 to 9 | 0.01 | mg/L Br₂ | Liquid | False |
| 351 | Chloramine (696) | Chlorine Free | FCL - CLA | 0 to 6 | 0.01 | mg/L fCl₂ | Tablet | False |
| 319 | Chloramine (696) | Monochloramine | MCLA | 0 to 8.7 | 0.01 | mg/L NH₂Cl | Tablet | False |
| 320 | Chloramine (696) | Dichloramine | DCLA | 0 to 14.5 | 0.01 | mg/L NHCl₂ | Tablet | False |
| 321 | Chlorine (697) | Chlorine Free | FCL | 0 to 6 | 0.01 | mg/L fCl₂ | Tablet | False |
| 325 | Chlorine (697) | Chlorine Total | TCL | 0 to 6 | 0.01 | mg/L tCl₂ | Tablet | False |
| 323 | Chlorine (697) | Chlorine Combined | CCL | 0 to 6 | 0.01 | mg/L cCl₂ | Tablet | False |
| 322 | Chlorine Liq (698) | Chlorine Free | FCL | 0 to 4 | 0.01 | mg/L fCl₂ | Liquid | False |
| 326 | Chlorine Liq (698) | Chlorine Total | TCL | 0 to 4 | 0.01 | mg/L tCl₂ | Liquid | False |
| 324 | Chlorine Liq (698) | Chlorine Combined | CCL | 0 to 4 | 0.01 | mg/L cCl₂ | Liquid | False |
| 327 | Chlorine HR KI (699) | Chlorine HR (KI) | CLHR | 5 to 200 | 1 | mg/L Cl₂ | Powder Pack | False |
| 328 | Chlorine Dioxide (700) | Chlorine Dioxide | CLO2 | 0 to 11 | 0.01 | mg/L ClO₂ | Tablet | False |
| 329 | Chlorine Dioxide Liq (701) | Chlorine Dioxide | CLO2 | 0 to 7.5 | 0.01 | mg/L ClO₂ | Liquid | False |
| 333 | Cyanuric Acid (703) | Cyanuric Acid | CYA | 0 to 100 | 1 | mg/L CYA | Tablet | False |
| 336 | Iron LR (706) | Iron | IRON | 0 to 1 | 0.01 | mg/L Fe²⁺/³⁺ | Tablet | False |
| 318 | Calcium Hardness (695) | Calcium Hardness | CH | 0 to 500 | 1 | mg/L CaCO₃ | Liquid | False |
| 348 | Total Hardness (718) | Total Hardness | TH | 0 to 500 | 1 | mg/L CaCO₃ | Liquid | False |
| 346 | Potassium (716) | Potassium | POT | 0.7 to 12 | 0.1 | mg/L K⁺ | Tablet | False |
| 330 | Copper (702) | Copper Free | FCU | 0 to 5 | 0.01 | mg/L fCu | Tablet | False |
| 331 | Copper (702) | Copper Total | TCU | 0 to 5 | 0.01 | mg/L tCu | Tablet | False |
| 332 | Copper (702) | Copper Combined | CCU | 0 to 5 | 0.01 | mg/L cCu | Tablet | False |
| 337 | Nitrate (707) | Nitrate | NTRA | 1 to 50 | 1 | mg/L NO₃⁻ | Powder Pack | False |
| 338 | Nitrite (708) | Nitrite | NITRI | 0 to 1.5 | 0.01 | mg/L NO₂⁻ | Powder Pack | False |
| 339 | Ozone (709) | Ozone | OZON | 0 to 4 | 0.01 | mg/L O₃ | Tablet | False |
| 340 | Ozone Liq (710) | Ozone | OZON | 0 to 2.7 | 0.01 | mg/L O₃ | Liquid | False |
| 341 | pH (711) | pH | PH | 6.5 to 8.4 | 0.01 | pH | Tablet | False |
| 342 | pH Liq (712) | pH | PH | 6.5 to 8.4 | 0.01 | pH | Liquid | False |
| 343 | PHMB (713) | PHMB | PHMB | 5 to 60 | 1 | mg/L PHMB | Tablet | False |
| 344 | Phosphate LR (714) | Phosphate | PPLR | 0 to 4 | 0.01 | mg/L PO₄³⁻ | Powder Pack | False |
| 345 | Phosphate HR (715) | Phosphate | PPHR | 0 to 80 | 1 | mg/L PO₄³⁻ | Powder Pack | False |
| 347 | Sulfate (717) | Sulphate | SULF | 5 to 100 | 1 | mg/L SO₄²⁻ | Powder Pack | False |
| 334 | Hydrogen Peroxide LR (704) | Hydrogen Peroxide | HYDL | 0 to 2.4 | 0.01 | mg/L H₂O₂ | Tablet | False |
| 335 | Hydrogen Peroxide HR (705) | Hydrogen Peroxide | HYDH | 0 to 180 | 1 | mg/L H₂O₂ | Tablet | False |
| 350 | Zinc (720) | Zinc | ZINC | 0 to 1 | 0.01 | mg/L Zn²⁺ | Tablet | False |
| 349 | Urea (719) | Urea | UREA | 0.1 to 2.5 | 0.01 | mg/L (NH₂)₂CO | Liquid | False |

351 is free chlorine measured as part of the chloramine test.

## 8. Tests

Byte-exact frames and answers built from the tables above; every status code; a wrong or missing characteristic; the count at 0, 1, 20, 21 and 1024;
a short answer; over and under range in all variants; garbage times; both pairs of chlorine; the battery estimate; a 1.0 with an address that starts with `60:44:7A`; recognition of the model in all ways; an entry
of 3.0.1 for a 2.0; restart with the device off; and that **account data never ends up in the log, in the states, in the stored data or in the diagnostics** (put a recognisable
string in bytes 44 to 107 and search everything for it, debug logging on).
For the diagnostics: the full content after a success, what is left after a failure at each step, before any read, and the strings of the account, serial
number, address and receiver nowhere, hex included.

## 9. Diagnostics download

One file from a tester has to answer the points marked "check". It shows what the last read collected; it never connects and sends nothing. The
content is an allow-list: everything in it is named, nothing is redacted afterwards.

Both models: integration version, model and what decided it (`stored`, `title`, `advertisement`, `service`, `read before` or `default`), time and success of the last read, the last
failure, and firmware, number of results, battery percentage and clock drift of the last successful read. The failure has a time, a code, the step (2.0 only) and the class of
the exception. Its text only when it is one of our own, which names no more than numbers and UUIDs.

Only the 2.0, for each attempt of the last read that got as far as connecting, so also when that read failed. None when the device was not seen at
that read:

- start, seconds per step (connect, notifications, battery, quick info, measurements), the step that failed and the class of the exception (`TimeoutError` when
  the time for the whole read was up);
- "proxy" or "local adapter" when that can be told, never a name; the MTU, only for a proxy, as a local adapter does not know it;
- UUIDs of the services, UUID and properties of the characteristics of the service, and which one was taken for writing;
- of every answer the command, type, status and length;
- the battery in millivolts;
- of GET_QUICK_INFO only bytes 0 to 9 (firmware, hardware, OEM, database, NVM version) and 108 to 127 (count, clock, auto dim, auto off, number of sources), as
  hex and decoded, cut out as soon as the answer is in. The rest is not kept anywhere. With it the time of Home Assistant in UTC at that moment and its offset in minutes;
- the newest 40 results as hex and decoded, with their position in the memory.

Both parts of GET_QUICK_INFO are withheld, with a fixed text instead, unless the serial number is exactly where it belongs: bytes 10 to 25 are 16 readable ASCII
characters, and bytes 0 to 9, 26 to 43 and 108 to 127 have no seven or more of those in a row. Otherwise the layout is not what API 2 says, and a few
characters of the serial number or the account could be in them. Bytes 10 to 43 are only looked at for this. The results are withheld when they contain
seven or more readable characters in a row: numbers do not give that by chance, so an old answer was read, and it could be the cloud account.

Home Assistant itself adds system information to the file, such as its version, the time zone and the installed custom integrations.
