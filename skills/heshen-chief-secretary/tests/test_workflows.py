# -*- coding: utf-8 -*-
"""跨工具业务链：把真实工作场景一次跑通，验的是业务结果而不是 ok=True。

单测保的是单个方法，专家包真正的风险在**链条衔接处**——记账记了出表不平、
会议建了纪要挂不上行动项、评分口径与招标文件对不上。这里逐条链验证。
"""
import json
import zipfile
from pathlib import Path

import pytest

from mcp_server import handle_request
from scripts import config


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HESHEN_MAIL_DRY_RUN", "true")
    monkeypatch.delenv("HESHEN_IMAP_HOST", raising=False)
    monkeypatch.delenv("HESHEN_SMTP_HOST", raising=False)


def call(_tool, **args):
    r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": _tool, "arguments": args}})
    assert "error" not in r, "%s 协议级错误: %s" % (_tool, r.get("error"))
    return json.loads(r["result"]["content"][0]["text"])


def need(name, res):
    assert res.get("ok") is True, "%s 未成功: %s" % (name, res.get("reason"))
    return res


def strip_keys(obj, drop):
    """递归去掉合规声明类字段——它们本来就写着'不输出买入/卖出指令'，
    拿全文做关键词封禁会自己抓自己。"""

    def walk(x):
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items() if k not in drop}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x

    return json.dumps(walk(obj), ensure_ascii=False)


# ---------------------------------------------------------------- 财务：记账→报表→报税→导出

def test_ledger_chain_balances_and_exports(tmp_path):
    for name, kind, rate in (("库存现金", "asset", None), ("银行存款", "asset", None),
                             ("主营业务收入", "income", 0.06), ("管理费用", "expense", None)):
        need("ledger_add_account", call("ledger_add_account", name=name, kind=kind, tax_rate=rate))

    # 不传 direction：收入类科目必须自动记成 income，否则损益表把这笔收入算成支出
    r1 = need("record", call("ledger_record", date="2026-06-10", account="主营业务收入",
                             amount="53000", counterparty="甲客户", invoice_no="04400191",
                             description="六月服务费"))
    assert r1["entry"]["direction"] == "income", "记进收入科目却按 expense 入账"
    need("record", call("ledger_record", date="2026-06-12", account="管理费用",
                        amount="12000", counterparty="乙物业", description="办公室租金"))

    # 要六月的报表，就不能给一张当期的空表
    st = need("ledger_statement", call("ledger_statement", period="2026-06"))
    assert st["period"].startswith("2026-06"), "period=2026-06 被忽略: %s" % st["period"]
    assert st["total_income"] == "53000.00" and st["total_expense"] == "12000.00"
    assert st["profit"] == "41000.00"
    for row in st.get("rows", []):
        amt = str(row.get("balance") or row.get("amount") or "")
        assert "e" not in amt.lower(), "金额出现科学计数法: %s" % amt
    # 同一条链的另一种写法（month 锚点 + 粒度词）也得对上
    q = need("quarter", call("ledger_statement", period="quarter", month="2026-06"))
    assert q["period"] == "2026-04-01 ~ 2026-06-30"
    junk = call("ledger_statement", period="下个猴年")
    assert junk["ok"] is False and "期间" in junk["reason"], "期间认不出却静默返回当期表"

    tax = call("ledger_tax_summary", period="2026-06")
    assert tax.get("ok") or tax.get("reason"), "报税测算既无结果也无说明"
    if tax.get("ok"):
        assert tax["period"].startswith("2026-06"), "报税期间没跟着 period 走"
        assert tax.get("confidence") == "indicative"
        blob = json.dumps(tax, ensure_ascii=False)
        assert "人工" in blob or "需核验" in blob, "测算没提示任何需人工复核的口径"
        assert "disclaimer" in tax or "仅供" in blob, "缺申报免责声明"
        assert "%%" not in blob, "格式化串漏了 %%(用户看到的是 3%%)"

    exp = need("ledger_export", call("ledger_export", format="csv", start="2026-06-01", end="2026-06-30"))
    assert exp.get("text") or exp.get("path") or exp.get("content"), "导出无内容"


# ---------------------------------------------------------------- 审计：造问题→抓出→成报告→追踪

def test_audit_chain_catches_and_reports():
    entries = [
        {"date": "2026-06-05", "summary": "支付某咨询公司服务费", "amount": 198000,
         "counterparty": "某咨询公司"},
        {"date": "2026-06-06", "summary": "餐饮", "amount": 880, "counterparty": "某饭店",
         "invoice_no": "04400191"},
        {"date": "2026-06-06", "summary": "餐饮", "amount": 890, "counterparty": "某饭店",
         "invoice_no": "04400192"},
    ]
    run = need("audit_run", call("audit_run", start="2026-06-01", end="2026-06-30", entries=entries))
    ids = {f.get("rule_id") for f in run["findings"]}
    assert ids, "大额支出与连号发票竟一条未命中"
    assert all({"severity", "rule"} <= set(f) for f in run["findings"]), "发现项缺severity/rule"

    rep = need("audit_report", call("audit_report", start="2026-06-01", end="2026-06-30",
                                    findings=run["findings"], audience="管理层"))
    assert "# 财务审计报告" in rep["markdown"]
    assert "整改建议" in rep["markdown"]
    assert str(len(run["findings"])) in rep["markdown"], "报告 findings 数与实际不符"

    # 报告必须能直接吃 audit_run 的原样输出，不需要手工加工
    again = call("audit_report", findings="不是数组")
    assert again["ok"] is False and "findings" in again["reason"]


# ---------------------------------------------------------------- 会议：预定→确认→议程→纪要→督办

def test_meeting_chain_closes_the_loop(tmp_path):
    plan = need("meeting_plan", call("meeting_plan", topic="季度经营分析会",
                                     start="2026-06-10 09:30", duration_min=90,
                                     organizer="李四",
                                     attendees=["张三", "李四", "王五"], room="大会议室"))
    mid = plan.get("meeting_id") or (plan.get("meeting") or {}).get("id")
    assert mid, "预定未返回 meeting_id，后续链条无从接起"
    # 不 confirm 的草稿不落库：后续工具必须明确说"要先登记"，不能让人对着不存在的 id 猜
    assert plan.get("recorded") is not True
    assert plan.get("confirm_required"), "草稿未提示需要 confirm 才能登记"
    ghost = call("meeting_confirm", meeting_id=mid, attendees_confirmed=["张三"])
    assert ghost.get("ok") is False, "草稿 id 竟能被当成已登记的会议"

    plan = need("confirm0", call("meeting_plan", topic="季度经营分析会",
                                 start="2026-06-10 09:30", duration_min=90, organizer="李四",
                                 attendees=["张三", "李四", "王五"], room="大会议室",
                                 confirm=True))
    mid = plan["meeting"]["id"]
    assert plan.get("recorded") is True, "confirm=True 却没落库"

    need("confirm", call("meeting_confirm", meeting_id=mid, attendees_confirmed=["张三", "李四"]))

    agenda = need("agenda", call("meeting_agenda", topic="季度经营分析会", duration_min=90))
    assert agenda.get("time_blocks") or agenda.get("agenda"), "议程未给出时间盒"

    minutes = need("minutes", call("meeting_draft_minutes", meeting_id=mid, save=True,
                                   decisions=["同意二季度预算调增 3%"],
                                   action_items=[{"text": "出具调整后的预算表",
                                                  "owner": "王五", "due": "2026-06-20"}]))
    body = minutes.get("body") or ""
    assert "会议纪要" in body, "纪要缺标题"
    assert "季度经营分析会" in body and "王五" in body

    need("attach", call("meeting_attach_actions", meeting_id=mid,
                        actions=[{"text": "出具调整后的预算表", "owner": "王五", "due": "2026-06-20"}]))
    ledger = need("actions", call("meeting_actions", status="pending"))
    rows = ledger.get("items") or []
    assert any(a.get("owner") == "王五" for a in rows), "行动项未进入跨会议台账"
    assert any(a.get("overdue") for a in rows), "已到期未完成的任务没被识别为逾期"

    rpt = need("followup", call("meeting_followup_report", meeting_id=mid, as_of="2026-07-01"))
    txt = json.dumps(rpt, ensure_ascii=False)
    assert "王五" in txt

    exp = need("export", call("meeting_export", meeting_id=mid, output_dir=str(tmp_path / "out")))
    files = list(Path(tmp_path / "out").rglob("*"))
    assert any(f.is_file() for f in files), "声明导出成功却没落盘"

    # 拒绝写包目录（用绝对路径，别拿 cwd 代表包目录）
    rej = call("meeting_export", meeting_id=mid, output_dir=str(config.PKG_ROOT))
    assert rej.get("ok") is False and "包目录" in rej.get("reason", ""), rej


# ---------------------------------------------------------------- 交办：分析→拆解→排序→派出→验收

def test_delegation_chain_from_text_to_ticket():
    cls = need("classify", call("work_classify", text="月底前完成年中述职 PPT 并汇总三个部门数据"))
    assert cls.get("quadrant") or cls.get("type")

    dec = need("decompose", call("work_decompose", task="年中述职材料准备", deadline="2026-06-30"))
    assert dec.get("packages") or dec.get("steps"), "拆解没给出工作包"

    pri = need("prioritize", call("work_prioritize", capacity_hours=6, items=[
        {"task": "汇总三部门数据", "due": "2026-06-25", "hours": 4},
        {"task": "做述职 PPT", "due": "2026-06-29", "hours": 6},
        {"task": "回复客户邮件", "due": "2026-06-20", "hours": 1}]))
    order = json.dumps(pri, ensure_ascii=False)
    assert "回复客户邮件" in order

    sel = need("select", call("work_select_assignee", task="汇总三个部门经营数据",
                              candidates=["张三", "李四"]))
    assert sel.get("ok")

    asg = need("assign", call("work_assign", task="汇总三个部门经营数据", assignee="张三",
                              due="2026-06-25", acceptance="三部门口径一致、数据有出处"))
    tid = (asg.get("task_record") or {}).get("id") or asg.get("task_id")
    assert tid, "交办未返回任务编号，后续派单/验收无从接起"

    tk = need("ticket", call("work_ticket", task_id=tid))
    ticket_text = json.dumps(tk, ensure_ascii=False)
    assert "张三" in ticket_text and "2026-06-25" in ticket_text

    trk = need("track", call("work_track", assignee="张三"))
    assert json.dumps(trk, ensure_ascii=False).count(str(tid)) or trk.get("rows") or trk.get("tasks")

    rev = need("review", call("work_review", task_id=tid, outcome="按期提交，口径统一",
                              quality_score=88))
    assert rev.get("ok")

    retro = need("retro", call("work_retrospective", task_id=tid))
    assert retro.get("ok")


# ---------------------------------------------------------------- 招投标：解析→清单→响应→合对→筛标

TENDER_TEXT = """关于2026年度园区智能化改造项目的公开招标公告
一、项目基本情况：本项目预算金额 480 万元，最高限价 470 万元，交付工期 90 日历天。
二、投标人资格要求：具备建筑智能化工程专业承包二级及以上资质；近三年内不少于 2 个同类项目业绩；
未被列入失信被执行人名单。
三、技术需求：系统需支持不少于 2000 个终端接入点，提供 7×24 小时运维响应，故障响应时间不超过 2 小时。
四、商务要求：付款方式为验收后支付 70%，质保期满支付 30%；质保期不少于 3 年。
五、评标办法：综合评分法，技术分 50 分、商务分 30 分、价格分 20 分。
六、投标截止时间为 2026-07-10 09:30，逾期送达不予受理。
"""


def test_tender_chain_analyze_to_screen():
    an = need("analyze", call("tender_analyze", text_or_path=TENDER_TEXT))
    txt = json.dumps(an, ensure_ascii=False)
    assert "480" in txt or "470" in txt, "未抓到预算/限价"
    assert "资质" in txt or "二级" in txt, "未抓到资格要求"
    assert "综合评分法" in txt, "未抓到评标办法"

    ck = need("checklist", call("tender_checklist", tender_text=TENDER_TEXT))
    assert ck.get("items") or ck.get("checklist")

    resp = need("response", call("tender_draft_response", tender=an, ours={
        "name": "本方公司", "qualification": "建筑智能化工程专业承包一级",
        "cases": "2024年某园区智能化项目", "price": "4550000", "duration": "85 日历天"}))
    rtxt = json.dumps(resp, ensure_ascii=False)
    assert "一级" in rtxt or "本方公司" in rtxt

    cons = need("consistency", call("tender_consistency_check", tender=an, response_text=rtxt))
    assert cons.get("results") or cons.get("gaps") or cons.get("matched")

    criteria = [{"item": "技术", "max_score": 50}, {"item": "商务", "max_score": 30}]
    bids = [
        {"bidder": "甲公司", "price": "4550000", "scores": {"技术": 45, "商务": 28},
         "qualification": {"pass": True}},
        {"bidder": "乙公司", "price": "4200000", "scores": {"技术": 40, "商务": 35},
         "qualification": {"pass": True}},
        {"bidder": "丙公司", "price": "1000000", "scores": {"技术": 30, "商务": 20},
         "qualification": {"pass": False, "reason": "缺二级资质"}},
        {"bidder": "丁公司", "price": "1500000", "scores": {"技术": 44, "商务": 29},
         "qualification": {"pass": True}},
    ]
    sc = need("score", call("tender_score_bids", bids=bids, criteria=criteria,
                            scoring_method="综合评分法"))
    assert sc["confidence"] == "indicative"
    assert all(r["rank"] == i + 1 for i, r in enumerate(sc["ranking"])), "排名不连续"
    assert not any(r["bidder"] == "丙公司" for r in sc["ranking"]), "未通过资格审查的竟进入排名"
    # 异常低价只对通过资格审查的报价判，且是以有效报价均值为基准
    low = [f for f in sc["flags"] if f["issue"] == "异常低价"]
    assert [f["bidder"] for f in low] == ["丁公司"], "异常低价识别错了对象: %s" % sc["flags"]
    # 乙公司商务 35 分超过该项分值上限 30 —— 必须截断并标记需复核，不能悄悄算进总分
    tech = [b for b in sc["ranking"] if b["bidder"] == "乙公司"][0]
    biz = [x for x in tech["breakdown"] if x["criterion"] == "商务"][0]
    assert biz["score"] == 30 and biz["max_score"] == 30
    assert any(w["bidder"] == "乙公司" for w in sc["评分异常需复核"])


# ---------------------------------------------------------------- 置业与投资：只出测算不出指令

def test_property_chain_stays_advisory():
    m = need("mortgage", call("life_mortgage", principal=1200000, annual_rate_pct=3.85,
                              years=30, monthly_income=25000))
    s = m.get("summary") or {}
    assert s.get("monthly_payment"), "房贷测算无月供"
    assert 0 < s["monthly_payment"] < 1200000 / 360 * 3, "月供量级离谱: %s" % s["monthly_payment"]
    blob = json.dumps(m, ensure_ascii=False)
    assert "不构成" in blob or "indicative" in blob, "缺免责/置信标注"

    # 利率不默认给：缺了必须报缺，给了才出测算
    no_rate = call("life_affordability", monthly_income=25000, savings=800000)
    assert no_rate["ok"] is False and "annual_rate_pct" in no_rate["need"]
    aff = need("afford", call("life_affordability", monthly_income=25000, savings=800000,
                              annual_rate_pct=3.1))
    assert aff.get("affordable_total_price") or aff.get("max_total") or aff.get("scenarios")
    assert aff.get("confidence") == "indicative" and aff.get("requires_verification") is True

    cost = need("costs", call("life_purchase_costs", home_price=3500000, area=89, first_home=True))
    assert cost.get("items") or cost.get("estimated_total")
    assert cost.get("requires_verification") is True and cost.get("assumed_items"), \
        "政策参数用了默认值却没标需核验"
    assert cost.get("verification_channels"), "没给到核验渠道"

    cmp_ = need("compare", call("life_compare_properties", options=[
        {"name": "A 苑", "scores": {"总价": 8, "地段通勤": 7, "配套": 6}},
        {"name": "B 苑", "scores": {"总价": 6, "地段通勤": 9, "交易安全": "未体现"}}]))
    ranking = cmp_["ranking"]
    assert cmp_["score_scale"] == 10, "8/9 这类分值被当成 5 分制截断"
    assert ranking[0]["weighted_score"] != ranking[1]["weighted_score"], \
        "两套房源算出同一个总分，排序等于掷硬币"
    b = [x for x in ranking if x["name"] == "B 苑"][0]
    assert "交易安全" in b["missing_dimensions"] and b["scores"]["交易安全"] is None
    assert cmp_.get("unevidenced") and "交易安全" in json.dumps(cmp_, ensure_ascii=False)

    bad = call("life_compare_properties", options=["A 苑", "B 苑"])
    assert bad["ok"] is False and "options" in bad["reason"]


def test_investment_chain_refuses_stock_tips():
    alloc = need("alloc", call("life_allocation_check", risk_level="balanced", holdings=[
        {"name": "某货基", "class": "现金与货币类", "value": 80000},
        {"name": "某偏股基金", "class": "权益类", "value": 700000, "issuer": "同一家管理人"},
        {"name": "某银行理财", "class": "固收类", "value": 120000}]))
    blob = json.dumps(alloc, ensure_ascii=False)
    assert "不构成投资建议" in blob, "投顾输出缺合规声明"
    assert "不输出买入" in blob or "no_trade_instruction" in alloc, "缺'不下交易指令'声明"
    stripped = strip_keys(alloc, {"no_trade_instruction", "disclaimer"})
    for banned in ("买入", "卖出", "目标价", "建仓", "清仓", "加仓", "减仓"):
        assert banned not in stripped, "投顾建议字段里出现了交易指令词: %s" % banned

    gate = call("life_suitability_gate", product={"risk_level": "R5"}, risk_level="conservative")
    assert gate.get("ok") is False or gate.get("pass") is False or gate.get("blocked"), \
        "保守型客户买 R5 产品竟未被拦"


def test_entertainment_chain_no_fabricated_realtime():
    split = need("split", call("life_cost_split", participants=["张三", "李四", "王五"], payments=[
        {"payer": "张三", "amount": 900}, {"payer": "李四", "amount": 300}]))
    blob = json.dumps(split, ensure_ascii=False)
    assert "张三" in blob and "李四" in blob
    transfers = split.get("transfers") or split.get("settlement") or []
    total_out = sum(float(t.get("amount", 0)) for t in transfers)
    assert abs(total_out) <= 1200 + 1, "结清金额超过实际垫付总额，算错了"

    # 逗号串也要能当参与人（客户端常这么发）
    alt = need("split2", call("life_cost_split", participants="张三,李四、王五",
                              payments=[{"payer": "张三", "amount": 600}]))
    assert alt.get("ok")

    din = need("dining", call("life_dining_shortlist", scene="客户宴请", city="杭州",
                              party_size=8, per_person_budget=300))
    assert "verification_needed" in json.dumps(din, ensure_ascii=False) or "核验" in json.dumps(din, ensure_ascii=False), \
        "商家/实时信息没有进入待核验"


# ---------------------------------------------------------------- 凭证归集：无邮箱必须诚实降级

def test_invoice_chain_degrades_honestly_then_packages(tmp_path):
    scan = call("invoice_scan", since="2026-06-01")
    assert scan["ok"] is False, "未配置邮箱竟声称扫描成功"
    assert scan.get("manual_steps") or scan.get("reason")

    src = tmp_path / "饭票.pdf"
    src.write_text("模拟发票正文", encoding="utf-8")
    hotel = tmp_path / "住宿.pdf"
    hotel.write_text("模拟住宿发票", encoding="utf-8")

    out = tmp_path / "归档"
    pkg = need("build", call("invoice_build_package", output_dir=str(out), candidates=[
        {"uid": "e1", "kind": "fapiao", "label_cn": "增值税发票", "date": "2026-06-15",
         "amount": 680, "subject": "6月15日餐费发票", "verify_status": "未验真",
         "files": [{"filename": "饭票.pdf", "path_or_uid": str(src)}]},
        {"uid": "e2", "kind": "fapiao", "label_cn": "增值税发票", "date": "2026-06-16",
         "amount": 1200, "subject": "住宿发票", "files": [{"filename": "住宿.pdf", "path_or_uid": str(hotel)}]},
    ]))
    blob = json.dumps(pkg, ensure_ascii=False)
    assert "未验真" in blob, "打包清单丢失了验真状态"

    zips = list(out.rglob("*.zip"))
    assert zips, "声称打包成功却没有 zip 文件: %s" % blob[:200]
    with zipfile.ZipFile(str(zips[0])) as z:
        names = z.namelist()
    assert any("饭票" in n for n in names), "zip 内缺附件: %s" % names
    assert not any(n.endswith(".py") for n in names), "zip 混进了不该有的文件"

    # 包目录必须被拒（绝对路径，不随 pytest 启动目录漂移）
    inside = call("invoice_build_package", output_dir=str(config.PKG_ROOT), candidates=[
        {"uid": "e3", "kind": "fapiao", "date": "2026-06-17",
         "files": [{"filename": "x.pdf", "path_or_uid": str(src)}]}])
    assert inside.get("ok") is False or "包目录" in json.dumps(inside, ensure_ascii=False)
