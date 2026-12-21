# Particulars laser driver: USB-HID protocol

Reconstructed from the original Windows driver (`USBM3.dll`, class `HIDDLL`,
and `PaLaserLV.dll`) for interoperability. Details marked below as open are
not yet confirmed on the hardware.

## Transport

* USB HID, **VID 0xC251, PID 0x2201** (opened with `hid_open(0xC251, 0x2201, NULL)`).
* Output reports: 65 bytes written with `hid_write`. Byte 0 is the report ID (0),
  byte 1 is the command, bytes 2.. are arguments (little endian).
* Input reports: 64 bytes read with `hid_read` / `hid_read_timeout` (2000 ms).
* Any HID library works: ChatTCT uses `hidapi` on Linux, macOS and Windows.
  Linux needs a udev rule granting access to `c251:2201` (see `udev/`).

The temperature controller driver (`USBTC.dll`) uses the same scheme on
**VID 0xC251, PID 0x2202**.

## Commands (byte 1)

| Cmd | Function in DLL | Args | Notes |
|---|---|---|---|
| 0x01 | sequence header | `seqLen` (u16), `freq` (u8) | First packet of a sequence-file upload |
| 0x02 | `clearMCU` | none | Clears MCU state |
| 0x03 | `seqMODE(n)` | `n` (u8) | Selects sequence mode; 100 ms sleep before |
| 0x04 | (laser off, 2nd step) | none | Sent 100 ms after 0x5A by `LASERTurnOff` |
| 0x0A | sequence chunk ack/advance | none | Sent after every full 63-byte data chunk |
| 0x0B + 10*ch + k | sequence data | up to 63 bytes | Channel `ch` (0-based), chunk `k` |
| 0x2F | `enableEXTInterrupt` | none | External trigger input on |
| 0x30 | `disableEXTInterrupt` | none | |
| 0x5A | `hardSeqDis` | none | Stop pulsing |
| 0x5B | `hardSeqEn` | none | Start pulsing |
| 0x5C | `enableDAC` | none | |
| 0x5D | `disableDAC` | none | |
| 0x5E | `setDAC(mV)` | code (u16) | `code = mV * 1024 / 3300` (10-bit DAC, 3.3 V ref) |
| 0x5F | `RITdis` | none | Repetitive interrupt timer off |
| 0x60 | `RITen` | none | |
| 0x61 | `sendInterruptPeriod(t)` | ticks (u32) | `ticks = t * 25000` (25 MHz clock, t in ms) |
| 0x62 0x01 | `acquireADC` | none | Then read 64-byte input report |
| 0x63 | `sendFreq(n)` | n (u16) | Raw timing word, 50 ms sleep after |

## Higher-level operations

* **Set repetition frequency f [Hz]** (`SetFrequency`, valid 43 Hz to 500 kHz):
  `n = int((500e6 / f - 440) / 180 + 1)`, send `0x63 n`, wait 50 ms, then `0x5B` (start).
* **Set pulse duration p [ps]** (`PaLaserLV_MCU_SetPulseDuration`): `n = (p - 440) / 180`,
  then same timing command. UI states range 350 ps (max) to 4000 ps (min).
* **Laser off** (`LASERTurnOff`): `0x5A`, wait 100 ms, `0x04`.
* **Laser state** (`readLASERstate`): read a 64-byte report, laser is on if byte 6 == 1.
* **ADC read** (`acquireADC` then `showADCData(ch)`):
  `raw_ch1 = b[0] | b[1]<<8`, `raw_ch2 = b[2] | b[3]<<8`, `raw_ch3 = b[4] | b[5]<<8`;
  `mV = raw * 3300 / 4096` (12-bit ADC).
* **Laser temperature** (`PaLaserLV_T(sensor)`): ADC channel 3 in mV;
  LM35: `T = mV / 10`; MCP9700: `T = (mV - 500) / 10` [deg C].
* **Sequence upload** (`selectDefaultFile(path)`): parses the stream file
  (`freq:`, `seqLength:`, `CH number:`, then `CHn:` blocks of hex bytes with `;`
  line ends), sends header `0x01`, then for each channel packs the bytes into
  63-byte chunks sent with command `0x0B + 10*ch + k`, 20 ms between packets,
  200 ms and a `0x0A` after each full chunk. This part is only partly decoded.

## Open questions

* Whether the 0x63 word is a period count or a delay-line code (frequency and
  pulse-width both use the `(x - 440) / 180` mapping, which looks like a
  shared timing unit of 180 ps / 440 ps offset). Needs a scope check.
* Exact meaning of ADC channels 1 and 2 (probably DAC readback and threshold).
* Firmware version / any read-back of device identity.
