# Installation

This guide takes you from a fresh computer to a working setup. Follow the
section for your operating system, then [connect your instruments](#3-connect-your-instruments).

- [1. Install Python and ChatTCT](#1-install-python-and-chattct)
  - [Linux](#linux)
  - [macOS](#macos)
  - [Windows](#windows)
- [2. Check the installation with the simulator](#2-check-the-installation-with-the-simulator)
- [3. Connect your instruments](#3-connect-your-instruments)
- [4. Build the DRS4 library (DRS4 users only)](#4-build-the-drs4-library-drs4-users-only)
- [5. Create your configuration file](#5-create-your-configuration-file)
- [Updating ChatTCT](#updating-chattct)

## Which extras do I need?

ChatTCT is installed with `pip install -e ".[extras]"`. The extras pull in the
Python packages for each part of the setup. Pick the ones you need, or use
`hardware` for all instrument drivers at once.

| Extra | Installs | You need it for |
|---|---|---|
| `gui` | PySide6, pyqtgraph | the graphical interface |
| `mcp` | mcp | AI assistant control |
| `laser` | hidapi | the Particulars laser |
| `ximc` | libximc, pyserial | Standa 8SMC4/8SMC5 stage controllers |
| `usmc` | pyusb (and libusb-package on Windows) | Standa 8SMC1-USBhF stage controllers |
| `bias` | pyvisa | Keithley instruments and Tektronix oscilloscopes |
| `hardware` | all of `laser`, `ximc`, `usmc` and `bias` | a complete setup |
| `test` | pytest | running the test suite |

A typical lab computer uses `".[hardware,gui,mcp]"`.

## 1. Install Python and ChatTCT

### Linux

These steps are for Ubuntu and Debian. Other distributions need the same
packages under their own names.

1. Install Python, Git, and the libraries the GUI and the USB drivers use:

   ```bash
   sudo apt update
   sudo apt install python3 python3-venv python3-dev git build-essential \
       libusb-1.0-0-dev libhidapi-hidraw0 \
       libegl1 libgl1 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libfontconfig1 libdbus-1-3
   ```

2. Download ChatTCT and install it in its own Python environment:

   ```bash
   git clone https://github.com/mathieubenoit/chatTCT.git ~/chattct
   cd ~/chattct
   python3 -m venv ~/chattct-venv
   source ~/chattct-venv/bin/activate
   pip install -e ".[hardware,gui,mcp]"
   ```

3. Let your user account open the instruments without `sudo`. The udev rules
   give the `plugdev` group access to the laser, the DRS4 board and the uSMC
   controllers, and give 8SMC4/5 controllers stable names under `/dev/ximc/`:

   ```bash
   sudo cp udev/60-chattct.rules /etc/udev/rules.d/
   sudo udevadm control --reload
   sudo udevadm trigger
   sudo usermod -aG plugdev,dialout $USER
   ```

   Log out and log back in so the new groups take effect.

4. **GPIB only:** if your Keithley is on GPIB, install a GPIB driver. With a
   National Instruments GPIB-USB adapter, install
   [linux-gpib](https://linux-gpib.sourceforge.io/) and then
   `pip install gpib-ctypes`. Alternatively, use a Prologix adapter or the
   Keithley's RS-232 port, which need no extra driver.

Each time you open a new terminal, activate the environment with
`source ~/chattct-venv/bin/activate` before you run `chattct`.

### macOS

Tested on macOS 26 on Apple Silicon. Intel Macs work the same way.

1. Install Apple's command-line tools (compilers) and
   [Homebrew](https://brew.sh) if you don't have them:

   ```bash
   xcode-select --install
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```

2. Install Python and the USB libraries:

   ```bash
   brew install python git libusb hidapi pkg-config
   ```

3. Download ChatTCT and install it in its own Python environment:

   ```bash
   git clone https://github.com/mathieubenoit/chatTCT.git ~/chattct
   cd ~/chattct
   python3 -m venv ~/chattct-venv
   source ~/chattct-venv/bin/activate
   pip install -e ".[hardware,gui,mcp]"
   ```

macOS needs no extra permissions or drivers for the laser, the stage
controllers or the DRS4 board.

**Standa 8SMC4/8SMC5 on Apple Silicon:** Standa's `libximc` package only
contains an Intel library for macOS, which can't load into an Apple Silicon
Python. ChatTCT detects this and uses its own built-in driver, which talks to
the controllers directly over their USB serial port. You don't need to do
anything. See [Configuration](configuration.md#standa-8smc48smc5-ximc) to
choose a driver explicitly.

**GPIB on macOS:** install NI-VISA and NI-488.2 from National Instruments, or
use a Prologix adapter or the Keithley's RS-232 port.

Each time you open a new terminal, activate the environment with
`source ~/chattct-venv/bin/activate` before you run `chattct`.

### Windows

The test suite runs on Windows with simulated instruments. Windows with real
instruments is not yet tested: see the notes for each instrument below.

1. Install [Python](https://www.python.org/downloads/windows/) 3.10 or newer.
   In the installer, select **Add python.exe to PATH**.

2. Install [Git for Windows](https://git-scm.com/download/win).

3. Open **PowerShell** and download ChatTCT:

   ```powershell
   git clone https://github.com/mathieubenoit/chatTCT.git $HOME\chattct
   cd $HOME\chattct
   ```

4. Create a Python environment for ChatTCT and install it:

   ```powershell
   py -m venv $HOME\chattct-venv
   & $HOME\chattct-venv\Scripts\Activate.ps1
   pip install -e ".[hardware,gui,mcp]"
   ```

   If PowerShell refuses to run `Activate.ps1`, allow local scripts once with
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` and try again. In the
   classic Command Prompt, activate with `%USERPROFILE%\chattct-venv\Scripts\activate.bat`.

Each time you open a new PowerShell window, activate the environment with
`& $HOME\chattct-venv\Scripts\Activate.ps1` before you run `chattct`.

## 2. Check the installation with the simulator

With the environment active, run:

```bash
chattct --simulate status
chattct --simulate gui
```

The first command prints the state of the simulated instruments. The second
opens the GUI. If both work, ChatTCT is installed correctly.

Developers can also run the test suite (install the `test` extra first):

```bash
pip install -e ".[test]"
python -m pytest -q
```

## 3. Connect your instruments

Plug in your instruments, then run:

```bash
chattct devices
```

It lists the lasers, stage controllers, VISA instruments and DRS4 boards it
finds. If an instrument is missing, check the notes for it below and the
[troubleshooting section](hardware-checklist.md#troubleshooting).

### Particulars laser

| | |
|---|---|
| Linux | Works after the udev rules are installed (step 3 of the Linux install). |
| macOS | Works out of the box. |
| Windows | Works out of the box: Windows' built-in USB HID driver is used. |

### Standa 8SMC4 and 8SMC5 (XIMC)

The controllers appear as USB serial ports.

| | Port name | Notes |
|---|---|---|
| Linux | `/dev/ximc/<serial>` (with the udev rules) or `/dev/ttyACM0` | |
| macOS | `/dev/cu.usbmodem<serial>1` | ChatTCT's built-in driver is used on Apple Silicon. |
| Windows | `COM3`, `COM4`, ... | Windows 10 and 11 load the serial driver automatically. If a controller shows up without a COM port in Device Manager, install Standa's XILab software, which includes the driver. |

### Standa 8SMC1-USBhF (uSMC)

ChatTCT talks to these older controllers directly through libusb.

| | |
|---|---|
| Linux | Works after the udev rules are installed. |
| macOS | Works with Homebrew's `libusb`. |
| Windows | **Experimental.** libusb needs the WinUSB driver. Use [Zadig](https://zadig.akeo.ie) to install WinUSB for each controller. This replaces Standa's own driver, so Standa's software won't see the controllers until you reinstall it. |

### Keithley instruments and Tektronix oscilloscopes (VISA)

ChatTCT uses [PyVISA](https://pyvisa.readthedocs.io). PyVISA needs a VISA
library, either:

- **NI-VISA** from National Instruments (Windows, macOS, Linux). Required for
  GPIB through an NI adapter. Install NI-488.2 too for GPIB.
- **pyvisa-py**, a pure-Python VISA (`pip install pyvisa-py pyserial pyusb`).
  It handles RS-232, LAN (Tektronix scopes, Keithley 2600 series) and USB, and
  GPIB on Linux through linux-gpib. Set `visa_library = "@py"` in the
  instrument's section of the config to use it.

Typical addresses:

| Connection | Example address |
|---|---|
| GPIB, address 24 | `GPIB0::24::INSTR` |
| RS-232 on Linux | `ASRL/dev/ttyUSB0::INSTR` |
| RS-232 on macOS | `ASRL/dev/cu.usbserial-1410::INSTR` |
| RS-232 on Windows (COM3) | `ASRL3::INSTR` |
| LAN | `TCPIP0::192.168.1.30::inst0::INSTR` |

`chattct devices` lists the VISA addresses it can see.

### PSI DRS4 evaluation board

The DRS4 board needs a small compiled library, built from PSI's open-source
DRS software. See the next section.

| | |
|---|---|
| Linux | Works after the udev rules are installed. |
| macOS | Works out of the box. |
| Windows | First install PSI's DRS4 software for Windows (from the [PSI DRS download page](https://www.psi.ch/en/ltp-muon-physics/software-download)). It installs the USB driver. Check that PSI's `drsosc` program sees the board, then close it. |

## 4. Build the DRS4 library (DRS4 users only)

Skip this section if you use a Tektronix oscilloscope or only the simulator.

ChatTCT talks to the DRS4 board through a small library (the "shim") compiled
from PSI's DRS sources. You build it once.

1. Get PSI's DRS sources and unpack them. You need the `software` folder
   inside. ChatTCT is tested with version 5.0.6. Any of these works:

   - the source archive on the [PSI DRS download page](https://www.psi.ch/en/ltp-muon-physics/software-download)
     (`drs-5.0.5.tar.gz` at the time of writing),
   - PSI's repository at <https://bitbucket.org/ritt/drs4eb/>,
   - on Debian and Ubuntu, `apt source drs4eb`.

2. Build and install the library.

   **Linux and macOS:**

   ```bash
   cd ~/chattct
   make -C native/drs4 DRS_SRC=/path/to/drs/software install
   ```

   This installs `~/.local/lib/libchattct_drs4.so` (Linux) or
   `~/.local/lib/libchattct_drs4.dylib` (macOS). CMake works too, as on Windows.

   **Windows:** install the
   [Build Tools for Visual Studio](https://visualstudio.microsoft.com/downloads/#build-tools-for-visual-studio-2022)
   (select **Desktop development with C++**, which includes CMake). Then, in
   the **Developer PowerShell for VS**:

   ```powershell
   cd $HOME\chattct
   cmake -S native\drs4 -B native\drs4\build -DDRS_SRC=C:\path\to\drs\software
   cmake --build native\drs4\build --config Release
   cmake --install native\drs4\build --config Release
   ```

   This installs `%USERPROFILE%\.local\lib\chattct_drs4.dll`.

3. Check that ChatTCT finds the board:

   ```bash
   chattct devices
   ```

ChatTCT looks for the library in `~/.local/lib` and in `native/drs4/build`. To
keep it elsewhere, set the `CHATTCT_DRS4_LIB` environment variable to its full
path, or set `library = "/full/path"` in the `[digitizer]` section.

## 5. Create your configuration file

ChatTCT reads its settings from `setup.toml`:

| | Location |
|---|---|
| Linux and macOS | `~/.config/chattct/setup.toml` |
| Windows | `%USERPROFILE%\.config\chattct\setup.toml` |

The easiest way to create it is with the GUI:

1. Start `chattct gui`.
2. In the **Init** tab, click **Find devices**.
3. For each instrument, choose the device and its address, then click **Connect**.
4. Click **Save config...** and save to the location above.

You can also copy [`examples/setup.toml`](../examples/setup.toml) to that
location and edit it. [Configuration](configuration.md) explains every setting.

Then run `chattct status` (without `--simulate`) to check that every instrument
connects, and work through the [first-run checklist](hardware-checklist.md).

## Updating ChatTCT

```bash
cd ~/chattct            # Windows: cd $HOME\chattct
git pull
pip install -e ".[hardware,gui,mcp]"
```

Rebuild the DRS4 library only if `native/drs4` changed.
