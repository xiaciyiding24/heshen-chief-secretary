# -*- coding: utf-8 -*-
"""共用层：期间解析与产物目录校验。

这两个能力被四五个模块共用，出问题时症状出现在业务链上、根因在共用层，
所以按"解析口径"和"落盘边界"各自单列测试。
"""
from datetime import date

import pytest

from scripts import config
from scripts import store

TODAY = date(2026, 10, 3)


def rp(spec, anchor=None):
    return store.resolve_period(spec, anchor=anchor, today=TODAY)


# ---------------------------------------------------------------- 期间解析

@pytest.mark.parametrize("spec,expected", [
    ("2026-06", (date(2026, 6, 1), date(2026, 6, 30))),
    ("2026-6", (date(2026, 6, 1), date(2026, 6, 30))),
    ("2026年6月", (date(2026, 6, 1), date(2026, 6, 30))),
    ("2026-12", (date(2026, 12, 1), date(2026, 12, 31))),
    ("2026Q2", (date(2026, 4, 1), date(2026, 6, 30))),
    ("2026q4", (date(2026, 10, 1), date(2026, 12, 31))),
    ("2026年第三季度", (date(2026, 7, 1), date(2026, 9, 30))),
    ("第三季度", (date(2026, 7, 1), date(2026, 9, 30))),
    ("2026-06-01~2026-06-30", (date(2026, 6, 1), date(2026, 6, 30))),
    ("2026-06-01至2026-06-30", (date(2026, 6, 1), date(2026, 6, 30))),
    ("2026-06-15", (date(2026, 6, 15), date(2026, 6, 15))),
    ("2026", (date(2026, 1, 1), date(2026, 12, 31))),
    ("本月", (date(2026, 10, 1), date(2026, 10, 31))),
    ("上月", (date(2026, 9, 1), date(2026, 9, 30))),
    ("本季度", (date(2026, 10, 1), date(2026, 12, 31))),
    ("去年", (date(2025, 1, 1), date(2025, 12, 31))),
    ("上季度", (date(2026, 7, 1), date(2026, 9, 30))),
    ("上周", (date(2026, 9, 21), date(2026, 9, 27))),
    ("近30天", (date(2026, 9, 4), date(2026, 10, 3))),
    ("week", (date(2026, 9, 28), date(2026, 10, 4))),
])
def test_resolve_period_accepts_common_wordings(spec, expected):
    start, end, err = rp(spec)
    assert err is None, err
    assert (start, end) == expected


def test_last_quarter_wraps_across_new_year():
    """一月说"上季度"要去去年四季度，跨年不能只减 92 天蒙。"""
    assert rp("上季度", anchor="2026-01-15")[:2] == (date(2025, 10, 1), date(2025, 12, 31))
    assert rp("上月", anchor="2026-01-15")[:2] == (date(2025, 12, 1), date(2025, 12, 31))
    assert rp("上季度", anchor="2026-07-05")[:2] == (date(2026, 4, 1), date(2026, 6, 30))


def test_resolve_period_granularity_honours_anchor():
    """粒度词相对锚点月：报表要二季度，就得给二季度。"""
    assert rp("quarter", anchor="2026-05")[:2] == (date(2026, 4, 1), date(2026, 6, 30))
    assert rp("year", anchor="2024-08")[:2] == (date(2024, 1, 1), date(2024, 12, 31))
    assert rp("month", anchor="2026-02")[:2] == (date(2026, 2, 1), date(2026, 2, 28))


@pytest.mark.parametrize("spec", ["junk", "下个猴年", "2026-13", "2026Q9", ""])
def test_resolve_period_rejects_garbage_instead_of_defaulting(spec):
    """认不出来必须报 err：静默退回当期，用户拿到的是另一段区间的空表。"""
    start, end, err = rp(spec)
    assert err, "%r 竟被当成可用期间" % spec
    assert (start, end) == (None, None)


def test_resolve_period_range_order_insensitive():
    start, end, err = rp("2026-06-30~2026-06-01")
    assert err is None and start == date(2026, 6, 1) and end == date(2026, 6, 30)


# ---------------------------------------------------------------- 产物落盘边界

def test_writable_dir_rejects_package_root_and_subdirs(tmp_path):
    _, err = config.writable_dir(config.PKG_ROOT)
    assert err and "专家包" in err
    _, err = config.writable_dir(config.PKG_ROOT / "out")
    assert err, "包内子目录被当成合法输出地"
    _, err = config.writable_dir(str(config.GUARD_ROOT) + "-backup")
    assert err is None, "包的同名前缀目录被误判为包内"


@pytest.mark.skipif(config.EXPERT_ROOT is None,
                    reason="独立技能包没有专家外壳，专家根守卫不适用")
def test_writable_dir_rejects_expert_package_root(tmp_path):
    """四层布局：技能根之外、专家包根之内（agents/、包根 out/）也不许落产物。"""
    assert config.EXPERT_ROOT is not None, "专家包布局下应识别到包根"
    assert config.EXPERT_ROOT != config.PKG_ROOT
    for rel in ("out", "报销归档", "agents/附件"):
        _, err = config.writable_dir(config.EXPERT_ROOT / rel)
        assert err and "专家包" in err, "专家包根内的 %s 被当成合法输出地" % rel


def test_writable_dir_allows_user_dir_and_data(tmp_path, monkeypatch):
    got, err = config.writable_dir(str(tmp_path / "导出"), create=True)
    assert err is None and got.is_dir()
    data = config.data_dir()
    _, err = config.writable_dir(data)
    assert err is None, "data/ 是允许的产物目录却被拒"


def test_writable_dir_names_the_missing_param(tmp_path):
    _, err = config.writable_dir("", param="output_dir")
    assert "output_dir" in err
    _, err = config.writable_dir(None, param="path")
    assert "path" in err


# ---------------------------------------------------------------- 对象数组归一

def test_object_rows_accepts_single_dict_and_rejects_strings():
    rows, err = store.object_rows({"a": 1}, "rows")
    assert err is None and rows == [{"a": 1}]
    rows, err = store.object_rows([{"a": 1}, "甲公司"], "rows")
    assert rows == [] and err and "第 2 项" in err
    rows, err = store.object_rows(["甲公司"], "rows", accept_str="name")
    assert err is None and rows == [{"name": "甲公司"}]
    rows, err = store.object_rows(None, "rows")
    assert err is None and rows == []


def test_object_rows_unwraps_pasted_tool_envelope():
    """客户端把 ledger_query 的整包返回贴进参数是常态，不能当成一条记录。"""
    for key in ("rows", "entries", "items", "results"):
        env = {"ok": True, "count": 1, key: [{"date": "2026-01-01", "amount": "10.00"}]}
        rows, err = store.object_rows(env, "entries")
        assert err is None and len(rows) == 1, (key, rows, err)
        assert rows[0]["date"] == "2026-01-01"
    # 列表里混进非对象时不是信封，按单条记录交回，由调用方的校验分支报错
    rows, err = store.object_rows({"ok": True, "rows": ["甲公司"]}, "entries")
    assert err is None and rows == [{"ok": True, "rows": ["甲公司"]}]


# ---------------------------------------------------------------- 字符串数组归一

def test_as_list_splits_every_common_separator():
    """客户端发 "a,b、c；d" 这种一串是常态，直接 list(str) 会得到单个汉字。"""
    assert store.as_list("发票A,发票B、发票C；发票D") == ["发票A", "发票B", "发票C", "发票D"]
    assert store.as_list("a|b/c\n d ") == ["a", "b", "c", "d"]
    assert store.as_list("只有其一") == ["只有其一"]


def test_as_list_never_breaks_a_string_into_characters():
    assert store.as_list("出差") == ["出差"]
    assert store.as_list(["出差", " 接待 "]) == ["出差", "接待"]


@pytest.mark.parametrize("value,expected", [
    (None, []),
    ("", []),
    ([], []),
    ({}, []),
    ({"发票": 1, " x ": 2}, ["发票", "x"]),
    (123, ["123"]),
    ([None, "", "  "], []),
])
def test_as_list_edge_values(value, expected):
    assert store.as_list(value) == expected


def test_as_list_keeps_dict_elements_as_text():
    """传了对象进来不静默丢：序列化成 JSON 文本，至少信息还在、也不炸。"""
    assert store.as_list([{"name": "发票A"}]) == ['{"name": "发票A"}']


# ---------------------------------------------------------------- 类型收敛

@pytest.mark.parametrize("value,expected", [
    ("1000.50", 1000.5),
    ("1,200", 1200.0),
    (5, 5.0),
])
def test_coerce_number_parses_plain_numeric_text(value, expected):
    assert store.coerce(value, "number") == pytest.approx(expected)


@pytest.mark.parametrize("value", ["true", "12万元", "abc", None, []])
def test_coerce_number_leaves_what_it_cannot_parse(value):
    """转不动就原样返回：取值错误留给业务分支给 need/manual_steps。"""
    assert store.coerce(value, "number") == value


@pytest.mark.parametrize("value,expected", [
    ("true", True), ("是", True), ("1", True), ("开", True),
    ("false", False), ("否", False), ("0", False), ("无需", False),
    (True, True), (False, False),
])
def test_coerce_boolean_accepts_cn_and_numeric_words(value, expected):
    assert store.coerce(value, "boolean") is expected


@pytest.mark.parametrize("value", ["随便", None, 3, []])
def test_coerce_boolean_leaves_ambiguous_values(value):
    assert store.coerce(value, "boolean") == value


def test_coerce_integer_rounds_and_rejects_text():
    assert store.coerce("45", "integer") == 45
    assert store.coerce(45.0, "integer") == 45
    assert store.coerce("一刻", "integer") == "一刻"


def test_coerce_array_accepts_separators_and_json():
    assert store.coerce("张三,李四、王五", "array") == ["张三", "李四", "王五"]
    assert store.coerce('["张三", "李四"]', "array") == ["张三", "李四"]
    assert store.coerce("单一个", "array") == ["单一个"]
    assert store.coerce({"rows": [{"a": 1}], "ok": True}, "array") == [{"a": 1}]


def test_coerce_object_parses_json_text():
    assert store.coerce('{"title": "议题"}', "object") == {"title": "议题"}
    assert store.coerce('{"坏": ,}', "object") == '{"坏": ,}'
    assert store.coerce("纯文本", "object") == "纯文本"


def test_coerce_object_array_does_not_invent_fields():
    """对象数组收到纯文本时不编造字段，原样交给业务分支报错。"""
    assert store.coerce("听取安全汇报", "array", "object") == "听取安全汇报"
    assert store.coerce("听取安全汇报", "array") == ["听取安全汇报"]


def test_coerce_leaves_unknown_type_and_empty_alone():
    assert store.coerce("x", None) == "x"
    assert store.coerce("", "array") == ""
    assert store.coerce(None, "object") is None
    assert store.coerce("1200", "string") == "1200"
