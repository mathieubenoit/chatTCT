# AI assistant control (MCP)

ChatTCT includes an [MCP](https://modelcontextprotocol.io) server, which lets an
AI assistant such as Claude operate the setup. You describe what you want in
plain language ("find the sensor, focus on its edge, then scan the edge from
-50 V to -200 V"), and the assistant calls ChatTCT's tools to do it, while you
watch every step.

The assistant gets the same tools as the GUI, and the same safety limits:
it cannot exceed the travel limits, the bias limit or the scan size limit, and
it cannot set a bias above `safety.confirm_above_v` (only a person can).

Install the `mcp` extra first: `pip install -e ".[mcp]"`.

## Option 1: from the GUI (recommended)

Run the server inside the GUI, so you and the assistant work on the same
instruments and you can see everything it does.

![The MCP tab](images/gui-mcp.png)

1. Start `chattct gui` and open the **MCP** tab.
2. Click **Start**. The server listens at `http://127.0.0.1:8765/mcp`, which
   only programs on this computer can reach.
3. Connect your assistant (below). The **Connect a client** box shows the
   exact command and configuration for your address and port.
4. Every call the assistant makes appears in the table, with its arguments and
   result or error. Double-click a row for details.

Select **Start with the GUI** to start the server every time the GUI opens.

**Claude Code** (in a terminal):

```bash
claude mcp add --transport http chattct http://127.0.0.1:8765/mcp
```

**Claude Desktop:** open **Settings > Developer > Edit config** and add the
`chattct` entry to `claude_desktop_config.json`, then restart Claude Desktop.
This needs [Node.js](https://nodejs.org) for `npx`:

```json
{
  "mcpServers": {
    "chattct": {"command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8765/mcp"]}
  }
}
```

## Option 2: without the GUI

The assistant can also start its own ChatTCT server. Don't do this while the GUI
is open: both would try to open the same instruments.

**Claude Code:**

```bash
claude mcp add chattct -- chattct --config ~/.config/chattct/setup.toml mcp
```

**Claude Desktop** (`claude_desktop_config.json`). Use the full path of the
`chattct` program inside your Python environment.

macOS:

```json
{
  "mcpServers": {
    "chattct": {
      "command": "/Users/YOU/chattct-venv/bin/chattct",
      "args": ["--config", "/Users/YOU/.config/chattct/setup.toml", "mcp"]
    }
  }
}
```

Windows (note the doubled backslashes):

```json
{
  "mcpServers": {
    "chattct": {
      "command": "C:\\Users\\YOU\\chattct-venv\\Scripts\\chattct.exe",
      "args": ["--config", "C:\\Users\\YOU\\.config\\chattct\\setup.toml", "mcp"]
    }
  }
}
```

Replace `YOU` with your user name. Add `"--simulate"` before `"mcp"` in
`args` to rehearse with simulated instruments.

## What the assistant can do

| Area | Tools |
|---|---|
| Overview | `get_status`, `find_devices`, `connect_instrument` |
| Laser | `laser_on`, `laser_off`, `laser_set_dac` |
| Stage | `move_stage`, `home_axis` |
| Bias | `set_bias`, `bias_off` |
| Digitizer | `acquire` (waveform and pulse metrics), `set_trigger`, `set_trigger_mode` |
| Routines | `start_find_signal`, `start_find_edge`, `start_focus`, `start_line_scan`, `start_adaptive_scan`, `start_scan` |
| Jobs | `job_status`, `cancel_job` |
| Data | `list_scans`, `scan_summary` |
| Safety | `safe_state` |

Routines and scans run as background jobs: the assistant starts one, checks
on it with `job_status`, and can cancel it.

## Safety

- All limits are enforced by ChatTCT itself, not by the assistant. See the
  [`[safety]` settings](configuration.md#safety).
- High bias needs a person: set it in the GUI or with
  `chattct bias set ... --confirm`. Only set `safety.mcp_allow_confirm = true`
  if you accept that the assistant can confirm it alone.
- Keep the server on `127.0.0.1`. Anyone who can reach it can control the setup.
- Every call is logged with `source = "mcp"` in `actions.jsonl`, and shown in
  the GUI's **Log** and **MCP** tab.
- The red **SAFE STATE** button always works, also while the assistant is
  running a job.

## Example requests

- "What's connected, and what's the current bias?"
- "Turn on the laser at 1 kHz, ramp the bias to -100 V, and show me the pulse."
- "I don't see a signal. Search the area x from -2 mm to 2 mm, y from -2 mm to 2 mm."
- "Find the edge along x near the current position and focus the laser on it."
- "Scan x from -50 to 350 um in 5 um steps at -50, -100 and -150 V, 200 averages."
- "Summarize the last scan: where is the signal strongest?"
