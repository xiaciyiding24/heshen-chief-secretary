# -*- coding: utf-8 -*-
import json

import pytest

from scripts.tender_toolkit import TenderToolkit

TENDER_TEXT = """
项目名称：某某系统开发项目
采购人：某某集团有限公司
预算：500万元
资金来源：自筹
代理机构：某某招标代理有限公司

投标截止时间：2026年10月20日 09:00
开标时间：2026年10月20日 09:30

资格要求：
（1）具有独立法人资格，注册资本不低于 1000 万元；
（2）具备 ISO9001 质量管理体系认证；
（3）近三年具有类似项目业绩不少于 3 个；
（4）必须提供社保缴纳证明。

技术要求：
技术参数：系统并发用户数不低于 1000；
功能要求：支持多级权限管理；
工期要求：合同签订后 6 个月内交付。

商务条款：
付款方式：验收合格后支付 90%，质保期满后支付 10%；
质保期：验收合格后 1 年；
履约保证金：合同金额的 5%。

评分办法：综合评分法
价格分：30 分
技术分：50 分
商务分：20 分

废标情形：
未按招标文件要求密封的投标文件将被拒绝；
投标保证金未按时到账的按无效投标处理。
"""


@pytest.fixture
def tt():
    return TenderToolkit()


def test_analyze_tender_project(tt):
    r = tt.analyze_tender(TENDER_TEXT)
    assert r["ok"] is True
    assert r["project"]["name"] == "某某系统开发项目"
    assert r["project"]["purchaser"] == "某某集团有限公司"
    assert "500" in r["project"]["budget"]


def test_analyze_tender_key_dates(tt):
    r = tt.analyze_tender(TENDER_TEXT)
    assert r["key_dates"]
    assert any("投标截止" in d["event"] for d in r["key_dates"])


def test_analyze_tender_qualification_with_source(tt):
    r = tt.analyze_tender(TENDER_TEXT)
    assert r["qualification"]
    for q in r["qualification"]:
        assert q["source"]
    assert any(q["must"] for q in r["qualification"])


def test_analyze_tender_scoring(tt):
    r = tt.analyze_tender(TENDER_TEXT)
    assert r["scoring"]["method"] == "综合评分法"
    assert r["scoring"]["criteria"]


def test_analyze_tender_disqualification(tt):
    r = tt.analyze_tender(TENDER_TEXT)
    assert r["disqualification"]


def test_requirement_checklist(tt):
    r = tt.requirement_checklist(tender_text=TENDER_TEXT)
    assert r["ok"] is True
    assert r["count"] > 0
    assert all(i["status"] == "pending" for i in r["items"])


def test_collect_materials(tt):
    cl = tt.requirement_checklist(tender_text=TENDER_TEXT)
    r = tt.collect_materials(cl, available=["资质证书/营业执照/业绩证明"])
    assert r["ok"] is True
    assert r["total"] == r["done"] + sum(1 for t in r["todo"] if t["status"] == "待办")


def test_draft_response(tt):
    tender = tt.analyze_tender(TENDER_TEXT)
    r = tt.draft_response(tender, ours={})
    assert r["ok"] is True
    assert r["outline"]
    assert any("【待填" in o["draft_text"] for o in r["outline"])


def test_consistency_check_missing_must(tt):
    tender = tt.analyze_tender(TENDER_TEXT)
    r = tt.consistency_check(tender, response_text="我方具备 ISO9001 认证")
    assert r["ok"] is True
    assert r["verdict"] in ("需补正", "高风险")
    if r["disqualification_risk"]:
        assert r["verdict"] == "高风险"


def test_evaluate_qualification_not_shown(tt):
    bidder = {"name": "A公司", "evidence": ""}
    reqs = [{"requirement": "具有独立法人资格"}]
    r = tt.evaluate_qualification(bidder, reqs)
    assert r["results"][0]["status"] == "材料未体现"
    assert r["qualified"] is False


def test_score_bids_comprehensive(tt):
    bids = [
        {"bidder": "A", "price": "100", "scores": {"技术": 40, "商务": 15}, "qualification": {"pass": True}},
        {"bidder": "B", "price": "120", "scores": {"技术": 45, "商务": 18}, "qualification": {"pass": True}},
    ]
    criteria = [{"item": "技术", "max_score": 50}, {"item": "商务", "max_score": 20}]
    r = tt.score_bids(bids, criteria, scoring_method="综合评分法")
    assert r["ok"] is True
    assert r["ranking"][0]["rank"] == 1
    assert "sensitivity" in r


def test_score_bids_lowest_price(tt):
    bids = [
        {"bidder": "A", "price": "100", "qualification": {"pass": True}},
        {"bidder": "B", "price": "90", "qualification": {"pass": True}},
    ]
    r = tt.score_bids(bids, [], scoring_method="最低评标价法")
    assert r["ranking"][0]["bidder"] == "B"


def test_score_bids_prequalification_fail(tt):
    bids = [
        {"bidder": "A", "price": "100", "qualification": {"pass": False, "reason": "缺资质"}},
        {"bidder": "B", "price": "120", "qualification": {"pass": True}},
    ]
    r = tt.score_bids(bids, [], scoring_method="最低评标价法")
    assert r["prequalification"][0]["pass"] is False
    assert len(r["ranking"]) == 1


def test_score_bids_abnormal_low(tt, monkeypatch):
    monkeypatch.setenv("HESHEN_ABNORMAL_LOW_RATIO", "0.6")
    bids = [
        {"bidder": "A", "price": "100", "qualification": {"pass": True}},
        {"bidder": "B", "price": "100", "qualification": {"pass": True}},
        {"bidder": "C", "price": "40", "qualification": {"pass": True}},
    ]
    r = tt.score_bids(bids, [], scoring_method="最低评标价法")
    assert any(f["issue"] == "异常低价" for f in r["flags"])


def test_export_forms(tt):
    r = tt.export_forms()
    assert r["ok"] is True
    assert "【待填" in r["forms"]["投标函"]


@pytest.fixture
def parsed(tt):
    return tt.analyze_tender(TENDER_TEXT)


def test_export_forms_prefills_tender_and_ours(tt, parsed):
    """传了招标解析结果与我方要素还全线【待填】，等于把已确定的事实丢掉。"""
    r = tt.export_forms(tender=parsed, ours={"名称": "某某科技有限公司", "报价": "4680000",
                                             "工期": "合同签订后 6 个月", "资质": "ISO9001 认证"})
    letter = r["forms"]["投标函"]
    assert "某某集团有限公司" in letter and "某某系统开发项目" in letter
    assert "4680000" in letter and "合同签订后 6 个月" in letter
    assert "某某科技有限公司" in r["forms"]["资格声明"]
    assert r["prefilled"] == ["duration", "name", "price", "qualification"]
    assert "ISO9001" in r["forms"]["资格声明"]


def test_export_forms_deviation_rows_follow_parsed_clauses(tt, parsed):
    rows = [l for l in r_lines(tt.export_forms(tender=parsed)["forms"]["偏离表"])
            if l.startswith("|") and "---" not in l and "条款" not in l]
    assert len(rows) >= 2
    assert any("并发用户数" in l for l in rows), rows
    assert "【待填：我方响应】" in rows[0]


def r_lines(text):
    return text.splitlines()


def test_export_forms_unfilled_lists_only_missing(tt, parsed):
    r = tt.export_forms(tender=parsed, ours={"报价": "1"})
    assert "报价" not in r["unfilled"]
    assert "投标人名称" in r["unfilled"]


def test_export_forms_plain_format_has_no_markdown_pipes(tt, parsed):
    r = tt.export_forms(tender=parsed, format="text")
    assert "|" not in r["document"]
    assert r["forms"]["投标函"].startswith("致：某某集团有限公司")


def test_export_forms_rejects_non_dict_inputs(tt):
    for kw in ({"tender": "招标文件正文"}, {"ours": ["某某公司"]}):
        r = tt.export_forms(**kw)
        assert r["ok"] is False and r["need"] == [list(kw)[0]]


def test_export_forms_rejects_failed_tender(tt):
    r = tt.export_forms(tender={"ok": False, "reason": "未读到招标文件内容"})
    assert r["ok"] is False
    assert "tender_analyze" in r["manual_steps"][0]


def test_export_forms_unknown_form_set_lists_valid(tt):
    r = tt.export_forms(form_set="开标记录")
    assert r["ok"] is False
    assert set(r["valid_form_sets"]) >= {"bid", "qual"}


def test_export_forms_qual_set_is_smaller(tt):
    r = tt.export_forms(form_set="qual")
    assert sorted(r["forms"]) == ["业绩一览表", "拟投入人员表", "资格声明"]
    assert "投标函" not in r["forms"]


def test_json_serializable(tt):
    r = tt.analyze_tender(TENDER_TEXT)
    json.dumps(r, ensure_ascii=False)
    r2 = tt.score_bids([{"bidder": "A", "price": "100", "qualification": {"pass": True}}], [])
    json.dumps(r2, ensure_ascii=False)


# ------------------------------------------------------------ 冒号+分号式条文（真实公告最常见写法）

INLINE_TENDER = """关于2026年度园区智能化改造项目的公开招标公告
一、项目基本情况：本项目预算金额 480 万元，最高限价 470 万元，交付工期 90 日历天。
二、投标人资格要求：具备建筑智能化工程专业承包二级及以上资质；近三年内不少于 2 个同类项目业绩；
未被列入失信被执行人名单。
三、技术需求：系统需支持不少于 2000 个终端接入点，提供 7×24 小时运维响应。
四、商务要求：付款方式为验收后支付 70%，质保期满支付 30%；质保期不少于 3 年。
五、评标办法：综合评分法，技术分 50 分、商务分 30 分、价格分 20 分。
六、投标截止时间为 2026-07-10 09:30，逾期送达不予受理。
"""


def test_inline_qualification_section_is_parsed(tt):
    """条件跟在冒号后、用分号分隔，不是逐行编号——老写法一律抓空。"""
    r = tt.analyze_tender(INLINE_TENDER)
    reqs = [q["requirement"] for q in r["qualification"]]
    assert len(reqs) == 3, reqs
    assert any("二级" in x for x in reqs)
    assert any("失信" in x for x in reqs)
    assert all(q["must"] for q in r["qualification"]), "资格条件不写必须也是门槛"
    assert not any("：" in x for x in reqs), "条目里混进了节标题"


def test_inline_technical_commercial_and_disqualification(tt):
    r = tt.analyze_tender(INLINE_TENDER)
    assert any("2000" in t["spec"] for t in r["technical"])
    assert any("70%" in c["detail"] for c in r["commercial"])
    assert any("质保期" in c["detail"] for c in r["commercial"])
    assert r["disqualification"], "逾期不予受理没进废标项"


def test_budget_and_ceiling_are_separate_fields(tt):
    """预算 480、限价 470 混成一个字段会让人误读可报价上限。"""
    p = tt.analyze_tender(INLINE_TENDER)["project"]
    assert p["budget"].startswith("480"), p
    assert p["ceiling_price"].startswith("470"), p
    assert p["name"] and "公告" not in p["name"]


def test_numbered_form_still_parsed(tt):
    """新写法不能把老写法挤掉：编号条文式仍要出条目。"""
    r = tt.analyze_tender(TENDER_TEXT)
    assert len(r["qualification"]) >= 4


# ------------------------------------------------------------ 响应稿必须吃我方要素

def test_draft_response_uses_ours_instead_of_all_placeholders(tt):
    tender = tt.analyze_tender(INLINE_TENDER)
    r = tt.draft_response(tender, ours={
        "名称": "本方公司", "资质": "建筑智能化工程专业承包一级",
        "业绩": "2024年某园区智能化项目", "报价": "4550000",
        "售后": "7×24 响应，故障 2 小时内到场"})
    blob = json.dumps(r, ensure_ascii=False)
    assert "一级" in blob and "本方公司" in blob
    assert r["bidder"] == "本方公司"
    assert any(o["title"] == "报价响应" and "4550000" in o["draft_text"] for o in r["outline"])
    qual = [o for o in r["outline"] if o["title"].startswith("资格响应")]
    assert all(o["filled"] for o in qual)
    assert "【待填" not in blob or r.get("still_to_fill"), "全篇待填却没有交代缺什么"


def test_draft_response_marks_what_is_missing(tt):
    tender = tt.analyze_tender(INLINE_TENDER)
    r = tt.draft_response(tender, ours={})
    assert r["ok"] is True
    assert r["still_to_fill"] and r["manual_steps"]
    assert "不代拟资质与业绩" in r["note"], "必须说清不代编材料"


def test_draft_response_rejects_non_dict_ours(tt):
    tender = tt.analyze_tender(INLINE_TENDER)
    r = tt.draft_response(tender, ours="建筑智能化一级")
    assert r["ok"] is False and "ours" in r["reason"]


# ---------- analyze_tender 的 sections 口径 ----------
def test_analyze_sections_keeps_only_what_was_asked(tt):
    r = tt.analyze_tender(TENDER_TEXT, sections=["废标", "评分"])
    assert r["ok"] is True
    assert r["sections_reported"] == ["disqualification", "scoring"]
    assert "technical" not in r and "commercial" not in r
    assert r["disqualification"] and r["scoring"]["criteria"]
    # project 是后续工具（清单、模板、响应）的输入，gaps 是"有没有抓漏"的交代
    assert r["project"]["name"] and "gaps" in r


def test_analyze_sections_accepts_en_and_comma_string(tt):
    a = tt.analyze_tender(TENDER_TEXT, sections=["qualification", "technical"])
    b = tt.analyze_tender(TENDER_TEXT, sections="资格, 技术")
    assert a["sections_reported"] == b["sections_reported"] == ["qualification", "technical"]
    assert len(a["qualification"]) == len(b["qualification"])


def test_analyze_sections_unknown_name_lists_valid(tt):
    r = tt.analyze_tender(TENDER_TEXT, sections=["住宿"])
    assert r["ok"] is False and "住宿" in r["reason"]
    assert r["need"] == ["sections"]
    assert "disqualification" in r["valid_sections"] and len(r["valid_sections"]) == 10
    assert any("留空" in s for s in r["manual_steps"])


def test_analyze_without_sections_returns_everything(tt):
    full = tt.analyze_tender(TENDER_TEXT)
    assert "sections_reported" not in full
    for key in ("key_dates", "qualification", "technical", "commercial",
                "scoring", "disqualification", "submission", "risks", "ambiguous"):
        assert key in full


# ---------- score_bids 的评委名单 ----------
def test_score_bids_trims_extreme_scores(tt):
    r = tt.score_bids([{"bidder": "甲", "price": "100",
                        "scores": {"技术": [9, 8, 7, 6, 5, 10, 10]}}],
                      [{"item": "技术", "max_score": 10}],
                      evaluators=["评委%d" % i for i in range(1, 8)])
    b = r["ranking"][0]["breakdown"][0]
    # 去掉一个最高、一个最低后 (6+7+8+9+10)/5 = 8.0；全量平均是 7.86
    assert b["score"] == pytest.approx(8.0)
    assert "最高分" in b["trim"]
    assert r["evaluators"]["count"] == 7


def test_score_bids_flags_score_count_mismatch(tt):
    r = tt.score_bids([{"bidder": "甲", "price": "100", "scores": {"技术": [8, 8, 8]}},
                       {"bidder": "乙", "price": "90", "scores": {"技术": [7, 7, 7, 7, 7, 7]}}],
                      [{"item": "技术", "max_score": 10}],
                      evaluators=["张", "王", "李", "赵", "孙", "钱"])
    mismatch = {(m["bidder"], m["实际打分"]) for m in r["score_count_mismatch"]}
    assert mismatch == {("甲", 3)}
    assert r["score_count_mismatch"][0]["评委人数"] == 6
    assert any("打分数与评委人数不一致" in s for s in r["manual_steps"])
    assert "回避" in r["evaluators"]["note"]


def test_score_bids_without_evaluators_says_nothing_about_them(tt):
    r = tt.score_bids([{"bidder": "甲", "price": "100", "scores": {"技术": 8}}],
                      [{"item": "技术", "max_score": 10}])
    assert "evaluators" not in r and "score_count_mismatch" not in r
    assert "trim" not in r["ranking"][0]["breakdown"][0]


def test_score_bids_evaluators_as_comma_string(tt):
    r = tt.score_bids([{"bidder": "甲", "price": "100", "scores": {"技术": [8, 8, 8]}}],
                      [{"item": "技术", "max_score": 10}], evaluators="张、王、李")
    assert r["evaluators"]["names"] == ["张", "王", "李"]
    assert "score_count_mismatch" not in r


# ---------- 讲标自查 bid_review ----------

def test_bid_review_without_scoring_refuses_to_guess(tt):
    r = tt.bid_review("甲司")
    assert r["ok"] is True
    assert r["weak_points"] == []
    assert "未给 scoring" in r["reason"]
    assert any("tender_score_bids" in s for s in r["manual_steps"])
    assert any("不要凭感觉" in s for s in r["manual_steps"])


def test_bid_review_orders_weak_points_by_absolute_loss(tt):
    r = tt.bid_review("甲司", scoring=[
        {"criterion": "技术方案", "score": 18, "max_score": 25},
        {"criterion": "类似业绩", "score": 4, "max_score": 10},
        {"criterion": "投标报价", "score": 20, "max_score": 20},
    ])
    assert [w["criterion"] for w in r["weak_points"]] == ["技术方案", "类似业绩"]
    assert r["weak_points"][0]["lost"] == 7 and r["weak_points"][0]["lost_pct"] == 28.0
    assert r["full_marks"] == ["投标报价"]
    assert "技术方案" in r["讲标重点"][0]


def test_bid_review_separates_no_score_from_zero_score(tt):
    r = tt.bid_review("甲司", scoring=[
        {"criterion": "售后服务", "max_score": 10},
        {"criterion": "工期保障", "score": 0, "max_score": 10},
    ])
    assert r["missing_scores"] == ["售后服务"], "没打分不能算成零分丢光"
    assert [w["criterion"] for w in r["weak_points"]] == ["工期保障"]
    assert any("售后服务" in s and "不等于零分" in s for s in r["manual_steps"])
    assert "工期保障" in r["讲标重点"][0], "真零分照常进弱点，缺分项另说"


def test_bid_review_needs_max_score_to_measure_loss(tt):
    r = tt.bid_review("甲司", scoring=[{"criterion": "加分项", "score": 5}])
    assert r["weak_points"] == [] and r.get("missing_scores", []) == []
    assert r["items_without_max_score"] == 1
    assert "max_score" in r["reason"] and r["need"] == ["scoring"]
    assert "讲标重点" not in r, "连满分都不知道，不能宣布'均未失分'"


def test_bid_review_all_unscored_gives_no_clean_slate_claim(tt):
    r = tt.bid_review("甲司", scoring=[{"criterion": "售后服务", "max_score": 10}])
    assert r["weak_points"] == [] and r["missing_scores"] == ["售后服务"]
    assert "讲标重点" not in r and "各项均未失分" not in str(r)
    assert "还没打分" in r["reason"]


def test_bid_review_accepts_whole_ranking_row_and_reads_breakdown(tt):
    scored = tt.score_bids(
        [{"bidder": "甲司", "price": "500", "scores": {"技术": 18, "商务": 20}},
         {"bidder": "乙司", "price": "480", "scores": {"技术": 25, "商务": 19}}],
        [{"item": "技术", "max_score": 25}, {"item": "商务", "max_score": 20}])
    ours = next(r for r in scored["ranking"] if r["bidder"] == "甲司")
    r = tt.bid_review("甲司", scoring=ours)
    assert [w["criterion"] for w in r["weak_points"]] == ["技术"]
    assert r["full_marks"] == ["商务"]
    assert "技术" in r["讲标重点"][0]


def test_bid_review_refuses_to_borrow_another_bidders_scores(tt):
    theirs = {"bidder": "乙司", "breakdown": [{"criterion": "技术", "score": 25, "max_score": 25}]}
    r = tt.bid_review("甲司", scoring=[theirs])
    assert r["weak_points"] == [] and r["full_marks"] == [], "对手的满分不能算成我方的"
    assert "乙司" in r["reason"] and "甲司" in r["reason"]
    assert any("ranking" in s for s in r["manual_steps"])


# ---------- 开标复盘 win_loss_review ----------

THREE_BIDS = [
    {"bidder": "乙司", "total": 88, "scores": {"技术方案": 30, "商务": 20, "业绩": 18}},
    {"bidder": "甲司", "total": 80, "scores": {"技术方案": 25, "商务": 20, "业绩": 15}},
    {"bidder": "丙司", "total": 75, "scores": {"技术方案": 28, "商务": 15, "业绩": 12}},
]


def test_win_loss_review_needs_at_least_two_bidders(tt):
    r = tt.win_loss_review([{"bidder": "甲司", "total": 80}])
    assert r["ok"] is False
    assert "至少两家" in r["reason"] and r["need"] == ["bids"]


def test_win_loss_review_localizes_the_gap(tt):
    r = tt.win_loss_review(THREE_BIDS, our_bidder="甲司")
    assert r["our_rank"] == 2 and r["field_size"] == 3
    assert r["total_gap_to_top"] == 8 and r["top_bidder"] == "乙司"
    top_gap = r["分项差距"][0]
    assert top_gap["评分项"] == "技术方案" and top_gap["差距"] == 5.0
    assert top_gap["对手"] == "乙司" and top_gap["我方得分"] == 25
    assert all(g["差距"] > 0 for g in r["分项差距"]), "只列对手领先的项"
    assert any("评标是否公正" in s for s in r["manual_steps"])


def test_win_loss_review_rejects_unknown_our_bidder(tt):
    r = tt.win_loss_review(THREE_BIDS, our_bidder="丁司")
    assert r["ok"] is False and r["need"] == ["our_bidder"]
    assert "丁司" in r["reason"]
    assert any("留空" in s for s in r["manual_steps"])


def test_win_loss_review_defaults_to_top_bidder_with_note(tt):
    r = tt.win_loss_review(THREE_BIDS)
    assert r["our_bidder"] == "乙司" and r["our_rank"] == 1
    assert "中标不等于好干" in r["note"]


def test_win_loss_review_without_item_scores_only_sums_totals(tt):
    r = tt.win_loss_review([{"bidder": "甲", "total": "86.5"},
                           {"bidder": "乙", "total": "90"}], our_bidder="甲")
    assert r["分项差距"] == [] and r["our_rank"] == 2
    assert r["total_gap_to_top"] == 3.5, "字符串总分要认"
    assert "只能算总分差" in r["note"]


def test_win_loss_review_exposes_missing_opponent_totals(tt):
    r = tt.win_loss_review([{"bidder": "甲", "total": 80, "scores": {"技术": 20}},
                           {"bidder": "乙", "scores": {"技术": 30}}], our_bidder="甲")
    assert r["missing_totals"] == ["乙"]
    assert r["our_rank"] == 1, "乙没有总分时按 0 参与排名，名次会偏乐观"
    assert any("偏乐观" in s for s in r["manual_steps"])


def test_win_loss_review_refuses_to_rank_without_our_total(tt):
    r = tt.win_loss_review([{"bidder": "甲", "scores": {"技术": 20}},
                           {"bidder": "乙", "total": 90}], our_bidder="甲")
    assert r["ok"] is False and r["need"] == ["bids"]
    assert "排不出名次" in r["reason"]
    assert any("别猜名次" in s for s in r["manual_steps"])


# ---------- 材料归集与资格判定 ----------

def test_collect_materials_accepts_checklist_envelope_and_punctuation_string(tt):
    checklist = {"ok": True, "items": [
        {"id": "Q1", "requirement": "近三年财务审计", "evidence_needed": "审计报告"},
        {"id": "Q2", "requirement": "项目经理资质", "evidence_needed": "人员证书"},
    ]}
    r = tt.collect_materials(checklist, available="营业执照、近三年审计报告")
    assert r["ok"] is True and r["total"] == 2
    by_id = {t["id"]: t for t in r["todo"]}
    assert by_id["Q1"]["status"] == "已有", "顿号串要能命中材料，不能按字拆开比"
    assert by_id["Q1"]["owner"] == "财务" and by_id["Q1"]["lead_time"] == "3-5 个工作日"
    assert by_id["Q2"]["status"] == "待办" and by_id["Q2"]["owner"] == "行政/人事"
    assert r["done"] == 1


def test_collect_materials_accepts_plain_string_items(tt):
    r = tt.collect_materials(["需要社保证明", "需要审计报告"], available=[])
    assert r["ok"] is True and r["total"] == 2
    assert all(t["status"] == "待办" for t in r["todo"])


def test_collect_materials_rejects_prose_and_empty(tt):
    bad = tt.collect_materials("把该准备的材料都列一下")
    assert bad["ok"] is False and bad["need"] == ["checklist"]
    empty = tt.collect_materials([])
    assert empty["ok"] is False and "归集不出缺件" in empty["reason"]
    assert any("tender_checklist" in s for s in empty["manual_steps"])


def test_evaluate_qualification_three_states_and_no_backing(tt):
    reqs = [{"requirement": "具备建筑总承包二级"}, {"requirement": "近三年审计报告"},
            {"requirement": "缴纳社保证明"}]
    r = tt.evaluate_qualification({"name": "甲司", "evidence": "已提供审计报告，未提供社保证明"}, reqs)
    status = {x["requirement"]: x["status"] for x in r["results"]}
    assert status["近三年审计报告"] == "符合"
    assert status["缴纳社保证明"] == "不符合"
    assert status["具备建筑总承包二级"] == "材料未体现"
    assert r["qualified"] is False
    assert r["unproven"] and r["not_qualified"] == ["缴纳社保证明"]
    assert "评标委员会" in r["note"] and "不等于不具备" in r["note"]


def test_evaluate_qualification_refuses_empty_requirements(tt):
    """零条款时 all([]) 为真——绝不能因此判"资格合格"。"""
    r = tt.evaluate_qualification({"name": "甲司", "evidence": "材料齐全"}, [])
    assert r["ok"] is False and r["need"] == ["requirements"]
    assert "qualified" not in r
    assert any("不得给" in s or "不得'合格'" in s or "合格" in s for s in r["manual_steps"])


def test_evaluate_qualification_without_evidence_says_so(tt):
    r = tt.evaluate_qualification("甲司", ["需要二级资质"])
    assert r["ok"] is True and r["qualified"] is False
    assert r["results"][0]["status"] == "材料未体现"
    assert any("evidence" in s for s in r["manual_steps"])
