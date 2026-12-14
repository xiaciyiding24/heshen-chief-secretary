# -*- coding: utf-8 -*-
"""珅府统一入口（Mode B 便捷启动 / 工具调用）。

用法：
  python __main__.py mcp                       # 启动 MCP Server（stdio）
  python __main__.py tools [--names]           # 列出全部工具（JSON；--names 只列名）
  python __main__.py call <工具> ['{json}']    # 一次性调用一个工具
  python __main__.py check                     # 配置体检 + 依赖自检（不联网）
  python __main__.py version                   # 打印版本（取自 mcp_server.SERVER_VERSION）

`call` 的参数可写成 JSON 字符串、`@参数.json`（从文件读）或 `-`（从 stdin 读）。
返回体就是工具的 JSON 结果；`ok:false` 时按 need / valid_* / manual_steps 处理。
"""
from __future__ import annotations

import json
import os
import sys

sys.dont_write_bytecode = True
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _version():
    """版本只认一个来源：`mcp_server.SERVER_VERSION`（由测试与包版本实时比对）。

    这里曾写死 `VERSION = "1.0.0"`：包升到 1.1.0 后 `python __main__.py version`
    还在报旧版，和 `initialize` 握手报旧版是同一个毛病。导入不了就如实说 unknown，
    不猜一个号。
    """
    try:
        from mcp_server import SERVER_VERSION
        return SERVER_VERSION
    except Exception:
        return "unknown"


def cmd_check():
    from scripts import config
    from mcp_server import TOOLS
    print("和珅·首席秘书与超级智囊 v%s" % _version())
    print("MCP 工具数：", len(TOOLS))
    print("配置体检（不含密码）：")
    print(json.dumps(config.status(), ensure_ascii=False, indent=2))
    return 0


def cmd_tools(argv):
    from mcp_server import TOOLS
    if "--names" in argv or "-n" in argv:
        print("\n".join(t["name"] for t in TOOLS))
        return 0
    print(json.dumps(
        [{"name": t["name"], "description": t.get("description", "")} for t in TOOLS],
        ensure_ascii=False, indent=2))
    return 0


def _read_args(spec):
    if spec is None or spec == "":
        return {}
    if spec == "-":
        raw = sys.stdin.read()
    elif spec.startswith("@"):
        with open(spec[1:], encoding="utf-8") as f:
            raw = f.read()
    else:
        raw = spec
    if not raw.strip():
        return {}
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("参数必须是 JSON 对象（形如 {\"key\": \"value\"}）")
    return obj


def cmd_call(argv):
    if not argv:
        print("用法：python __main__.py call <工具名> ['{json}'|@参数.json|-]",
              file=sys.stderr)
        return 2
    name = argv[0]
    spec = argv[1] if len(argv) > 1 else ""
    try:
        args = _read_args(spec)
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "reason": "参数解析失败: %s" % e},
                         ensure_ascii=False))
        return 2
    from mcp_server import handle_request
    resp = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args}})
    if "error" in resp:
        print(json.dumps({"ok": False, "reason": resp["error"].get("message")},
                         ensure_ascii=False))
        return 2
    result = resp.get("result") or {}
    content = result.get("content") or [{}]
    text = content[0].get("text", "")
    sys.stdout.write(text + ("" if text.endswith("\n") else "\n"))
    return 1 if result.get("isError") else 0


def cmd_mcp():
    from mcp_server import main
    main()
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "check"
    if cmd in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    if cmd == "mcp":
        return cmd_mcp()
    if cmd == "tools":
        return cmd_tools(argv[1:])
    if cmd == "call":
        return cmd_call(argv[1:])
    if cmd == "version":
        print(_version())
        return 0
    return cmd_check()


if __name__ == "__main__":
    sys.exit(main())
