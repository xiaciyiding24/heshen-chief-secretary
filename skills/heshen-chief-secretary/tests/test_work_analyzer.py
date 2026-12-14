# -*- coding: utf-8 -*-
import datetime as dt

import pytest

from scripts import store
from scripts.team_manager import TeamManager
from scripts.work_analyzer import WorkAnalyzer


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path))
    yield


@pytest.fixture
def wa():
    return WorkAnalyzer()


@pytest.fixture
def wa_team():
    return WorkAnalyzer(team=TeamManager())


# ---------- 分类 ----------
def test_classify_recognises_types(wa):
    r = wa.classify("明天要交一份上半年经营分析报告")
    assert r["ok"] is True
    assert r["task_type"] in ("数据分析", "公文撰写")
    assert r["urgent"] is True
    assert r["quadrant"].startswith("Q1")
    assert r["confidence"] == "indicative"


def test_classify_empty(wa):
    assert wa.classify("")["ok"] is False


def test_classify_quadrant_matrix(wa):
    r = wa.classify("写年度战略规划，不急但很重要")
    assert r["important"] is True and r["urgent"] is False
    assert r["quadrant"].startswith("Q2")
    assert "整块时间" in r["advice"]


# ---------- 拆解 ----------
def test_decompose_returns_full_package(wa):
    r = wa.decompose("筹备三季度班子会并形成会议纪要", deadline="2026-12-20",
                     stakeholders=["办公室", "各分管"], objectives=["形成决议"])
    assert r["ok"] is True
    for k in ("steps", "deliverables", "dependencies", "risks", "acceptance_criteria",
              "milestones", "estimated_hours", "questions_to_ask"):
        assert k in r
    assert all("estimated_hours" in s and "seq" in s for s in r["steps"])
    assert all("mitigation" in x for x in r["risks"])
    assert r["milestones"] and r["milestones"][-1]["milestone"] == "交付截止"
    assert r["confidence"] == "indicative"


def test_decompose_granularity(wa):
    a = wa.decompose("写一份通知", granularity="精简")
    b = wa.decompose("写一份通知", granularity="详细")
    assert len(a["steps"]) < len(b["steps"])


def test_decompose_requires_task(wa):
    assert wa.decompose("")["ok"] is False


# ---------- 排序 ----------
def test_prioritize_ranks_overdue_first(wa):
    r = wa.prioritize([{"task": "整理票据归档"},
                       {"task": "今天必须报送上级检查数据", "due": (store.now().date()
                                                                   - dt.timedelta(days=2)).isoformat()},
                       {"task": "写年度规划", "importance": 9}])
    assert r["ok"] is True
    assert r["ranked"][0]["task"].startswith("今天必须报送")
    assert r["ranked"][0]["rank"] == 1
    assert "已逾期" in (r["ranked"][0]["warning"] or "")


def test_prioritize_capacity_plan(wa):
    r = wa.prioritize([{"task": "写报告", "hours": 6}, {"task": "开会", "hours": 2}],
                      capacity_hours=8)
    assert r["capacity_plan"] and len(r["capacity_plan"]) == 2


def test_prioritize_empty(wa):
    assert wa.prioritize([])["ok"] is False


TWO_TASKS = [{"task": "啃年度规划", "hours": 8, "importance": 9, "urgency": 5},
             {"task": "回一封例行邮件", "hours": 1, "importance": 3, "urgency": 5}]


def test_prioritize_rejects_unknown_mode(wa):
    """口径会决定今天先干哪件，猜不得：认不出就报错并列出可用值。"""
    r = wa.prioritize(TWO_TASKS, mode="随便排")
    assert r["ok"] is False
    assert "随便排" in r["reason"]
    assert r["need"] == ["mode"]
    assert r["valid_modes"] == ["weighted", "eat_the_frog", "cost_first"]


def test_prioritize_mode_changes_the_order(wa):
    """两种口径必须真的换序，否则参数只是装饰。"""
    frog = wa.prioritize(TWO_TASKS, mode="eat_the_frog")
    cheap = wa.prioritize(TWO_TASKS, mode="cost_first")
    assert frog["ok"] is True and cheap["ok"] is True
    assert frog["ranked"][0]["task"] == "啃年度规划"
    assert cheap["ranked"][0]["task"] == "回一封例行邮件"
    assert frog["mode"] == "eat_the_frog" and cheap["mode"] == "cost_first"


def test_prioritize_accepts_chinese_alias_and_case(wa):
    """中文写法和大小写是同一口径，回显要用规范名。"""
    assert wa.prioritize(TWO_TASKS, mode="先啃硬骨头")["mode"] == "eat_the_frog"
    assert wa.prioritize(TWO_TASKS, mode="性价比")["mode"] == "cost_first"
    assert wa.prioritize(TWO_TASKS, mode="WEIGHTED")["mode"] == "weighted"
    assert wa.prioritize(TWO_TASKS)["mode"] == "weighted"


# ---------- 授权判断 ----------
def test_delegation_advice_never_delegates_decisions(wa):
    assert wa.delegation_advice("审批这笔付款并签发文件")["verdict"] == "自办"
    assert wa.delegation_advice("决定考核结果")["verdict"] == "自办"


def test_delegation_advice_routine(wa):
    r = wa.delegation_advice("收集各部门上月数据")
    assert r["verdict"] == "授权" and r["suggested_level"] == 1
    assert r["control_points"]


def test_delegation_advice_capacity_gap(wa):
    r = wa.delegation_advice("写一份年度总结报告", my_hours_left=1)
    assert r.get("capacity_gap") is True


# ---------- 布置工作 ----------
def test_assign_requires_assignee(wa):
    r = wa.assign(task="整理台账", due="2026-11-01")
    assert r["ok"] is False and r["need"] == ["assignee"]
    assert "work_select_assignee" in r["questions_to_ask"][0] or "manual_steps" in r


def test_assign_bad_due(wa):
    r = wa.assign(task="写方案", assignee="张三", due="不知道什么时候")
    assert r["ok"] is False and r["reason"].startswith("交付时限")


def test_assign_records_and_writes_ticket(wa):
    r = wa.assign(task="起草安全生产整改通知", assignee="张三", due="2026-10-20",
                  owner="李主任", acceptance=["要素完整", "经领导签发"])
    assert r["ok"] is True and r["recorded"] is True
    assert r["needs_confirmation"] is False
    ticket = r["assignment_ticket"]
    body = ticket["body"]
    for token in ("工作交办单", "交办人：李主任", "承办人：张三", "任务名称", "完成时限", "验收标准"):
        assert token in body
    assert "珅" not in body
    assert r["reminder_suggestion"]
    assert r["followup_advice"]["advice"]


def test_assign_uses_template_acceptance_flag(wa):
    r = wa.assign(task="整理会议室设备台账", assignee="张三", due="2026-10-20")
    assert r["needs_confirmation"] is True
    assert "模板" in r["note"]


def test_select_assignee_no_discriminatory_basis(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", role="数据分析", skills={"数据分析"})
    tm.upsert_member("李四", role="行政", skills={"公文撰写"})
    r = wa_team.select_assignee("写一份数据分析报告", candidates=["张三", "李四"])
    assert r["ok"] is True
    assert r["recommended"]["basis"] == ["事项类型匹配", "在办负荷", "既往完成质量"]
    assert "性别" not in str(r["ranking"])
    assert r["decision"].startswith("人选由用户确定")
    assert "protected_factors" in r


def test_select_assignee_avoids_overloaded(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", role="综合", skills={"公文撰写"})
    tm.upsert_member("李四", role="综合", skills={"公文撰写"})
    for _ in range(6):
        wa_team.assign(task="堆量的活", assignee="张三", due="2026-10-30", estimated_hours=10)
    r = wa_team.select_assignee("写一份总结", candidates=["张三", "李四"])
    assert r["recommended"]["name"] == "李四"


def test_select_assignee_without_candidates(wa):
    r = wa.select_assignee("写总结", candidates=[])
    assert r["ok"] is False and r["manual_steps"]


# ---------- 跟踪闭环 ----------
def test_track_and_group(wa):
    a = wa.assign(task="写通知", assignee="张三", due="2020-01-01")["task_record"]["id"]
    b = wa.assign("改制度", assignee="李四", due="2030-01-01")["task_record"]["id"]
    t = wa.track(status="open")
    assert t["count"] == 2 and t["overdue"] == 1
    assert t["by_assignee"][0]["assignee"] == "张三"
    assert wa.track(keyword="制度")["count"] == 1


def test_update_and_status_guard(wa):
    tid = wa.assign(task="写方案", assignee="张三", due="2026-10-20")["task_record"]["id"]
    r = wa.update(tid, status="in_progress", progress=45, note="初稿完成")
    assert r["ok"] is True and r["task"]["progress"] == 45 and len(r["task"]["log"]) == 1
    assert wa.update(tid, status="done")["ok"] is True
    assert wa.update(tid, progress=999)["task"]["progress"] == 100
    assert wa.update(tid, progress="abc")["ok"] is False
    assert wa.update(tid, status="非法")["ok"] is False
    assert wa.update("w-none")["ok"] is False


def test_review_verdicts(wa):
    tid = wa.assign(task="写报告", assignee="张三", due="2026-10-20",
                    acceptance=["数据可追溯", "口径一致"])["task_record"]["id"]
    r0 = wa.review(tid)
    assert r0["verdict"] == "待补充证据"
    r1 = wa.review(tid, criteria_results={"数据可追溯": "通过", "口径一致": "不通过"})
    assert r1["verdict"] == "未通过" and r1["next_actions"][0].startswith("退回")
    r2 = wa.review(tid, criteria_results={"数据可追溯": "通过", "口径一致": "通过"})
    assert r2["verdict"] == "通过"
    assert wa._get(tid)["status"] == "done"


def test_review_without_criteria(wa):
    tid = wa.assign(task="写报告", assignee="张三")["task_record"]["id"]
    wa.update(tid, acceptance=[])
    r = wa.review(tid)
    assert r["verdict"] == "无法判定"


def test_chase_text_tones(wa):
    tid = wa.assign("催办事项", assignee="张三",
                    due=(store.now().date() - dt.timedelta(days=3)).isoformat())["task_record"]["id"]
    soft = wa.chase_text(tid, tone="提醒")
    hard = wa.chase_text(tid, tone="严肃")
    assert "困难" in soft["body"] and soft["requires_human_review"] is False
    assert "逾期 3 天" in hard["body"] and hard["requires_human_review"] is True


def test_chase_missing_task(wa):
    assert wa.chase_text("w-none")["ok"] is False


def test_load_board_suggestions(wa_team):
    wa_team._team.upsert_member("王五", role="综合")
    for _ in range(5):
        wa_team.assign(task="压担子", assignee="王五", due="2020-01-01", estimated_hours=10)
    r = wa_team.load_board()
    assert r["ok"] is True
    row = r["board"][0]
    assert row["overdue"] >= 2 or row["hours"] >= 32
    assert row["suggestion"]
    assert "王五" not in (r["unassigned_members"] or [])


def test_retrospective(wa):
    tid = wa.assign(task="写制度", assignee="张三", due="2026-10-20")["task_record"]["id"]
    wa.update(tid, status="blocked", note="等部门配合")
    r = wa.retrospective(period_days=30)
    assert r["ok"] is True and r["count"] == 1 and r["blocked"] == 1
    assert "工作复盘" in r["body"]
    assert r["improvements"] and r["confidence"] == "indicative"
    assert "caveat" in r


def test_retrospective_empty(wa):
    assert wa.retrospective(period_days=7)["count"] == 0


def test_daily_plan(wa):
    from scripts import meeting_manager as mmmod
    m = mmmod.MeetingManager()
    day = (store.now() + dt.timedelta(days=1)).strftime("%Y-%m-%d")
    m.plan_meeting(topic="当日调度会", start=day + " 09:00", attendees=["张三"], organizer="李四",
                   confirm=True)
    wa.assign(task="写周报", assignee="张三", due=day, estimated_hours=3)
    r = wa.daily_plan(date=day, capacity_hours=6)
    assert r["ok"] is True
    assert len(r["planned"]) >= 1
    assert r["meetings"] and r["meetings"][0]["topic"] == "当日调度会"
    assert "当日调度会" in r["body"] or "写周报" in r["body"]


# ---------- select_assignee 的判定时钟 now ----------
def _pick(r, name):
    return next(x for x in r["ranking"] if x["name"] == name)


def test_select_assignee_overdue_load_depends_on_clock(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", role="综合", skills={"公文撰写"})
    tm.upsert_member("李四", role="综合", skills={"公文撰写"})
    wa_team.assign(task="去年遗留的整改", assignee="李四", due="2026-09-01", estimated_hours=2)
    before = _pick(wa_team.select_assignee("写总结", candidates=["张三", "李四"],
                                           now="2026-08-01"), "李四")
    after = _pick(wa_team.select_assignee("写总结", candidates=["张三", "李四"],
                                          now="2026-10-01"), "李四")
    assert before["overdue_load_hours"] == 0
    assert after["overdue_load_hours"] == 2.0
    assert after["current_load_hours"] == 2.0
    assert after["capacity_score"] < before["capacity_score"]
    assert any("逾期未办结工时加倍" in b and "2026-10-01" in b for b in after["basis"])
    assert not any("逾期" in b for b in before["basis"])


def test_select_assignee_warns_when_overloaded_pick_has_old_debt(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", role="综合", skills={"公文撰写"})
    tm.upsert_member("李四", role="综合", skills={"数据分析"})
    wa_team.assign(task="旧件", assignee="张三", due="2026-01-01", estimated_hours=1)
    r = wa_team.select_assignee("写一份总结", candidates=["张三", "李四"], now="2026-06-01")
    assert r["recommended"]["name"] == "张三"
    assert any("先清旧账" in c for c in r["caveats"])


def test_select_assignee_rejects_unparseable_clock(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", role="综合", skills={"公文撰写"})
    r = wa_team.select_assignee("写总结", candidates=["张三"], now="下礼拜")
    assert r["ok"] is False and r["need"] == ["now"]
    assert "下礼拜" in r["reason"]
    assert any("2026-10-05" in s for s in r["manual_steps"])


def test_select_assignee_default_clock_is_today(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", role="综合", skills={"公文撰写"})
    wa_team.assign(task="昨天就该交的", assignee="张三",
                   due=(store.now().date() - dt.timedelta(days=1)).isoformat(),
                   estimated_hours=4)
    r = _pick(wa_team.select_assignee("写总结", candidates=["张三"]), "张三")
    assert r["overdue_load_hours"] == 4.0


# ---------- load_board 的部门口径 ----------
def _seed_two_departments(wa_team):
    tm = wa_team._team
    tm.upsert_member("张三", department="办公室", role="综合", skills={"公文撰写"})
    tm.upsert_member("李四", department="财务部", role="综合", skills={"公文撰写"})
    wa_team.assign(task="发通知", assignee="张三", due="2020-01-01", estimated_hours=4)
    wa_team.assign(task="出月报", assignee="李四", due="2030-01-01", estimated_hours=6)


def test_load_board_department_filter_recomputes_totals(wa_team):
    _seed_two_departments(wa_team)
    whole = wa_team.load_board()
    assert whole["total_open"] == 2 and whole["total_overdue"] == 1
    assert "department" not in whole
    office = wa_team.load_board(department="办公室")
    assert [b["assignee"] for b in office["board"]] == ["张三"]
    # 过滤后必须重算：沿用全局数字会让人以为办公室压着两件事
    assert office["total_open"] == 1 and office["total_overdue"] == 1
    assert office["department"] == "办公室"
    assert "已按部门 办公室 过滤" in office["note"]
    assert office["unassigned_members"] == []


def test_load_board_empty_department_slice_does_not_crash(wa_team):
    """部门名对不上时，原来会在未定义变量上炸掉。"""
    _seed_two_departments(wa_team)
    r = wa_team.load_board(department="不存在部")
    assert r["ok"] is True and r["board"] == []
    assert r["total_open"] == 0 and r["total_overdue"] == 0
    assert any("部门名" in s for s in r["manual_steps"])


def test_load_board_lists_members_without_department(wa_team):
    tm = wa_team._team
    tm.upsert_member("王五", role="综合")
    wa_team.assign(task="临时件", assignee="王五", due="2030-01-01", estimated_hours=2)
    r = wa_team.load_board(department="办公室")
    assert "王五" in r["unknown_department"]
    assert r["board"] == []


def test_load_board_without_tasks_is_not_an_error(wa_team):
    r = wa_team.load_board()
    assert r["ok"] is True and r["board"] == [] and r["total_open"] == 0
    assert "考核" in r["note"]


# ---------- 交办单的两种文风 ----------
def _ticket_task(wa):
    return wa.assign(task="汇总上半年经营数据", assignee="张三", due="2026-10-20",
                     brief="供季度经营会使用", acceptance=["口径与财务台账一致"])["task_record"]["id"]


def test_assignment_ticket_formal_and_brief(wa):
    tid = _ticket_task(wa)
    formal = wa.assignment_ticket(task_id=tid, style="正式")
    assert formal["style"] == "正式" and "工作交办单" in formal["body"]
    assert "不得自行变通" in formal["body"] and formal["channel"].startswith("内部 OA")
    brief = wa.assignment_ticket(task_id=tid, style="简洁")
    assert brief["style"] == "简洁"
    assert "工作交办单" not in brief["body"]
    assert len(brief["body"]) < len(formal["body"])
    assert "时限：2026-10-20" in brief["body"]
    assert "验收：口径与财务台账一致" in brief["body"]
    assert "口径有变或超出授权" in brief["body"]
    assert brief["char_count"] == len(brief["body"])


def test_assignment_ticket_unknown_style_falls_back_to_formal(wa):
    tid = wa.assign("写总结", assignee="李四", due="2026-10-30")["task_record"]["id"]
    r = wa.assignment_ticket(task_id=tid, style="文言文")
    assert r["style"] == "正式" and "未识别" in r["note"]
    assert r["valid_styles"] == ["正式", "简洁"]
    assert "工作交办单" in r["body"]


def test_assignment_ticket_missing_task(wa):
    r = wa.assignment_ticket(task_id="nope")
    assert r["ok"] is False and r["reason"]
