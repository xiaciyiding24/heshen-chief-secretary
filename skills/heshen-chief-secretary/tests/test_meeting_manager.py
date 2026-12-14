# -*- coding: utf-8 -*-
import datetime as dt

import pytest

from scripts import store
from scripts.meeting_manager import MeetingManager, _clean_owner, _parse_dt


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path))
    yield


@pytest.fixture
def mm():
    return MeetingManager()


# ---------- 时间解析 ----------
def test_parse_dt_variants():
    assert _parse_dt("2026-10-08 09:30").strftime("%H:%M") == "09:30"
    assert _parse_dt("2026年10月8日 14:00").day == 8
    assert _parse_dt("2026-10-08T09:00").hour == 9
    assert _parse_dt(None) is None
    assert _parse_dt("乱写的时间") is None
    assert _parse_dt("2026-10-08").hour == 9  # 默认时刻
    assert _parse_dt(dt.date(2026, 10, 8)).minute == 0


def test_clean_owner_strips_noise():
    assert _clean_owner("李四负责", ["李四"]) == "李四"
    assert _clean_owner("王五同志", ["王五"]) == "王五"
    assert _clean_owner("张三", []) == "张三"
    assert _clean_owner("", []) is None


# ---------- 预定与冲突 ----------
def test_plan_meeting_requires_elements(mm):
    r = mm.plan_meeting(topic="", start="2026-10-08 09:30", attendees=["张三"], organizer="李四")
    assert r["ok"] is False and r["need"] == ["topic"]
    r2 = mm.plan_meeting(topic="班子会", start="2026-10-08 09:30", attendees=[], organizer="李四")
    assert r2["ok"] is False and "attendees" in r2["need"]
    r3 = mm.plan_meeting(topic="班子会", attendees=["张三"], organizer="李四")
    assert r3["ok"] is False and r3["need"] == ["start"]
    assert r3["suggested_slots"]


def test_plan_meeting_not_saved_without_confirm(mm):
    r = mm.plan_meeting(topic="班子会", start="2026-10-08 09:30", duration_min=90,
                        attendees=["张三", "李四"], organizer="王五", room="第一会议室")
    assert r["ok"] is True and r["confirm_required"] is True
    assert mm.list_meetings("all")["count"] == 0


def test_plan_meeting_confirm_and_conflict(mm):
    a = mm.plan_meeting(topic="班子会", start="2026-10-08 09:30", duration_min=90,
                        attendees=["张三", "李四"], organizer="王五", room="第一会议室",
                        confirm=True)
    assert a["recorded"] is True
    b = mm.plan_meeting(topic="周例会", start="2026-10-08 10:00",
                        attendees=["李四"], organizer="王五", room="第一会议室")
    assert b["has_conflict"] is True
    kinds = {c["type"] for c in b["conflicts"]}
    assert "person" in kinds and "room" in kinds
    assert b["suggested_slots"]


def test_invitation_draft_is_formal(mm):
    r = mm.plan_meeting(topic="安全生产专题会", start="2026-10-08 09:30",
                        attendees=["张三", "李四"], organizer="王五", room="第一会议室",
                        purpose="研究整改", agenda=[{"title": "通报隐患", "owner": "张三"}])
    d = r["invitation_draft"]
    assert d["ok"] is True
    assert "关于召开安全生产专题会的通知" in d["subject"]
    body = d["body"]
    for token in ("会议时间", "会议地点", "主 持 人", "参会人员", "通报隐患"):
        assert token in body
    assert "珅" not in body and "小的" not in body  # 双副笔纪律


def test_reminder_spec_generated(mm):
    r = mm.plan_meeting(topic="班子会", start=(store.now() + dt.timedelta(days=2)).strftime("%Y-%m-%d 09:30"),
                        attendees=["张三"], organizer="李四")
    specs = r["reminder_suggestion"]
    assert specs and all(s["tool"] == "schedule_add_task" for s in specs)


# ---------- 时段建议与会议室 ----------
def test_suggest_slots_avoids_lunch(mm):
    slots = mm.suggest_slots(duration_min=60, days=5, count=6, now="2026-10-08 08:00")
    assert slots
    for s in slots:
        hhmm = s["start_at"].split(" ")[1]
        assert not (hhmm >= "12:00" and hhmm < "13:30")


def test_pick_room_and_book_room(mm):
    r = mm.pick_room(headcount=15)
    assert r["ok"] is True and r["room"] == "第一会议室"
    big = mm.pick_room(headcount=100)
    assert big["ok"] is False and big["candidates"]
    b = mm.book_room(room="报告厅", headcount=80, equipment=["投影", "音响"])
    assert b["ok"] is True and b["action"] == "created"
    dup = mm.book_room(room="报告厅")
    assert dup["ok"] is False
    upd = mm.book_room(room="报告厅", headcount=120, update=True)
    assert upd["ok"] is True and upd["room"]["capacity"] == 120


# ---------- 议程 ----------
def test_generate_agenda_items_shape(mm):
    r = mm.generate_agenda("经营分析会", 90, items=["上半年经营", "下半年预算"], attendees=["张三"])
    titles = [a["title"] for a in r["agenda"]]
    assert titles[0].startswith("开场")
    assert "上半年经营" in titles and "下半年预算" in titles
    assert any("决议与分工确认" in t for t in titles)
    assert r["agenda_total_min"] > 0
    for a in r["agenda"]:
        assert a["minutes"] >= 2 and "seq" in a


def test_generate_agenda_default_shape(mm):
    r = mm.generate_agenda("例会", 60)
    assert r["ok"] is True and len(r["agenda"]) == 5
    assert sum(a["minutes"] for a in r["agenda"]) == 60


def test_host_script_has_no_persona(mm):
    r = mm.host_script(topic="班子会", agenda=[{"title": "议题一", "owner": "张三"}], organizer="李四")
    assert r["ok"] is True and "现在开始开会" in r["script"]
    assert "珅" not in r["script"]


# ---------- 转写抽取 ----------
TRANSCRIPT = """张三：上半年营收增长8%，但成本上升较快。
李四：安全生产投入不足，有两个隐患点没有闭环。
会议决定追加安全预算200万元，专款专用。
由李四负责在10月15日前完成招标采购。
请王五同志月底前提交整改方案。
这部分争议较大，另行研究。
"""


def test_extract_from_transcript(mm):
    # 基准日固定为会议当天：用 now() 会在 10 月 15 日之后把“10月15日”滚到下一年
    e = mm.extract_from_transcript(TRANSCRIPT, attendees=["张三", "李四", "王五"],
                                   base_date="2026-10-01")
    assert e["ok"] is True
    assert e["decisions"] and "200万" in e["decisions"][0]["text"]
    owners = [a["owner"] for a in e["action_items"]]
    assert "李四" in owners and "王五" in owners
    du = {a["owner"]: a["due"] for a in e["action_items"]}
    assert du["李四"] == dt.date(2026, 10, 15).isoformat()
    assert du["王五"].endswith("-10-31") or du["王五"].endswith("-10-30") or "-10-" in du["王五"]
    assert e["unresolved_points"]
    assert "不得直接作为正式纪要发出" in e["warning"]


def test_extract_requires_length(mm):
    assert mm.extract_from_transcript("太短")["ok"] is False


def test_extract_needs_confirmation_lists_gaps(mm):
    e = mm.extract_from_transcript("张三：这个项目要尽快推进，需要各部门配合落实一下具体工作安排。",
                                   attendees=["张三"])
    assert e["needs_confirmation"] or e["decisions"] == []


# ---------- 纪要 ----------
def test_draft_minutes_structure_and_save(mm):
    a = mm.plan_meeting(topic="班子会", start="2026-10-08 09:30", attendees=["张三"], organizer="李四",
                        agenda=[{"title": "议题一", "minutes": 30}], confirm=True)
    r = mm.draft_minutes(meeting_id=a["meeting"]["id"],
                         decisions=[{"text": "追加预算200万元"}],
                         action_items=[{"text": "完成招标", "owner": "张三", "due": "2026-10-15"}],
                         save=True)
    assert r["ok"] is True and r["saved"] is True
    body = r["body"]
    for token in ("会议纪要", "时间：", "主持人：", "决定事项", "任务分工与时限", "追加预算200万元"):
        assert token in body
    assert "珅" not in body and "爷" not in body
    m = mm.get_meeting(a["meeting"]["id"])["meeting"]
    assert m["status"] == "done" and m["minutes"]["body"]
    assert r["review_checklist"]


def test_draft_minutes_without_id_not_saved(mm):
    r = mm.draft_minutes(topic="专题会", decisions=["同意方案"], save=True)
    assert r["ok"] is True and r["saved"] is False and r["save_warning"]


def test_minutes_template(mm):
    r = mm.minutes_template(topic="安全会")
    assert "任务分工与时限" in r["template"]


# ---------- 行动项闭环 ----------
def test_attach_and_track_actions(mm):
    a = mm.plan_meeting(topic="督办会", start="2026-10-08 09:30", attendees=["张三"], organizer="李四",
                        confirm=True)
    mid = a["meeting"]["id"]
    r = mm.attach_actions(mid, actions=[{"text": "完成整改", "owner": "张三", "due": "2020-01-01"},
                                        {"text": "补齐台账"}, {"text": ""}],
                         decisions=["同意"])
    assert r["ok"] is True and r["added"] == 2
    assert r["incomplete"]
    items = mm.action_items(status="open")
    assert items["count"] == 2 and items["overdue_count"] == 1
    assert items["no_owner_count"] == 1
    upd = mm.update_action(mid, r["added"] and items["items"][0]["action_id"], status="done",
                           note="已验收")
    assert upd["ok"] is True
    assert mm.update_action(mid, "act-nope", status="done")["ok"] is False


def test_followup_report(mm):
    a = mm.plan_meeting(topic="督办会", start="2026-10-08 09:30", attendees=["张三"], organizer="李四",
                        confirm=True)
    mid = a["meeting"]["id"]
    assert mm.followup_report(meeting_id=mid)["count"] == 0
    mm.attach_actions(mid, actions=[{"text": "整改", "owner": "张三", "due": "2020-01-01"}])
    rep = mm.followup_report(meeting_id=mid)
    assert rep["ok"] is True and rep["total"] == 1 and rep["overdue"] == 1
    assert "逾期" in rep["body"]
    assert rep["risk_flags"]


def test_cancel_meeting_with_notice(mm):
    a = mm.plan_meeting(topic="外事接待会", start="2026-10-08 09:30", attendees=["张三"], organizer="李四",
                        confirm=True)
    r = mm.cancel_meeting(a["meeting"]["id"], reason="领导出差", notify="办公室")
    assert r["ok"] is True and r["meeting"]["status"] == "cancelled"
    assert "取消" in r["notice_draft"]["subject"]
    # 取消后不再计入冲突
    b = mm.plan_meeting(topic="外事接待会", start="2026-10-08 09:30", attendees=["张三"], organizer="李四")
    assert b["has_conflict"] is False


def test_update_meeting_reschedule_checks_conflict(mm):
    a = mm.plan_meeting(topic="一", start="2026-10-08 09:30", duration_min=60, attendees=["张三"],
                        organizer="李四", confirm=True)
    b = mm.plan_meeting(topic="二", start="2026-10-10 09:30", attendees=["张三"], organizer="李四",
                        confirm=True)
    upd = mm.update_meeting(b["meeting"]["id"], start="2026-10-08 10:00")
    assert upd["ok"] is True
    assert upd["meeting"]["start_at"] == "2026-10-08 10:00"
    assert upd["meeting"]["conflict_check"]


def test_confirm_and_list_scopes(mm):
    a = mm.plan_meeting(topic="例会", start=(store.now() + dt.timedelta(days=1)).strftime("%Y-%m-%d 15:00"),
                        attendees=["张三"], organizer="李四", confirm=True)
    mm.confirm_meeting(a["meeting"]["id"], attendees_confirmed=["张三"])
    got = mm.get_meeting(a["meeting"]["id"])
    assert got["meeting"]["status"] == "confirmed"
    assert got["meeting"]["attendees_confirmed"] == ["张三"]
    assert mm.list_meetings("upcoming")["count"] == 1
    assert mm.list_meetings("past")["count"] == 0
    assert mm.get_meeting("mt-none")["ok"] is False


def test_recurring_plan(mm):
    r = mm.recurring_plan("周例会", weekday="二", hour=10, weeks=3)
    assert len(r["occurrences"]) == 3
    assert r["cron_suggestion"]["cron"] == "0 10 * * 2"
    for o in r["occurrences"]:
        assert o["plan_args"]["topic"].startswith("周例会")


def test_export_minutes_writes_md_and_validates_input(mm, tmp_path):
    a = mm.plan_meeting(topic="外派", start="2026-10-08 09:30", attendees=["张三"], organizer="李四",
                        confirm=True)
    mm.draft_minutes(meeting_id=a["meeting"]["id"], decisions=["同意"], save=True)
    r = mm.export_minutes(a["meeting"]["id"], output_dir=str(tmp_path / "out"))
    assert r["ok"] is True and r["path"].endswith(".md")
    bad_dir = tmp_path / "x"
    assert mm.export_minutes(a["meeting"]["id"], output_dir=str(bad_dir), format="pdf")["ok"] is False
    assert not bad_dir.exists(), "格式不支持时不该先把输出目录建出来"
    assert mm.export_minutes("mt-none", output_dir=str(tmp_path))["ok"] is False
