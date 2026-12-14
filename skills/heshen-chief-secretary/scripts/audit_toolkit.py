# -*- coding: utf-8 -*-
"""珅府审计工具：规则引擎识别异常，产出审计报告与证据链。

合规底线：不做虚假审计结论；数据不足走 not_applicable，不硬凑。
"""
import sys as _sys

_sys.dont_write_bytecode = True

from collections import defaultdict
from datetime import datetime, timedelta

from . import config
from . import store

RULES = [
    {"id": "R01", "name": "大额支出超阈值", "severity": "high", "how_it_works": "单笔支出超过 HESHEN_AUDIT_LARGE_AMOUNT（默认 50000）"},
    {"id": "R02", "name": "连号发票", "severity": "high", "how_it_works": "发票号码相邻且开票方相同或间隔短"},
    {"id": "R03", "name": "同一供应商同日多笔拆分", "severity": "high", "how_it_works": "疑似拆分规避审批"},
    {"id": "R04", "name": "整数金额可疑", "severity": "medium", "how_it_works": "餐饮/咨询频繁整千整万"},
    {"id": "R05", "name": "跨期报销", "severity": "medium", "how_it_works": "发票与入账日期差超阈值或跨年"},
    {"id": "R06", "name": "无凭证/无发票号支出", "severity": "high", "how_it_works": "支出缺少发票号或凭证"},
    {"id": "R07", "name": "重号重复报销", "severity": "high", "how_it_works": "同一发票号出现两次"},
    {"id": "R08", "name": "超标准报销", "severity": "medium", "how_it_works": "超出 standards 或 HESHEN_EXPENSE_LIMIT_*"},
    {"id": "R09", "name": "节假日/周末交易", "severity": "low", "how_it_works": "非工作日发生交易"},
    {"id": "R10", "name": "深夜交易", "severity": "medium", "how_it_works": "00:00-05:00 发生交易"},
    {"id": "R11", "name": "供应商集中度过高", "severity": "medium", "how_it_works": "单一供应商占比超阈值"},
    {"id": "R12", "name": "税负率异常", "severity": "medium", "how_it_works": "与 HESHEN_TAX_RATIO_BENCHMARK 偏离"},
    {"id": "R13", "name": "借贷不平", "severity": "high", "how_it_works": "试算平衡检查"},
    {"id": "R14", "name": "长期挂账应收/应付", "severity": "medium", "how_it_works": "挂账超 180 天"},
    {"id": "R15", "name": "频繁红字冲销/负数分录", "severity": "medium", "how_it_works": "负数分录占比异常"},
    {"id": "R16", "name": "摘要含糊", "severity": "low", "how_it_works": "摘要为'其他''费用''款'等"},
    {"id": "R17", "name": "金额与合同/审批不符", "severity": "high", "how_it_works": "需传 approvals 比对"},
    {"id": "R18", "name": "现金交易占比异常", "severity": "medium", "how_it_works": "现金交易占比超阈值"},
]

_RULE_MAP = {r["id"]: r for r in RULES}

# 一条规则可以属于多个口径，所以用"口径 -> 规则号"而不是给规则打单标签
_RULE_SCOPES = {
    "发票": {"R02", "R05", "R06", "R07", "R12"},
    "支出": {"R01", "R03", "R04", "R08", "R16", "R17", "R18"},
    "审批": {"R03", "R08", "R17"},
    "账务": {"R11", "R13", "R14", "R15"},
    "时间": {"R05", "R09", "R10"},
    "税务": {"R12"},
}
_SCOPE_ALIAS = {"all": "全部", "全部": "全部", "invoice": "发票", "expense": "支出",
                "approval": "审批", "ledger": "账务", "time": "时间", "tax": "税务"}

_VAGUE = ("其他", "费用", "款", "杂项", "零星")


class AuditToolkit:
    """财务审计与合对。所有公开方法返回 dict。"""

    def __init__(self, ledger=None):
        self.ledger = ledger

    def _entries(self, entries, start=None, end=None):
        rows = entries if entries is not None else (self.ledger.query(start=start, end=end, limit=100000).get("rows", []) if self.ledger else [])
        out = []
        for e in rows:
            d = store.parse_date(e.get("date"))
            if start and d and d < store.parse_date(start):
                continue
            if end and d and d > store.parse_date(end):
                continue
            out.append(e)
        return out

    @staticmethod
    def _select_rules(rules, scope):
        """把 scope/rules 收成"要报告哪些规则号"，返回 (选中集合, 错误对象或 None)。

        选中为 None 表示全部——保持既有输出不变。两个条件都给时取交集，
        识别不了的规则号/口径直接报错，不静默当成"没这条规则"。
        """
        wanted = None
        picked_scopes = set()
        for token in store.as_list(scope):
            key = _SCOPE_ALIAS.get(str(token).strip().lower(), str(token).strip())
            if key in ("all", "全部", ""):
                continue
            group = _RULE_SCOPES.get(key)
            if group is None:
                return None, {"ok": False, "reason": "不认识的审计口径: %s" % token,
                              "valid_scopes": ["all"] + list(_RULE_SCOPES),
                              "manual_steps": ["照 valid_scopes 改一个口径，或留空跑全部规则"]}
            picked_scopes |= group
        if picked_scopes:
            wanted = picked_scopes

        by_name = dict((r["name"], r["id"]) for r in RULES)
        sel = store.as_list(rules)
        if sel:
            picked = set()
            unknown = []
            for token in sel:
                rid = str(token).strip().upper()
                if rid not in _RULE_MAP:
                    rid = by_name.get(str(token).strip())
                if rid:
                    picked.add(rid)
                else:
                    unknown.append(str(token))
            if unknown:
                return None, {"ok": False, "reason": "不认识的审计规则: %s" % "、".join(unknown),
                              "valid_rules": [{"id": r["id"], "name": r["name"]} for r in RULES],
                              "manual_steps": ["规则号（R01…R18）或规则名都可以，照 valid_rules 改"]}
            wanted = picked if wanted is None else (wanted & picked)
        if wanted is not None and not wanted:
            return None, {"ok": False, "reason": "口径与规则取交集后没有可报告的规则",
                          "manual_steps": ["放宽 scope，或只保留 rules 一个筛选条件"]}
        return wanted, None

    def run_audit(self, start=None, end=None, scope="all", rules=None, entries=None,
                  invoices=None, approvals=None, standards=None, config_overrides=None):
        entries, bad_e = store.object_rows(
            entries, "entries", example='{"date":"2026-06-15","summary":"付某公司货款","amount":60000,"counterparty":"某公司"}')
        invoices, bad_i = store.object_rows(
            invoices, "invoices", example='{"invoice_no":"04400...","date":"2026-06-15","amount":1200,"seller":"某公司"}')
        approvals, bad_a = store.object_rows(
            approvals, "approvals", example='{"date":"2026-06-15","amount":60000","approver":"李四"}')
        bad = bad_e or bad_i or bad_a
        if bad:
            return {"ok": False, "reason": bad, "need": ["entries", "invoices", "approvals"]}
        keep, sel_err = self._select_rules(rules, scope)
        if sel_err:
            return sel_err
        keep_names = set(_RULE_MAP[i]["name"] for i in keep) if keep is not None else None

        def excluded_rules():
            if keep is None:
                return []
            return [{"rule_id": r["id"], "rule": r["name"]}
                    for r in RULES if r["id"] not in keep]
        entries = self._entries(entries, start, end)
        cfg = dict(config_overrides or {})
        large_amount = float(cfg.get("large_amount", config.env_int("AUDIT_LARGE_AMOUNT", 50000)))
        cross_days = int(cfg.get("cross_period_days", config.env_int("AUDIT_CROSS_PERIOD_DAYS", 60)))
        low_ratio = float(cfg.get("abnormal_low_ratio", config.env("ABNORMAL_LOW_RATIO", "0.5")))
        tax_bench = config.env("TAX_RATIO_BENCHMARK")
        standards = standards or {}

        findings = []
        passed = []
        not_app = []

        def add(rule_id, samples, amount_at_risk=0, why="", evidence=None, action=""):
            r = _RULE_MAP[rule_id]
            findings.append({
                "finding_id": store.new_id("find"), "rule_id": rule_id, "rule": r["name"],
                "severity": r["severity"], "count": len(samples),
                "amount_at_risk": str(store.money(amount_at_risk)),
                "samples": samples[:5], "why": why or r["how_it_works"],
                "evidence_needed": evidence or ["发票原件", "审批单", "合同", "银行回单"],
                "action": action or "核实业务真实性与审批完整性",
            })

        def skip(rule_id, reason):
            not_app.append({"rule": _RULE_MAP[rule_id]["name"], "reason": reason})

        if not entries:
            for r in RULES:
                skip(r["id"], "本期无分录数据")
            if keep_names is not None:
                not_app = [n for n in not_app if n["rule"] in keep_names]
            # 一条规则都没跑起来时，"0 项发现"不等于"合规"——这里给 100 分/低风险
            # 会被直接抄进报告，等于用工具背书了一份没有依据的结论。
            return {"ok": False,
                    "reason": "本期没有任何分录数据，%d 条规则全部无从执行" % len(not_app),
                    "need": ["entries"],
                    "manual_steps": [
                        "entries 传分录数组，或直接整包粘贴 ledger_query / ledger_export 的返回",
                        "确实没有业务数据时，审计结论应写'本期未发生业务'，而不是'未发现风险'",
                        "只传了 invoices/approvals 而不传 entries 时，规则引擎不会单独跑发票与审批"],
                    "period": {"start": start, "end": end},
                    "score": None, "score_meaning": "无数据，分数不可计算；不得据此判定合规",
                    "risk_level": "unknown", "data_sufficiency": "none",
                    "findings": [], "passed_rules": [], "not_applicable": not_app,
                    "summary": {"entries": 0, "findings": 0},
                    "rules_reported": sorted(keep) if keep is not None else "all",
                    "rules_excluded": excluded_rules()}

        # R01 大额
        big = [e for e in entries if abs(float(store.money(e.get("amount")))) >= large_amount and e.get("direction") == "expense"]
        if big:
            add("R01", big, sum(float(store.money(e.get("amount"))) for e in big),
                action="补充大额支出审批与合同依据")
        else:
            passed.append("R01")

        # R02 连号发票
        invs = invoices or [e for e in entries if e.get("invoice_no")]
        seq = self._sequential(invs)
        if seq:
            add("R02", seq, 0, action="核实连号发票业务真实性，排查虚开风险")
        else:
            passed.append("R02")

        # R03 同日同供应商多笔
        by_key = defaultdict(list)
        for e in entries:
            if e.get("direction") == "expense" and e.get("counterparty"):
                by_key[(e.get("counterparty"), str(e.get("date"))[:10])].append(e)
        split = [v for v in by_key.values() if len(v) >= 3]
        if split:
            flat = [e for grp in split for e in grp]
            add("R03", flat, sum(float(store.money(e.get("amount"))) for e in flat),
                action="核实是否拆分规避审批权限")
        else:
            passed.append("R03")

        # R04 整数金额
        round_susp = [e for e in entries if e.get("category") in ("餐饮", "咨询", "服务费")
                      and float(store.money(e.get("amount"))) % 1000 == 0
                      and float(store.money(e.get("amount"))) >= 1000]
        if len(round_susp) >= 3:
            add("R04", round_susp, sum(float(store.money(e.get("amount"))) for e in round_susp),
                action="核实整数金额业务真实性")
        else:
            passed.append("R04")

        # R05 跨期报销
        cross = []
        for e in entries:
            inv_d = store.parse_date(e.get("invoice_date"))
            ent_d = store.parse_date(e.get("date"))
            if inv_d and ent_d:
                gap = (ent_d - inv_d).days
                if gap > cross_days or inv_d.year != ent_d.year:
                    cross.append(e)
        if cross:
            add("R05", cross, 0, action="核实跨期原因，关注费用归属期")
        else:
            passed.append("R05")

        # R06 无凭证
        no_voucher = [e for e in entries if e.get("direction") == "expense"
                      and not e.get("invoice_no") and not e.get("voucher_no")]
        if no_voucher:
            add("R06", no_voucher, sum(float(store.money(e.get("amount"))) for e in no_voucher),
                action="补齐发票与审批凭证")
        else:
            passed.append("R06")

        # R07 重号
        seen = defaultdict(list)
        for e in entries:
            if e.get("invoice_no"):
                seen[e["invoice_no"]].append(e)
        dup = [e for v in seen.values() if len(v) > 1 for e in v]
        if dup:
            add("R07", dup, sum(float(store.money(e.get("amount"))) for e in dup),
                action="排查重复报销")
        else:
            passed.append("R07")

        # R08 超标准
        over = []
        for e in entries:
            cat = e.get("category")
            if cat and cat in standards:
                limit = float(store.money(standards[cat]))
                if float(store.money(e.get("amount"))) > limit:
                    over.append(e)
        if standards:
            if over:
                add("R08", over, sum(float(store.money(e.get("amount"))) for e in over),
                    action="核实超标准报销审批")
            else:
                passed.append("R08")
        else:
            skip("R08", "未提供报销标准 standards")

        # R09 节假日/周末
        weekend = [e for e in entries if store.parse_date(e.get("date")) and store.parse_date(e.get("date")).weekday() >= 5]
        if weekend:
            add("R09", weekend, 0, action="核实非工作日交易业务背景")
        else:
            passed.append("R09")

        # R10 深夜
        night = [e for e in entries if self._is_night(e.get("date"))]
        if night:
            add("R10", night, 0, action="核实深夜交易业务背景")
        else:
            passed.append("R10")

        # R11 供应商集中度
        exp_by_cp = defaultdict(float)
        total_exp = 0.0
        for e in entries:
            if e.get("direction") == "expense":
                amt = float(store.money(e.get("amount")))
                total_exp += amt
                if e.get("counterparty"):
                    exp_by_cp[e["counterparty"]] += amt
        if total_exp > 0 and exp_by_cp:
            top_cp, top_amt = max(exp_by_cp.items(), key=lambda x: x[1])
            if top_amt / total_exp > 0.5:
                add("R11", [{"counterparty": top_cp, "amount": top_amt, "ratio": round(top_amt / total_exp, 3)}],
                    top_amt, action="关注单一供应商依赖与定价公允性")
            else:
                passed.append("R11")
        else:
            skip("R11", "无支出数据")

        # R12 税负率
        if tax_bench:
            try:
                bench = float(tax_bench)
                income = sum(float(store.money(e.get("amount"))) for e in entries if e.get("direction") == "income")
                tax_paid = sum(float(store.money(e.get("amount"))) for e in entries if e.get("category") == "税金")
                if income > 0:
                    ratio = tax_paid / income
                    if abs(ratio - bench) / bench > 0.3:
                        add("R12", [{"income": income, "tax": tax_paid, "ratio": round(ratio, 4), "benchmark": bench}],
                            tax_paid, action="核实税负率偏离原因")
                    else:
                        passed.append("R12")
                else:
                    skip("R12", "无收入数据")
            except (ValueError, TypeError):
                skip("R12", "基准值配置异常")
        else:
            skip("R12", "未配置 HESHEN_TAX_RATIO_BENCHMARK")

        # R13 借贷平衡
        debit = sum(float(store.money(e.get("amount"))) for e in entries if e.get("direction") in ("expense", "asset"))
        credit = sum(float(store.money(e.get("amount"))) for e in entries if e.get("direction") in ("income", "liability"))
        if abs(debit - credit) > 0.01 and entries:
            add("R13", [{"debit": debit, "credit": credit, "gap": abs(debit - credit)}],
                abs(debit - credit), action="检查试算平衡，排查漏记/错记")
        else:
            passed.append("R13")

        # R14 长期挂账
        cutoff = store.now().date() - timedelta(days=180)
        long_ar = [e for e in entries if e.get("category") in ("应收", "应付")
                   and store.parse_date(e.get("date")) and store.parse_date(e.get("date")) < cutoff]
        if long_ar:
            add("R14", long_ar, sum(float(store.money(e.get("amount"))) for e in long_ar),
                action="清理长期挂账，评估减值")
        else:
            passed.append("R14")

        # R15 红字/负数
        neg = [e for e in entries if float(store.money(e.get("amount"))) < 0]
        if len(neg) >= 3 or (entries and len(neg) / len(entries) > 0.1):
            add("R15", neg, sum(abs(float(store.money(e.get("amount")))) for e in neg),
                action="核实频繁红字冲销原因")
        else:
            passed.append("R15")

        # R16 摘要含糊
        vague = [e for e in entries if e.get("description") and any(v == e.get("description", "").strip() for v in _VAGUE)]
        if vague:
            add("R16", vague, 0, action="补充摘要明细")
        else:
            passed.append("R16")

        # R17 金额与审批不符
        if approvals:
            mismatch = []
            appr_map = {a.get("voucher_no") or a.get("id"): a for a in approvals}
            for e in entries:
                key = e.get("voucher_no")
                if key and key in appr_map:
                    appr_amt = float(store.money(appr_map[key].get("amount")))
                    if abs(float(store.money(e.get("amount"))) - appr_amt) > 0.01:
                        mismatch.append({"entry": e, "approval": appr_map[key]})
            if mismatch:
                add("R17", mismatch, sum(abs(float(store.money(m["entry"].get("amount"))) - float(store.money(m["approval"].get("amount")))) for m in mismatch),
                    action="核实入账金额与审批金额差异")
            else:
                passed.append("R17")
        else:
            skip("R17", "未提供 approvals 审批单")

        # R18 现金占比
        cash = [e for e in entries if e.get("payment_method") == "现金"]
        if entries and len(cash) / len(entries) > 0.3:
            add("R18", cash, sum(float(store.money(e.get("amount"))) for e in cash),
                action="关注现金交易占比，优先银行转账留痕")
        else:
            passed.append("R18")

        # 只报告选中的规则：分数必须跟着过滤走，否则会出现"零发现但 40 分"
        if keep is not None:
            findings = [f for f in findings if f["rule_id"] in keep]
            passed = [p for p in passed if p in keep]
            not_app = [n for n in not_app if n["rule"] in keep_names]

        high = sum(1 for f in findings if f["severity"] == "high")
        med = sum(1 for f in findings if f["severity"] == "medium")
        score = max(0, 100 - high * 15 - med * 6 - (len(findings) - high - med) * 2)
        risk = "high" if score < 60 or high >= 3 else ("medium" if score < 85 or high >= 1 else "low")
        total_risk = sum(float(f["amount_at_risk"]) for f in findings)
        executed = len(passed) + len({f["rule_id"] for f in findings})
        out = {"ok": True, "period": {"start": start, "end": end},
               "score": score, "risk_level": risk, "findings": findings,
               "passed_rules": passed, "not_applicable": not_app,
               "data_sufficiency": "partial" if not_app else "full",
               "rules_executed": executed,
               "rules_reported": sorted(keep) if keep is not None else "all",
               "rules_excluded": excluded_rules(),
               "summary": {"entries": len(entries), "findings": len(findings),
                           "high": high, "medium": med, "amount_at_risk": str(store.money(total_risk))}}
        if not_app:
            out["score_caveat"] = ("%d 条规则因缺数据未执行，%d 分只覆盖实际执行的 %d 条；未执行不等于通过"
                                   % (len(not_app), score, executed))
        return out

    def _is_night(self, dt_str):
        if not dt_str:
            return False
        try:
            s = str(dt_str)
            if "T" in s:
                hh = int(s.split("T")[1][:2])
            elif " " in s and ":" in s:
                hh = int(s.split(" ")[1].split(":")[0])
            else:
                return False
            return 0 <= hh < 5
        except (ValueError, IndexError):
            return False

    def _sequential(self, invoices):
        nums = []
        for e in invoices:
            no = e.get("invoice_no")
            if no and str(no).isdigit():
                nums.append((int(no), e))
        nums.sort()
        groups = []
        for i in range(1, len(nums)):
            if nums[i][0] - nums[i - 1][0] == 1:
                same_cp = nums[i][1].get("counterparty") == nums[i - 1][1].get("counterparty")
                if same_cp:
                    groups.append([nums[i - 1][1], nums[i][1]])
        seen, out = set(), []
        for g in groups:
            key = tuple(x.get("invoice_no") for x in g)
            if key not in seen:
                seen.add(key)
                out.extend(g)
        return out

    def schedule(self, period="monthly", day=None):
        day = int(day or 5)
        cron = "0 9 %d * *" % day
        return {"cron": cron, "task_spec": {"name": "定期财务审计", "action": "运行审计规则引擎并生成报告",
                                            "payload": {"tool": "audit_run", "period": period}},
                "tool": "audit_run"}

    def generate_report(self, start=None, end=None, findings=None, format="markdown", audience="管理层"):
        findings, bad = store.object_rows(
            findings, "findings",
            example='{"rule":"大额支出无审批","severity":"high","amount_at_risk":"60000.00","why":"...","action":"..."}')
        if bad:
            return {"ok": False, "reason": bad, "need": ["findings"],
                    "hint": "findings 直接取自 audit_run 的返回值，不用手工构造"}
        total_risk = float(sum(store.money(f.get("amount_at_risk", 0)) for f in findings))
        high = [f for f in findings if f.get("severity") == "high"]
        lines = ["# 财务审计报告", "",
                 "**审计期间**：%s 至 %s" % (start or "—", end or "—"),
                 "**呈报对象**：%s" % audience, "",
                 "## 一、审计范围与方法", "对本期账务分录执行规则引擎检查，覆盖大额支出、发票合规、供应商集中度、试算平衡等 18 项规则。", "",
                 "## 二、总体结论", "发现 %d 项问题（高风险 %d 项），涉及金额约 %s 元。" % (len(findings), len(high), store.money(total_risk)), "",
                 "## 三、主要发现"]
        for i, f in enumerate(findings, 1):
            lines.append("%d. **%s**（%s，涉及 %s 元）：%s" % (i, f.get("rule"), f.get("severity"), f.get("amount_at_risk"), f.get("why")))
        lines += ["", "## 四、整改建议"]
        for f in findings:
            lines.append("- %s：%s" % (f.get("rule"), f.get("action")))
        lines += ["", "## 五、后续安排", "建议责任部门于 15 个工作日内反馈整改情况，下次审计进行整改追踪。"]
        return {"ok": True, "format": format, "audience": audience, "markdown": "\n".join(lines),
                "findings_count": len(findings), "amount_at_risk": str(store.money(total_risk))}

    def evidence_chain(self, finding_id=None):
        base = [
            {"item": "发票原件", "status": "待补"},
            {"item": "审批单", "status": "待补"},
            {"item": "合同/协议", "status": "待补"},
            {"item": "银行回单", "status": "待补"},
            {"item": "行程单/验收单", "status": "待补"},
        ]
        return {"ok": True, "finding_id": finding_id, "evidence": base}

    def checklist(self, scenario="periodic"):
        tables = {
            "periodic": ["核对银行对账单与账面余额", "抽查大额支出凭证", "检查发票连号与重号", "核对应收应付账龄", "检查试算平衡", "复核税负率"],
            "resignation": ["盘点任期资产负债", "核实未决诉讼与担保", "检查离任前突击支出", "核对公章与合同使用", "移交未了事项清单"],
            "special": ["明确专项审计目标", "锁定检查期间与范围", "设计针对性程序", "保留完整工作底稿"],
            "tax": ["核对申报表与账面", "检查进项抵扣凭证", "核实税收优惠依据", "准备税务问询应答"],
        }
        return {"ok": True, "scenario": scenario, "items": tables.get(scenario, tables["periodic"])}

    def recheck(self, previous_findings, new_entries):
        prev, bad_p = store.object_rows(
            previous_findings, "previous_findings", example='{"rule_id":"large_no_approval","rule":"大额支出无审批"}')
        ents, bad_e = store.object_rows(new_entries, "new_entries",
                                        example='{"date":"2026-07-02","summary":"付货款","amount":60000}')
        if bad_p or bad_e:
            return {"ok": False, "reason": bad_p or bad_e, "need": ["previous_findings", "new_entries"]}
        prev_rules = {str(f.get("rule_id") or "") for f in prev} - {""}
        result = self.run_audit(entries=ents)
        if not result.get("ok", True):
            return result
        now_rules = {str(f.get("rule_id") or "") for f in result.get("findings", [])} - {""}
        resolved = sorted(prev_rules - now_rules)
        persisting = sorted(prev_rules & now_rules)
        new = sorted(now_rules - prev_rules)
        rate = round(len(persisting) / max(len(prev_rules), 1), 3)
        return {"ok": True, "resolved": resolved, "persisting": persisting, "new": new,
                "recurrence_rate": rate}

    def cross_check(self, a_source, b_source, key_fields):
        a_rows, bad_a = store.object_rows(a_source, "a_source", example='{"invoice_no":"0440...","amount":1200}')
        b_rows, bad_b = store.object_rows(b_source, "b_source", example='{"invoice_no":"0440...","amount":1200}')
        if bad_a or bad_b:
            return {"ok": False, "reason": bad_a or bad_b, "need": ["a_source", "b_source"]}
        keys = [str(k) for k in (key_fields or []) if str(k).strip()]
        if not keys:
            return {"ok": False, "reason": "需要 key_fields 指定用哪些字段对齐", "need": ["key_fields"]}

        def key_of(row):
            return tuple(str(row.get(k, "")) for k in keys)
        a_map = {key_of(r): r for r in a_rows}
        b_map = {key_of(r): r for r in b_rows}
        only_a = [r for k, r in a_map.items() if k not in b_map]
        only_b = [r for k, r in b_map.items() if k not in a_map]
        common = [k for k in a_map if k in b_map]
        diffs = []
        for k in common:
            a_amt = store.money(a_map[k].get("amount"))
            b_amt = store.money(b_map[k].get("amount"))
            if a_amt != b_amt:
                diffs.append({"key": k, "a_amount": str(a_amt), "b_amount": str(b_amt),
                              "gap": str(a_amt - b_amt)})
        return {"ok": True, "matched": len(common) - len(diffs), "only_in_a": only_a,
                "only_in_b": only_b, "amount_diffs": diffs,
                "reconciled": not only_a and not only_b and not diffs}
