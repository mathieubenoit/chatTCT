# Configuration

ChatTCT reads one TOML file, `setup.toml`, that describes your instruments,
their addresses, and the safety limits. You rarely need to write it by hand:
the GUI's **Init** tab finds your devices and saves the file for you. This page
explains each setting so you can check or adjust it.

## Where the file lives

ChatTCT uses the first of these that exists:

1. the file given with `chattct --config FILE ...` (or `-c FILE`),
2. the file named in the `CHATTCT_CONFIG` environment variable,
3. the default location:
   - Linux and macOS: `~/.config/chattct/setup.toml`
   - Windows: `%USERPROFILE%\.config\chattct\setup.toml`

If there is no configuration file, ChatTCT uses simulated instruments.

Start from [`examples/setup.toml`](../examples/setup.toml), which lists every
setting with a short comment.

## Settings you can leave out

Every setting has a default. A minimal file only names your instruments and
their addresses. Any instrument you leave out, or set to `backend = "sim"`,
is simulated, so you can test a new laser while the rest of the setup is
simulated.

`chattct --simulate ...` replaces every instrument with its simulator without
changing the file.

## `[setup]`

| Setting | Default | Meaning |
|---|---|---|
| `name` | `"tct"` | A name for this setup, saved with every scan. |
| `data_dir` | `"~/chattct-data"` | The working folder for scans, their metadata and the action log. Change it at any time in the GUI, or with `chattct --data-dir DIR ...`. |
| `simulate` | `false` | `true` simulates every instrument. |

## `[laser]`

| Setting | Default | Meaning |
|---|---|---|
| `backend` | `"sim"` | `"hid"` for a Particulars laser on USB. |
| `serial` | none | USB serial number, if more than one laser is connected. |
| `temp_sensor` | `"LM35"` | The laser head's temperature sensor: `"LM35"` or `"MCP9700"`. |
| `default_frequency_hz` | `1000` | Pulse rate used when none is given. |

## `[stage]`

`backend` applies to all three axes. Each axis has its own table, `[stage.x]`,
`[stage.y]` and `[stage.z]`, which can also override `backend`.

Settings for every axis:

| Setting | Default | Meaning |
|---|---|---|
| `min_um`, `max_um` | `-25000`, `25000` | Travel limits in micrometers. ChatTCT refuses any move outside them. Set them to your stage's real travel. |
| `speed_mm_s` | `0.5` | Move speed. |

### Standa 8SMC4/8SMC5 (XIMC)

```toml
[stage]
backend = "ximc"

[stage.x]
uri = "xi-com:/dev/ximc/000077C8"
um_per_step = 2.5
```

| Setting | Default | Meaning |
|---|---|---|
| `uri` | required | The controller's port, prefixed with `xi-com:`. See the examples below. `chattct devices` lists them. |
| `um_per_step` | `2.5` | Stage travel per full motor step, in micrometers (2.5 for the Standa 8MT173). |
| `microstep` | `256` | Microsteps per step, as set in the controller. |
| `driver` | `"auto"` | `"libximc"` uses Standa's library, `"native"` uses ChatTCT's built-in serial driver, `"auto"` uses libximc when it loads and the built-in driver otherwise (for example on Apple Silicon Macs). |

`uri` examples:

| System | Example |
|---|---|
| Linux, with the udev rules | `"xi-com:/dev/ximc/000077C8"` |
| Linux, without | `"xi-com:/dev/ttyACM0"` |
| macOS | `"xi-com:/dev/cu.usbmodem000077C81"` |
| Windows | `'xi-com:\\.\COM3'` (single quotes, so TOML keeps the backslashes) |

### Standa 8SMC1-USBhF (uSMC)

```toml
[stage]
backend = "usmc"

[stage.x]
serial = "0000000000001234"
units_per_mm = 3200
```

| Setting | Default | Meaning |
|---|---|---|
| `serial` | first found | Serial number of this axis' controller (`chattct stage list`). |
| `units_per_mm` | `3200` | Controller units per millimeter (3200 for an 8MT173 at 1/8 step). Check it once by moving 1 mm and measuring. |
| `invert` | `false` | Reverse the axis direction. |
| `home_direction` | `-1` | Which limit switch homing goes to: `-1` lower, `1` upper. |

## `[bias]`

| Setting | Default | Meaning |
|---|---|---|
| `backend` | `"sim"` | `"keithley2400"` (2400 series, SCPI), `"keithley2600"` (2600 series, TSP) or `"keithley6517"` (6517A/B electrometer's built-in source). |
| `resource` | required | The VISA address, for example `"GPIB0::24::INSTR"`. See [Installation](installation.md#keithley-instruments-and-tektronix-oscilloscopes-visa) for more examples. |
| `visa_library` | NI-VISA | `"@py"` to use pyvisa-py instead of NI-VISA. |
| `channel` | `"a"` | 2600 series only: SMU channel `"a"` or `"b"`. |
| `max_abs_v` | `100` | **Hard limit.** Nothing, not even a confirmed request, can set a bias beyond this value. |
| `ramp_step_v` | `5` | Bias changes in steps of this size... |
| `ramp_delay_s` | `0.25` | ...with this pause between steps. |
| `compliance_a` | `1e-4` | Current limit in amperes. |

### Separate current meter (optional)

To measure the sensor current with an electrometer or picoammeter instead of
the bias supply:

```toml
[bias.ammeter]
backend = "keithley6514"     # "keithley6514", "keithley6485" (also 6487) or "keithley6517"
resource = "GPIB0::14::INSTR"
zero_correct = true
```

## `[digitizer]`

### PSI DRS4 evaluation board

| Setting | Default | Meaning |
|---|---|---|
| `backend` | `"sim"` | `"drs4"` |
| `channels` | `[1]` | Channels to read, 1 to 4. |
| `frequency_ghz` | `5.0` | Sampling rate, 0.7 to 5.12 GS/s. |
| `range_center_v` | `0.0` | Center of the 1 V input range, -0.5 to 0.5 V. |
| `calibration_dir` | none | Folder with extra calibration files for PSI's library. Usually not needed: the board stores its calibration. |
| `library` | automatic | Full path of the DRS4 library, if it is not in a standard place. |

### Tektronix 4, 5 and 6 Series MSO

| Setting | Default | Meaning |
|---|---|---|
| `backend` | `"sim"` | `"tektronix"` |
| `resource` | required | VISA address, for example `"TCPIP0::192.168.1.30::inst0::INSTR"`. |
| `channels` | `[1]` | Channels to read. |
| `configure_trigger` | `false` | `true` applies `[digitizer.trigger]` when connecting (`ext` is the AUX input). `false` keeps the trigger set on the scope's front panel. |
| `setup_commands` | none | SCPI commands sent when connecting, for example `["CH1:SCAle 0.02", "HORizontal:SCAle 20e-9"]`. |

The scope does the averaging itself.

### Trigger: `[digitizer.trigger]`

| Setting | Default | Meaning |
|---|---|---|
| `source` | `"ext"` | `"ext"` (external trigger input) or `"ch1"` to `"ch4"`. |
| `level_v` | `-0.05` | Trigger level in volts. |
| `negative_edge` | `true` | `true` triggers on a falling edge. |
| `delay_ns` | `150` | Trigger delay in nanoseconds. |
| `mode` | `"normal"` | `"normal"` waits for a trigger. `"auto"` reads out anyway after `auto_ms` without one. `"software"` never waits, which is useful before you have any signal. |
| `auto_ms` | `100` | Wait time for `"auto"` mode. |

You can change the trigger at any time in the GUI's **Waveform** tab.

## `[safety]`

| Setting | Default | Meaning |
|---|---|---|
| `confirm_above_v` | `200` | Setting a bias larger than this (in absolute value) needs explicit confirmation from a person: a dialog in the GUI, or `--confirm` on the command line. |
| `max_scan_points` | `200000` | Largest scan allowed. |
| `mcp_allow_confirm` | `false` | `true` lets the AI assistant confirm high bias itself. Leave it `false` unless you are sure. |

## `[mcp]`

Settings for the AI assistant server that runs inside the GUI. See
[AI assistant control](llm-control.md).

| Setting | Default | Meaning |
|---|---|---|
| `host` | `"127.0.0.1"` | Only programs on this computer can connect. Don't change it unless you know what you are doing: anyone who can reach the server can control the setup. |
| `port` | `8765` | |
| `autostart` | `false` | Start the server whenever the GUI starts. |

## `[sim]`

Parameters of the simulated sample (edge position, focus, beam waist, and so
on), used only by the simulators. The defaults are fine for trying out the
software.
