# -*- coding: utf-8 -*-
import json

import pytest

from scripts.audit_toolkit import AuditToolkit, RULES


@pytest.fixture
def at():
    return AuditToolkit()


def entry(**kw):
    base = {"date": "2026-06-15", "amount": "100.00", "direction": "expense",
            "description": "办公用品采购", "invoice_no": "INV001", "voucher_no": "V001"}
    base.update(kw)
    return base


def test_rules_count(at):
    assert len(RULES) == 18


def test_empty_entries_is_not_reported_as_compliant(at):
    """零数据不得输出 100 分 / low 风险——那等于用工具背书了一份没依据的结论。"""
    r = at.run_audit(entries=[])
    assert r["ok"] is False
    assert r["score"] is None
    assert r["risk_level"] == "unknown"
    assert r["data_sufficiency"] == "none"
    assert r["need"] == ["entries"]
    assert len(r["not_applicable"]) == 18
    assert any("未发生业务" in s or "ledger_query" in s for s in r["manual_steps"])
    assert "不得据此判定合规" in r["score_meaning"]
    assert json.dumps(r, ensure_ascii=False)


def test_partial_data_score_carries_caveat(at):
    """有分录没发票时分数照样算，但必须标明只覆盖执行了的规则。"""
    r = at.run_audit(entries=[entry()])
    assert r["ok"] is True
    assert r["data_sufficiency"] == "partial"
    assert r["not_applicable"], "该有用发票/审批的规则要留在未执行清单里"
    assert "未执行不等于通过" in r["score_caveat"]
    assert str(len(r["not_applicable"])) in r["score_caveat"]
    assert r["rules_executed"] == len(RULES) - len(r["not_applicable"])


def test_full_data_has_no_caveat_and_clean_period(at, monkeypatch):
    """18 条规则全能跑时不给 caveat；period 也不得把"没给"写成字符串 "None"。"""
    monkeypatch.setenv("HESHEN_TAX_RATIO_BENCHMARK", "0.03")

    def row(i, amount, cp, direction="expense"):
        return entry(date="2026-06-1%d" % i, amount=amount, counterparty=cp,
                     invoice_no="INV00%d" % i, voucher_no="V00%d" % i,
                     direction=direction,
                     description="办公用品采购" if direction == "expense" else "销售回款")

    r = at.run_audit(
        entries=[row(1, "100.00", "甲公司"), row(2, "200.00", "乙公司"),
                 row(3, "300.00", "丙公司"), row(4, "900.00", "甲公司", "income")],
        invoices=[{"invoice_no": "INV001", "date": "2026-06-15", "amount": 100, "seller": "甲公司"}],
        approvals=[{"date": "2026-06-15", "amount": 100, "approver": "李四"}],
        standards={"餐饮": "300"})
    assert r["ok"] is True
    assert r["data_sufficiency"] == "full"
    assert r["rules_executed"] == len(RULES)
    assert "score_caveat" not in r
    assert r["period"] == {"start": None, "end": None}


def test_large_amount_hit(at):
    r = at.run_audit(entries=[entry(amount="60000")])
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R01" in ids


def test_large_amount_pass(at):
    r = at.run_audit(entries=[entry(amount="100")])
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R01" not in ids
    assert "R01" in r["passed_rules"]


def test_sequential_invoice_hit(at):
    invs = [{"invoice_no": "1001", "counterparty": "A"}, {"invoice_no": "1002", "counterparty": "A"}]
    r = at.run_audit(entries=[entry()], invoices=invs)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R02" in ids


def test_split_same_day_hit(at):
    rows = [entry(counterparty="供应商X", date="2026-06-15", amount="1000"),
            entry(counterparty="供应商X", date="2026-06-15", amount="2000"),
            entry(counterparty="供应商X", date="2026-06-15", amount="3000")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R03" in ids


def test_round_amount_hit(at):
    rows = [entry(category="餐饮", amount="1000"), entry(category="餐饮", amount="2000"),
            entry(category="咨询", amount="5000")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R04" in ids


def test_cross_period_hit(at):
    r = at.run_audit(entries=[entry(date="2026-06-15", invoice_date="2026-01-01")])
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R05" in ids


def test_no_voucher_hit(at):
    r = at.run_audit(entries=[entry(invoice_no=None, voucher_no=None)])
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R06" in ids


def test_duplicate_invoice_hit(at):
    rows = [entry(invoice_no="DUP1"), entry(invoice_no="DUP1")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R07" in ids


def test_over_standard_hit(at):
    r = at.run_audit(entries=[entry(category="餐饮", amount="500")], standards={"餐饮": "300"})
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R08" in ids


def test_over_standard_na_without_standards(at):
    r = at.run_audit(entries=[entry(category="餐饮", amount="500")])
    na_rules = [n["rule"] for n in r["not_applicable"]]
    assert "超标准报销" in na_rules


def test_weekend_hit(at):
    r = at.run_audit(entries=[entry(date="2026-06-14")])  # 周日
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R09" in ids


def test_night_hit(at):
    r = at.run_audit(entries=[entry(date="2026-06-15T02:30:00")])
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R10" in ids


def test_supplier_concentration_hit(at):
    rows = [entry(counterparty="大供应商", amount="9000"), entry(counterparty="小供应商", amount="500")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R11" in ids


def test_imbalance_hit(at):
    rows = [entry(direction="expense", amount="1000"), entry(direction="income", amount="500")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R13" in ids


def test_negative_entries_hit(at):
    rows = [entry(amount="-100"), entry(amount="-200"), entry(amount="-300")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R15" in ids


def test_vague_description_hit(at):
    r = at.run_audit(entries=[entry(description="其他")])
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R16" in ids


def test_approval_mismatch_hit(at):
    appr = [{"voucher_no": "V001", "amount": "200"}]
    r = at.run_audit(entries=[entry(voucher_no="V001", amount="100")], approvals=appr)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R17" in ids


def test_cash_ratio_hit(at):
    rows = [entry(payment_method="现金") for _ in range(4)] + [entry(payment_method="银行")]
    r = at.run_audit(entries=rows)
    ids = [f["rule_id"] for f in r["findings"]]
    assert "R18" in ids


def test_score_and_risk_level(at):
    clean = at.run_audit(entries=[entry()])
    dirty = at.run_audit(entries=[entry(amount="60000", invoice_no=None, voucher_no=None, description="其他")])
    assert clean["score"] >= dirty["score"]
    assert dirty["risk_level"] in ("medium", "high")


def test_schedule(at):
    s = at.schedule(period="monthly", day=5)
    assert s["cron"] == "0 9 5 * *"
    assert s["tool"] == "audit_run"


def test_generate_report(at):
    findings = [{"rule": "大额支出超阈值", "severity": "high", "amount_at_risk": "60000.00",
                 "why": "单笔超阈值", "action": "补审批"}]
    r = at.generate_report(start="2026-01-01", end="2026-06-30", findings=findings)
    assert r["ok"] is True
    assert "60000" in r["markdown"]
    assert "整改" in r["markdown"]


def test_recheck(at):
    prev = [{"rule_id": "R01"}, {"rule_id": "R06"}]
    new_entries = [entry(amount="100", invoice_no="OK1", voucher_no="V1")]
    r = at.recheck(prev, new_entries)
    assert "R01" in r["resolved"] or "R01" in r["persisting"]
    assert 0 <= r["recurrence_rate"] <= 1


def test_cross_check(at):
    a = [{"id": "1", "amount": "100"}, {"id": "2", "amount": "200"}]
    b = [{"id": "1", "amount": "100"}, {"id": "3", "amount": "300"}]
    r = at.cross_check(a, b, key_fields=["id"])
    assert r["ok"] is True
    assert len(r["only_in_a"]) == 1
    assert len(r["only_in_b"]) == 1
    assert r["reconciled"] is False


def test_json_serializable(at):
    r = at.run_audit(entries=[entry(amount="60000")])
    json.dumps(r, ensure_ascii=False)


# ---------- 跨期报销：开票日期与记账日期分属两期 ----------

@pytest.fixture
def lg(monkeypatch, tmp_path):
    from scripts.finance_ledger import FinanceLedger

    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    return FinanceLedger()


def cross(a):
    return [f for f in a["findings"] if f["rule_id"] == "R05"]


def test_cross_period_posting_caught_by_invoice_date(lg, at):
    """记账接口存不进 invoice_date 时，这条审计规则永远是哑的——两头都要验。"""
    lg.add_account("管理费用", kind="expense")
    r = lg.record_entry("2026-07-05", "管理费用", "1000.00",
                        invoice_no="INV-9", invoice_date="2026-04-20")
    assert r["ok"] is True
    assert r["entry"]["invoice_date"] == "2026-04-20"
    a = at.run_audit(entries=lg.query()["rows"])
    hit = cross(a)
    assert hit, "4 月开票 7 月入账必须被 R05 抓到: %s" % [f["rule"] for f in a["findings"]]
    assert hit[0]["severity"] == "medium"
    assert hit[0]["samples"][0]["invoice_no"] == "INV-9"


def test_same_month_invoice_is_not_cross_period(lg, at):
    lg.add_account("管理费用", kind="expense")
    lg.record_entry("2026-07-05", "管理费用", "1000.00", invoice_date="2026-07-01")
    assert not cross(at.run_audit(entries=lg.query()["rows"]))


def test_cross_year_invoice_hits_even_when_within_days(lg, at):
    lg.add_account("管理费用", kind="expense")
    lg.record_entry("2026-01-02", "管理费用", "1000.00", invoice_date="2025-12-31")
    assert cross(at.run_audit(entries=lg.query()["rows"])), "跨年必须单独算跨期"


def test_missing_invoice_date_leaves_rule_silent(lg, at):
    """没填开票日期时规则不该乱报——宁可不判，也不给一条没有依据的发现。"""
    lg.add_account("管理费用", kind="expense")
    lg.record_entry("2026-07-05", "管理费用", "1000.00")
    assert not cross(at.run_audit(entries=lg.query()["rows"]))


def test_audit_accepts_pasted_query_envelope(lg, at):
    """客户端把 ledger_query 的整个返回贴进 entries 是常见用法，不能当成一条记录。"""
    lg.add_account("管理费用", kind="expense")
    lg.record_entry("2026-07-05", "管理费用", "1000.00",
                    invoice_no="INV-9", invoice_date="2026-04-20")
    a = at.run_audit(entries=lg.query())
    assert a["ok"] is True
    assert a["summary"]["entries"] == 1, a["summary"]
    assert cross(a)


def test_audit_report_rejects_bare_rule_id_in_findings(at):
    """findings 里漏写 severity 时，报告不能崩，也不能把未知风险算进合计。"""
    r = at.generate_report(findings=[{"rule_id": "R01", "amount_at_risk": "100.00"}])
    assert r["ok"] is True, r


# ---------------------------------------------------------------- 口径与规则选择

NOISY = [entry(amount="60000"), entry(date="2026-06-16", amount="5000", category="餐饮",
                                      description="餐费", invoice_no="INV002"),
         entry(date="2026-06-17", amount="4000", category="餐饮", description="餐费",
               invoice_no="INV003")]


def ids(r):
    return [f["rule_id"] for f in r["findings"]]


def test_rules_limits_reported_findings_and_score(at):
    """只看一条规则时，分数必须跟着过滤走，不能出现"零发现但 40 分"。"""
    full = at.run_audit(entries=NOISY)
    one = at.run_audit(entries=NOISY, rules=["R01"])
    assert ids(one) == ["R01"]
    assert one["score"] > full["score"], (one["score"], full["score"])
    assert len(one["rules_excluded"]) == len(RULES) - 1
    assert {"rule_id", "rule"} <= set(one["rules_excluded"][0])


def test_rules_accepts_chinese_name(at):
    r = at.run_audit(entries=NOISY, rules=["大额支出超阈值"])
    assert r["ok"] is True and r["rules_reported"] == ["R01"]


def test_rules_rejects_unknown_id_and_lists_valid(at):
    r = at.run_audit(entries=NOISY, rules=["R99"])
    assert r["ok"] is False
    assert "R99" in r["reason"]
    assert len(r["valid_rules"]) == len(RULES)


def test_scope_keeps_only_matching_rules(at):
    r = at.run_audit(entries=NOISY, scope="发票")
    assert "R01" not in ids(r)
    assert "R01" not in r["passed_rules"]
    assert set(r["passed_rules"]) <= {"R02", "R05", "R06", "R07", "R12"}
    assert len(r["rules_excluded"]) == len(RULES) - 5


def test_scope_rejects_unknown_name(at):
    r = at.run_audit(entries=NOISY, scope="玄学")
    assert r["ok"] is False
    assert "玄学" in r["reason"]
    assert "all" in r["valid_scopes"]


def test_scope_and_rules_take_intersection(at):
    """口径里没有的规则不该因为 rules 又冒出来。"""
    r = at.run_audit(entries=NOISY, scope="发票", rules="R01")
    assert r["ok"] is False and "交集" in r["reason"]


def test_scope_all_keeps_previous_output(at):
    r = at.run_audit(entries=NOISY, scope="all")
    assert r["rules_reported"] == "all" and r["rules_excluded"] == []


def test_empty_entries_still_honour_rules(at):
    r = at.run_audit(entries=[], rules=["R01"])
    assert [n["rule"] for n in r["not_applicable"]] == [_rule_name("R01")]
    assert r["rules_reported"] == ["R01"]


def _rule_name(rid):
    return [x["name"] for x in RULES if x["id"] == rid][0]
