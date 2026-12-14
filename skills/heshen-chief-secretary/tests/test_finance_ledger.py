# -*- coding: utf-8 -*-
"""FinanceLedger 测试：Decimal 精度、幂等、CSV 宽容解析、对账、税算、导出。"""
import sys as _sys

_sys.dont_write_bytecode = True

import csv
import io
import json
import os
from datetime import date, timedelta
from decimal import Decimal

import pytest

from scripts import store
from scripts.finance_ledger import FinanceLedger, DISCLAIMER


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    for k in list(os.environ):
        if k.upper().startswith("HESHEN_") and k.upper() != "HESHEN_DATA_DIR":
            monkeypatch.delenv(k, raising=False)
    return FinanceLedger()


@pytest.fixture
def ledger_auto(ledger):
    ledger.auto_create = True
    return ledger


def jdump(obj):
    return json.dumps(obj, ensure_ascii=False, default=str)


# ---------- 科目 ----------

def test_add_account_and_find(ledger):
    r = ledger.add_account("管理费用-办公费", kind="expense", code="560101")
    assert r["ok"] is True and r["account"]["code"] == "560101"
    jdump(r)
    dup = ledger.add_account("管理费用-办公费", kind="expense")
    assert dup["ok"] is False
    bad = ledger.add_account("X", kind="zzz")
    assert bad["ok"] is False and "asset" in bad["reason"]
    f = ledger.find_account("560101")
    assert f["ok"] is True and f["account"]["name"] == "管理费用-办公费"
    lst = ledger.list_accounts()
    assert lst["count"] == 1


def test_find_account_fuzzy_multi_returns_candidates(ledger):
    ledger.add_account("管理费用-办公费", kind="expense")
    ledger.add_account("销售费用-办公费", kind="expense")
    r = ledger.find_account("办公费")
    assert r["ok"] is False and len(r["candidates"]) == 2
    jdump(r)


def test_add_account_tax_rate(ledger):
    r = ledger.add_account("主营业务收入", kind="income", tax_rate=0.13)
    assert r["ok"] is True and r["account"]["tax_rate"] == "0.1300"


# ---------- 分录 ----------

def test_record_entry_decimal_precision(ledger_auto):
    r1 = ledger_auto.record_entry("2026-01-05", "办公费", "0.10", direction="expense")
    r2 = ledger_auto.record_entry("2026-01-05", "办公费", "0.20", direction="expense")
    assert r1["ok"] and r2["ok"]
    q = ledger_auto.query()
    # Decimal 路径：0.1+0.2 必须精确等于 0.30
    assert q["total_expense"] == "0.30"
    assert q["count"] == 2
    jdump(q)


def test_record_entry_validation(ledger_auto):
    assert ledger_auto.record_entry("2026-01-05", "办公费", "0")["ok"] is False
    assert ledger_auto.record_entry("2026-01-05", "办公费", "-5")["ok"] is False
    future = (date.today() + timedelta(days=3)).isoformat()
    r = ledger_auto.record_entry(future, "办公费", "10")
    assert r["ok"] is False and "未来" in r["reason"] or "晚于" in r["reason"]
    assert ledger_auto.record_entry("bad-date", "办公费", "10")["ok"] is False
    assert ledger_auto.record_entry("2026-01-05", "办公费", "10", direction="xx")["ok"] is False


def test_record_entry_account_not_exist(ledger):
    r = ledger.record_entry("2026-01-05", "不存在科目", "10")
    assert r["ok"] is False and "manual_steps" in r
    # auto_create=True 才自动建
    ledger.auto_create = True
    r2 = ledger.record_entry("2026-01-05", "不存在科目", "10")
    assert r2["ok"] is True and r2["entry"]["entry_id"]


def test_voucher_idempotent(ledger_auto):
    a = ledger_auto.record_entry("2026-01-05", "办公费", "100", voucher_no="PZ-001")
    b = ledger_auto.record_entry("2026-01-05", "办公费", "100", voucher_no="PZ-001")
    assert a["ok"] and b["ok"] and b.get("duplicated") is True
    assert b["entry"]["entry_id"] == a["entry"]["entry_id"]
    q = ledger_auto.query()
    assert q["count"] == 1 and q["total_expense"] == "100.00"


def test_record_many_partial_failure(ledger_auto):
    rows = [
        {"date": "2026-01-05", "account": "办公费", "amount": "10"},
        {"date": "bad", "account": "办公费", "amount": "10"},
        {"date": "2026-01-06", "account": "差旅费", "amount": "20", "direction": "expense"},
    ]
    r = ledger_auto.record_many(rows)
    assert r["imported"] == 2 and len(r["failed"]) == 1
    assert r["failed"][0]["row"] == 1
    jdump(r)


# ---------- CSV 导入 ----------

def test_import_csv_chinese_date_thousands_paren(ledger_auto):
    text = (
        "日期,摘要,收入,支出,对方,流水号\n"
        "2026年1月5日,收到货款,\"12,500.00\",,甲公司,LS001\n"
        "2026/1/6,支付房租,,\"(3,000.00)\",乙物业,LS002\n"
        "2026-01-07,坏行,,,,LS003\n"
    )
    r = ledger_auto.import_csv(text)
    assert r["ok"] is True
    assert r["imported"] == 2
    assert len(r["unmatched_rows"]) == 1 and r["unmatched_rows"][0]["row"] == 4
    q = ledger_auto.query()
    assert q["total_income"] == "12500.00"
    assert q["total_expense"] == "3000.00"
    jdump(r)


def test_import_csv_duplicate_voucher(ledger_auto):
    text = "日期,摘要,收入,支出,对方,流水号\n2026-01-05,货款,100,,甲,LS001\n"
    r1 = ledger_auto.import_csv(text)
    r2 = ledger_auto.import_csv(text)
    assert r1["imported"] == 1
    assert r2["imported"] == 0 and r2["duplicates"] == 1


def test_import_csv_no_date_col(ledger_auto):
    r = ledger_auto.import_csv("摘要,金额\n测试,100\n")
    assert r["ok"] is False and "日期" in r["reason"]


# ---------- 查询/导出 ----------

def test_query_filters(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "办公费", "100", department="行政部", category="办公")
    ledger_auto.record_entry("2026-01-06", "差旅费", "500", department="销售部", description="出差北京")
    ledger_auto.record_entry("2026-01-07", "货款", "8000", direction="income")
    assert ledger_auto.query(department="销售部")["count"] == 1
    assert ledger_auto.query(min_amount="200")["count"] == 2
    assert ledger_auto.query(keyword="北京")["count"] == 1
    assert ledger_auto.query(direction="income")["total_income"] == "8000.00"
    q = ledger_auto.query(start="2026-01-06", end="2026-01-07")
    assert q["count"] == 2 and q["net"] == "7500.00"


def test_export_csv_bom_parseable(ledger_auto, tmp_path):
    ledger_auto.record_entry("2026-01-05", "办公费", "100", voucher_no="PZ-1")
    r = ledger_auto.export(format="csv")
    assert r["ok"] and r["text"].startswith("﻿")
    rows = list(csv.DictReader(io.StringIO(r["text"].lstrip("﻿"))))
    assert len(rows) == 1 and rows[0]["amount"] == "100.00"
    out = tmp_path / "out" / "流水.csv"
    rp = ledger_auto.export_path(str(out))
    assert rp["ok"] and out.exists()
    jdump(rp)


def test_export_path_refuses_pkg_dir(ledger_auto):
    from scripts import config
    bad = config.PKG_ROOT / "evil.csv"
    r = ledger_auto.export_path(str(bad))
    assert r["ok"] is False and "包目录" in r["reason"]


def test_export_markdown_and_accounts(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "办公费", "100")
    md = ledger_auto.export(format="markdown")
    assert md["ok"] and "| entry_id |" in md["text"]
    acc = ledger_auto.export(scope="accounts")
    assert acc["ok"] and "办公费" in acc["text"]


# ---------- 报表 ----------

def test_statement_debit_credit_balance(ledger_auto):
    ledger_auto.add_account("主营业务收入", kind="income", code="6001")
    ledger_auto.add_account("管理费用", kind="expense", code="5601")
    ledger_auto.record_entry("2026-01-05", "主营业务收入", "10000", direction="income")
    ledger_auto.record_entry("2026-01-06", "管理费用", "3000", direction="expense")
    st = ledger_auto.statement(month="2026-01")
    assert st["ok"] is True
    by_acc = {r["account"]: r for r in st["rows"]}
    assert by_acc["主营业务收入"]["credit"] == "10000.00"
    assert by_acc["主营业务收入"]["balance"] == "10000.00"
    assert by_acc["管理费用"]["debit"] == "3000.00"
    assert st["profit"] == "7000.00"
    assert "bar" in st["charts_ready"] and "pie" in st["charts_ready"]
    jdump(st)


# ---------- 对账 ----------

def test_reconcile_three_diff_types(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "货款", "1000", direction="income", voucher_no="A1")
    ledger_auto.record_entry("2026-01-06", "办公费", "200", voucher_no="A2")
    ledger_auto.record_entry("2026-01-07", "差旅费", "300", voucher_no="A3")
    bank = [
        {"date": "2026-01-05", "amount": "1000", "direction": "income"},   # 完全匹配
        {"date": "2026-01-06", "amount": "200.005", "direction": "expense"},  # 容差内差异
        {"date": "2026-01-08", "amount": "999", "direction": "expense"},   # 银行独有
    ]
    r = ledger_auto.reconcile(bank_rows=bank, tolerance=0.01)
    assert r["ok"] is True
    assert len(r["matched"]) == 1
    assert len(r["amount_diffs"]) == 1
    assert len(r["bank_only"]) == 1
    assert len(r["ledger_only"]) == 1   # 差旅费 300 账上独有
    assert r["reconciled"] is False
    assert r["balance_check"]["gap"] is not None
    assert r["suggestions"]
    jdump(r)


def test_reconcile_clean(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "货款", "1000", direction="income")
    bank = [{"date": "2026-01-05", "amount": "1000", "direction": "income"}]
    r = ledger_auto.reconcile(bank_rows=bank)
    assert r["reconciled"] is True
    assert r["balance_check"]["gap"] == "0.00"


def test_reconcile_bank_statement_text(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "货款", "500", direction="income")
    text = "日期,摘要,收入,支出\n2026-01-05,货款,500,\n2026-01-06,利息,5,\n"
    r = ledger_auto.reconcile(bank_statement_text=text)
    assert r["ok"] is True
    assert len(r["matched"]) == 1 and len(r["bank_only"]) == 1


# ---------- 税务 ----------

def test_tax_summary_vat_linkage(ledger_auto):
    ledger_auto.add_account("销售收入", kind="income", tax_rate="0.13")
    ledger_auto.add_account("采购成本", kind="expense", tax_rate="0.13")
    ledger_auto.record_entry("2026-01-05", "销售收入", "11300", direction="income")
    ledger_auto.record_entry("2026-01-06", "采购成本", "5650", direction="expense")
    ts = ledger_auto.tax_summary(period="month", start="2026-01-01", end="2026-01-31")
    assert ts["ok"] and ts["disclaimer"] == DISCLAIMER
    taxes = {t["tax"]: t for t in ts["taxes"]}
    vat = taxes["增值税"]
    # 销项 1300 - 进项 650 = 650
    assert vat["breakdown"]["output_total"] == "1300.00"
    assert vat["breakdown"]["input_total"] == "650.00"
    assert vat["payable"] == "650.00"
    assert vat["confidence"] == "indicative"
    cit = taxes["企业所得税"]
    assert cit["base"] == "5650.00"  # 利润 11300-5650
    assert cit["payable"] == "1412.50"
    for t in ts["taxes"]:
        assert t["confidence"] == "indicative"
    jdump(ts)


def test_tax_summary_small_taxpayer_no_input_deduction(ledger_auto, monkeypatch):
    monkeypatch.setenv("HESHEN_TAXPAYER_TYPE", "small")
    ledger_auto.add_account("销售收入", kind="income", tax_rate="0.03")
    ledger_auto.add_account("采购成本", kind="expense", tax_rate="0.03")
    ledger_auto.record_entry("2026-01-05", "销售收入", "10300", direction="income")
    ledger_auto.record_entry("2026-01-06", "采购成本", "5150", direction="expense")
    ts = ledger_auto.tax_summary(start="2026-01-01", end="2026-01-31")
    vat = {t["tax"]: t for t in ts["taxes"]}["增值税"]
    # 小规模：进项不抵扣，应纳=销项 300
    assert vat["payable"] == "300.00"
    assert vat["breakdown"]["taxpayer_type"] == "small"


def test_tax_summary_iit_and_stamp(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "工资", "20000", category="工资")
    ledger_auto.record_entry("2026-01-06", "合同款", "100000", direction="income", tags=["合同"])
    ts = ledger_auto.tax_summary(start="2026-01-01", end="2026-01-31")
    taxes = {t["tax"]: t for t in ts["taxes"]}
    iit = taxes["个人所得税（工资薪金代扣代缴）"]
    assert iit["base"] == "20000.00"
    assert "非最终申报依据" in iit["breakdown"]["note"] or "非最终" in str(iit["filing_notes"])
    stamp = taxes["印花税"]
    assert stamp["base"] == "100000.00"
    assert stamp["payable"] == "30.00"  # 万分之三


def test_tax_calendar_days_left(ledger):
    fixed = date(2026, 1, 10)

    class FakeDT:
        @staticmethod
        def now(tz=None):
            import datetime as _dt
            return _dt.datetime(2026, 1, 10, 9, 0, tzinfo=tz)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(store, "now", lambda: __import__("datetime").datetime(2026, 1, 10, 9, 0, tzinfo=store.CN_TZ))
    try:
        r = ledger.tax_calendar(year=2026, month=1)
        assert r["ok"] is True
        jan15 = [i for i in r["items"] if i["deadline"] == "2026-01-15"][0]
        assert jan15["days_left"] == 5
        annual = [i for i in r["items"] if "汇算清缴" in i["item"]][0]
        assert annual["deadline"] == "2026-05-31"
        assert annual["days_left"] == (date(2026, 5, 31) - fixed).days
        assert "以主管税务机关通知为准" in r["note"]
        jdump(r)
    finally:
        monkeypatch.undo()


# ---------- 分析 ----------

def test_aging_buckets(ledger_auto, monkeypatch):
    monkeypatch.setattr(store, "now", lambda: __import__("datetime").datetime(2026, 6, 1, 9, 0, tzinfo=store.CN_TZ))
    ledger_auto.record_entry("2026-05-20", "应收", "100")   # 12 天
    ledger_auto.record_entry("2026-03-01", "应收", "200")   # 92 天
    ledger_auto.record_entry("2025-06-01", "应收", "300")   # 365 天
    r = ledger_auto.aging()
    assert r["ok"] is True
    by = {b["range"]: b for b in r["buckets"]}
    assert by["0-30"]["amount"] == "100.00"
    assert by["61-90"]["count"] == 0
    assert by["91-180"]["amount"] == "200.00"
    assert by["181+"]["amount"] == "300.00"
    jdump(r)


def test_cost_analysis_mom_yoy(ledger_auto):
    ledger_auto.record_entry("2026-01-10", "办公费", "100", department="行政部")
    ledger_auto.record_entry("2025-12-10", "办公费", "50", department="行政部")
    ledger_auto.record_entry("2025-01-10", "办公费", "200", department="行政部")
    r = ledger_auto.cost_analysis(start="2026-01-01", end="2026-01-31", group_by="department")
    assert r["ok"] is True
    row = r["rows"][0]
    assert row["group"] == "行政部" and row["current"] == "100.00"
    assert row["mom_pct"] == "100.0"   # 50 -> 100
    assert row["yoy_pct"] == "-50.0"   # 200 -> 100
    jdump(r)


def test_budget_vs_actual_alert(ledger_auto):
    ledger_auto.record_entry("2026-01-10", "差旅费", "6000", department="销售部")
    ledger_auto.record_entry("2026-01-11", "办公费", "800", department="行政部")
    r = ledger_auto.budget_vs_actual(budget={"销售部": "5000", "行政部": "1000"},
                                     start="2026-01-01", end="2026-01-31")
    assert r["ok"] is True
    by = {x["department"]: x for x in r["rows"]}
    assert by["销售部"]["over_budget"] is True
    assert by["销售部"]["execution_rate_pct"] == "120.0"
    assert by["行政部"]["over_budget"] is False
    assert any("销售部" in a for a in r["alerts"])
    no_budget = ledger_auto.budget_vs_actual()
    assert no_budget["ok"] is False and no_budget["manual_steps"]


def test_cash_forecast(ledger_auto):
    ledger_auto.record_entry("2026-01-05", "货款", "9000", direction="income")
    ledger_auto.record_entry("2026-01-06", "成本", "4500")
    r = ledger_auto.cash_forecast(days=90)
    assert r["ok"] is True
    assert r["method"] and r["limitations"]
    assert r["confidence"] == "indicative" and r["disclaimer"] == DISCLAIMER
    jdump(r)


# ---------- 降级与序列化 ----------

def test_empty_ledger_degrades(ledger):
    q = ledger.query()
    assert q["ok"] is True and q["count"] == 0 and q["total_income"] == "0.00"
    st = ledger.statement()
    assert st["ok"] is True and st["rows"] == [] and st["profit"] == "0.00"
    ts = ledger.tax_summary()
    assert ts["ok"] is True and len(ts["taxes"]) == 4
    rec = ledger.reconcile(bank_rows=[])
    assert rec["ok"] is True and rec["reconciled"] is True
    jdump(ts)


def test_all_returns_json_serializable(ledger_auto):
    ledger_auto.add_account("收入", kind="income", tax_rate="0.13")
    ledger_auto.record_entry("2026-01-05", "收入", "113", direction="income", voucher_no="V1")
    outs = [
        ledger_auto.list_accounts(),
        ledger_auto.find_account("收入"),
        ledger_auto.query(),
        ledger_auto.statement(),
        ledger_auto.reconcile(bank_rows=[]),
        ledger_auto.tax_summary(),
        ledger_auto.tax_calendar(),
        ledger_auto.aging(),
        ledger_auto.cost_analysis(),
        ledger_auto.budget_vs_actual(budget={"未分组": "100"}),
        ledger_auto.cash_forecast(),
    ]
    for o in outs:
        jdump(o)


# ---------- 期间表达式与方向判定（黑盒压测后补的回归） ----------

def test_record_entry_infers_direction_from_account_kind(ledger):
    """不传 direction 时按科目性质判：记进收入类科目却判成 expense，损益表会把这笔收入当支出抵掉。"""
    ledger.add_account("主营业务收入", kind="income", code="6001")
    ledger.add_account("管理费用", kind="expense", code="5601")
    inc = ledger.record_entry("2026-01-05", "主营业务收入", "5000")
    assert inc["ok"] is True
    assert inc["entry"]["direction"] == "income"
    assert "按科目" in inc["note"]
    exp = ledger.record_entry("2026-01-06", "管理费用", "800")
    assert exp["entry"]["direction"] == "expense"
    st = ledger.statement(month="2026-01")
    assert st["total_income"] == "5000.00"
    assert st["total_expense"] == "800.00"
    assert st["profit"] == "4200.00"


def test_record_entry_explicit_direction_wins_over_account_kind(ledger):
    ledger.add_account("主营业务收入", kind="income", code="6001")
    r = ledger.record_entry("2026-01-05", "主营业务收入", "500", direction="expense")
    assert r["entry"]["direction"] == "expense"
    assert "note" not in r, "显式传了方向就不该再给自动判定的提示"


def test_record_entry_rejects_unknown_direction(ledger):
    r = ledger.record_entry("2026-01-05", "办公费", "10", direction="借")
    assert r["ok"] is False and "direction" in r["reason"]


def test_statement_honors_period_expression(ledger):
    """老行为：period 传 '2026-06' 会被当成未知粒度词静默忽略，用户拿到当期空表。"""
    ledger.add_account("主营业务收入", kind="income", code="6001")
    ledger.add_account("管理费用", kind="expense", code="5601")
    ledger.record_entry("2026-05-20", "主营业务收入", "1000", direction="income")
    ledger.record_entry("2026-06-10", "管理费用", "400", direction="expense")
    ledger.record_entry("2026-07-01", "管理费用", "9999", direction="expense")
    for spec in ["2026Q2", "2026-04-01~2026-06-30", "2026年第二季度"]:
        st = ledger.statement(period=spec)
        assert st["ok"] is True, spec
        assert st["period"] == "2026-04-01 ~ 2026-06-30", spec
        assert st["total_income"] == "1000.00" and st["total_expense"] == "400.00", spec
        assert [r["account"] for r in st["rows"]] == ["主营业务收入", "管理费用"], spec


def test_statement_month_acts_as_anchor_for_granularity(ledger):
    ledger.add_account("管理费用", kind="expense", code="5601")
    ledger.record_entry("2025-11-11", "管理费用", "70", direction="expense")
    st = ledger.statement(period="quarter", month="2025-11")
    assert st["ok"] is True
    assert st["period"] == "2025-10-01 ~ 2025-12-31"
    assert st["total_expense"] == "70.00"


def test_statement_rejects_unparseable_period(ledger):
    for spec in ["下个猴年", "2026-13", "2026Q9", "随便"]:
        st = ledger.statement(period=spec)
        assert st["ok"] is False, spec
        assert "期间" in st["reason"]
        assert st["examples"], "报错要给出可用写法"
        jdump(st)


# ---------- 开票日期、附件、批量分录、现金流外推 ----------

def test_record_entry_stores_invoice_date(ledger):
    """审计规则 R05 读的是 entry["invoice_date"]，存不进去就等于那条规则不存在。"""
    ledger.add_account("管理费用", kind="expense")
    r = ledger.record_entry("2026-07-05", "管理费用", "1000.00",
                            invoice_no="INV-9", invoice_date="2026-04-20")
    assert r["ok"] is True
    assert r["entry"]["invoice_date"] == "2026-04-20"
    assert ledger.query()["rows"][0]["invoice_date"] == "2026-04-20"


def test_record_entry_rejects_unparseable_invoice_date(ledger):
    ledger.add_account("管理费用", kind="expense")
    r = ledger.record_entry("2026-07-05", "管理费用", "100.00", invoice_date="下周三")
    assert r["ok"] is False
    assert "开票日期" in r["reason"]
    assert ledger.query()["count"] == 0, "解析失败不许留下一条半记账"


def test_record_entry_keeps_string_lists_as_items(ledger):
    """attachments="票A,票B" 走 list() 会变成 ['票','A',',','票','B']，附件就废了。"""
    ledger.add_account("管理费用", kind="expense")
    r = ledger.record_entry("2026-07-05", "管理费用", "100.00",
                           attachments="行程单.pdf,发票.pdf", tags="出差,北京")
    assert r["entry"]["attachments"] == ["行程单.pdf", "发票.pdf"]
    assert r["entry"]["tags"] == ["出差", "北京"]
    r2 = ledger.record_entry("2026-07-06", "管理费用", "50.00", attachments=["a.pdf"])
    assert r2["entry"]["attachments"] == ["a.pdf"]


def test_record_many_reports_unknown_fields_per_row(ledger):
    """批量分录里写错字段名：以前 **row 直接 TypeError，整批炸掉。"""
    ledger.add_account("管理费用", kind="expense")
    r = ledger.record_many([{"date": "2026-07-01", "account": "管理费用", "amount": "10.00"},
                            {"date": "2026-07-02", "account": "管理费用", "amout": "20.00"}])
    assert r["ok"] is False
    assert r["imported"] == 1, "好的那行要落库，坏的那行要指名道姓"
    bad = r["failed"][0]
    assert bad["row"] == 1
    assert "amout" in bad["reason"]
    assert "amount" in bad["valid_fields"]
    assert bad["manual_steps"]


def test_record_many_accepts_invoice_fields(ledger):
    ledger.add_account("管理费用", kind="expense")
    r = ledger.record_many([{"date": "2026-07-01", "account": "管理费用", "amount": "10.00",
                             "invoice_date": "2026-06-30", "tags": "季度末"}])
    assert r["ok"] is True and r["imported"] == 1
    assert r["entries"][0]["invoice_date"] == "2026-06-30"
    assert r["entries"][0]["tags"] == ["季度末"]


def test_cash_forecast_validates_days(ledger_auto):
    for bad in ("abc", 0, -5, 99999):
        r = ledger_auto.cash_forecast(days=bad)
        assert r["ok"] is False, bad
        assert "days" in r["reason"], r
        assert r["manual_steps"]


def test_cash_forecast_projects_recent_net_only(ledger):
    """外推只看近 90 天窗口：太久远的账不能污染流动性预警，数字也要对得上。"""
    ledger.add_account("货款", kind="income")
    ledger.add_account("成本", kind="expense")
    today = date.today()
    d = lambda n: (today - timedelta(days=n)).isoformat()
    ledger.record_entry(d(3), "货款", "9000", direction="income")
    ledger.record_entry(d(2), "成本", "3000", direction="expense")
    ledger.record_entry(d(400), "成本", "999999", direction="expense")
    r = ledger.cash_forecast(days=30)
    assert r["ok"] is True
    # 净额 6000 摊到 90 天窗口（方法就是这么定的，limitations 里写清楚）
    assert r["daily_net_avg"] == "66.67", r["daily_net_avg"]
    assert r["projected_net_cashflow"] == "2000.10"
    assert r["horizon"] == (today + timedelta(days=30)).isoformat()
    assert r["confidence"] == "indicative"
    assert "90" in r["method"], "算法口径要写在返回值里，别让人猜"
