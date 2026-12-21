# ChatTCT: control software for Particulars scanning-TCT setups

ChatTCT runs a [Particulars](https://www.particulars.si) scanning Transient
Current Technique (TCT) setup from Linux, macOS or Windows. It drives the
pulsed laser, the motorized stages, the bias supply and the digitizer, and
records scans to HDF5 files.

You can use it four ways, all sharing the same instruments and safety limits:

- a **graphical interface** (GUI) for everyday work,
- a **command line** (`chattct ...`) for quick actions and scripts,
- a **Python API** for your own measurement programs and Jupyter notebooks,
- an **MCP server**, so an AI assistant such as Claude can help you align the
  setup, find the signal, focus the laser and run scans.

![The Scan tab showing a live amplitude map](docs/images/gui-scan.png)

> **Project status.** Every part is tested against simulated instruments on
> Linux, macOS and Windows. It has been used with real Standa 8SMC5 stages and
> a DRS4 V5 board on macOS. Other hardware combinations, and Windows with real
> hardware, are not yet tested: please read the
> [first-run checklist](docs/hardware-checklist.md) before you connect a
> detector, and [report](#getting-help) what works and what doesn't.
>
> ChatTCT is an independent project. It is not an official Particulars product.

## Supported hardware

| Instrument | Models | Connection |
|---|---|---|
| Laser | Particulars pulsed laser drivers | USB |
| Stages | Standa 8SMC4-USB and 8SMC5-USB (XIMC) | USB |
| | Standa 8SMC1-USBhF ("uSMC") | USB |
| Bias supply | Keithley 2400 series (2410 and others) | GPIB, RS-232 |
| | Keithley 2600 series SourceMeters (2601B to 2657A) | GPIB, LAN, USB |
| | Keithley 6517A/B electrometer (built-in 1000 V source) | GPIB, RS-232 |
| Current meter (optional) | Keithley 6514, 6485, 6487, 6517A/B | GPIB, RS-232 |
| Digitizer | PSI DRS4 evaluation board V5 | USB |
| | Tektronix 4, 5 and 6 Series MSO oscilloscopes | LAN, USB |

Every instrument also has a simulator, so you can try the software, write
scripts and train new users without any hardware.

## Quick start (no hardware needed)

You need Python 3.10 or newer and Git.

**Linux and macOS**

```bash
git clone https://github.com/mathieubenoit/chatTCT.git
cd chatTCT
python3 -m venv ~/chattct-venv
source ~/chattct-venv/bin/activate
pip install -e ".[gui]"
chattct --simulate gui
```

**Windows** (PowerShell)

```powershell
git clone https://github.com/mathieubenoit/chatTCT.git
cd chatTCT
py -m venv $HOME\chattct-venv
& $HOME\chattct-venv\Scripts\Activate.ps1
pip install -e ".[gui]"
chattct --simulate gui
```

The GUI opens with simulated instruments. Turn on the laser, set a bias, and
look at the pulse in the **Waveform** tab, or start a scan in the **Scan** tab.

To connect real instruments, follow the [installation guide](docs/installation.md).

## Documentation

| Guide | What it covers |
|---|---|
| [Installation](docs/installation.md) | Step-by-step setup on Linux, macOS and Windows, including USB drivers and the DRS4 library |
| [Configuration](docs/configuration.md) | The `setup.toml` file: instruments, addresses, limits and safety settings |
| [User guide](docs/user-guide.md) | The GUI, the command line, the Python API and the data files |
| [AI assistant control (MCP)](docs/llm-control.md) | Connecting Claude Code or Claude Desktop, and what the assistant can and cannot do |
| [First-run checklist](docs/hardware-checklist.md) | What to check the first time you connect each instrument, and troubleshooting |
| [Architecture](docs/architecture.md) | How the code is organized, for developers |
| [Protocols](docs/protocols/) | USB protocols of the laser and the uSMC stage controllers |

## Safety

Safety limits are enforced in one place, the `Setup` object, so the GUI, the
command line, scripts and the AI assistant all obey the same rules:

- the bias never exceeds `bias.max_abs_v`, and always ramps in small steps;
- bias above `safety.confirm_above_v` needs explicit confirmation from a person;
- the stages never leave their configured travel range;
- a scan can't exceed `safety.max_scan_points`;
- the red **SAFE STATE** button (or `safe_state` for the assistant) ramps the
  bias down, stops the stages and turns off the laser.

Every action is written to `actions.jsonl` in the data folder, with its
source (GUI, command line, API or assistant).

## Getting help

Open an issue on GitHub with:

- your operating system and Python version (`python --version`),
- the output of `chattct devices`,
- the full error message, and the last lines of `actions.jsonl` if relevant.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

ChatTCT is free software, released under the GNU General Public License,
version 3 or later (GPL-3.0-or-later). See [LICENSE](LICENSE). The DRS4
support links against PSI's DRS library, which is also GPL-3.0.
