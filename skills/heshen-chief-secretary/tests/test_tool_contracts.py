# -*- coding: utf-8 -*-
"""工具契约黑盒：schema 声明必须与真实实现一致，坏入参不得漏出裸 Python 异常。

这些用例专门盯住两类"单测全绿但客户端一定踩"的漂移：
1. 实现里必填的参数没写进 schema.required —— 客户端照 schema 调用直接 TypeError；
2. 对象数组只声明 `{"type": "array"}` —— 客户端发一串字符串过来，实现里 `.get()` 炸掉。
"""
import inspect
import json
import re

import pytest

from mcp_server import TOOLS, _DISPATCH, handle_request

# 返回值里出现这些字样，说明内部异常被原样抛给了用户
RAW_ERROR = re.compile(
    r"has no attribute|Traceback|unsupported operand|invalid literal for|"
    r"index out of range|division by zero|KeyError|TypeError|ValueError|"
    r"AttributeError|object is not|NoneType")

BY_NAME = {t["name"]: t for t in TOOLS}

# 实现里按 dict 消费的数组参数（历史上崩过的那批），必须声明 items
OBJECT_ARRAYS = {
    "invoice_build_package": ["candidates"],
    "invoice_reimbursable_check": ["candidates"],
    "audit_run": ["entries", "invoices"],
    "audit_report": ["findings"],
    "tender_score_bids": ["bids", "criteria"],
    "life_compare_properties": ["options"],
    "life_allocation_check": ["holdings"],
    "life_cost_split": ["payments"],
}


@pytest.fixture(autouse=True)
def _isolate_data(tmp_path, monkeypatch):
    """所有调用落到临时数据目录，绝不碰包内 data/，也不发真邮件。"""
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HESHEN_MAIL_DRY_RUN", "true")


def call(name, args):
    r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": name, "arguments": args}})
    assert "error" not in r or name == "__never__", "%s 返回了协议级错误: %s" % (name, r.get("error"))
    content = (r.get("result") or {}).get("content") or []
    assert content, "%s 没有任何返回内容" % name
    text = content[0]["text"]
    try:
        d = json.loads(text)
    except ValueError:
        pytest.fail("%s 返回值不是合法 JSON（协议要求 text 必须是 JSON）：%.200s" % (name, text))
    assert isinstance(d, dict), "%s 返回值不是对象：%s" % (name, type(d).__name__)
    json.dumps(d, ensure_ascii=False)  # 契约：结果必须可序列化
    return d


def plausible(prop, spec):
    """按类型与字段名造一个"看得出意图"的合法值。"""
    t = spec.get("type")
    if isinstance(t, list):  # 如 ["array","object"]：按数组那条分支造值
        t = "array" if "array" in t else (t[0] if t else "string")
    n = prop.lower()
    if t == "array":
        items = (spec.get("items") or {})
        if items.get("type") == "object":
            keys = items.get("required") or list(items.get("properties") or {})[:1] or ["name"]
            return [{k: ("2026-06-15" if "date" in k else 100 if k in
                         ("amount", "value", "price", "max_score", "hours") else "张三")
                     for k in keys}]
        return ["张三", "李四"]
    if t == "object":
        return {"pass": True, "text": "示例"}
    if t == "boolean":
        return True
    if t == "integer":
        return 2
    if t == "number":
        return 1000
    if "mail" in n and "box" not in n:
        return "zhangsan@corp.com"
    if "dir" in n or "path" in n:
        return "./out"
    if "date" in n or "since" in n or "start" in n or "end" in n or "time" in n:
        return "2026-06-15 09:30"
    if "amount" in n or "price" in n or "total" in n:
        return "1200.00"
    if "rate" in n or "pct" in n:
        return 3.85
    if "id" in n:
        return "X-1"
    if "text" in n or "content" in n or "body" in n:
        return "关于二季度经营工作安排的通知如下：一、各单位于6月20日前报送材料。"
    return "示例%s" % prop


def args_of(tool, keys):
    props = tool["inputSchema"].get("properties") or {}
    return {k: plausible(k, props.get(k, {"type": "string"})) for k in keys}


# ---------------------------------------------------------------- schema ↔ 实现

def test_required_covers_every_no_default_param():
    """实现里没有默认值的参数，schema 必须标 required，否则客户端照单调用必崩。"""
    offenders = []
    for tool in TOOLS:
        fn = _DISPATCH.get(tool["name"])
        if fn is None:
            continue
        sig = inspect.signature(fn)
        required = set(tool["inputSchema"].get("required") or [])
        for p in sig.parameters.values():
            if p.kind not in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
                continue
            if p.default is p.empty and p.name not in required:
                offenders.append("%s.%s" % (tool["name"], p.name))
    assert not offenders, "必填参数未声明 required: %s" % offenders


def test_object_arrays_declare_item_schema():
    """按 dict 消费的数组参数必须声明 items，不能只写 {"type": "array"}。"""
    for name, params in OBJECT_ARRAYS.items():
        props = BY_NAME[name]["inputSchema"].get("properties") or {}
        for p in params:
            spec = props.get(p)
            assert spec, "%s 缺参数 %s" % (name, p)
            assert spec.get("type") == "array", "%s.%s 应为 array" % (name, p)
            items = spec.get("items") or {}
            assert items.get("type") == "object", \
                "%s.%s 是对象数组但没声明 items.type=object" % (name, p)
            assert items.get("properties"), "%s.%s items 未给出字段" % (name, p)


def test_required_fields_are_declared_in_properties():
    for tool in TOOLS:
        schema = tool["inputSchema"]
        for field in schema.get("required") or []:
            assert field in (schema.get("properties") or {}), \
                "%s required 里有未声明的 %s" % (tool["name"], field)


# ---------------------------------------------------------------- 坏入参不发疯

def test_string_arrays_never_leak_python_errors():
    """每个数组参数都发一版"字符串数组"，返回值必须是干净 JSON，不能漏裸异常。"""
    problems = []
    for tool in TOOLS:
        props = tool["inputSchema"].get("properties") or {}
        arrays = [k for k, v in props.items() if v.get("type") == "array"]
        if not arrays:
            continue
        for target in arrays:
            args = {k: args_of(tool, [k])[k] for k in props}
            args[target] = ["占位甲", "占位乙"]  # 故意发错形状
            try:
                d = call(tool["name"], args)
            except Exception as e:  # pytest.fail 抛出的也算问题
                problems.append("%s.%s -> %s" % (tool["name"], target, e))
                continue
            reason = str(d.get("reason", ""))
            if RAW_ERROR.search(reason):
                problems.append("%s.%s reason=%s" % (tool["name"], target, reason[:80]))
    assert not problems, "字符串数组入参漏出内部异常: %s" % problems[:10]


def _object_array_params():
    """schema 里所有按对象消费的元素（不用手工清单，schema 说什么就测什么）。"""
    for tool in TOOLS:
        props = tool["inputSchema"].get("properties") or {}
        for key, spec in props.items():
            types = spec.get("type")
            types = types if isinstance(types, list) else [types]
            if "array" in types and (spec.get("items") or {}).get("type") == "object":
                yield tool["name"], key


def test_prose_in_object_array_param_is_not_reported_as_success():
    """对象数组参数收到一句白话，必须是**失败**的参数错误。

    实现里 `return err`（store.object_rows 的裸字符串）经 `_normalize` 会被包成
    `{"ok": true, "result": "…必须是数组…"}`——客户端看到的是调用成功。
    """
    problems = []
    for name, param in _object_array_params():
        tool = BY_NAME[name]
        args = args_of(tool, list(tool["inputSchema"].get("properties") or {}))
        args[param] = "张三很优秀，直接录用吧"
        try:
            d = call(name, args)
        except Exception as e:
            problems.append("%s.%s 抛异常: %s" % (name, param, str(e)[:70]))
            continue
        body = d.get("result")
        if d.get("ok") is True and isinstance(body, str) and "必须是" in body:
            problems.append("%s.%s 把参数错误报成成功: %s" % (name, param, body[:60]))
    assert not problems, "参数错误被判成功: %s" % problems[:10]


def test_every_tool_survives_required_only_call():
    """只给 required 参数，每个工具都必须返回带 ok 的干净 JSON（可以失败，但不能炸）。"""
    problems = []
    for tool in TOOLS:
        req = tool["inputSchema"].get("required") or []
        try:
            d = call(tool["name"], args_of(tool, req))
        except Exception as e:
            problems.append("%s -> %s" % (tool["name"], str(e)[:90]))
            continue
        if "ok" not in d:
            problems.append("%s 返回值缺 ok 字段: %s" % (tool["name"], list(d)[:5]))
        elif RAW_ERROR.search(str(d.get("reason", ""))):
            problems.append("%s reason 漏异常: %s" % (tool["name"], d["reason"][:80]))
    assert not problems, "只传 required 参数时出问题: %s" % problems


def test_every_tool_survives_empty_and_full_args():
    """空参和全参两种极端都不能抛协议级错误——全参里含臆造值，走的是宽容分支。"""
    for tool in TOOLS:
        name = tool["name"]
        for args in ({}, args_of(tool, list(tool["inputSchema"].get("properties") or {}))):
            r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": args}})
            assert "error" not in r, "%s(%s) 抛了协议级错误: %s" % (name, list(args)[:2], r["error"])
            text = ((r.get("result") or {}).get("content") or [{}])[0].get("text", "")
            assert text, "%s(%s) 返回空" % (name, list(args)[:2])
            json.loads(text)


def test_manual_steps_never_point_at_unreachable_names():
    """`manual_steps` 是给客户端看的下一步，写的必须是**能调到的工具名**。

    历史上这里全漏：错误提示让人"先 analyze_tender / add_account / list_tasks"，
    而工具表里叫 tender_analyze / ledger_add_account / schedule_list——照着提示找
    工具的人只会卡住。方法名（多段、含下划线）出现在提示里就不是工具名。

    用 AST 而不是 import 模块来收集方法名：客户端可读的提示串和实现里的函数名
    都在同一份源码里，扫文本就够，不必把 14 个模块拖进测试环境。
    """
    import ast
    import glob
    import os

    root = os.path.dirname(os.path.abspath(__file__))
    pkg = os.path.dirname(root)
    paths = sorted(glob.glob(os.path.join(pkg, "scripts", "*.py")))
    paths.append(os.path.join(pkg, "mcp_server.py"))

    fn_names = set()
    trees = []
    docstrings = set()
    for path in paths:
        if not os.path.exists(path):
            continue
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
        trees.append((path, tree))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and "_" in node.name:
                fn_names.add(node.name)
            if isinstance(node, (ast.Module, ast.ClassDef,
                                 ast.FunctionDef, ast.AsyncFunctionDef)):
                # 文档串是写给维护者的，不是给客户端的下一步，不参与检查
                first = (node.body or [None])[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                        and isinstance(first.value.value, str):
                    docstrings.add(id(first.value))

    tool_names = {t["name"] for t in TOOLS}
    # schema 里声明过的参数名可以在提示里出现（"例如 output_dir=D:/…"），不算假指针
    props = set()
    for t in TOOLS:
        props.update((t["inputSchema"].get("properties") or {}).keys())
    # "先/请/用/改用 X" 里出现的 X 若不是工具名也不是参数名，就是假指针。
    # 再加一条高置信规则：把工具名去掉前缀后的尾巴当危险词——
    # 提示里写 analyze / consistency_check 时，作者其实想说 tender_analyze、
    # tender_consistency_check，客户端照着前缀表找不到的就是坑。
    tool_suffixes = {n.split("_", 1)[1] for n in tool_names if "_" in n}
    # 这些词是 JSON/Python 通用词，撞上了不算缺陷
    EXCLUDE = {"properties", "property_names", "output_dir", "input_path", "entry_payload"}
    offenders = []
    for path, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in docstrings:
                continue
            text = node.value
            if not any(k in text for k in ("示例", "先", "核对", "改用", "改成", "传", "用", "调用")):
                continue
            for tok in re.findall(r"(?<![.\w])[a-z][a-z]*(?:_[a-z0-9]+)+(?![.\w])", text):
                if tok in tool_names or tok in props or tok in EXCLUDE:
                    continue
                if tok in tool_suffixes or tok in fn_names:
                    offenders.append("%s:%d %s -> %s" % (
                        os.path.basename(path), node.lineno, tok, text[:70]))
    assert not offenders, "提示里写了客户端调不到的名字: %s" % sorted(set(offenders))[:15]


_AST_CACHE = {}


def _func_node(fn):
    """定位工具实现的 AST 函数节点；装饰器会让 co_firstlineno 落在 @ 那一行。"""
    import ast
    target = fn.__func__ if hasattr(fn, "__func__") else fn
    path = inspect.getsourcefile(target)
    if path not in _AST_CACHE:
        with open(path, encoding="utf-8") as fh:
            _AST_CACHE[path] = ast.parse(fh.read(), filename=path)
    hit = None
    for node in ast.walk(_AST_CACHE[path]):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        starts = {node.lineno} | set(d.lineno for d in node.decorator_list)
        if target.__code__.co_firstlineno in starts:
            hit = node
    return hit


def test_no_ghost_params_in_schema():
    """schema 里声明了、实现里却一次都没读的参数＝假能力。

    客户端照单传值，实现默默丢掉，用户看到的是"我给了，它没理"。
    单测一般不检查未用参数，所以这类漂移只有对着 AST 核才抓得住。
    """
    import ast
    ghosts = []
    for tool in TOOLS:
        node = _func_node(_DISPATCH[tool["name"]])
        if node is None:
            continue
        read = set()
        for n in ast.walk(node):
            if isinstance(n, ast.Name):
                read.add(n.id)
            elif isinstance(n, ast.Attribute):
                read.add(n.attr)
            elif isinstance(n, ast.keyword):
                read.add(n.arg)
        declared = [a.arg for a in node.args.args + node.args.kwonlyargs]
        for prop in (tool["inputSchema"].get("properties") or {}):
            if prop in read or prop not in declared:
                continue  # 交给 **kwargs 转发的由实现自己校验，这里不硬判
            ghosts.append("%s.%s" % (tool["name"], prop))
    assert not ghosts, "schema 声明了实现里没用的参数: %s" % sorted(ghosts)


# ---------------------------------------------------------------- 参数描述

def test_polysemous_params_are_described_per_tool():
    """同名不同义的参数不得套全局文案。

    真出过的事故：`mode` 在 _AUG_DESC 里只有一条 kb_push 的"推送方式：auto／
    append／…"，结果 doc_decode.mode（看哪副镜片）和 work_prioritize.mode
    （排序口径）也拿到了同一句话，客户端照着填就全错。
    """
    from mcp_server import _AUG_DESC, _POLYSEMOUS

    users = {}
    for tool in TOOLS:
        for key, spec in (tool["inputSchema"].get("properties") or {}).items():
            if key in _POLYSEMOUS:
                users.setdefault(key, []).append((tool["name"], spec.get("description") or ""))
    assert users, "_POLYSEMOUS 里登记的名字如今一个都没用到，该清账了"
    for key, hits in users.items():
        assert key not in _AUG_DESC, "一词多义的 %s 不许留在全局描述表里" % key
        for tool, text in hits:
            assert text, "%s.%s 没有描述，客户端只能猜" % (tool, key)
        assert len({text for _t, text in hits}) > 1, \
            "%s 在 %d 个工具里含义不同，却只有一条万能文案" % (key, len(hits))


def test_tool_names_cited_in_descriptions_are_real():
    """描述里点名的工具必须存在。

    描述是客户端唯一的说明书——写着"看 mail_accounts"而包里没有这个工具，
    等于把用户引到一堵墙上。
    """
    prefix = r"(?:mail|ledger|team|work|doc|kb|audit|invoice|tender|deck|schedule|journal|meeting|life|config)"
    pat = re.compile(r"\b%s_[a-z][a-z_]*\b" % prefix)
    names = {t["name"] for t in TOOLS}
    # 参数名也算"认识的词"：描述里写 invoice_no 是字段名，不是工具名
    known = set(names)
    for tool in TOOLS:
        known |= set((tool["inputSchema"].get("properties") or {}))
    bad = []
    for tool in TOOLS:
        texts = [(tool.get("description") or "")] + \
                [(s.get("description") or "") for s in (tool["inputSchema"].get("properties") or {}).values()]
        for text in texts:
            for cited in pat.findall(text):
                if cited not in known:
                    bad.append("%s → %s" % (tool["name"], cited))
    assert not bad, "描述里出现了不存在的工具名: %s" % sorted(set(bad))


def _undocumented_props():
    out = []
    for tool in TOOLS:
        for key, spec in (tool["inputSchema"].get("properties") or {}).items():
            if not spec.get("description"):
                out.append("%s.%s" % (tool["name"], key))
    return out


def test_every_param_is_described():
    """每一个参数都得有描述——schema 就是客户端唯一的说明书。

    历史上欠着 518 个没描述；本轮补到 0，并改成硬断言：新工具或新参数没写
    描述就直接失败。含义不清的参数**不许**编一句话糊上去，先跟实现对齐再写
    （一词多义的名字走 _AUG_DESC_BY_TOOL，见上一条用例）。
    """
    missing = _undocumented_props()
    assert not missing, "这些参数没有描述，客户端只能猜: %s" % sorted(missing)

