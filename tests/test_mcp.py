import asyncio
import json
import time

import pytest

mcp = pytest.importorskip("mcp")

from chattct.config import load_config
from chattct.mcp_server import build_server
from chattct.setup import Setup


def call(server, name, **args):
    res = asyncio.run(server.call_tool(name, args))
    # mcp 1.x returns (content, structured) or content; 2.x returns a result object
    if isinstance(res, tuple):
        res = res[1] if res[1] is not None else res[0]
    if hasattr(res, "structured_content") and res.structured_content is not None:
        res = res.structured_content
    if isinstance(res, dict) and set(res) == {"result"}:
        res = res["result"]
    if isinstance(res, list) and res and hasattr(res[0], "text"):
        res = json.loads(res[0].text)
    if hasattr(res, "content"):
        if getattr(res, "is_error", False) or getattr(res, "isError", False):
            raise RuntimeError(res.content[0].text)
        res = json.loads(res.content[0].text)
    return res


@pytest.fixture
def server(tmp_path):
    cfg = load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)},
                                 "safety": {"confirm_above_v": 90}})
    setup = Setup(cfg)
    yield build_server(setup), setup
    setup.close()


def test_tools_listed(server):
    srv, _ = server
    names = {t.name for t in asyncio.run(srv.list_tools())}
    assert {"get_status", "move_stage", "set_bias", "start_focus", "job_status", "safe_state"} <= names


def test_workflow_through_mcp(server):
    srv, setup = server
    call(srv, "laser_on", frequency_hz=1000)
    call(srv, "set_bias", volts=-80)
    with pytest.raises(Exception):
        call(srv, "set_bias", volts=-95)  # above confirm threshold: model may not do it
    assert setup.bias.measure().voltage_v == -80
    call(srv, "move_stage", x=100, z=0)
    m = call(srv, "acquire", averages=10)
    assert m["amplitude_mv"] < -30 and len(m["waveform"]["mv"]) == 128
    job = call(srv, "start_find_edge", axis="x", start=-60, stop=60, step=4, averages=5)
    for _ in range(200):
        st = call(srv, "job_status", job_id=job["job_id"])
        if st["state"] != "running":
            break
        time.sleep(0.05)
    assert st["state"] == "done" and st["result"]["found"]
    call(srv, "safe_state")
    assert not setup.laser.enabled
    log = (setup.data_dir / "actions.jsonl").read_text()
    assert '"source": "mcp"' in log


def test_connect_instrument_cannot_loosen_limits():
    from chattct.mcp_server import _no_looser_limits

    old = {"backend": "sim", "max_abs_v": 100.0, "x": {"min_um": -10.0, "max_um": 10.0}}
    new = _no_looser_limits(old, {"backend": "keithley2400", "max_abs_v": 1000,
                                  "x": {"min_um": -50.0, "max_um": 5.0, "serial": "A"}})
    assert new["max_abs_v"] == 100.0 and new["backend"] == "keithley2400"
    assert new["x"] == {"min_um": -10.0, "max_um": 5.0, "serial": "A"}


def test_tool_calls_are_recorded(server):
    srv, setup = server
    call(srv, "laser_on", frequency_hz=2000)
    with pytest.raises(Exception):
        call(srv, "move_stage", x=1e9)
    calls = [r for _, r in setup.log_since(0) if r["action"] == "mcp_call"]
    assert calls[0]["tool"] == "laser_on" and calls[0]["ok"] and "2000" in calls[0]["args"]
    assert calls[-1]["tool"] == "move_stage" and not calls[-1]["ok"] and "limit" in calls[-1]["error"]


def test_http_server_starts_and_answers(tmp_path):
    import socket
    import urllib.request

    from chattct.mcp_server import HttpServer

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    setup = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}))
    srv = HttpServer(setup, port=port)
    srv.start()
    try:
        assert srv.running, srv.error
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"}}}).encode()
        req = urllib.request.Request(srv.url, body, {"Content-Type": "application/json",
                                                     "Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200 and b"chattct" in r.read()
        assert srv.requests >= 1 and "127.0.0.1" in srv.clients
    finally:
        srv.stop()
        setup.close()
    assert not srv.running
