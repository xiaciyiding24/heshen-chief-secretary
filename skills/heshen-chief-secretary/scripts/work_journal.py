# -*- coding: utf-8 -*-
"""珅府工作日志：自动留痕、生成日/周/月报、从日志文本认领"时间承诺"。

数据：data/journal.jsonl（事件流）+ data/journal_open.json（未了事项台账）。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import calendar
import json
import re
from datetime import date, datetime, timedelta

from . import config
from . import store
from .logger_util import get_logger

_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("journal")
    return _log


JOURNAL_FILE = "journal.jsonl"
OPEN_FILE = "journal_open.json"

CATEGORIES = ("公文", "邮件", "财务", "招标", "会议", "人员", "报销", "提醒", "调研", "其他")
TONES = ("positive", "neutral", "negative")

_EXPORT_COLUMNS = ["event_id", "date", "time", "category", "summary", "detail", "outcome",
                   "related_person", "related_doc", "tags", "duration_minutes", "tone", "channel"]

# 从任务名猜分类：关键词→类别，命中即止
_NAME_CATEGORY = [
    ("会议", "会议"), ("会见", "会议"),
    ("邮件", "邮件"), ("函", "邮件"),
    ("发票", "报销"), ("报销", "报销"),
    ("招标", "招标"), ("投标", "招标"), ("开标", "招标"),
    ("报税", "财务"), ("税", "财务"), ("审计", "财务"), ("账", "财务"), ("财务", "财务"),
    ("公文", "公文"), ("报告", "公文"), ("总结", "公文"), ("稿", "公文"), ("材料", "公文"),
    ("调研", "调研"), ("走访", "调研"),
    ("人事", "人员"), ("面试", "人员"), ("入职", "人员"),
]

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_WEEK_CHARS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}

# 节假日近似公历锚点（农历节日逐年漂移，只作估算，confidence 降低）
_HOLIDAY_ANCHORS = {
    "元旦": (1, 1, "公历固定"),
    "五一": (5, 1, "公历固定"),
    "国庆": (10, 1, "公历固定"),
    "中秋": (9, 25, "农历节日按公历9月下旬近似"),
    "春节": (2, 10, "农历节日按公历1月底至2月中旬近似"),
}


def _cn_int(text):
    s = str(text).strip()
    if s.isdigit():
        return int(s)
    if "十" in s:
        parts = s.split("十")
        tens = _CN_DIGITS.get(parts[0], 1) if parts[0] else 1
        ones = _CN_DIGITS.get(parts[1], 0) if len(parts) > 1 and parts[1] else 0
        return tens * 10 + ones
    return _CN_DIGITS.get(s)


def _as_date(value):
    """宽容入参：date/datetime/iso/中文日期 → date；失败 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return store.parse_date(value)


def _merge_key(category, summary):
    """合并同类事项：类别 + 去标点数字后的摘要。"""
    norm = re.sub(r"[，。；、,.;：:\s0-9（）()【】\[\]《》\-—_·]+", "", str(summary or ""))
    return (category, norm)


class WorkJournal(object):
    """首席秘书工作日志。所有时间走 store.now()（Asia/Shanghai），测试可 monkeypatch。"""

    def __init__(self):
        self._issued = set()

    def _gen_id(self, prefix):
        """固定时钟（测试）下 new_id 会撞车，撞了加序号保证幂等键唯一。"""
        base = store.new_id(prefix)
        cid = base
        i = 1
        while cid in self._issued:
            cid = "%s-%d" % (base, i)
            i += 1
        self._issued.add(cid)
        return cid

    # ---------- 数据读写 ----------

    def _events(self):
        rows = store.read_jsonl(JOURNAL_FILE)
        for r in rows:
            if not r.get("date"):
                d = _as_date((r.get("ts") or "")[:10])
                r["date"] = d.isoformat() if d else ""
        return rows

    def _open_rows(self):
        rows = store.read_json(OPEN_FILE, default=[])
        return rows if isinstance(rows, list) else []

    def _save_open(self, rows):
        store.write_json(OPEN_FILE, rows)

    # ---------- 记录 ----------

    def log_event(self, category, summary, detail=None, outcome=None, related_person=None,
                  related_doc=None, tags=None, duration_minutes=None, tone="neutral", channel=None):
        """落一条工作事件；非法分类归一到"其他"并标记 normalized。"""
        rec, normalized, used_cat = self._build_event(
            category, summary, detail=detail, outcome=outcome, related_person=related_person,
            related_doc=related_doc, tags=tags, duration_minutes=duration_minutes,
            tone=tone, channel=channel)
        if rec is None:
            return {"ok": False, "reason": "summary 不能为空，日志必须先写清楚『做了什么』",
                    "manual_steps": ["示例：journal_log(category='公文', summary='起草年度总结初稿', duration_minutes=60)"]}
        store.append_jsonl(JOURNAL_FILE, rec)
        return {"ok": True, "normalized": normalized, "category": used_cat, "event": rec}

    def _build_event(self, category, summary, **kw):
        text = str(summary or "").strip()
        if not text:
            return None, False, None
        cat = str(category or "").strip()
        normalized = False
        if cat not in CATEGORIES:
            cat, normalized = "其他", True
        tone = str(kw.get("tone") or "neutral").strip().lower()
        if tone not in TONES:
            tone, normalized = "neutral", True
        duration = None
        raw_dur = kw.get("duration_minutes")
        if raw_dur not in (None, ""):
            try:
                duration = max(0, int(round(float(raw_dur))))
            except (TypeError, ValueError):
                duration, normalized = None, True
        now_dt = store.now()
        tags = [str(t).strip() for t in (kw.get("tags") or []) if str(t).strip()]
        rec = {
            "event_id": self._gen_id("evt"),
            "ts": now_dt.isoformat(timespec="seconds"),
            "date": now_dt.date().isoformat(),
            "category": cat,
            "summary": text[:200],
            "detail": (str(kw["detail"]).strip() if kw.get("detail") else None),
            "outcome": (str(kw["outcome"]).strip() if kw.get("outcome") else None),
            "related_person": (str(kw["related_person"]).strip() if kw.get("related_person") else None),
            "related_doc": (str(kw["related_doc"]).strip() if kw.get("related_doc") else None),
            "tags": tags,
            "duration_minutes": duration,
            "tone": tone,
            "channel": kw.get("channel"),
            "source": kw.get("source") or "manual",
        }
        return rec, normalized, cat

    def record_from_task(self, task, result=None):
        """供 task_scheduler 回调：把一次任务执行落成日志。result 可为 None。"""
        if not isinstance(task, dict):
            return {"ok": False, "reason": "task 需为任务 dict（scheduler tick 传入的原文）",
                    "manual_steps": ["传 TaskScheduler 的 task dict", "或改用 journal_log 手工记一条"]}
        name = str(task.get("name") or task.get("task_id") or "未命名任务")
        cat = "提醒"
        for kw, c in _NAME_CATEGORY:
            if kw in name:
                cat = c
                break
        tone, outcome, duration = "neutral", None, None
        if isinstance(result, dict):
            duration = result.get("duration_minutes")
            ok_flag = result.get("ok")
            if ok_flag is True:
                tone = "positive"
                outcome = str(result.get("output") or result.get("reminder") or result.get("note") or "执行成功").strip()[:200]
                status_txt = "执行成功"
            elif ok_flag is False:
                tone = "negative"
                outcome = str(result.get("reason") or "执行失败").strip()[:200]
                status_txt = "执行失败"
            else:
                status_txt = "已触发（结果未标成败）"
        elif result is None:
            status_txt = "到期触发（未回传结果）"
        else:
            status_txt = "已触发"
            outcome = str(result)[:200]
        rec, normalized, used_cat = self._build_event(
            cat, "定时任务「%s」%s" % (name, status_txt),
            detail=task.get("action"), outcome=outcome if status_txt != "执行成功" else outcome,
            duration_minutes=duration, tone=tone, channel="scheduler",
            tags=list(task.get("tags") or []), source="scheduler")
        rec["task_id"] = task.get("task_id")
        rec["task_priority"] = task.get("priority")
        store.append_jsonl(JOURNAL_FILE, rec)
        return {"ok": True, "normalized": normalized, "category": used_cat,
                "tone": tone, "event": rec}

    # ---------- 查询 ----------

    def list_events(self, date=None, since=None, until=None, category=None, person=None,
                    keyword=None, tone=None, limit=100):
        rows = self._events()
        target = _as_date(date)
        d_since, d_until = _as_date(since), _as_date(until)
        kw = str(keyword).strip().lower() if keyword else None
        prs = str(person).strip() if person else None
        picked = []
        for r in rows:
            rd = _as_date(r.get("date") or r.get("ts"))
            if target and rd != target:
                continue
            if d_since and rd and rd < d_since:
                continue
            if d_until and rd and rd > d_until:
                continue
            if category and r.get("category") != category:
                continue
            if tone and r.get("tone") != tone:
                continue
            if prs and prs not in str(r.get("related_person") or ""):
                continue
            if kw:
                blob = " ".join(str(r.get(k) or "") for k in ("summary", "detail", "outcome", "tags")).lower()
                if kw not in blob:
                    continue
            picked.append(r)
        picked.sort(key=lambda r: str(r.get("ts") or r.get("date") or ""), reverse=True)
        try:
            lim = max(1, int(limit))
        except (TypeError, ValueError):
            lim = 100
        return {"ok": True, "count": len(picked), "returned": len(picked[:lim]),
                "limit": lim, "events": picked[:lim]}

    def search(self, keyword, since=None, until=None, limit=30):
        """中文子串检索：查询按标点切词后全命中才算；给出带省略号的上下文片段。"""
        raw = str(keyword or "").strip()
        if not raw:
            return {"ok": False, "reason": "检索词为空",
                    "manual_steps": ["示例：search('投标', since='2026-10-01')"]}
        tokens = [t for t in re.split(r"[，。；！？、,;!?\s]+", raw) if t]
        d_since, d_until = _as_date(since), _as_date(until)
        out = []
        for r in self._events():
            rd = _as_date(r.get("date") or r.get("ts"))
            if d_since and rd and rd < d_since:
                continue
            if d_until and rd and rd > d_until:
                continue
            blob = " ".join(str(r.get(k) or "") for k in ("summary", "detail", "outcome", "related_person"))
            low = blob.lower()
            if not all(t.lower() in low for t in tokens):
                continue
            out.append({"event_id": r.get("event_id"), "date": r.get("date"),
                        "category": r.get("category"), "summary": r.get("summary"),
                        "snippet": self._snippet(blob, tokens[0])})
            if len(out) >= max(1, int(limit or 30)):
                break
        return {"ok": True, "count": len(out), "keyword": raw, "tokens": tokens, "results": out}

    @staticmethod
    def _snippet(blob, token, width=48):
        pos = blob.lower().find(token.lower())
        if pos < 0:
            head = blob[:width]
            return (head + "……") if len(blob) > width else head
        start = max(0, pos - width // 3)
        end = min(len(blob), pos + len(token) + width)
        return "%s%s%s" % ("……" if start > 0 else "", blob[start:end], "……" if end < len(blob) else "")

    # ---------- 未了事项 ----------

    def add_open_item(self, text, due=None, owner=None, source_event=None):
        clean = str(text or "").strip()
        if not clean:
            return {"ok": False, "reason": "未了事项 text 不能为空",
                    "manual_steps": ["示例：journal_add_open_item(text='催财务部出三季度报表', due='2026-10-31')"]}
        d = _as_date(due)
        item = {
            "item_id": self._gen_id("open"),
            "text": clean[:200],
            "due": d.isoformat() if d else (str(due).strip() or None),
            "owner": (str(owner).strip() if owner else None),
            "source_event": source_event,
            "status": "open",
            "created_at": store.now_iso(),
            "closed_at": None,
            "close_note": None,
            "reopened_at": None,
            "reopen_note": None,
        }
        rows = self._open_rows()
        rows.append(item)
        self._save_open(rows)
        return {"ok": True, "item": item}

    def open_items(self, status="open"):
        rows = self._open_rows()
        if status in (None, "all"):
            picked = rows
        else:
            picked = [r for r in rows if r.get("status") == status]
        picked = sorted(picked, key=lambda r: (r.get("due") or "9999", str(r.get("created_at") or "")))
        return {"ok": True, "status_filter": status or "all", "count": len(picked), "items": picked}

    def close_item(self, item_id, note=None):
        rows = self._open_rows()
        for r in rows:
            if r.get("item_id") == item_id:
                if r.get("status") == "closed":
                    return {"ok": True, "item": r, "note": "本就是已办结状态"}
                r["status"] = "closed"
                r["closed_at"] = store.now_iso()
                r["close_note"] = (str(note).strip() if note else None)
                self._save_open(rows)
                return {"ok": True, "item": r}
        return {"ok": False, "reason": "找不到事项 %s" % item_id,
                "manual_steps": ["journal_open_items(status='all') 核对 item_id"]}

    def reopen_item(self, item_id, reason=None):
        rows = self._open_rows()
        for r in rows:
            if r.get("item_id") == item_id:
                if r.get("status") == "open" and not r.get("closed_at"):
                    return {"ok": True, "item": r, "note": "本就未完成，无需重开"}
                r["status"] = "open"
                r["reopened_at"] = store.now_iso()
                r["reopen_note"] = (str(reason).strip() if reason else None)
                self._save_open(rows)
                return {"ok": True, "item": r}
        return {"ok": False, "reason": "找不到事项 %s" % item_id,
                "manual_steps": ["journal_open_items(status='all') 核对 item_id"]}

    def reopened(self):
        """结案后又重新打开的事项（复盘"承诺反复"用）。"""
        items = [r for r in self._open_rows() if r.get("status") == "open" and r.get("reopened_at")]
        return {"ok": True, "count": len(items), "items": items}

    # ---------- 时间承诺识别 ----------

    def extract_action_hints(self, text, base_date=None):
        """从日志文本里认"时间承诺"，返回 [{raw,due,action,confidence,pattern}]；无时间词返回空表。"""
        s = str(text or "").strip()
        if not s:
            return []
        base = _as_date(base_date) or store.now().date()
        found, hints = [], []
        for rx, handler in _HINT_PATTERNS:
            for m in rx.finditer(s):
                if any(a < m.end() and m.start() < b for a, b in found):
                    continue
                hint = handler(m, base)
                if hint is None:
                    continue
                found.append((m.start(), m.end()))
                hints.append((m.start(), m.end(), hint))
        hints.sort(key=lambda x: x[0])
        out = []
        for start, end, h in hints:
            action, conf, note = self._resolve_action(s, h["raw"], start, h["confidence"])
            item = {"raw": h["raw"], "due": h["due"], "action": action,
                    "confidence": round(conf, 2), "pattern": h["pattern"]}
            if h.get("note"):
                item["note"] = h["note"]
            if note:
                item["action_note"] = note
            out.append(item)
        return out

    @staticmethod
    def _resolve_action(text, raw, pos, confidence):
        """把时间词所在分句切出来当动作短语；切不出则退整句并降权。"""
        clauses = []
        idx = 0
        for piece in re.split(r"([，。；！？,;!?\n])", text):
            if re.match(r"^[，。；！？,;!?\n]$", piece or ""):
                continue
            clauses.append((idx, piece))
            idx += len(piece)
        clause = None
        for cstart, ctext in clauses:
            if cstart <= pos < cstart + len(ctext):
                clause = ctext
                break
        fallback = ""
        if clause:
            fallback = re.sub(re.escape(raw), "", clause)
            fallback = re.sub(r"^(记得|别忘了|提醒我|请|要|于|在)\s*", "", fallback.strip()).strip("，。；、 ")
        if len(fallback) >= 2:
            return fallback, confidence, None
        whole = text.strip("，。；、 ")
        return whole, confidence * 0.6, "未切出动作短语，采用整句并降权"

    # ---------- 报告 ----------

    def _period(self, start, end):
        rows = [r for r in self._events()
                if (_as_date(r.get("date") or r.get("ts")) or date.min) >= start
                and (_as_date(r.get("date") or r.get("ts")) or date.max) <= end]
        rows.sort(key=lambda r: str(r.get("ts") or ""))
        return rows

    def _stats_block(self, rows):
        by_cat, tone_counts = {}, {"positive": 0, "neutral": 0, "negative": 0}
        duration = 0
        for r in rows:
            by_cat[r.get("category") or "其他"] = by_cat.get(r.get("category") or "其他", 0) + 1
            tone_counts[r.get("tone") if r.get("tone") in tone_counts else "neutral"] += 1
            duration += int(r.get("duration_minutes") or 0)
        return {"events": len(rows), "by_category": by_cat, "tone_counts": tone_counts,
                "duration_minutes_total": duration,
                "merged_items": None}

    def daily_report(self, date=None):
        target = _as_date(date) or store.now().date()
        rows = self._period(target, target)
        stats = self._stats_block(rows)
        head = "本日共记录事件 %d 件" % stats["events"]
        if stats["duration_minutes_total"]:
            head += "，投入约 %d 分钟" % stats["duration_minutes_total"]
        head += "；正面收尾 %d 件，受阻 %d 件。" % (stats["tone_counts"]["positive"], stats["tone_counts"]["negative"])
        lines = ["# 工作日报 · %s" % target.isoformat(), "", "## 一、总体情况", head]
        if rows:
            for cat in CATEGORIES:
                items = [r for r in rows if r.get("category") == cat]
                if not items:
                    continue
                lines.append("")
                lines.append("## %s（%d 件）" % (cat, len(items)))
                for r in items:
                    t = (r.get("ts") or "")[11:16]
                    line = "- %s %s" % (("%s " % t) if t else "", r.get("summary"))
                    extras = []
                    if r.get("duration_minutes"):
                        extras.append("约 %d 分钟" % r["duration_minutes"])
                    if r.get("outcome"):
                        extras.append("结果：%s" % r["outcome"])
                    if r.get("related_person"):
                        extras.append("经手：%s" % r["related_person"])
                    if extras:
                        line += "（%s）" % "；".join(extras)
                    lines.append(line)
        else:
            lines += ["", "本日无事件记录。"]
        return {"ok": True, "markdown": "\n".join(lines), "stats": stats,
                "period": {"start": target.isoformat(), "end": target.isoformat(), "label": "日报"}}

    def weekly_report(self, week_of=None):
        anchor = _as_date(week_of) or store.now().date()
        monday = anchor - timedelta(days=anchor.weekday())
        sunday = monday + timedelta(days=6)
        rows = self._period(monday, sunday)
        stats = self._stats_block(rows)
        merged, order = {}, []
        for r in rows:
            key = _merge_key(r.get("category"), r.get("summary"))
            if key not in merged:
                merged[key] = {"category": r.get("category"), "summary": r.get("summary"),
                               "count": 0, "duration": 0, "outcomes": [], "worst_tone": "positive"}
                order.append(key)
            slot = merged[key]
            slot["count"] += 1
            slot["duration"] += int(r.get("duration_minutes") or 0)
            if r.get("outcome"):
                slot["outcomes"].append(r["outcome"])
            tone_rank = {"negative": 0, "neutral": 1, "positive": 2}
            if tone_rank.get(r.get("tone"), 1) < tone_rank.get(slot["worst_tone"], 2):
                slot["worst_tone"] = r.get("tone")
        stats["merged_items"] = len(order)
        head = "本周共记录事件 %d 件，合并同类后 %d 项" % (stats["events"], len(order))
        if stats["duration_minutes_total"]:
            head += "，投入约 %d 分钟" % stats["duration_minutes_total"]
        head += "。总体判断：%s。" % ("进展顺利" if stats["tone_counts"]["positive"] >= max(stats["tone_counts"]["negative"], 1)
                                    and stats["tone_counts"]["negative"] == 0 else
                                    "基本平稳，个别事项受阻" if stats["tone_counts"]["negative"] <= 1 else
                                    "受阻事项偏多，需重点关注")
        lines = ["# 工作周报 · %s 至 %s" % (monday.isoformat(), sunday.isoformat()),
                 "", "## 一、总体结论", head]
        for cat in CATEGORIES:
            items = [merged[k] for k in order if merged[k]["category"] == cat]
            if not items:
                continue
            lines.append("")
            lines.append("## %s（%d 项）" % (cat, len(items)))
            for it in items:
                line = "- %s" % it["summary"]
                if it["count"] > 1:
                    line += "（累计 %d 次）" % it["count"]
                if it["duration"]:
                    line += " 合计约 %d 分钟" % it["duration"]
                if it["outcomes"]:
                    line += "；最近结果：%s" % it["outcomes"][-1]
                lines.append(line)
        opens = self.open_items()["items"]
        next_monday = sunday + timedelta(days=1)
        upcoming = [x for x in opens if (_as_date(x.get("due")) or next_monday) <= next_monday + timedelta(days=6)]
        rest = [x for x in opens if x not in upcoming]
        lines.append("")
        lines.append("## 下周待办（按未了事项推导）")
        if upcoming or rest:
            for x in upcoming + rest:
                tail = []
                if x.get("due"):
                    tail.append("限 %s" % x["due"])
                if x.get("owner"):
                    tail.append("责任人 %s" % x["owner"])
                lines.append("- %s%s" % (x["text"], ("（%s）" % "；".join(tail)) if tail else ""))
        else:
            lines.append("- （无未了事项）")
        return {"ok": True, "markdown": "\n".join(lines), "stats": stats,
                "period": {"start": monday.isoformat(), "end": sunday.isoformat(), "label": "周报"}}

    def monthly_report(self, month=None):
        anchor = _as_date(month) or store.now()
        if isinstance(month, str) and re.match(r"^\d{4}-\d{1,2}$", month.strip()):
            y, mo = month.strip().split("-")
            anchor = date(int(y), int(mo), 1)
        start = anchor.replace(day=1) if isinstance(anchor, date) else anchor.date().replace(day=1)
        end = date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])
        rows = self._period(start, end)
        stats = self._stats_block(rows)
        by_day = {}
        for r in rows:
            by_day[r.get("date")] = by_day.get(r.get("date"), 0) + 1
        busiest = max(by_day.items(), key=lambda kv: (kv[1], kv[0])) if by_day else None
        head = "本月共记录事件 %d 件" % stats["events"]
        if stats["duration_minutes_total"]:
            head += "，投入约 %d 分钟" % stats["duration_minutes_total"]
        if busiest:
            head += "；最忙一天 %s（%d 件）" % busiest
        head += "。"
        lines = ["# 工作月报 · %d-%02d" % (start.year, start.month), "", "## 一、总体结论", head]
        for cat in CATEGORIES:
            items = [r for r in rows if r.get("category") == cat]
            if not items:
                continue
            lines.append("")
            lines.append("## %s（%d 件）" % (cat, len(items)))
            summaries = {}
            seq = []
            for r in items:
                key = r.get("summary")
                if key not in summaries:
                    summaries[key] = [0, None]
                    seq.append(key)
                summaries[key][0] += 1
                summaries[key][1] = r.get("outcome") or summaries[key][1]
            for key in seq:
                cnt, outcome = summaries[key]
                line = "- %s" % key
                if cnt > 1:
                    line += "（累计 %d 次）" % cnt
                if outcome:
                    line += "；结果：%s" % outcome
                lines.append(line)
        if not rows:
            lines += ["", "本月无事件记录。"]
        return {"ok": True, "markdown": "\n".join(lines), "stats": stats,
                "period": {"start": start.isoformat(), "end": end.isoformat(),
                           "label": "月报", "month": "%d-%02d" % (start.year, start.month)}}

    # ---------- 待办 / 统计 / 导出 ----------

    def todolist_from_journal(self, date=None):
        """未了事项 + 日志文本里的时间承诺，逾期标记。"""
        today = _as_date(date) or store.now().date()
        items = []
        for x in self.open_items()["items"]:
            due = _as_date(x.get("due"))
            items.append({"kind": "open_item", "item_id": x.get("item_id"), "text": x.get("text"),
                          "due": x.get("due"), "owner": x.get("owner"),
                          "overdue": bool(due and due < today)})
        seen_actions = set()
        for r in self._events():
            for h in self.extract_action_hints(r.get("summary") or "", base_date=today):
                key = (h.get("due"), h.get("action"))
                if not h.get("action") or key in seen_actions:
                    continue
                seen_actions.add(key)
                due = _as_date(h.get("due"))
                items.append({"kind": "hint", "item_id": None, "event_id": r.get("event_id"),
                              "text": h["action"], "due": h.get("due"), "owner": None,
                              "confidence": h.get("confidence"),
                              "overdue": bool(due and due < today)})
        items.sort(key=lambda i: (i["due"] is None, str(i.get("due") or ""), i["kind"]))
        overdue_count = sum(1 for i in items if i["overdue"])
        return {"ok": True, "date": today.isoformat(), "count": len(items),
                "overdue_count": overdue_count, "items": items}

    def stats(self, days=30):
        try:
            days = max(1, int(float(days)))
        except (TypeError, ValueError):
            days = 30
        today = store.now().date()
        start = today - timedelta(days=days - 1)
        rows = self._period(start, today)
        base = self._stats_block(rows)
        persons = {}
        for r in rows:
            p = str(r.get("related_person") or "").strip()
            if p:
                persons[p] = persons.get(p, 0) + 1
        top_persons = sorted(({"person": k, "count": v} for k, v in persons.items()),
                             key=lambda x: (-x["count"], x["person"]))[:5]
        by_day = {}
        for r in rows:
            d = r.get("date")
            if d:
                cur = by_day.setdefault(d, {"events": 0, "positive": 0, "negative": 0})
                cur["events"] += 1
                if r.get("tone") in ("positive", "negative"):
                    cur[r["tone"]] += 1
        most_active = "not_applicable"
        if by_day:
            best = max(by_day.items(), key=lambda kv: (kv[1]["events"], kv[0]))
            most_active = {"date": best[0], "events": best[1]["events"]}
        half = days // 2 or 1
        first_half = [d for d in sorted(by_day) if (_as_date(d) - start).days < half]
        second_half = [d for d in sorted(by_day) if (_as_date(d) - start).days >= half]

        def _net(day_list):
            return sum(by_day[d]["positive"] - by_day[d]["negative"] for d in day_list)
        if not by_day:
            trend = "not_applicable"
        else:
            diff = _net(second_half) - _net(first_half)
            trend = "回暖" if diff > 0 else ("走低" if diff < 0 else "平稳")
        return {"ok": True, "window_days": days, "start": start.isoformat(), "end": today.isoformat(),
                "events_total": base["events"], "by_category": base["by_category"],
                "duration_minutes_total": base["duration_minutes_total"],
                "tone_counts": base["tone_counts"], "tone_trend": trend,
                "top_persons": top_persons, "most_active_date": most_active,
                "note": "口径：窗口内事件流统计；趋势=后半段正负净值对比前半段"}

    def export(self, format="csv", since=None, until=None):
        fmt = str(format or "csv").strip().lower()
        if fmt not in ("csv", "json"):
            return {"ok": False, "reason": "暂支持 csv / json 两种导出（当前 '%s'）" % format,
                    "manual_steps": ["export(format='csv') 交我落盘或用 open(...,'w') 自行保存 content"]}
        d_since, d_until = _as_date(since), _as_date(until)
        picked = []
        for r in self._events():
            rd = _as_date(r.get("date") or r.get("ts"))
            if d_since and rd and rd < d_since:
                continue
            if d_until and rd and rd > d_until:
                continue
            row = dict(r)
            row["tags"] = "|".join(row.get("tags") or [])
            row["time"] = (row.get("ts") or "")[11:16]
            picked.append({k: ("" if row.get(k) is None else row.get(k)) for k in _EXPORT_COLUMNS})
        if fmt == "json":
            return {"ok": True, "format": "json", "count": len(picked),
                    "content": json.dumps(picked, ensure_ascii=False)}
        content = store.to_csv(picked, columns=_EXPORT_COLUMNS)
        return {"ok": True, "format": "csv", "count": len(picked), "content": content}

    def to_summary_markdown(self, since=None, until=None, audience="领导"):
        """呈报体总结：干了什么 / 结果 / 遗留 / 需拍板。"""
        today = store.now().date()
        start = _as_date(since) or today - timedelta(days=29)
        end = _as_date(until) or today
        rows = self._period(start, end)
        opens = self.open_items()["items"]
        decided = [x for x in opens
                   if re.search(r"拍板|定夺|决策|定案|是否", str(x.get("text") or ""))]
        neg = [r for r in rows if r.get("tone") == "negative"]
        pos = [r for r in rows if r.get("tone") == "positive"]
        by_cat = {}
        for r in rows:
            by_cat.setdefault(r.get("category") or "其他", []).append(r)
        lines = ["# 工作汇报（%s 至 %s）· 呈 %s" % (start.isoformat(), end.isoformat(), audience), ""]
        lines.append("## 一、干了什么")
        if by_cat:
            for cat in CATEGORIES:
                if cat in by_cat:
                    lines.append("- %s：%d 件（%s）" % (
                        cat, len(by_cat[cat]),
                        "、".join(sorted({str(r.get("summary"))[:16] for r in by_cat[cat]})[:3])))
        else:
            lines.append("- 窗口内无事件记录，以下为未体现项，不作结论。")
        lines.append("")
        lines.append("## 二、结果")
        lines.append("- 办结向好 %d 件，受阻 %d 件；合计投入约 %d 分钟。" % (
            len(pos), len(neg), sum(int(r.get("duration_minutes") or 0) for r in rows)))
        for r in neg[:5]:
            lines.append("- 受阻：%s%s" % (r.get("summary"),
                                           ("（%s）" % r["outcome"]) if r.get("outcome") else ""))
        lines.append("")
        lines.append("## 三、遗留")
        if opens:
            for x in opens:
                lines.append("- %s%s" % (x.get("text"),
                                         ("（限 %s）" % x["due"]) if x.get("due") else ""))
        else:
            lines.append("- 暂无未了事项。")
        lines.append("")
        lines.append("## 四、需拍板")
        if decided:
            for x in decided:
                lines.append("- %s%s" % (x.get("text"),
                                         ("（责任人 %s）" % x["owner"]) if x.get("owner") else ""))
        else:
            lines.append("- 本期待无需拍板事项；如有新指示请批转。")
        return {"ok": True, "audience": audience,
                "period": {"start": start.isoformat(), "end": end.isoformat()},
                "markdown": "\n".join(lines)}


# ---------- 时间词处理器（供 extract_action_hints 逐条匹配） ----------

def _hint_weekday_prefix(m, base):
    prefix, wd = m.group(1), _WEEK_CHARS[m.group(3)]
    monday = base - timedelta(days=base.weekday())
    if prefix == "下":
        due = monday + timedelta(days=7 + wd)
        conf, pattern = 0.9, "下周X"
    else:
        due = monday + timedelta(days=wd)
        conf, pattern = 0.85, "本周X"
    return {"raw": m.group(0), "due": due.isoformat(), "pattern": pattern, "confidence": conf}


def _hint_weekday_plain(m, base):
    wd = _WEEK_CHARS[m.group(1)]
    monday = base - timedelta(days=base.weekday())
    due = monday + timedelta(days=wd)
    if due < base:
        due += timedelta(days=7)
    return {"raw": m.group(0), "due": due.isoformat(), "pattern": "周X",
            "confidence": 0.6, "note": "未言明本周/下周，按最近一个周%s估算" % m.group(1)}


def _mk_offset(days, pattern, conf=0.9):
    def h(m, base):
        return {"raw": m.group(0), "due": (base + timedelta(days=days)).isoformat(),
                "pattern": pattern, "confidence": conf}
    return h


def _hint_days_span(m, base):
    n = _cn_int(m.group(1))
    if n is None or n < 1:
        return None
    return {"raw": m.group(0), "due": (base + timedelta(days=n)).isoformat(),
            "pattern": "X天内", "confidence": 0.85}


def _hint_month_end(m, base):
    last = calendar.monthrange(base.year, base.month)[1]
    return {"raw": m.group(0), "due": date(base.year, base.month, last).isoformat(),
            "pattern": "月底前", "confidence": 0.85}


def _hint_month_start(m, base):
    return {"raw": m.group(0), "due": date(base.year, base.month, 5).isoformat(),
            "pattern": "月初", "confidence": 0.55, "note": "月初按当月5日估算"}


def _hint_day_of_month(m, base):
    n = _cn_int(m.group(1))
    if n is None or not (1 <= n <= 31):
        return None
    try:
        due = date(base.year, base.month, n)
    except ValueError:
        return None
    if due < base:
        ny, nm = (base.year + 1, 1) if base.month == 12 else (base.year, base.month + 1)
        due = date(ny, nm, min(n, calendar.monthrange(ny, nm)[1]))
    return {"raw": m.group(0), "due": due.isoformat(), "pattern": "X号前", "confidence": 0.8}


def _hint_quarter_end(m, base):
    last_month = 3 * ((base.month - 1) // 3 + 1)
    due = date(base.year, last_month, calendar.monthrange(base.year, last_month)[1])
    return {"raw": m.group(0), "due": due.isoformat(), "pattern": "季度末", "confidence": 0.8}


def _hint_year_end(m, base):
    return {"raw": m.group(0), "due": date(base.year, 12, 31).isoformat(),
            "pattern": "年前/年底", "confidence": 0.75}


def _hint_holiday(m, base):
    name = m.group(1)
    mo, dd, note = _HOLIDAY_ANCHORS[name]
    tail = m.group(2) or ""
    rel = "后" if "后" in tail else ("前" if "前" in tail else "")
    year = base.year
    anchor = date(year, mo, dd)
    if rel == "后":
        due = anchor + timedelta(days=7)
    elif rel == "前":
        due = anchor - timedelta(days=1)
    else:
        due = anchor
        if due < base:
            due = date(year + 1, mo, dd)
    if due < base and rel == "后":
        due = date(year + 1, mo, dd) + timedelta(days=7)
    return {"raw": m.group(0), "due": due.isoformat(), "pattern": "%s后/前" % name,
            "confidence": 0.4,
            "note": "节日『%s』按公历近似锚点估算（%s），实际日期以放假安排为准" % (name, note)}


def _hint_meeting_relative(m, base):
    pat = "下次会前" if "下次" in m.group(0) else ("会后" if "后" in m.group(0) else "会前")
    return {"raw": m.group(0), "due": None, "pattern": pat, "confidence": 0.45,
            "note": "依赖会议实际时间，暂无法定日"}


_HINT_PATTERNS = [
    (re.compile(r"(下|本|这)\s*(周|星期|礼拜)([一二三四五六日天])\s*(?:之?前)?"), _hint_weekday_prefix),
    (re.compile(r"(?:大后天)"), _mk_offset(3, "大后天")),
    (re.compile(r"(?:后天)"), _mk_offset(2, "后天")),
    (re.compile(r"(?:明早|明晨|明晚|明天|明日)(?:上午|下午|晚上|中午)?"), _mk_offset(1, "明天")),
    (re.compile(r"(?:今晚|今夜|今天晚上|今天)"), _mk_offset(0, "今天")),
    (re.compile(r"([0-9一二三四五六七八九十两]{1,3})\s*(?:个)?天\s*(?:之?前|内)"), _hint_days_span),
    (re.compile(r"(?:本)?(?:月底|月末|月终)\s*(?:之?前)?"), _hint_month_end),
    (re.compile(r"(?:(?:本)?季度末|季末)(?:之?前)?"), _hint_quarter_end),
    (re.compile(r"(?:月初|上旬)"), _hint_month_start),
    (re.compile(r"([0-9一二三四五六七八九十]{1,3})\s*[号日]\s*(?:之?前)?"), _hint_day_of_month),
    (re.compile(r"(?:年底前|年底|年末前|年末|年终|年前)"), _hint_year_end),
    (re.compile(r"(国庆|春节|元旦|五一|中秋)(?:节)?(之?(?:前|后|左右))?"), _hint_holiday),
    (re.compile(r"下次会前"), _hint_meeting_relative),
    (re.compile(r"(?:散会|会后|会前|闭门会后)"), _hint_meeting_relative),
    (re.compile(r"(?:周|星期|礼拜)([一二三四五六日天])\s*(?:之?前)?"), _hint_weekday_plain),
]
