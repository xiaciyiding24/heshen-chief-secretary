# -*- coding: utf-8 -*-
"""一击式 CLI：WorkBuddy 的 Bash 不接 stdio MCP，必须能用一条命令调通工具。

这一层守的是"命令看着成功、结果却不在 stdout"这类事故：每条测试都把 stdout
整段交给 json.loads，任何日志/提示混进来都会当场失败。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

from mcp_server import TOOLS

ROOT = Path(__file__).resolve().parents[1]


def _run(args, data_dir):
    env = dict(os.environ)
    env["HESHEN_DATA_DIR"] = str(data_dir)
    return subprocess.run(
        [sys.executable, "__main__.py", *args], cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", timeout=120,
    )


def test_tools_command_lists_every_real_tool(tmp_path):
    proc = _run(["tools", "--names"], tmp_path)
    assert proc.returncode == 0, proc.stderr[-500:]
    assert proc.stdout.split() == [t["name"] for t in TOOLS]


def test_tools_command_emits_full_json(tmp_path):
    proc = _run(["tools"], tmp_path)
    assert proc.returncode == 0, proc.stderr[-500:]
    tools = json.loads(proc.stdout)
    assert [t["name"] for t in tools] == [t["name"] for t in TOOLS]
    assert all(t["description"] for t in tools), "每个工具都要有描述"


def test_call_returns_tool_json_on_stdout(tmp_path):
    proc = _run(["call", "config_status", "{}"], tmp_path)
    assert proc.returncode == 0, proc.stderr[-500:]
    result = json.loads(proc.stdout)
    assert result["ok"] is True
    assert Path(result["data_dir"]).resolve() == Path(tmp_path).resolve(), \
        "CLI 没有遵守 HESHEN_DATA_DIR"


def test_call_reads_arguments_from_file(tmp_path):
    args_file = tmp_path / "args.json"
    args_file.write_text(json.dumps({"year": 2026, "month": 10}), encoding="utf-8")
    proc = _run(["call", "ledger_tax_calendar", "@%s" % args_file], tmp_path)
    assert proc.returncode == 0, proc.stderr[-500:]
    assert json.loads(proc.stdout)["ok"] is True


def test_call_rejects_bad_json(tmp_path):
    proc = _run(["call", "config_status", "{oops"], tmp_path)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["ok"] is False


def test_call_rejects_non_object_arguments(tmp_path):
    proc = _run(["call", "config_status", "[]"], tmp_path)
    assert proc.returncode == 2
    assert "JSON 对象" in json.loads(proc.stdout)["reason"]


def test_call_unknown_tool_is_an_error(tmp_path):
    proc = _run(["call", "no_such_tool", "{}"], tmp_path)
    assert proc.returncode == 2
    assert "未知工具" in json.loads(proc.stdout)["reason"]
