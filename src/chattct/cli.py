"""Command-line interface: ``chattct <command>``.

The config file comes from ``--config``, else ``$CHATTCT_CONFIG``, else
``~/.config/chattct/setup.toml``; with none of those every instrument is simulated.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .errors import ChatTCTError


def _config_path(arg: str | None) -> str | None:
    for p in (arg, os.environ.get("CHATTCT_CONFIG"), "~/.config/chattct/setup.toml"):
        if p and Path(p).expanduser().exists():
            return str(Path(p).expanduser())
    if arg:
        raise ChatTCTError(f"config file not found: {arg}")
    return None


def _setup(args, connect: bool | str = True):
    from .setup import Setup

    path = _config_path(args.config)
    simulate = args.simulate or path is None
    if path is None:
        print("no config file found: using simulated instruments", file=sys.stderr)
    s = Setup.from_file(path, simulate=simulate, connect=connect)
    s.config_path = path
    if args.data_dir:
        s.set_data_dir(args.data_dir, source="cli")
    for name, err in s.connection_errors.items():
        print(f"warning: {name} not connected: {err}", file=sys.stderr)
    return s


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _scan_spec(path: str):
    from .config import load_legacy_dat, tomllib
    from .scan import ScanSpec

    p = Path(path)
    if p.suffix == ".dat":
        return ScanSpec.from_dict(load_legacy_dat(p)["scan"])
    return ScanSpec.from_dict(tomllib.loads(p.read_text()).get("scan", {}))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="chattct", description="ChatTCT: control software for Particulars scanning-TCT setups")
    ap.add_argument("-c", "--config", help="setup TOML file")
    ap.add_argument("--simulate", action="store_true", help="replace all instruments by simulators")
    ap.add_argument("-d", "--data-dir", help="working folder for scans, their metadata and the action log")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="show the state of all instruments")
    sub.add_parser("devices", help="list the lasers, stage controllers, VISA instruments and DRS4 boards found")

    lp = sub.add_parser("laser", help="laser control")
    lsub = lp.add_subparsers(dest="action", required=True)
    on = lsub.add_parser("on")
    on.add_argument("--freq", type=float, default=None, help="repetition rate in Hz")
    lsub.add_parser("off")
    lsub.add_parser("temp")
    dac = lsub.add_parser("dac")
    dac.add_argument("millivolts", type=float)
    seq = lsub.add_parser("sequence", help="upload a pulse-sequence file (experimental)")
    seq.add_argument("file")
    seq.add_argument("--mode", type=int, default=None)

    sp = sub.add_parser("stage", help="stage control")
    ssub = sp.add_subparsers(dest="action", required=True)
    ssub.add_parser("list", help="list connected uSMC and XIMC controllers")
    ssub.add_parser("pos")
    mv = ssub.add_parser("move")
    mv.add_argument("targets", nargs="+", help="e.g. x=100 z=-20 (um)")
    mv.add_argument("--rel", action="store_true")
    hm = ssub.add_parser("home")
    hm.add_argument("axis")
    dg = ssub.add_parser("diag", help="dump raw uSMC state bytes (for verifying the protocol)")
    dg.add_argument("axis")
    ssub.add_parser("off", help="power off the motors")

    bp = sub.add_parser("bias", help="bias supply")
    bsub = bp.add_subparsers(dest="action", required=True)
    bs = bsub.add_parser("set")
    bs.add_argument("volts", type=float)
    bs.add_argument("--confirm", action="store_true", help="needed above safety.confirm_above_v")
    bsub.add_parser("off")
    bsub.add_parser("read")

    aq = sub.add_parser("acquire", help="take an averaged waveform and print its metrics")
    aq.add_argument("-n", "--averages", type=int, default=100)
    aq.add_argument("--save", help="write time and waveform to this CSV file")

    sc = sub.add_parser("scan", help="run a scan from a TOML [scan] table or an old PSTCT .dat file")
    sc.add_argument("spec")
    sc.add_argument("-o", "--output")
    sc.add_argument("--confirm", action="store_true")

    ed = sub.add_parser("edge", help="find an edge along an axis")
    ed.add_argument("axis")
    ed.add_argument("start", type=float)
    ed.add_argument("stop", type=float)
    ed.add_argument("step", type=float)
    ed.add_argument("-n", "--averages", type=int, default=50)

    fc = sub.add_parser("focus", help="find the best z focus using an edge along x")
    for a in ("z_start", "z_stop", "z_step", "edge_start", "edge_stop", "edge_step"):
        fc.add_argument(a, type=float)
    fc.add_argument("-n", "--averages", type=int, default=50)

    mc = sub.add_parser("mcp", help="run the MCP server (stdio) for Claude Code / Claude Desktop")
    mc.add_argument("--transport", default="stdio", choices=["stdio", "streamable-http"])

    sub.add_parser("gui", help="start the graphical interface")

    args = ap.parse_args(argv)
    try:
        return _run(args)
    except ChatTCTError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def _run(args) -> int:
    if args.cmd == "stage" and args.action == "list":
        return _stage_list()
    if args.cmd == "devices":
        from .discovery import find_devices

        _print(find_devices())
        return 0
    if args.cmd == "gui":
        from .gui import main as gui_main

        # open the window even if some instruments are missing: they can be connected from the Init tab
        return gui_main(_setup(args, connect="lenient"))

    setup = _setup(args, connect="lenient" if args.cmd in ("mcp", "status") else True)
    try:
        if args.cmd == "status":
            _print(setup.status())
        elif args.cmd == "laser":
            L = setup.laser
            if args.action == "on":
                setup.laser_on(args.freq, source="cli")
            elif args.action == "off":
                setup.laser_off(source="cli")
            elif args.action == "dac":
                setup.laser_dac(args.millivolts, source="cli")
            elif args.action == "sequence":
                L.load_sequence(args.file, args.mode)
            if args.action == "temp":
                print(f"{L.temperature():.2f} degC")
            else:
                _print(L.status())
        elif args.cmd == "stage":
            if args.action == "pos":
                _print(setup.stage.position())
            elif args.action == "move":
                targets = {}
                for t in args.targets:
                    k, _, v = t.partition("=")
                    targets[k.strip()] = float(v)
                _print(setup.move(source="cli", relative=args.rel, **targets))
            elif args.action == "home":
                _print(setup.home(args.axis, source="cli"))
            elif args.action == "diag":
                ax = setup.stage[args.axis]
                raw = ax.ctrl.raw_state() if hasattr(ax, "ctrl") else None
                _print({"raw_hex": raw.hex(" ") if raw else None, "status": ax.status().__dict__})
            elif args.action == "off":
                setup.stage.power(False)
        elif args.cmd == "bias":
            if args.action == "set":
                _print(setup.set_bias(args.volts, confirm=args.confirm, source="cli"))
            elif args.action == "off":
                _print(setup.bias_off(source="cli"))
            else:
                _print(setup.bias.measure().__dict__)
        elif args.cmd == "acquire":
            m = setup.acquire(args.averages)
            if args.save and setup.last is not None:
                import numpy as np

                wf = setup.last
                cols = [wf.time_ns] + [wf.channel(c) for c in setup.digitizer.channels]
                hdr = "time_ns," + ",".join(f"ch{c}_mv" for c in setup.digitizer.channels)
                np.savetxt(args.save, np.column_stack(cols), delimiter=",", header=hdr, comments="")
            _print(m)
        elif args.cmd == "scan":
            from .scan import run_scan

            spec = _scan_spec(args.spec)
            print(f"{spec.n_points} points", file=sys.stderr)

            def progress(job):
                return run_scan(setup, spec, job=job, path=args.output, confirmed=args.confirm)

            job = setup.jobs.start("scan", progress, background=False)
            _print(job.summary())
            return 0 if job.state == "done" else 1
        elif args.cmd == "edge":
            from .scan import find_edge

            r = find_edge(setup, args.axis, args.start, args.stop, args.step, args.averages)
            r.pop("scan", None)
            _print(r)
        elif args.cmd == "focus":
            from .scan import focus

            _print(focus(setup, args.z_start, args.z_stop, args.z_step, "x", args.edge_start,
                         args.edge_stop, args.edge_step, args.averages))
        elif args.cmd == "mcp":
            from .mcp_server import run

            run(setup, args.transport)
    finally:
        setup.close()
    return 0


def _stage_list() -> int:
    from .discovery import find_devices

    _print(find_devices(["usmc", "ximc"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
