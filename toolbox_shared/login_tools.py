"""Manual login routing uses the same state directories as the business tools."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

# tool_id -> data subdirectory key; every tool keeps its own auth state and profile under data/<tool_id>/.
STATE_DIRS = {tool_id: tool_id for tool_id in (
    "power-adjust", "section-analysis", "online-energy", "wind-forecast", "market-table",
    "transaction-info", "power-benefit", "spot-price", "daily-pdf-parser", "report",
    "market-report", "guangdong-price",
)}


def login_tool(workspace: Path, tool_id: str):
    from types import SimpleNamespace
    from .auth_loader import load_login_module, standalone_login
    from .credentials import read_login_config
    from .storage import tool_data_dir
    state = tool_data_dir(tool_id, workspace=workspace)
    config = read_login_config(state / "config.json", tool_data_dir("online-energy", "config.json", workspace=workspace), workspace=workspace)
    auth = load_login_module(workspace, module_name="manual_login_" + tool_id.replace("-", "_"), state_dir=state)
    standalone_login(auth, SimpleNamespace(username=str(config.get("username") or ""), password=str(config.get("password") or "")),
                     app_url=auth.LOGIN_URL, log=print, label=tool_id)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from toolbox_shared.login_tools import login_tool, STATE_DIRS
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--tool", choices=STATE_DIRS, required=True)
    args = parser.parse_args()
    login_tool(args.workspace, args.tool)
