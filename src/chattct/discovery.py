"""Find connected instruments, for the GUI's Init tab, ``chattct devices`` and the MCP server.

Every probe is independent: a missing driver package or permission problem is
reported as a string for that instrument instead of failing the whole search.
"""

from __future__ import annotations


def _laser() -> list[dict]:
    from .laser.device import HidapiTransport

    out = []
    for d in HidapiTransport.enumerate():
        out.append({"serial": d.get("serial_number") or "", "product": d.get("product_string") or "",
                    "path": (d.get("path") or b"").decode(errors="replace")})
    return out


def _usmc() -> list[str]:
    from .stages.usmc import UsmcController

    out = []
    for c in UsmcController.find_all():
        try:
            out.append(c.serial())
        finally:
            c.close()
    return out


def _ximc() -> list:
    from .stages.ximc import enumerate_devices

    return enumerate_devices()


def _visa() -> list[str]:
    import pyvisa

    rm = pyvisa.ResourceManager()
    try:
        return list(rm.list_resources())
    finally:
        rm.close()


def _drs4() -> list[dict]:
    from .digitizer.drs4 import DRS4

    try:
        d = DRS4()
    except Exception as exc:
        if "no board" in str(exc).lower() or "not found" in str(exc).lower():
            return []
        raise
    try:
        return [d.info()]
    finally:
        d.close()


PROBES = {"laser": _laser, "usmc": _usmc, "ximc": _ximc, "visa": _visa, "drs4": _drs4}


def find_devices(which: list[str] | None = None) -> dict:
    """Probe the buses. Returns ``{kind: [found...]}`` or ``{kind: "unavailable: why"}``."""
    found: dict = {}
    for kind, probe in PROBES.items():
        if which and kind not in which:
            continue
        try:
            found[kind] = probe()
        except Exception as exc:
            found[kind] = f"unavailable: {type(exc).__name__}: {exc}"
    return found
