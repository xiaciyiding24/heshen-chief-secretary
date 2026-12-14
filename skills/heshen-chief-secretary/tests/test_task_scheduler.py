# -*- coding: utf-8 -*-
"""TaskScheduler 测试：时间全部走 monkeypatch 的 store.now，不依赖真实系统日期。"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
from datetime import datetime

import pytest

from scripts import store
from scripts.task_scheduler import SCHEDULE_FILE, TaskScheduler

FIXED = datetime(2026, 10, 29, 9, 30, tzinfo=store.CN_TZ)  # 周四


def at(hour, minute, day=29):
    return datetime(2026, 10, day, hour, minute, tzinfo=store.CN_TZ)


@pytest.fixture
def sched(monkeypatch, tmp_path):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(store, "now", lambda: FIXED)
    return TaskScheduler()


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, default=str)


# ---------- parse_cron ----------

def test_parse_cron_step():
    parsed = TaskScheduler.parse_cron("*/5 * * * *")
    assert parsed["valid"] is True
    assert parsed["minute"] == list(range(0, 60, 5))
    assert parsed["human"] == "每5分钟"
    assert dumps(parsed)


def test_parse_cron_workday():
    parsed = TaskScheduler.parse_cron("0 9 * * 1-5")
    assert parsed["valid"]
    assert parsed["weekday"] == [1, 2, 3, 4, 5]
    assert parsed["human"] == "每个工作日 09:00"


def test_parse_cron_monthly_first():
    parsed = TaskScheduler.parse_cron("0 0 1 * *")
    assert parsed["valid"]
    assert parsed["day"] == [1] and parsed["hour"] == [0]
    assert parsed["human"] == "每月1日 00:00"


def test_parse_cron_weekday_names_and_lists():
    assert TaskScheduler.parse_cron("0 9 * * MON")["weekday"] == [1]
    assert TaskScheduler.parse_cron("0 9 * * mon,fri")["weekday"] == [1, 5]
    assert TaskScheduler.parse_cron("0 0 * * 7")["weekday"] == [0]  # 7 与 0 同为周日
    assert TaskScheduler.parse_cron("0 0 * * 0,7")["weekday"] == [0]
    assert TaskScheduler.parse_cron("0 9 * * 0,6")["human"] == "每个周末 09:00"


@pytest.mark.parametrize("expr,expect_in_error", [
    ("0 9 * *", "5 段"),
    ("0 99 * * *", "第2段"),
    ("0 9 32 * *", "第3段"),
    ("60 * * * *", "第1段"),
    ("abc * * * *", "第1段"),
    ("0 9 * * XXYZ", "第5段"),
])
def test_parse_cron_invalid_points_segment(expr, expect_in_error):
    parsed = TaskScheduler.parse_cron(expr)
    assert parsed["valid"] is False
    assert expect_in_error in parsed["error"]
    assert parsed["human"] == ""


# ---------- add_task ----------

def test_add_task_invalid_cron_reports_segment(sched):
    r = sched.add_task(name="开会", cron="0 99 * * *")
    assert r["ok"] is False
    assert "第2段" in r["reason"] and "hour" in r["reason"]
    assert r["manual_steps"] and "示例" in dumps(r["manual_steps"])
    assert sched.list_tasks()["count"] == 0


def test_add_task_requires_exactly_one_schedule(sched):
    assert sched.add_task(name="没有调度")["ok"] is False
    both = sched.add_task(name="两个调度", cron="0 9 * * *", interval_minutes=30)
    assert both["ok"] is False and "恰好选一个" in both["reason"]
    assert sched.add_task(name="", cron="0 9 * * *")["ok"] is False
    assert sched.add_task(name="坏优先级", cron="0 9 * * *", priority="最高")["ok"] is False


def test_add_cron_next_due_and_interval(sched):
    r = sched.add_task(name="巡检", cron="*/5 * * * *", action="check", payload={"host": "a"})
    assert r["ok"]
    assert r["next_due_at"] == "2026-10-29T09:35:00+08:00"
    r2 = sched.add_task(name="浇水", interval_minutes=90)
    assert r2["next_due_at"] == "2026-10-29T11:00:00+08:00"
    assert dumps(r2)


def test_add_once_when_flexible_formats(sched):
    r = sched.add_task(name="汇报", when="2026-11-03 15:00")
    assert r["next_due_at"] == "2026-11-03T15:00:00+08:00"
    r2 = sched.add_task(name="签约", when="2026年11月5日")
    assert r2["next_due_at"] == "2026-11-05T09:00:00+08:00"  # 无时间默认 09:00
    assert sched.add_task(name="坏时间", when="下辈子")["ok"] is False


# ---------- next_runs ----------

def test_next_runs_step_with_desc(sched):
    tid = sched.add_task(name="心跳", cron="*/5 * * * *")["task_id"]
    r = sched.next_runs(tid, count=3, from_time="2026-10-29 09:31")
    assert r["ok"] and r["count"] == 3
    assert [x["iso"] for x in r["runs"]] == [
        "2026-10-29T09:35:00+08:00", "2026-10-29T09:40:00+08:00", "2026-10-29T09:45:00+08:00"]
    assert r["runs"][0]["desc"] == "今天 09:35"
    assert dumps(r)


def test_next_runs_cross_month_and_year(sched):
    tid = sched.add_task(name="月初对账", cron="0 0 1 * *")["task_id"]
    r = sched.next_runs(tid, count=3, from_time="2026-12-15 10:00")
    assert [x["iso"][:10] for x in r["runs"]] == ["2027-01-01", "2027-02-01", "2027-03-01"]
    tid2 = sched.add_task(name="晨会", cron="0 9 * * *")["task_id"]
    r2 = sched.next_runs(tid2, count=1, from_time="2026-12-31 10:00")
    assert r2["runs"][0]["iso"] == "2027-01-01T09:00:00+08:00"


def test_next_runs_february_leap(sched):
    tid = sched.add_task(name="闰日提醒", cron="0 0 29 2 *")["task_id"]
    r = sched.next_runs(tid, count=1, from_time="2026-03-01 00:01")
    assert r["runs"][0]["iso"] == "2028-02-29T00:00:00+08:00"


def test_next_runs_scan_limit_800_days(sched):
    r0 = sched.add_task(name="不可能的日期", cron="0 0 30 2 *")
    assert r0["ok"] is False and "800" in r0["reason"]  # 建卡时就拦下
    tid = sched.add_task(name="晨会", cron="0 9 * * *")["task_id"]
    rows = store.read_json(SCHEDULE_FILE, default=[])
    for row in rows:
        if row["task_id"] == tid:
            row["schedule"] = {"type": "cron", "cron": "0 0 30 2 *"}  # 手工塞入永不命中的调度
    store.write_json(SCHEDULE_FILE, rows)
    r = sched.next_runs(tid, count=2)
    assert r["ok"] and r["count"] == 0
    assert "800" in r["note"]
    assert sched.next_runs("task-不存在")["ok"] is False


# ---------- tick ----------

def test_tick_fires_advances_and_is_idempotent(sched):
    tid = sched.add_task(name="巡检", cron="*/5 * * * *", action="check")["task_id"]
    r = sched.tick(now=at(9, 35))
    assert r["ok"] and len(r["fired"]) == 1
    f = r["fired"][0]
    assert f["task_id"] == tid and f["name"] == "巡检" and f["action"] == "check"
    assert f["result"]["ok"] and f["reminder"]
    assert r["audit_id"]
    t = sched.get_task(tid)["task"]
    assert t["next_due_at"] == "2026-10-29T09:40:00+08:00"
    assert t["fire_count"] == 1
    r2 = sched.tick(now=at(9, 35))  # 同一触发点不得重复 firing
    assert r2["fired"] == []
    assert dumps(r)


def test_tick_calls_runner_with_task(sched):
    seen = []

    def runner(task):
        seen.append(task)
        return {"ok": True, "done": "已呈送"}

    tid = sched.add_task(name="呈送折子", cron="*/5 * * * *", action="deliver",
                         payload={"to": "军机处"})["task_id"]
    r = sched.tick(now=at(9, 35), runner=runner)
    assert len(seen) == 1 and seen[0]["task_id"] == tid
    assert seen[0]["payload"] == {"to": "军机处"}
    assert r["fired"][0]["result"]["done"] == "已呈送"


def test_tick_runner_exception_goes_to_skipped(sched):
    def bad_runner(task):
        raise RuntimeError("下游炸了")

    tid = sched.add_task(name="危险动作", cron="*/5 * * * *")["task_id"]
    r = sched.tick(now=at(9, 35), runner=bad_runner)
    assert r["fired"] == [] and len(r["skipped"]) == 1
    assert "异常" in r["skipped"][0]["reason"]
    assert sched.get_task(tid)["task"]["next_due_at"] == "2026-10-29T09:35:00+08:00"


def test_tick_once_completes_after_fire(sched):
    tid = sched.add_task(name="汇报", when="2026-10-29 09:00")["task_id"]
    r = sched.tick()
    assert len(r["fired"]) == 1 and r["fired"][0]["overdue_minutes"] == 30
    t = sched.get_task(tid)["task"]
    assert t["status"] == "completed" and t["next_due_at"] is None
    assert sched.tick()["fired"] == []


def test_tick_overdue_wording_varies_by_priority(sched):
    sched.add_task(name="救火", when="2026-10-29 08:00", priority="urgent")
    sched.add_task(name="补材料", when="2026-10-29 09:00", priority="high")
    sched.add_task(name="浇花", when="2026-10-29 09:15", priority="low")
    fired = {f["name"]: f for f in sched.tick()["fired"]}
    assert fired["救火"]["overdue_minutes"] == 90
    assert "已逾期 1小时30分钟" in fired["救火"]["reminder"] and "立即处理" in fired["救火"]["reminder"]
    assert "尽快" in fired["补材料"]["reminder"] and "【重要】" in fired["补材料"]["reminder"]
    assert "有空时" in fired["浇花"]["reminder"] and "【备忘】" in fired["浇花"]["reminder"]


def test_due_tasks_overdue_flag_and_filter(sched):
    tid = sched.add_task(name="旧账", when="2026-10-29 08:00")["task_id"]
    due = sched.due_tasks(now=at(9, 30))
    assert due["count"] == 1 and due["tasks"][0]["overdue_minutes"] == 90
    assert sched.due_tasks(now=at(9, 30), include_overdue=False)["count"] == 0
    # 大跨度逾期也只会推进到 now 之后的下一个点，不会连环补火
    tid2 = sched.add_task(name="每日晨报", cron="0 9 * * *")["task_id"]
    rows = store.read_json(SCHEDULE_FILE, default=[])
    for row in rows:
        if row["task_id"] == tid2:
            row["next_due_at"] = "2026-10-27T09:00:00+08:00"
    store.write_json(SCHEDULE_FILE, rows)
    r = sched.tick(now=at(9, 30))
    late = [f for f in r["fired"] if f["task_id"] == tid2][0]
    assert late["overdue_minutes"] == 2910
    assert sched.get_task(tid2)["task"]["next_due_at"] == "2026-10-30T09:00:00+08:00"


# ---------- 生命周期 ----------

def test_pause_resume(sched):
    tid = sched.add_task(name="巡检", cron="*/5 * * * *")["task_id"]
    assert sched.pause_task(tid)["status"] == "paused"
    assert sched.tick(now=at(9, 35))["fired"] == []
    r = sched.resume_task(tid)
    assert r["status"] == "active"
    assert r["task"]["next_due_at"] > "2026-10-29T09:30:00"


def test_update_task(sched):
    tid = sched.add_task(name="晨会", cron="0 9 * * 1-5", priority="normal")["task_id"]
    r = sched.update_task(tid, priority="high", cron="30 8 * * *")
    assert r["ok"] and "schedule" in r["changed"]
    t = sched.get_task(tid)["task"]
    assert t["priority"] == "high"
    assert t["next_due_at"] == "2026-10-30T08:30:00+08:00"
    assert sched.update_task(tid, cron="0 99 * * *")["ok"] is False
    assert sched.update_task("task-不存在", name="x")["ok"] is False
    assert sched.update_task(tid, 穿云箭="响")["ok"] is False  # 全是不认识字段
    sched.complete_task(tid)
    assert sched.update_task(tid, name="改不动")["ok"] is False


def test_remove_soft_and_hard(sched):
    tid = sched.add_task(name="废案", cron="0 9 * * *")["task_id"]
    sched.remove_task(tid)
    assert sched.list_tasks()["count"] == 0
    assert [t["task_id"] for t in sched.list_tasks(status="removed")["tasks"]] == [tid]
    assert sched.tick(now=at(10, 0))["fired"] == []
    sched.remove_task(tid, hard=True)
    assert store.read_json(SCHEDULE_FILE, default=[]) == []
    assert sched.remove_task(tid)["ok"] is False


# ---------- reminders / briefing / overdue / stats ----------

def test_reminders_window(sched):
    sched.add_task(name="例会", cron="0 10 * * *")
    r = sched.reminders(window_minutes=60)
    assert r["count"] == 1
    item = r["items"][0]
    assert item["due_in_minutes"] == 30
    assert "今天 10:00" in item["text"] and "还有 30分钟" in item["text"]
    assert sched.reminders(window_minutes=5)["count"] == 0
    assert dumps(r)


def test_daily_briefing(sched):
    sched.add_task(name="例会", cron="0 10 * * *")
    old = sched.add_task(name="旧账", when="2026-10-29 08:00", tags=["财务"])["task_id"]
    rows = store.read_json(SCHEDULE_FILE, default=[])
    for row in rows:
        if row["task_id"] == old:
            row["history"] = [{"at": "2026-10-28T09:00:00+08:00", "overdue_minutes": 0, "ok": True}]
    store.write_json(SCHEDULE_FILE, rows)
    b = sched.daily_briefing()
    assert b["ok"] and b["date"] == "2026-10-29"
    assert "珅府晨报 · 2026-10-29" in b["markdown"]
    assert b["counts"]["due_today"] == 2
    assert b["counts"]["overdue"] == 1
    assert b["counts"]["completed_yesterday"] == 1
    assert b["counts"]["week_todo"] >= 1
    assert "例会" in b["markdown"]
    assert dumps(b)
    assert sched.daily_briefing(date="2026年10月30日")["date"] == "2026-10-30"
    assert sched.daily_briefing(date="胡说八道")["ok"] is False


def test_overdue_report(sched):
    sched.add_task(name="旧账", when="2026-10-29 08:00", priority="high")
    r = sched.overdue_report()
    assert r["count"] == 1
    item = r["items"][0]
    assert item["overdue_minutes"] == 90 and item["overdue_text"] == "1小时30分钟"
    assert "补处理" in item["advice"]
    assert dumps(r)


def test_stats(sched):
    t1 = sched.add_task(name="救火", when="2026-10-29 08:00", tags=["紧急"], priority="urgent")["task_id"]
    sched.add_task(name="补材料", when="2026-10-29 09:00", tags=["紧急"])
    sched.tick()  # 90 + 30 分钟逾期
    s = sched.stats(days=30)
    assert s["ok"]
    assert s["fired_in_window"] == 2
    assert s["avg_overdue_minutes"] == 60.0
    assert s["completion_rate"] == 1.0
    assert s["most_missed"]["task_id"] == t1 and s["most_missed"]["missed_times"] == 1
    assert s["tag_distribution"] == {"紧急": 2}
    assert dumps(s)
    assert sched.stats(days=0)["window_days"] == 1


# ---------- suggest_from_text ----------

def test_suggest_weekly_report(sched):
    r = sched.suggest_from_text("每周五下班前交周报")
    assert r["ok"]
    assert r["suggestion"]["cron"] == "0 17 * * 5"
    assert r["suggestion"]["name"] == "交周报"
    assert TaskScheduler.parse_cron(r["suggestion"]["cron"])["human"] == "每周五 17:00"
    assert dumps(r)


@pytest.mark.parametrize("text,expect", [
    ("每天早上8点开晨会", {"cron": "0 8 * * *", "name": "开晨会"}),
    ("每30分钟检查一次服务器", {"cron": "*/30 * * * *", "name": "检查一次服务器"}),
    ("提醒我每周一 09:00 主持例会", {"cron": "0 9 * * 1", "name": "主持例会"}),
    ("每月15日上报送材料", {"cron": "0 9 15 * *", "name": "上报送材料"}),
    ("每两小时备份一次台账", {"cron": "0 */2 * * *", "name": "备份一次台账"}),
])
def test_suggest_variants(sched, text, expect):
    r = sched.suggest_from_text(text)
    assert r["ok"], r
    for k, v in expect.items():
        assert r["suggestion"][k] == v, (text, r["suggestion"])


def test_suggest_once_and_priority(sched):
    r = sched.suggest_from_text("明天下午3点开会")
    assert r["ok"] and "when" in r["suggestion"]
    assert r["suggestion"]["when"] == "2026-10-30T15:00:00+08:00"
    assert r["suggestion"]["name"] == "开会"
    hot = sched.suggest_from_text("加急：每工作日 18:00 催款")
    assert hot["suggestion"]["priority"] == "urgent"


def test_suggest_failure_paths(sched):
    assert sched.suggest_from_text("")["ok"] is False
    vague = sched.suggest_from_text("记得交材料")
    assert vague["ok"] is False or "cron" not in vague.get("suggestion", {})


# ---------- 留痕 / 导出 / 降级 ----------

def test_audit_trail_written(sched):
    tid = sched.add_task(name="巡检", cron="*/5 * * * *")["task_id"]
    sched.tick(now=at(9, 35))
    sched.pause_task(tid)
    events = [rec["event"] for rec in store.read_jsonl("scheduler_audit.jsonl")]
    assert events[:2] == ["add", "tick"]
    assert "status" in events


def test_export_cron_line(sched):
    sched.add_task(name="晨会", cron="0 9 * * 1-5")
    sched.add_task(name="汇报", when="2026-11-03 15:00")
    r = sched.export_cron_line()
    assert r["ok"]
    assert r["cron_line"].startswith("*/5 * * * *")
    assert "TaskScheduler().tick()" in r["cron_line"]
    joined = "\n".join(r["task_lines"])
    assert "0 9 * * 1-5 # 任务：晨会" in joined
    assert "单次任务：汇报" in joined
    assert dumps(r)


def test_missing_data_files_degrade_gracefully(sched):
    assert sched.list_tasks()["count"] == 0
    r = sched.tick()
    assert r["ok"] and r["fired"] == [] and r["reminders"] == []
    assert sched.get_task("task-不存在")["ok"] is False
    assert sched.due_tasks()["count"] == 0
    assert sched.overdue_report()["count"] == 0
    assert sched.stats()["completion_rate"] == "not_applicable"
    assert sched.stats()["avg_overdue_minutes"] == "not_applicable"
    for call in (sched.list_tasks, sched.tick, sched.stats, sched.overdue_report,
                 sched.daily_briefing, sched.reminders, sched.export_cron_line):
        dumps(call())
