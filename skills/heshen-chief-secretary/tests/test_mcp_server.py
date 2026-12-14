# -*- coding: utf-8 -*-
import inspect
import json
import re

import pytest

from mcp_server import TOOLS, _DISPATCH, handle_request


def test_tools_count():
    # 条数不写死也不设下限（旧写法 >=118 在升到 186 后等于没断言）：
    # 真实数量由 test_reachability 与 SKILL/README/plugin/_meta/agents 逐一对齐。
    # 这里守的是"每个工具都真能派发"——比条数更硬的双向不变量。
    assert len(TOOLS) == len(_DISPATCH)
    assert {t["name"] for t in TOOLS} == set(_DISPATCH)


def test_no_duplicate_tool_names():
    names = [t["name"] for t in TOOLS]
    assert len(names) == len(set(names))


def _bound_names(fn):
    """fn 能接受的关键字参数名集合；返回 None 表示接受任意关键字。"""
    while isinstance(fn, property):  # pragma: no cover
        fn = fn.fget
    target = fn
    if inspect.ismethod(target):
        target = target.__func__
    sig = inspect.signature(target)
    names = set()
    for p in sig.parameters.values():
        if p.kind is p.VAR_KEYWORD:
            return None
        if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
            names.add(p.name)
    return names


def test_schema_properties_match_method_signature():
    """每个工具 inputSchema 的属性名，必须是被调用方法的合法参数名。"""
    bad = []
    for t in TOOLS:
        fn = _DISPATCH[t["name"]]
        allowed = _bound_names(fn)
        if allowed is None:
            continue
        for prop in (t["inputSchema"].get("properties") or {}):
            if prop not in allowed:
                bad.append((t["name"], prop, sorted(allowed)))
    assert not bad, "schema 与方法签名不一致: %s" % bad


def test_signature_params_are_exposed():
    """反向守卫：实现里能收的参数，schema 必须看得见。

    只守 properties ⊆ 签名会放任"能做但调不到"——客户端看不见的能力等于没有。
    """
    from mcp_server import _AUG_DEAD, _AUG_INTERNAL
    skip = {}
    for tool, pname in _AUG_DEAD | _AUG_INTERNAL:
        skip.setdefault(tool, set()).add(pname)
    missing = []
    for t in TOOLS:
        allowed = _bound_names(_DISPATCH[t["name"]])
        if allowed is None:
            continue
        allowed.discard("self")
        allowed.discard("cls")
        props = set((t["inputSchema"].get("properties") or {}).keys())
        for pname in sorted(allowed - props - skip.get(t["name"], set())):
            missing.append("%s.%s" % (t["name"], pname))
    assert not missing, "实现参数未暴露给客户端: %s" % missing


def test_dead_params_stay_hidden():
    """_AUG_DEAD 是给"实现里没用"的参数留的黑名单：一旦暴露就是对外承诺了假能力。"""
    from mcp_server import _AUG_DEAD
    props = dict((t["name"], set((t["inputSchema"].get("properties") or {}).keys()))
                 for t in TOOLS)
    for tool, pname in sorted(_AUG_DEAD):
        assert pname not in props.get(tool, set()), \
            "%s.%s 在死参数黑名单里，不该出现在 schema；先在实现里真正用起来再放开" % (tool, pname)


def test_args_are_coerced_to_declared_types():
    """客户端发 "1000"、"张三,李四"、JSON 串都要能落到正确类型上。"""
    r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "ledger_query",
                                   "arguments": {"min_amount": "1000.50", "limit": "5"}}})
    assert not r["result"].get("isError"), r["result"]["content"][0]["text"]
    r = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "schedule_add",
                                   "arguments": {"name": "报送月报", "when": "2026-10-10 09:00",
                                                 "tags": "月报,重点", "repeat": "false"}}})
    text = r["result"]["content"][0]["text"]
    assert not r["result"].get("isError"), text
    assert "月报" in text


def test_required_fields_exist_in_schema():
    for t in TOOLS:
        props = set((t["inputSchema"].get("properties") or {}).keys())
        for req in t["inputSchema"].get("required") or []:
            assert req in props, "%s 的 required 字段 %s 未在 properties 中声明" % (t["name"], req)


def test_tool_names_are_snake_case_prefixed():
    for t in TOOLS:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", t["name"]), t["name"]


def test_call_with_empty_args_never_typeerror():
    """无参工具走 fn() 路径；有参工具缺参时应返回结构化错误而不是抛 TypeError 给调用方。"""
    for t in TOOLS:
        r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": t["name"], "arguments": {}}})
        assert "error" not in r or r["error"]["code"] == -32601
        if "result" in r:
            txt = r["result"]["content"][0]["text"]
            if r["result"].get("isError"):
                assert "TypeError" not in txt
            json.loads(txt)


def test_every_tool_has_schema():
    for t in TOOLS:
        assert t["name"]
        assert t["description"]
        assert t["inputSchema"]["type"] == "object"


def test_initialize():
    r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r["result"]["serverInfo"]["name"] == "heshen-chief-secretary"
    assert r["result"]["protocolVersion"]


def test_tools_list():
    r = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert len(r["result"]["tools"]) == len(TOOLS)


def test_unknown_tool():
    r = handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "nope", "arguments": {}}})
    assert r["error"]["code"] == -32601


def test_unknown_method():
    r = handle_request({"jsonrpc": "2.0", "id": 4, "method": "resources/list", "params": {}})
    assert r["error"]["code"] == -32601


def test_notification_returns_none():
    r = handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert r is None


def test_config_status_tool():
    r = handle_request({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {"name": "config_status", "arguments": {}}})
    d = json.loads(r["result"]["content"][0]["text"])
    assert "mail" in d and "obsidian" in d and "dify" in d


def test_schedule_parse_cron_tool():
    r = handle_request({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                        "params": {"name": "schedule_parse_cron", "arguments": {"expr": "0 9 * * 1-5"}}})
    d = json.loads(r["result"]["content"][0]["text"])
    assert d["valid"] is True
    assert "工作日" in d["human"]


def test_schedule_parse_cron_invalid():
    r = handle_request({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                        "params": {"name": "schedule_parse_cron", "arguments": {"expr": "bad expr"}}})
    d = json.loads(r["result"]["content"][0]["text"])
    assert d["valid"] is False


def test_deck_proofread_tool():
    r = handle_request({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                        "params": {"name": "deck_proofread", "arguments": {"text": "这是最好的方案，绝对正确。"}}})
    d = json.loads(r["result"]["content"][0]["text"])
    assert d["ok"] is True


def test_tool_error_is_caught():
    r = handle_request({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                        "params": {"name": "doc_read", "arguments": {"path": "Z:/no/such/file.pdf"}}})
    d = json.loads(r["result"]["content"][0]["text"])
    assert d["ok"] is False


def test_tool_result_json_text():
    r = handle_request({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                        "params": {"name": "kb_targets", "arguments": {}}})
    content = r["result"]["content"][0]
    assert content["type"] == "text"
    d = json.loads(content["text"])
    assert isinstance(d, dict)


# ---------------------------------------------------------------- 端到端 stdio
# 进程内 handle_request 测试抓不到这类 bug：silent_stdout() 会把 sys.stdout
# 换成"改道 stderr"的路由器，协议帧必须写真实 stdout 才能被客户端收到。

def _run_server(tmp_path, lines, timeout=120):
    import os
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, HESHEN_DATA_DIR=str(tmp_path))
    proc = subprocess.run(
        [sys.executable, "mcp_server.py"], cwd=root, env=env,
        input="\n".join(lines) + "\n",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", timeout=timeout,
    )
    return proc


def test_stdio_protocol_frames_land_on_stdout(tmp_path):
    proc = _run_server(tmp_path, [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ])
    assert proc.returncode == 0, proc.stderr[-800:]
    frames = [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]
    assert [f.get("id") for f in frames] == [1, 2]
    # 不写死条数也不写下限：拿代码里的真实 TOOLS 比，工具掉了就是掉了
    from mcp_server import TOOLS
    assert len(frames[1]["result"]["tools"]) == len(TOOLS)
    assert frames[0]["result"]["serverInfo"]["name"] == "heshen-chief-secretary"
    # 通知不应产生回复
    assert not any("jsonrpc" in f and "id" not in f for f in frames)


def test_stdio_no_protocol_leak_to_stderr(tmp_path):
    proc = _run_server(tmp_path, [json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/list"})])
    leaked = [l for l in proc.stderr.splitlines() if l.lstrip().startswith('{"jsonrpc"')]
    assert leaked == []


def test_stdio_tools_call_returns_json_on_stdout(tmp_path):
    proc = _run_server(tmp_path, [
        json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                    "params": {"name": "kb_targets", "arguments": {}}}),
        json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                    "params": {"name": "not_a_tool", "arguments": {}}}),
    ])
    frames = [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]
    assert len(frames) == 2
    assert json.loads(frames[0]["result"]["content"][0]["text"])["ok"] is True
    assert frames[1]["error"]["code"] == -32601
