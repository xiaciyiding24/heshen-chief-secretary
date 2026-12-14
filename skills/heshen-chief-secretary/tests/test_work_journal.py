# -*- coding: utf-8 -*-
"""WorkJournal 测试：时钟固定在 2026-10-03（周六），全部走 monkeypatch 的 store.now 与临时数据目录。"""
import sys as _sys

_sys.dont_write_bytecode = True

import csv
import io
import json
from datetime import datetime, timedelta

import pytest

from scripts import store
from scripts.work_journal import CATEGORIES, JOURNAL_FILE, WorkJournal

BASE = datetime(2026, 10, 3, 10, 0, tzinfo=store.CN_TZ)  # 周六


@pytest.fixture
def journal(monkeypatch, tmp_path):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    clock = {"dt": BASE}
    monkeypatch.setattr(store, "now", lambda: clock["dt"])
    j = WorkJournal()
    j.clock = clock
    return j


def shift(j, days=0, hour=None):
    dt = BASE + timedelta(days=days)
    if hour is not None:
        dt = dt.replace(hour=hour)
    j.clock["dt"] = dt


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, default=str)


# ---------- log_event ----------

def test_log_event_basic(journal):
    r = journal.log_event("公文", "起草年度总结初稿", detail="含三稿",
                          outcome="已定稿", related_person="张秘书",
                          tags=["年报"], duration_minutes=60, tone="positive", channel="桌面")
    assert r["ok"] is True and r["normalized"] is False and r["category"] == "公文"
    ev = r["event"]
    assert ev["summary"] == "起草年度总结初稿"
    assert ev["date"] == "2026-10-03"
    assert ev["duration_minutes"] == 60
    assert ev["tone"] == "positive"
    assert dumps(r)
    rows = store.read_jsonl(JOURNAL_FILE)
    assert len(rows) == 1 and rows[0]["event_id"] == ev["event_id"]


def test_log_event_illegal_category_normalized(journal):
    r = journal.log_event("闲聊", "随便记一笔")
    assert r["ok"] is True
    assert r["category"] == "其他" and r["normalized"] is True
    assert r["event"]["category"] == "其他"


def test_log_event_requires_summary_and_tone_normalized(journal):
    bad = journal.log_event("公文", "   ")
    assert bad["ok"] is False and bad["manual_steps"]
    r = journal.log_event("邮件", "回复询价邮件", tone="激动")
    assert r["normalized"] is True and r["event"]["tone"] == "neutral"
    assert dumps(bad) and dumps(r)


def test_log_event_bad_duration(journal):
    r = journal.log_event("财务", "核对三季度账目", duration_minutes="很久")
    assert r["ok"] is True and r["event"]["duration_minutes"] is None
    assert r["normalized"] is True


# ---------- record_from_task ----------

def test_record_from_task_success(journal):
    task = {"task_id": "task-9", "name": "扫描邮箱里的发票", "priority": "high", "tags": ["票据"]}
    r = journal.record_from_task(task, {"ok": True, "duration_minutes": 12, "output": "归集 3 张"})
    assert r["ok"] is True
    assert r["category"] == "报销"          # 名称关键词推断
    assert r["tone"] == "positive"
    ev = r["event"]
    assert "执行成功" in ev["summary"] and "task-9" == ev["task_id"]
    assert ev["duration_minutes"] == 12 and ev["channel"] == "scheduler"
    assert dumps(r)


def test_record_from_task_failure_and_none(journal):
    task = {"task_id": "task-10", "name": "每周提交周报"}
    fail = journal.record_from_task(task, {"ok": False, "reason": "SMTP 未配置"})
    assert fail["tone"] == "negative"
    assert fail["event"]["outcome"] == "SMTP 未配置"
    assert fail["category"] == "提醒"
    none_r = journal.record_from_task(task)
    assert none_r["ok"] is True and none_r["tone"] == "neutral"
    assert "未回传结果" in none_r["event"]["summary"]
    assert dumps(fail) and dumps(none_r)


def test_record_from_task_rejects_non_dict(journal):
    r = journal.record_from_task("task-11")
    assert r["ok"] is False and r["manual_steps"]


# ---------- list / search ----------

def test_list_events_reverse_and_filters(journal):
    shift(journal, days=0, hour=9)
    journal.log_event("公文", "起草致辞", related_person="王主任")
    shift(journal, days=1, hour=8)
    journal.log_event("招标", "递交标书")
    shift(journal, days=2, hour=20)
    journal.log_event("会议", "接待巡查组")
    all_r = journal.list_events()
    assert all_r["count"] == 3 and all_r["returned"] == 3
    assert all_r["events"][0]["category"] == "会议"      # 倒序：最新在前
    assert journal.list_events(date="2026-10-04")["events"][0]["summary"] == "递交标书"
    assert journal.list_events(category="公文")["count"] == 1
    assert journal.list_events(person="王主任")["count"] == 1
    assert journal.list_events(keyword="标书")["count"] == 1
    assert journal.list_events(since="2026-10-04", until="2026-10-05")["count"] == 2
    assert journal.list_events(limit=1)["returned"] == 1
    assert dumps(all_r)


def test_search_tokens_and_snippet(journal):
    journal.log_event("招标", "跟进滨江项目投标材料", detail="业主方要求补充资质证明，" + "说明文档很长" * 10,
                      outcome="已递交")
    r = journal.search("滨江")
    assert r["ok"] is True and r["count"] == 1
    assert "……" in r["results"][0]["snippet"]
    multi = journal.search("资质，补充")
    assert multi["count"] == 1 and multi["tokens"] == ["资质", "补充"]
    assert journal.search("不存在")["count"] == 0
    assert journal.search("")["ok"] is False
    assert dumps(r)


# ---------- 报告 ----------

def _seed_week(journal):
    shift(journal, days=0)
    journal.log_event("公文", "起草年度总结初稿", duration_minutes=60, tone="positive", outcome="已定稿")
    for i in range(3):
        shift(journal, days=i % 2, hour=8 + i)
        journal.log_event("招标", "跟进滨江项目投标材料", duration_minutes=30, outcome="已递交")


def test_daily_report(journal):
    _seed_week(journal)
    shift(journal, days=0)
    r = journal.daily_report("2026-10-03")
    assert r["ok"] is True
    assert "工作日报 · 2026-10-03" in r["markdown"]
    assert "起草年度总结初稿" in r["markdown"]
    assert r["stats"]["events"] == 3      # 10-03 当天：公文 1 + 招标 2
    assert r["period"]["start"] == "2026-10-03"
    assert dumps(r)


def test_weekly_report_merges_and_next_todo(journal):
    _seed_week(journal)
    journal.add_open_item("催财务部出三季度报表", due="2026-10-08", owner="李经理")
    r = journal.weekly_report("2026-10-03")
    assert r["ok"] is True
    assert "2026-09-28 至 2026-10-04" in r["markdown"]
    assert "累计 3 次" in r["markdown"]
    assert "下周待办" in r["markdown"] and "催财务部出三季度报表" in r["markdown"]
    assert r["stats"]["events"] == 4
    assert r["stats"]["merged_items"] == 2
    assert dumps(r)


def test_monthly_report(journal):
    _seed_week(journal)
    r = journal.monthly_report("2026-10")
    assert r["ok"] is True and r["stats"]["events"] == 4
    assert "工作月报 · 2026-10" in r["markdown"]
    assert r["period"]["end"] == "2026-10-31"
    assert dumps(r)


def test_reports_degrade_on_empty(journal):
    daily = journal.daily_report()
    assert daily["ok"] is True and "无事件记录" in daily["markdown"]
    assert daily["stats"]["events"] == 0
    weekly = journal.weekly_report()
    assert weekly["ok"] is True and "（无未了事项）" in weekly["markdown"]
    assert dumps(daily) and dumps(weekly)


# ---------- 未了事项闭环 ----------

def test_open_item_lifecycle(journal):
    added = journal.add_open_item("催签年度合同", due="2026年10月15日", owner="陈总", source_event="evt-1")
    assert added["ok"] is True
    item_id = added["item"]["item_id"]
    assert added["item"]["due"] == "2026-10-15"      # 中文日期宽容解析
    assert journal.open_items()["count"] == 1
    closed = journal.close_item(item_id, note="已签章")
    assert closed["ok"] is True and closed["item"]["status"] == "closed"
    assert journal.open_items()["count"] == 0
    assert journal.open_items(status="closed")["count"] == 1
    assert journal.reopened()["count"] == 0          # 只结案未重开
    reop = journal.reopen_item(item_id, reason="补充条款未谈妥")
    assert reop["ok"] is True
    assert journal.reopened()["count"] == 1
    assert journal.open_items()["count"] == 1
    assert journal.close_item("open-不存在")["ok"] is False
    assert journal.add_open_item("")["ok"] is False
    assert dumps(added) and dumps(journal.reopened())


# ---------- 时间承诺识别（重点） ----------

@pytest.mark.parametrize("text,expect_due,expect_pattern", [
    ("请下周三前把合同评审意见发我", "2026-10-07", "下周X"),
    ("明早给我答复", "2026-10-04", "明天"),
    ("月底前完成报税", "2026-10-31", "月底前"),
    ("3 天内回复函件", "2026-10-06", "X天内"),
    ("今晚把稿子过一遍", "2026-10-03", "今天"),
    ("后天上午签约", "2026-10-05", "后天"),
    ("20号前提交材料", "2026-10-20", "X号前"),
    ("季度末冲刺回款", "2026-12-31", "季度末"),
    ("年底前结清旧账", "2026-12-31", "年前/年底"),
    ("本周五交周报", "2026-10-02", "本周X"),
])
def test_extract_action_hints_dates(journal, text, expect_due, expect_pattern):
    hints = journal.extract_action_hints(text)
    assert len(hints) == 1, text
    assert hints[0]["due"] == expect_due
    assert hints[0]["pattern"] == expect_pattern
    assert hints[0]["confidence"] > 0.5
    assert dumps(hints)


def test_extract_holiday_estimate_downweighted(journal):
    hints = journal.extract_action_hints("国庆后启动审计")
    assert len(hints) == 1
    h = hints[0]
    assert h["due"] == "2026-10-08"          # 锚点 10-01 + 假期约一周
    assert h["confidence"] <= 0.5
    assert "估算" in h["note"]
    assert dumps(hints)


def test_extract_plain_weekday_and_li_badu(journal):
    h1 = journal.extract_action_hints("周五交材料")          # 本周已过→顺延到下一个周五
    assert h1[0]["due"] == "2026-10-09" and h1[0]["confidence"] <= 0.65
    h2 = journal.extract_action_hints("礼拜五值班")
    assert h2[0]["due"] == "2026-10-09"
    h3 = journal.extract_action_hints("会后把纪要发大家")
    assert h3[0]["due"] is None and h3[0]["pattern"] == "会后"
    h4 = journal.extract_action_hints("下次会前完成整改")
    assert h4[0]["pattern"] == "下次会前"
    assert dumps([h1, h2, h3, h4])


def test_extract_multiple_and_no_time_word(journal):
    hints = journal.extract_action_hints("这周五交周报，下周三前给初稿")
    assert len(hints) == 2
    assert [h["due"] for h in hints] == ["2026-10-02", "2026-10-07"]
    assert hints[0]["action"] == "交周报" and hints[1]["action"] == "给初稿"
    assert journal.extract_action_hints("把文件归档一下") == []
    assert journal.extract_action_hints("") == []


def test_extract_fallback_whole_sentence(journal):
    hints = journal.extract_action_hints("下周三前")
    assert len(hints) == 1
    h = hints[0]
    assert h["action"] == "下周三前"
    assert h["confidence"] < 0.7               # 切不出短语则降权
    assert "action_note" in h


def test_extract_respects_base_date(journal):
    hints = journal.extract_action_hints("明早给我答复", base_date="2026-12-31")
    assert hints[0]["due"] == "2027-01-01"


# ---------- 待办 / 统计 / 导出 / 呈报 ----------

def test_todolist_marks_overdue(journal):
    journal.add_open_item("催三季度报表", due="2026-10-01")
    journal.log_event("邮件", "对方说明天上午给盖章扫描件")
    r = journal.todolist_from_journal()
    assert r["ok"] is True and r["count"] == 2 and r["overdue_count"] == 1
    kinds = {i["kind"]: i for i in r["items"]}
    assert kinds["open_item"]["overdue"] is True
    assert kinds["hint"]["due"] == "2026-10-04" and kinds["hint"]["overdue"] is False
    assert dumps(r)


def test_stats_counts(journal):
    shift(journal, days=0, hour=9)
    journal.log_event("公文", "起草致辞", duration_minutes=40, related_person="王主任", tone="positive")
    shift(journal, days=0, hour=15)
    journal.log_event("招标", "评标会", duration_minutes=90, related_person="王主任", tone="negative",
                      outcome="流标")
    s = journal.stats(days=30)
    assert s["ok"] is True and s["events_total"] == 2
    assert s["by_category"] == {"公文": 1, "招标": 1}
    assert s["duration_minutes_total"] == 130
    assert s["top_persons"][0] == {"person": "王主任", "count": 2}
    assert s["tone_counts"] == {"positive": 1, "neutral": 0, "negative": 1}
    assert s["tone_trend"] in ("回暖", "走低", "平稳")
    assert s["most_active_date"] == {"date": "2026-10-03", "events": 2}
    assert dumps(s)


def test_stats_empty_window(journal):
    s = journal.stats()
    assert s["events_total"] == 0
    assert s["most_active_date"] == "not_applicable"
    assert s["tone_trend"] == "not_applicable"


def test_export_csv_parseable(journal):
    journal.log_event("财务", "核对三季度账目", tags=["季度", "审计"], duration_minutes=50)
    journal.log_event("会议", "接待巡查组", related_person="王主任")
    r = journal.export(format="csv")
    assert r["ok"] is True and r["count"] == 2
    reader = csv.reader(io.StringIO(r["content"]))
    rows = list(reader)
    assert rows[0][0].lstrip("\ufeff") == "event_id"
    assert len(rows) == 3
    data = {dict(zip(rows[0], row))["summary"] for row in rows[1:]}
    assert data == {"核对三季度账目", "接待巡查组"}
    assert "季度|审计" in r["content"]
    assert journal.export(format="xml")["ok"] is False
    assert dumps(r)


def test_to_summary_markdown(journal):
    journal.log_event("公文", "起草党建文稿", tone="positive", duration_minutes=30)
    journal.log_event("招标", "标书被退回", tone="negative", outcome="资质缺项")
    journal.add_open_item("外包方案是否续签请拍板", owner="陈总")
    r = journal.to_summary_markdown()
    assert r["ok"] is True
    for sec in ("干了什么", "结果", "遗留", "需拍板"):
        assert sec in r["markdown"]
    assert "标书被退回" in r["markdown"]
    assert "外包方案是否续签请拍板" in r["markdown"].split("## 四、需拍板")[1]
    assert dumps(r)


def test_to_summary_markdown_empty(journal):
    r = journal.to_summary_markdown(since="2020-01-01", until="2020-01-31")
    assert r["ok"] is True
    assert "无事件记录" in r["markdown"] and "暂无未了事项" in r["markdown"]


def test_categories_constant():
    assert list(CATEGORIES) == ["公文", "邮件", "财务", "招标", "会议", "人员", "报销", "提醒", "调研", "其他"]
