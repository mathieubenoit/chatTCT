# First-run checklist and troubleshooting

Some details of the instruments could only be worked out from documentation
and the original Windows software, so check them once when you connect a new
setup. Do these steps **without a sensor** mounted, or with the bias off,
until the bias supply checks out.

## First-run checklist

### 1. Everything is detected

```bash
chattct devices
```

You should see the laser, one controller per stage axis, your VISA instruments
and the DRS4 board. On Linux, `lsusb` also shows the USB devices:

| Device | USB ID |
|---|---|
| Particulars laser | `c251:2201` |
| PSI DRS4 evaluation board | `04b4:1175` |
| Standa 8SMC4/8SMC5 | `1cbe:0007` |
| Standa 8SMC1-USBhF (uSMC) | `10c4:0230` (to be confirmed) |

### 2. Laser

1. `chattct laser on --freq 1000`, and check on an oscilloscope (or with a
   photodiode) that the laser pulses at 1 kHz.
2. `chattct laser temp` should give a sensible temperature (room temperature or
   a little above). If not, check `laser.temp_sensor` (`LM35` or `MCP9700`).
3. Change the DAC (`chattct laser dac 2000`) and check that the pulse changes.
4. `chattct laser off`.

### 3. Stages

1. `chattct stage list` lists the controllers and their serial numbers. Make
   sure each one is assigned to the right axis in the config: move each axis a
   little in the GUI and watch which one moves.
2. Check the travel limits (`min_um`, `max_um`) against your stages and your
   mechanics, so that nothing can collide.
3. Move 1000 um and measure the actual travel. If it is wrong, correct
   `um_per_step` (8SMC4/5) or `units_per_mm` (uSMC).
4. Check the direction of each axis. Use `invert` (uSMC) or the GUI's **Flip**
   option if needed.
5. uSMC only: run `chattct stage diag x` before and after a small move, and check
   which limit switch is the lower one before you use **Home**.

### 4. Bias supply

1. `chattct bias read` should show the instrument's voltage and current.
2. Set a small voltage first: `chattct bias set -5`, check it with a multimeter,
   then `chattct bias off`.
3. Check that `bias.max_abs_v` and `bias.compliance_a` are right for your
   sensor **before** you connect it.

### 5. Digitizer

1. With the laser on and a sensor biased, run `chattct acquire`, or use the GUI's
   **Waveform** tab.
2. `chattct status` should report the DRS4 timing calibration as valid.
3. If nothing arrives, set the trigger mode to `auto` or `software` (GUI
   **Waveform** tab, or `[digitizer.trigger] mode`) so the board reads out even
   without a trigger. `auto` still uses real triggers when they come; readouts
   without a trigger are counted and shown next to the pulse metrics.
4. Adjust the trigger source, level and delay until the pulse is stable, then
   go back to `normal`.

Please report what you found, including what worked, so the next user doesn't
have to repeat these checks: open an issue on GitHub.

## Troubleshooting

### All systems

**"no config file found: using simulated instruments"**
ChatTCT didn't find your `setup.toml`. Check its location in
[Configuration](configuration.md#where-the-file-lives), or pass it with
`chattct --config FILE`.

**An instrument shows "not connected" in `chattct status`**
The line before it (`warning: ... not connected: ...`) gives the reason.
Usually the device is unplugged or switched off, open in another program, or
its address in the config is wrong. Compare with `chattct devices`.

**The device is "busy" or "not accessible"**
Close any other program using it: the vendor's software, another `chattct`
window, or a `chattct mcp` server started by an AI assistant while the GUI is open.

**"libchattct_drs4 ... not found"**
Build the DRS4 library: see [Installation](installation.md#4-build-the-drs4-library-drs4-users-only).

**A Keithley doesn't answer**
Check the VISA address with `chattct devices`. Check the GPIB address or the
RS-232 baud rate and terminator in the instrument's front-panel menu.
With pyvisa-py, set `visa_library = "@py"`.

### Linux

**Permission denied, or devices found only with `sudo`**
Install the udev rules and add yourself to the `plugdev` and `dialout` groups
(see [Installation](installation.md#linux)), then log out and back in. Check
with `groups`.

**The GUI doesn't start: missing `libEGL`, `libxkbcommon` or `xcb` libraries**
Install Qt's system libraries:

```bash
sudo apt install libegl1 libgl1 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libfontconfig1 libdbus-1-3
```

**The GUI doesn't start: `undefined symbol ... Qt_6_PRIVATE_API`**
Another Qt installation (often from ROOT or conda) is loaded instead of the one
that comes with PySide6, usually through `LD_LIBRARY_PATH`. Start the GUI with

```bash
env -u LD_LIBRARY_PATH chattct gui
```

or remove the Qt folder from `LD_LIBRARY_PATH` in your shell profile.

### macOS

**"libusb not found"**
Run `brew install libusb`.

**8SMC4/8SMC5 controllers: libximc fails to load**
Expected on Apple Silicon Macs. ChatTCT uses its built-in driver instead when
`driver = "auto"` (the default). If you set `driver = "libximc"`, change it to
`"auto"` or `"native"`.

**The serial port name changes**
Use the `/dev/cu.usbmodem...` name that `chattct devices` shows. It includes the
controller's serial number, so it stays the same for a given controller.

### Windows

**`chattct` is not recognized as a command**
Activate the Python environment first: `& $HOME\chattct-venv\Scripts\Activate.ps1`.

**PowerShell won't run `Activate.ps1`**
Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

**uSMC controllers are not found**
They need the WinUSB driver, installed with [Zadig](https://zadig.akeo.ie). See
[Installation](installation.md#standa-8smc1-usbhf-usmc).

**The DRS4 board is not found**
Install PSI's DRS4 software for Windows, which includes the USB driver, and
check that PSI's `drsosc` program sees the board. Close `drsosc` before you
start ChatTCT.

**8SMC4/8SMC5 controllers have no COM port**
Install Standa's XILab software, which includes the driver, and check Device
Manager under **Ports (COM & LPT)**.
