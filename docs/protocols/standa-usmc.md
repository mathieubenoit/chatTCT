# Standa 8SMC1-USBhF ("uSMC") protocol

Source: the open-source Linux kernel driver `usmcdrv` from the f9daq
repository at the Jožef Stefan Institute (`8SMC1-USBhF/usmcdrv/usmcpkt.c`,
`usmctypes.h`). ChatTCT (`chattct.stages.usmc`) sends the same vendor control
transfers with pyusb, so no kernel module is needed and the same code works
on Linux, macOS and Windows.

All transfers use endpoint 0. IN: `bmRequestType 0xC0`; OUT: `0x40`.

| Request | bRequest | wValue / wIndex | Data |
|---|---|---|---|
| Get serial | 0xC9 | 0 / 0 | 16 bytes IN |
| Get state | 0x82 | 0 / 0 | 11 bytes IN (STATE_PACKET) |
| Get encoder | 0x85 | 0 / 0 | 8 bytes IN |
| Go to | 0x80 | DestPos high word / low word | 3 bytes OUT: TimerPeriod (u16) + flags |
| Set mode | 0x81 | (b0<<8)\|b1 / (b2<<8)\|b3 | 3 bytes OUT (b4..b6) |
| Set parameters | 0x83 | (b0<<8)\|b1 / b2-b3 LE | 53 bytes OUT |
| Save parameters | 0x84 | 0 / 0 | none |
| Set position | 0x01 | position high word / low word | none |
| Stop | 0x07 | 0 / 0 | none |

STATE_PACKET: `CurPos i32, Temp u16, flags[3], Voltage u16`; flag bits are
GCC bitfields (first field = bit 0). Step interval for GO_TO is
`12 * (65536 - TimerPeriod) / 24 MHz`.

## To verify on the real controller

* VID/PID (assumed 0x10C4:0x0230; check `lsusb`).
* Units of `CurPos`/`DestPos` (assumed 1/8 microstep, 3200 units/mm on an 8MT173).
* Limit-switch polarity (`tr1_true_state`, `tr2_true_state`) and which switch is "lower".
* Whether the controller needs SET_PARAMETERS after power-up, or keeps its saved parameters.
