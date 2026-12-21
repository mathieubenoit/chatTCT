# Architecture

This page is for developers who want to change ChatTCT or add an instrument.

## Overview

ChatTCT is a Python package in three layers:

```
   GUI (Qt)    command line    Python scripts    MCP server (AI assistant)
       \             |               |                  /
        +------------+------ Setup --+-----------------+
                             |  safety limits, action log, jobs
          +---------+--------+---------+-----------+
        laser    stages     bias    digitizer    scans and routines
          |         |         |         |
     USB HID   libusb/serial  VISA   DRS4 shim / VISA
```

1. **Drivers**, one package per kind of instrument. Each defines a common
   interface, one or more hardware backends, and a simulator.
2. **`Setup`** (`setup.py`), the one object that owns the instruments. It
   enforces the safety limits, logs every action to `actions.jsonl`, and runs
   long operations as cancellable jobs.
3. **Interfaces**, thin layers over `Setup`: the GUI, the command line, the MCP
   server and the Python API. None of them can do anything the others can't,
   and none of them can bypass the limits in `Setup`.

## Source layout

| Path | Contents |
|---|---|
| `src/chattct/setup.py` | `Setup`: instruments, limits, logging, safe state |
| `src/chattct/config.py` | Loading and checking `setup.toml`; import of old PSTCT `Parameters_*.dat` files |
| `src/chattct/jobs.py` | Background jobs (scans, routines) that can be polled and cancelled |
| `src/chattct/discovery.py` | Finding connected instruments (`chattct devices`, the Init tab) |
| `src/chattct/analysis.py` | Waveform figures of merit: amplitude, charge, rise time, SNR |
| `src/chattct/laser/` | Particulars laser: USB HID protocol, device, simulator |
| `src/chattct/stages/` | Stage interface; Standa uSMC (libusb), XIMC (libximc or built-in serial driver), simulator |
| `src/chattct/bias/` | Bias supplies with ramping and limits: Keithley 2400, 2600, 6517; separate ammeters; simulator |
| `src/chattct/digitizer/` | DRS4 (through the C shim), Tektronix MSO (VISA), simulator; trigger settings |
| `src/chattct/scan/` | Scan geometry, the scan engine (HDF5 output), set-up routines (find signal, edge, focus, adaptive scans) |
| `src/chattct/gui/` | Qt GUI: main window, Init tab, joystick, scan map, log pane, MCP tab |
| `src/chattct/mcp_server.py` | MCP tools and the HTTP server used by the GUI |
| `src/chattct/cli.py` | The `chattct` command |
| `native/drs4/` | C++ shim over PSI's DRS library, loaded with `ctypes`; Makefile and CMake build |
| `udev/` | Linux udev rules |
| `tests/` | Tests, all running against the simulators |
| `tools/make_screenshots.py` | Renders the screenshots in `docs/images` |

## Design choices

- **Simulators everywhere.** Every instrument has a simulator, and the
  simulated laser, stage, bias and digitizer are linked through a simple sample
  model (an edge, a focus, a depletion voltage). Routines and scans can be
  developed and tested without hardware, and the whole test suite runs on
  simulators.
- **Pure Python where possible.** The laser, the stages and the VISA
  instruments need only Python packages. The DRS4 board is the exception: PSI's
  C++ library is compiled into a small shared library with a plain C API
  (`native/drs4/drs4shim.cpp`), loaded with `ctypes`.
- **Safety in one place.** Travel limits, the bias limit, ramping, confirmation
  above a threshold and the scan size limit all live in `Setup` and the
  drivers, never in the interfaces.
- **One open instrument, many interfaces.** The GUI can host the MCP server in
  the same process (`gui/mcp_tab.py`), so a person and an AI assistant work on
  the same instruments and see each other's actions in the log.
- **Plain data.** Scans are HDF5 files with a JSON sidecar holding the
  metadata; the action log is JSON Lines.

## Adding an instrument

1. Implement the interface of its kind (for example `BiasSource` in
   `bias/__init__.py`, `Axis` in `stages/base.py`, `Digitizer` in
   `digitizer/__init__.py`).
2. Register the backend name in the kind's `build_...` function (and in its
   `BACKENDS` table, where there is one), and add it to the Init tab
   (`gui/init_tab.py`).
3. Add discovery in `discovery.py` if it can be found automatically.
4. Write tests against a fake transport, like `tests/test_ximc_serial.py` or
   the Keithley tests in `tests/test_bias.py`.
5. Document it in `docs/configuration.md` and the README's hardware table.

## Protocols

- [Particulars laser, USB HID](protocols/laser-usb-hid.md)
- [Standa 8SMC1-USBhF (uSMC), USB](protocols/standa-usmc.md)

The XIMC serial protocol (8SMC4/8SMC5) follows Standa's published
documentation; see `stages/ximc_serial.py`.
