# Contributing to ChatTCT

Thank you for helping. Bug reports, hardware test results, documentation fixes
and new instrument drivers are all welcome.

## Reporting a problem

Open an issue on GitHub. Please include:

- your operating system and Python version,
- the output of `chattct devices` and `chattct status`,
- the full error message,
- what you expected to happen.

Reports that a piece of hardware *works* are useful too, since much of the
hardware support has only been tested on a few setups.

## Setting up for development

```bash
git clone https://github.com/mathieubenoit/chatTCT.git
cd chatTCT
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[gui,mcp,test]"
python -m pytest -q
```

The tests run entirely on simulated instruments. GUI tests need a display or
`QT_QPA_PLATFORM=offscreen`.

## Making a change

1. Create a branch for your change.
2. Keep commits small and focused, with a message that says what the change
   does ("Add Keithley 2470 bias supply", not "update").
3. Add or update tests. New drivers should be tested against a fake transport
   (see `tests/test_ximc_serial.py`).
4. Update the documentation in `docs/` when you change what users see.
5. Make sure `python -m pytest -q` passes, then open a pull request.

Continuous integration runs the tests on Linux, macOS and Windows, and builds
the DRS4 library on all three.

See [Architecture](docs/architecture.md) for how the code is organized and how
to add an instrument.

## Style

- Python 3.10 or newer, type hints where they help.
- Documentation in American English, in short, direct sentences.
- Never put safety limits in an interface (GUI, CLI, MCP): they belong in
  `Setup` and the drivers.

## License

By contributing, you agree that your contributions are licensed under the
GPL-3.0-or-later, like the rest of ChatTCT.
