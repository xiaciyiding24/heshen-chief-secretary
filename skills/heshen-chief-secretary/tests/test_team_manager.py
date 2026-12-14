# -*- coding: utf-8 -*-
import json

import pytest

from scripts import store
from scripts.team_manager import TeamManager


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path))
    yield


@pytest.fixture
def tm():
    return TeamManager()


def test_upsert_and_get(tm):
    r = tm.upsert_member("张三", role="经理", department="技术部")
    assert r["ok"] is True
    assert r["action"] == "created"
    r2 = tm.upsert_member("张三", role="高级经理", department="技术部")
    assert r2["action"] == "updated"
    g = tm.get_member("张三")
    assert g["member"]["role"] == "高级经理"


def test_get_member_ambiguous(tm):
    tm.upsert_member("张三", department="技术部")
    tm.upsert_member("张三", department="市场部")
    g = tm.get_member("张三")
    assert g["ambiguous"] is True
    assert len(g["candidates"]) == 2


def test_org_tree_and_cycle(tm):
    tm.upsert_member("老板", manager=None)
    tm.upsert_member("张三", manager="老板")
    tm.upsert_member("李四", manager="张三")
    t = tm.org_tree()
    assert t["ok"] is True
    assert not t["has_cycle"]
    tm.upsert_member("老板", manager="李四")
    t2 = tm.org_tree()
    assert t2["has_cycle"] is True


def test_workload_analysis(tm):
    tm.upsert_member("张三", department="技术部")
    tm.upsert_member("李四", department="技术部")
    for i in range(5):
        tm.log_workload("张三", "任务%d" % i, hours=10, complexity=3, status="done")
    tm.log_workload("李四", "任务X", hours=2, complexity=1, status="done")
    r = tm.workload_analysis()
    assert r["ok"] is True
    assert r["members"][0]["name"] == "张三"
    assert r["members"][0]["level"] in ("超载", "偏高")
    assert "李四" in r["idle"] or r["members"][1]["level"] == "偏轻"
    assert r["rebalance_suggestions"]


def test_performance_cycle_and_rate(tm):
    c = tm.performance_cycle("Q3考核", "2026Q3", criteria=["业绩", "协作"], weights={"业绩": 2, "协作": 1})
    cid = c["cycle_id"]
    r = tm.rate_member(cid, "张三", scores={"业绩": 90, "协作": 80})
    assert r["final"] == pytest.approx((90 * 2 + 80) / 3, 0.01)
    r2 = tm.rate_member(cid, "李四", scores={"业绩": 85})
    assert r2["missing"] == ["协作"]
    assert r2["final"] == 85.0


def test_assessment_report(tm):
    c = tm.performance_cycle("Q3", "2026Q3", criteria=["业绩"], weights={"业绩": 1})
    cid = c["cycle_id"]
    tm.rate_member(cid, "优秀", scores={"业绩": 95})
    tm.rate_member(cid, "待改进", scores={"业绩": 55})
    r = tm.assessment_report(cid)
    assert r["ok"] is True
    assert r["distribution"]["优"] == 1
    assert r["distribution"]["待改进"] == 1
    assert "优秀" in r["promotion_candidates"]
    assert "待改进" in r["pip_candidates"]
    assert len(r["draft_talk_points"]) == 2


def test_generate_jd_removes_discriminatory(tm):
    r = tm.new_requisition("工程师", "技术部", must_have=["本科以上", "35岁以下", "男性优先", "3年经验"])
    jd = tm.generate_jd(r["requisition_id"])
    assert jd["ok"] is True
    assert "35岁" not in jd["jd"]
    assert "男性" not in jd["jd"]
    assert "3年经验" in jd["jd"]
    assert jd["removed_discriminatory"]


def test_screen_resumes_not_shown(tm):
    r = tm.new_requisition("工程师", "技术部", must_have=["本科以上", "3年经验"])
    cands = [{"name": "A", "evidence": "本科以上，5年经验"}, {"name": "B", "evidence": ""}]
    s = tm.screen_resumes(cands, r["requisition_id"])
    assert s["results"][0]["candidate"] == "A"
    b = next(x for x in s["results"] if x["candidate"] == "B")
    assert all(ch["status"] == "未体现" for ch in b["checks"])
    assert b["qualified"] is False


def test_one_on_one_pending(tm):
    tm.one_on_one("张三", topics=["成长"], agreements=[{"text": "下周提交方案", "done": False}, "已办事项"])
    p = tm.pending_followups("张三")
    assert p["count"] >= 1
    assert any("方案" in f["agreement"] for f in p["followups"])


def test_interaction_and_relationship_map(tm):
    tm.record_interaction("upward", "王总", topic="预算")
    tm.record_interaction("peer", "财务部", topic="报销")
    tm.record_interaction("downward", "张三", topic="任务")
    log = tm.communication_log(direction="upward")
    assert log["count"] == 1
    rm = tm.relationship_map()
    assert rm["ok"] is True
    assert len(rm["stakeholders"]) == 3


def test_escalation_draft(tm):
    d = tm.escalation_draft("财务部", "报销延迟", "请于周五前反馈")
    assert d["ok"] is True
    assert "此致" in d["draft"]
    assert "珅" not in d["draft"]


def test_headcount_plan(tm, monkeypatch):
    monkeypatch.setenv("HESHEN_SALARY_COST", "20000")
    tm.upsert_member("张三", department="技术部", status="active")
    tm.upsert_member("李四", department="技术部", status="active")
    r = tm.headcount_plan(department="技术部")
    assert r["current_headcount"] == 2
    assert r["monthly_cost_estimate"] == 40000


def test_team_health(tm):
    tm.upsert_member("张三", department="技术部")
    tm.log_workload("张三", "重活", hours=80, complexity=5)
    tm.record_interaction("peer", "财务部", sentiment="negative")
    h = tm.team_health(department="技术部")
    assert h["ok"] is True
    assert h["note"]


def test_json_serializable(tm):
    tm.upsert_member("张三", department="技术部")
    tm.log_workload("张三", "任务", hours=5)
    for r in (tm.list_members(), tm.org_tree(), tm.workload_analysis(), tm.team_health()):
        json.dumps(r, ensure_ascii=False)


# ---------- 简历初筛：三态判定必须站得住 ----------

def test_match_requirement_three_states():
    """没写 ≠ 不行；写了但没拿到 ≠ 行。误杀和误放都会直接影响用人决定。"""
    from scripts.team_manager import match_requirement

    assert match_requirement("本科及以上", "本科，5年大客户经验")[0] == "符合"
    assert match_requirement("本科及以上", "无本科学历")[0] == "不符合"
    assert match_requirement("本科及以上", "普通话标准")[0] == "未体现"
    # "本科在读" 出现了关键词但学位还没拿到，不能算符合
    ok, basis = match_requirement("本科及以上", "本科在读")
    assert ok == "未体现"
    assert "在读" in basis


def test_match_requirement_year_threshold_outranks_keyword():
    from scripts.team_manager import match_requirement

    # 年限门槛不达标时，即使关键词命中也不能判符合
    st, basis = match_requirement("3年客户经验", "1年客户经验")
    assert st == "不符合"
    assert "3年" in basis and "1 年" in basis
    assert match_requirement("3年客户经验", "5年大客户经验")[0] == "符合"
    # 中英混排的空格不该让 "CPA 证书" 匹配不上
    assert match_requirement("持有CPA证书", "持有 CPA 证书")[0] == "符合"
    assert match_requirement("持有CPA证书", "暂无 CPA 证书")[0] == "不符合"


def test_screen_resumes_uses_normalized_keywords(tm):
    r = tm.new_requisition("客户经理", "销售部", must_have=["本科及以上", "3年客户经验"])
    s = tm.screen_resumes([{"name": "王五", "evidence": "本科，5年大客户经验"}],
                          r["requisition_id"])
    w = s["results"][0]
    assert w["score"] == 2, w["checks"]
    assert w["qualified"] is True
    assert all(ch.get("basis") for ch in w["checks"]), "判符合要给依据，不然复核无从查起"


def test_screen_resumes_excludes_discriminatory_requirement(tm):
    r = tm.new_requisition("客户经理", "销售部", must_have=["本科及以上", "限男性"])
    s = tm.screen_resumes([{"name": "赵六", "evidence": "本科"}], r["requisition_id"])
    assert s["excluded_requirements"] == ["限男性"]
    assert all(ch["requirement"] != "限男性" for ch in s["results"][0]["checks"]), \
        "受保护特征不能参与打分"
    assert any("限男性" in step for step in s["manual_steps"])


def test_screen_resumes_without_must_have_says_so(tm):
    r = tm.new_requisition("客户经理", "销售部")
    s = tm.screen_resumes([{"name": "赵六", "evidence": "本科"}], r["requisition_id"])
    assert s["results"][0]["qualified"] is False
    assert any("must_have" in step for step in s.get("manual_steps", []))


def test_screen_resumes_rejects_string_candidates(tm):
    r = tm.new_requisition("客户经理", "销售部", must_have=["本科"])
    s = tm.screen_resumes(["张三", "李四"], r["requisition_id"])
    assert s["ok"] is False
    assert "candidates" in s["need"]


def test_screen_resumes_unknown_requisition(tm):
    s = tm.screen_resumes([{"name": "张三"}], "req-not-exist")
    assert s["ok"] is False
    assert any("team_new_requisition" in step for step in s["manual_steps"])


# ---------- 需求单 ----------

def test_new_requisition_requires_title_and_department(tm):
    assert tm.new_requisition("", "销售部")["ok"] is False
    assert tm.new_requisition("工程师", "")["ok"] is False


def test_new_requisition_normalizes_lists_and_headcount(tm):
    r = tm.new_requisition("工程师", "技术部", headcount="3",
                           must_have="本科、3年经验；男性优先")
    assert r["ok"] is True
    req = r["requisition"]
    assert req["headcount"] == 3
    assert req["must_have"] == ["本科", "3年经验", "男性优先"], "逗号顿号分号都得切开"
    assert r["discriminatory_risk"] == ["男性优先"]
    assert req["status"] == "open"


def test_new_requisition_rejects_bad_headcount(tm):
    r = tm.new_requisition("工程师", "技术部", headcount="好几个")
    assert r["ok"] is False
    assert "headcount" in r["reason"]


# ---------- 考核：分制不能写死百分制 ----------

def test_assessment_report_infers_five_point_scale(tm):
    c = tm.performance_cycle("Q3", "2026Q3", criteria=["业绩"], weights={"业绩": 1})
    tm.rate_member(c["cycle_id"], "张三", scores={"业绩": 4.5})
    tm.rate_member(c["cycle_id"], "李四", scores={"业绩": 2.0})
    r = tm.assessment_report(c["cycle_id"])
    assert r["score_scale"] == 5.0
    assert r["ranking"][0]["score_100"] == 90.0
    assert r["ranking"][1]["score_100"] == 40.0
    # 1-5 分制按百分档硬卡会把全员划进待改进，这里必须按分制折算
    assert r["distribution"]["优"] == 1
    assert "5 分制" in r["note"]
    json.dumps(r, ensure_ascii=False)


def test_assessment_report_hundred_point_scale_unchanged(tm):
    c = tm.performance_cycle("Q3", "2026Q3", criteria=["业绩"])
    tm.rate_member(c["cycle_id"], "张三", scores={"业绩": 95})
    r = tm.assessment_report(c["cycle_id"])
    assert r["score_scale"] == 100.0
    assert r["ranking"][0]["score_100"] == 95.0


def test_performance_cycle_validates_weights(tm):
    r = tm.performance_cycle("Q3", "2026Q3", criteria=["业绩"], weights="业绩=1")
    assert r["ok"] is False
    assert "weights" in r["reason"]
    r2 = tm.performance_cycle("Q3", "2026Q3", criteria=["业绩"], weights={"业绩": "很高"})
    assert r2["ok"] is False
    r3 = tm.performance_cycle("Q3", "2026Q3", criteria=[])
    assert r3["ok"] is False


def test_rate_member_accepts_cycle_name_and_flags_unparsed(tm):
    c = tm.performance_cycle("Q3考核", "2026Q3", criteria=["业绩", "协作"])
    r = tm.rate_member("Q3考核", "张三", scores={"业绩": 80, "协作": "还行"})
    assert r["ok"] is True
    assert r["unparsed_scores"] == ["协作"], "非数字项要点名，但不能抛异常"
    assert "协作" in r["note"]
    assert r["final"] == 80.0
    bad = tm.rate_member("Q3考核", "张三", scores="很高")
    assert bad["ok"] is False
    assert "scores" in bad["need"]


def test_assessment_report_unknown_cycle(tm):
    r = tm.assessment_report("没这个周期")
    assert r["ok"] is False
    assert any("team_performance_cycle" in step for step in r["manual_steps"])


# ---------- 沟通台账时间窗 communication_log ----------

def _seed_interaction(counterpart, ts, direction="upward", topic="汇报"):
    store.append_jsonl("interactions.jsonl", {
        "direction": direction, "counterpart": counterpart, "channel": "email",
        "topic": topic, "summary": None, "outcome": None, "follow_up": None,
        "sentiment": None, "ts": ts})


def test_communication_log_filters_by_date_window(tm):
    _seed_interaction("王总", "2026-09-15T09:00:00+08:00")
    _seed_interaction("王总", "2026-10-02T09:00:00+08:00")
    _seed_interaction("李总", "2026-10-05T09:00:00+08:00")
    r = tm.communication_log(since="2026-10-01")
    assert r["ok"] is True and r["count"] == 2
    assert {i["counterpart"] for i in r["interactions"]} == {"王总", "李总"}
    assert r["window"]["since"] == "2026-10-01" and r["window"]["until"] == ""
    assert "skipped_undated" not in r
    both = tm.communication_log(since="2026-10-01", until="2026-10-03")
    assert both["count"] == 1 and both["interactions"][0]["counterpart"] == "王总"


def test_communication_log_accepts_chinese_date_and_still_direction_filter(tm):
    _seed_interaction("王总", "2026-09-15T09:00:00+08:00", direction="downward")
    _seed_interaction("王总", "2026-10-02T09:00:00+08:00")
    r = tm.communication_log(direction="upward", since="10月2日")
    assert r["count"] == 1 and r["interactions"][0]["direction"] == "upward"


def test_communication_log_rejects_unparseable_date(tm):
    _seed_interaction("王总", "2026-10-02T09:00:00+08:00")
    r = tm.communication_log(since="下礼拜")
    assert r["ok"] is False and r["need"] == ["since"]
    assert "下礼拜" in r["reason"]
    assert any("宁可留空" in s for s in r["manual_steps"])


def test_communication_log_counts_undated_records_instead_of_dropping_silently(tm):
    _seed_interaction("王总", "2026-10-02T09:00:00+08:00")
    store.append_jsonl("interactions.jsonl", {"direction": "upward", "counterpart": "老记录",
                                              "topic": "历史数据", "ts": ""})
    windowed = tm.communication_log(since="2026-10-01")
    assert windowed["count"] == 1
    assert windowed["skipped_undated"] == 1
    assert any("无法判断是否在窗口内" in s for s in windowed["manual_steps"])
    assert tm.communication_log()["count"] == 2, "不给时间窗时全量可见，不丢数据"


# ---------- 录用建议 make_offer_decision ----------

def test_offer_decision_ranks_and_keeps_compliance_line(tm):
    r = tm.make_offer_decision("REQ-001", [
        {"candidate": "张三", "score": 82, "note": "技术扎实"},
        {"candidate": "李四", "score": 90, "note": "沟通更强"},
    ])
    assert r["ok"] is True
    assert [c["candidate"] for c in r["ranking"]] == ["李四", "张三"]
    assert r["recommendation"] == "李四"
    assert "婚育" in r["compliance"] and "签字权" in r["decision_note"]
    assert "manual_steps" not in r


def test_offer_decision_accepts_text_scores_from_spreadsheet(tm):
    r = tm.make_offer_decision("REQ-001", [
        {"candidate": "张三", "score": "86.5"},
        {"candidate": "李四", "score": "90"},
    ])
    assert r["unscored"] == [], "表格粘贴的字符串分数不该被判成没打分"
    assert r["ranking"][0]["score"] == 90.0
    assert r["ranking"][0]["score_from_text"] == "90"
    assert "manual_steps" not in r


def test_offer_decision_does_not_rank_unscored_candidates(tm):
    r = tm.make_offer_decision("REQ-001", [
        {"candidate": "张三", "score": 70},
        {"candidate": "王五", "note": "二面还没安排"},
    ])
    assert r["unscored"] == ["王五"]
    assert r["recommendation"] == "张三"
    assert "王五" in r["manual_steps"][0] and "淘汰理由" in r["manual_steps"][0]
    assert all(c["candidate"] != "王五" for c in r["ranking"])


def test_offer_decision_flags_tie_instead_of_picking_arbitrarily(tm):
    r = tm.make_offer_decision("REQ-001", [
        {"candidate": "张三", "score": 88},
        {"candidate": "李四", "score": "88"},
    ])
    assert "recommendation" not in r, "同分时不硬给建议人选"
    assert sorted(r["tie"]) == ["张三", "李四"]
    assert any("同分" in s for s in r["manual_steps"])


def test_offer_decision_validates_input(tm):
    empty = tm.make_offer_decision("REQ-001", [])
    assert empty["ok"] is False and empty["need"] == ["evaluations"]
    assert any("不凭印象排序" in s for s in empty["manual_steps"])
    bad = tm.make_offer_decision("REQ-001", "张三很优秀")
    assert bad["ok"] is False and "evaluations" in bad["reason"]


# ---------- 面试安排与入职清单 ----------

def test_schedule_interview_persists_as_pending_and_does_not_book(tm):
    r = tm.schedule_interview("张三", "REQ-001", when="2026-10-08 14:00",
                              interviewers=["李经理", "王工"])
    assert r["ok"] is True and r["recorded"] is True
    assert r["record"]["status"] == "待确认"
    assert r["record"]["interviewers"] == ["李经理", "王工"]
    assert r["record"]["id"].startswith("itv")
    assert any("meeting_room_book" in s or "schedule_add" in s for s in r["manual_steps"])
    rows = store.read_jsonl("interviews.jsonl")
    assert len(rows) == 1 and rows[0]["candidate"] == "张三"


def test_schedule_interview_asks_for_missing_pieces(tm):
    r = tm.schedule_interview("张三", "REQ-001")
    assert "补 when" in r["manual_steps"][0]
    assert any("至少两人" in s for s in r["manual_steps"])
    assert r["record"]["when"] == "" and r["record"]["interviewers"] == []


def test_onboarding_checklist_links_to_member_file(tm):
    tm.upsert_member("张三", role="工程师", department="技术部")
    r = tm.onboarding_checklist("张三")
    assert r["ok"] is True and r["member"] == "张三"
    assert r["total"] == len(r["items"]) == 8
    assert any("廉洁" in i["item"] for i in r["items"])
    assert all(i.get("owner") and i.get("by") for i in r["items"])
    assert "manual_steps" not in r
    assert "人工登记" in r["note"]


def test_onboarding_checklist_flags_unregistered_and_ambiguous_members(tm):
    missing = tm.onboarding_checklist("临时工")
    assert any("team_upsert_member" in s for s in missing["manual_steps"])
    tm.upsert_member("张三", role="工程师")
    tm.upsert_member("张三丰", role="工程师")
    amb = tm.onboarding_checklist("张三")
    assert amb["ok"] is True and any("全名" in s for s in amb["manual_steps"])

