# User guide

This guide shows how to run measurements with ChatTCT: first with the GUI, then
with the command line and from Python. All three control the same instruments
with the same safety limits, so you can mix them freely, for example by
aligning in the GUI and running a long scan from a script.

- [Before you start](#before-you-start)
- [The GUI](#the-gui)
- [A typical measurement session](#a-typical-measurement-session)
- [The command line](#the-command-line)
- [Python API](#python-api)
- [Data files](#data-files)

## Before you start

- Activate the Python environment ChatTCT is installed in (see
  [Installation](installation.md)).
- Add `--simulate` to any command to use simulated instruments instead of the
  real ones. This is the safest way to learn the software.

## The GUI

Start it with:

```bash
chattct gui
```

The GUI opens even when some instruments are missing or switched off. You can
connect them later from the **Init** tab.

The window has three areas:

- the **Instruments** panel on the left, always visible,
- the **tabs** on the right, for setup, waveforms, routines, scans and the AI assistant,
- the **Log** at the bottom, which shows every action as it happens.

### Instruments panel

![The Waveform tab and the Instruments panel](images/gui-waveform.png)

- **SAFE STATE** (red): stops the stages, cancels running jobs, ramps the bias
  to 0 V and turns off the laser. Use it whenever something looks wrong.
- **Laser:** pulse rate, on and off, and the DAC level (pulse amplitude).
- **Bias:** target voltage, **Ramp to target** and **Off**. The line below shows
  the measured voltage and current and whether the output is on. Above
  `safety.confirm_above_v` a dialog asks you to confirm.
- **Stage:** drag the round **X / Y** pad or the **Z** lever to move: the
  further you push, the faster the stage moves, and it stops when you let go.
  **Max speed** sets the top speed, and **Flip** reverses an axis on the pad if
  it moves the wrong way on screen. Below are step buttons (`-` and `+` move by
  **Step** micrometers), absolute moves (**Go**), **Home** for each axis, and **Stop**.

### Init tab

![The Init tab](images/gui-init.png)

Set up and connect the instruments:

1. Click **Find devices**. The **Devices found** box lists what is plugged in,
   and the drop-down lists fill with the serial numbers, ports and VISA
   addresses found.
2. For each instrument, choose the device type and its address, then click
   **Connect**. The dot turns green when the instrument is connected.
3. Click **Save config...** to keep these settings in your
   [configuration file](configuration.md).

**Load config...** opens another configuration file, and **Connect all**
connects every instrument at once. The working folder for your data is also
set here.

### Waveform tab

Shows the live, averaged waveform from the digitizer:

- **Start live** starts and stops continuous acquisition.
- **Averages** sets how many pulses are averaged.
- **Trigger**: the trigger mode. Use `normal` once you see a signal, and `auto`
  or `software` while you are still searching for one (see
  [Configuration](configuration.md#trigger-digitizertrigger)).
- **Trigger source**, **level**, **falling** and **delay** change the trigger
  without reconnecting.
- **Time view** zooms in on the pulse; `full` shows the whole record.
- The numbers at the top right are the pulse amplitude, charge (integral),
  rise time and signal-to-noise ratio.

### Set-up routines tab

![The Set-up routines tab](images/gui-routines.png)

Automatic routines that help you align a sample:

- **Find signal:** scans the X-Y area you give in coarse steps and goes to the
  point with the largest signal. Use it when you don't know where the sensor is.
- **Find edge:** scans across a sensor edge along one axis, then reports the
  edge position and the beam width.
- **Focus:** repeats the edge scan at several Z positions and moves to the Z
  with the sharpest edge, which is the laser focus.

The plot and text box on the right show the result of the last routine.

### Scan tab

![The Scan tab](images/gui-scan.png)

Runs a grid scan and shows a live map of the result:

- On the left, set the grid: start (`x0_um`), step (`dx_um`) and number of
  points (`nx`) for each axis, the number of **averages** per point, and
  optionally a list of **bias** voltages (for example `-50, -100, -150`) to
  repeat the scan at each voltage.
- **sample** and **comment** are saved with the data. **save in** shows and
  changes the working folder.
- **snake ordering** scans every other row backwards to save travel time.
- **Start scan** starts it. **Cancel job** at the bottom right stops it; the
  points measured so far are kept.

The map on the right shows the maximum amplitude or the integral (**Show**) of
each point, for one **Channel** and **Bias**, and updates while the scan runs.
**Open scan...** shows a scan saved earlier. Double-click on the map to move the
stage to that point.

### MCP tab

Runs the server that lets an AI assistant control the setup, and lists every
action the assistant takes. See [AI assistant control](llm-control.md).

### Log

Every action from the GUI, the command line, scripts and the AI assistant
appears here as it happens. **Show** filters the messages, and **Follow** keeps
the newest line in view. The same log is saved as `actions.jsonl` in the
working folder.

## A typical measurement session

1. **Connect.** Start `chattct gui` and check in the **Init** tab that every
   instrument is connected.
2. **Laser on.** Set the rate (for example 1000 Hz) and click **On**.
3. **Bias.** Set a moderate bias, for example -50 V, and click **Ramp to target**.
4. **Find the signal.** In the **Waveform** tab, set **Trigger** to `auto` and
   click **Start live**. If you see no pulse, run **Find signal** in the
   **Set-up routines** tab, or move the stage with the pad until a pulse appears.
5. **Trigger.** Once the pulse is visible, adjust the trigger level and set
   **Trigger** back to `normal`.
6. **Find the edge and focus.** Use **Find edge** across the sensor edge, then
   **Focus** to find the best Z.
7. **Scan.** Set up the grid in the **Scan** tab, enter the sample name, and
   click **Start scan**.
8. **Finish.** Click **SAFE STATE** to ramp down the bias and switch off the laser.

## The command line

Every command starts with `chattct`. Global options come before the command:

| Option | Meaning |
|---|---|
| `-c FILE`, `--config FILE` | Use this configuration file. |
| `--simulate` | Use simulated instruments. |
| `-d DIR`, `--data-dir DIR` | Working folder for this run. |

Commands:

```bash
chattct status                        # state of every instrument
chattct devices                       # list connected lasers, stages, VISA instruments, DRS4 boards

chattct laser on --freq 1000          # start pulsing at 1 kHz
chattct laser dac 1650                # set the pulse amplitude DAC, in mV
chattct laser temp                    # laser head temperature
chattct laser off

chattct stage pos                     # current position
chattct stage move x=100 z=-20        # absolute move, micrometers
chattct stage move --rel y=50         # relative move
chattct stage home x
chattct stage list                    # stage controllers found
chattct stage off                     # power off the motors

chattct bias set -100                 # ramps to -100 V
chattct bias set -300 --confirm       # needed above safety.confirm_above_v
chattct bias read
chattct bias off

chattct acquire -n 200 --save wf.csv  # average 200 pulses, print metrics, save the waveform
chattct edge x -100 100 2             # edge along x from -100 to 100 um in 2 um steps
chattct focus -500 500 50 -60 60 2    # z from -500 to 500 in 50 um steps, edge from -60 to 60 in 2 um steps
chattct scan myscan.toml              # run a scan described in a file (see below)

chattct gui                           # graphical interface
chattct mcp                           # AI assistant server (see llm-control.md)
```

`chattct COMMAND --help` describes each command's options.

### Scan files

`chattct scan` reads the `[scan]` table of a TOML file:

```toml
[scan]
sample = "W5-diode-3"
comment = "edge-TCT, front side"
x0_um = -100
dx_um = 2
nx = 101
y0_um = 0
dy_um = 10
ny = 1
bias_v = [-50, -100, -150]   # leave out to keep the present bias
averages = 200
snake = true
```

Other settings: `z0_um`, `dz_um`, `nz`, `settle_s` (wait time after each
move), `rotation` (a 3 x 3 matrix) and `translation_um` (an X, Y, Z offset) to
scan along a tilted sample, and `temperature_k` (saved with the data).

`chattct scan` also reads `Parameters_*.dat` files saved by the original Windows
PSTCT program.

## Python API

Everything the GUI does is available from Python, which is the best way to
write your own measurement procedures:

```python
from chattct.setup import Setup
from chattct.scan import ScanSpec, run_scan, find_edge, focus

with Setup.from_file("~/.config/chattct/setup.toml") as s:
    s.laser_on(1000)
    s.set_bias(-150)
    s.move(x=0, y=0, z=0)

    print(s.acquire(100))                 # amplitude, charge, rise time, ...

    focus(s, -500, 500, 50, edge_start=-60, edge_stop=60, edge_step=2)
    run_scan(s, ScanSpec(x0_um=-100, dx_um=2, nx=101,
                         bias_v=[-50, -100, -150], averages=200, sample="W5-diode-3"))

    s.safe_state()
```

Use `Setup.from_file(None, simulate=True)` to work with simulated instruments.
Leaving the `with` block closes the connections but doesn't change the
instruments' state, so call `s.safe_state()` first, as above, when you are done.

## Data files

Each scan writes two files in the working folder, named after the sample and
the start time:

- **`<date>-<time>_<sample>.h5`** (HDF5), with:
  - `waveforms/ch<n>`: every averaged waveform, with shape
    (bias, z, y, x, samples),
  - `time_ns`: the time axis,
  - `position_um`, `bias_v`, `current_a`, `laser_temp_c`, `timestamp`:
    recorded at each point,
  - `amplitude_mv/ch<n>` and `charge_mv_ns/ch<n>`: the pulse amplitude and
    charge at each point, ready to plot as maps,
  - the full configuration and scan description as attributes.
- **`<date>-<time>_<sample>.json`**: the metadata (sample, comment, start and
  end time, points done, instrument identities, scan description and
  configuration), readable without any HDF5 tools.

`actions.jsonl` in the same folder logs every action, one JSON object per line.

Read a scan in Python with `h5py`:

```python
import h5py

with h5py.File("20261221-140455_W5-diode-3.h5") as f:
    t = f["time_ns"][:]
    w = f["waveforms/ch1"][:]       # (bias, z, y, x, samples)
    print(dict(f.attrs))
```
