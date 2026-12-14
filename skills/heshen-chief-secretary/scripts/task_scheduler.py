# -*- coding: utf-8 -*-
"""珅府定时任务与提醒中枢：不起常驻线程，外部调度器按计划调 tick()，模块自己算到期、执行、提醒。

数据在 data/schedule.json，一切 fire/增删改走 scheduler_audit.jsonl 留痕。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import re
from datetime import datetime, timedelta, time as dtime

from . import config
from . import store
from .logger_util import get_logger

_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("scheduler")
    return _log


SCHEDULE_FILE = "schedule.json"
AUDIT_FILE = "scheduler_audit.jsonl"

# (段名, 下界, 上界)——weekday 上界 7，解析后 7 折算为 0（同为周日）
_CRON_FIELDS = [("minute", 0, 59), ("hour", 0, 23), ("day", 1, 31), ("month", 1, 12), ("weekday", 0, 7)]
_WEEKDAY_ALIASES = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}
_WEEKDAY_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]

PRIORITIES = ("low", "normal", "high", "urgent")
_PRIORITY_LABEL = {"urgent": "【加急】", "high": "【重要】", "normal": "【提醒】", "low": "【备忘】"}
_HISTORY_CAP = 50

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
_WEEK_CHARS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 0, "天": 0}
_PERIODS = [("凌晨", 0), ("早上", 8), ("上午", 9), ("中午", 12), ("下午", 14), ("傍晚", 17), ("晚上", 20)]


def _cn_int(text):
    """把 '8'/'十二'/'二十三' 之类中文或数字串转 int，转不了返回 None。"""
    s = str(text).strip()
    if s.isdigit():
        return int(s)
    if "十" in s:
        parts = s.split("十")
        tens = _CN_DIGITS.get(parts[0], 1) if parts[0] else 1
        ones = _CN_DIGITS.get(parts[1], 0) if len(parts) > 1 and parts[1] else 0
        return tens * 10 + ones
    return _CN_DIGITS.get(s)


def _step_span(vals, modulus):
    """等差且恰好铺满一个周期时返回步长，否则 None（用于识别 */n）。"""
    if len(vals) < 2 or vals[0] != 0:
        return None
    step = vals[1] - vals[0]
    if step < 1 or len(vals) * step != modulus:
        return None
    return step if all(b - a == step for a, b in zip(vals, vals[1:])) else None


def _cron_human(minute, hour, day, month, weekday):
    wd = set(weekday)
    m_step = _step_span(minute, 60)
    h_step = _step_span(hour, 24)
    if len(hour) == 24 and m_step is not None:
        return "每分钟" if m_step == 1 else "每%d分钟" % m_step
    if m_step is None and minute == [0] and h_step is not None and 1 < h_step < 24 and wd == set(range(7)):
        return "每小时" if h_step == 1 else "每%d小时" % h_step
    if len(hour) == 1 and len(minute) == 1:
        time_part = "%02d:%02d" % (hour[0], minute[0])
    elif len(hour) == 1:
        time_part = "、".join("%02d:%02d" % (hour[0], m) for m in minute)
    elif len(minute) == 1:
        time_part = "%s 时的 %02d 分" % ("、".join(str(h) for h in hour), minute[0])
    else:
        time_part = "%s 时的 %s 分" % ("、".join(str(h) for h in hour), "、".join(str(m) for m in minute))
    if wd == {1, 2, 3, 4, 5}:
        day_part = "每个工作日"
    elif wd == {0, 6}:
        day_part = "每个周末"
    elif len(month) == 1 and len(day) == 1 and wd == set(range(7)):
        day_part = "每年%d月%d日" % (month[0], day[0])
    elif len(day) == 1 and len(month) == 12 and wd == set(range(7)):
        day_part = "每月%d日" % day[0]
    elif len(wd) == 1 and wd != set(range(7)):
        day_part = "每%s" % _WEEKDAY_CN[next(iter(wd))]
    elif len(wd) <= 3 and wd != set(range(7)):
        day_part = "每" + "、".join(_WEEKDAY_CN[w] for w in sorted(wd))
    elif len(day) == 31 and len(month) == 12 and wd == set(range(7)):
        day_part = "每天"
    else:
        day_part = "日[%s] 月[%s] 周[%s]" % (",".join(str(x) for x in day),
                                             ",".join(str(x) for x in month),
                                             ",".join(_WEEKDAY_CN[x] for x in weekday))
    return "%s %s" % (day_part, time_part)


class TaskScheduler(object):
    """定时任务台账。时区一律走 store.now()（Asia/Shanghai），测试可 monkeypatch。"""

    # ---------- 工具 ----------

    @staticmethod
    def _to_dt(value, end_of_day=False):
        """宽容解析时间入参：datetime / iso / 'YYYY-MM-DD HH:MM' / 'YYYY年M月D日'。无时间部分给 09:00。"""
        if value is None or value == "":
            return None
        if isinstance(value, datetime):
            dt = value if value.tzinfo else value.replace(tzinfo=store.CN_TZ)
            return dt.astimezone(store.CN_TZ)
        s = str(value).strip()
        s = s.replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        has_time = bool(re.search(r"\d{1,2}:\d{2}", s))
        for fmt in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S",
                    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
            except ValueError:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=store.CN_TZ)
            if not has_time:
                dt = dt.replace(hour=23, minute=59) if end_of_day else dt.replace(hour=9, minute=0)
            return dt.astimezone(store.CN_TZ)
        return None

    def _now(self, now=None):
        dt = self._to_dt(now) if now is not None else None
        return dt if dt else store.now()

    @staticmethod
    def _iso(dt):
        return dt.isoformat(timespec="seconds") if dt else None

    @staticmethod
    def _relative_desc(dt, ref=None):
        ref = ref or store.now()
        days = (dt.date() - ref.date()).days
        if days < 0:
            label = "%d天前" % (-days)
        else:
            label = {0: "今天", 1: "明天", 2: "后天"}.get(days, "%d天后" % days)
        return "%s %s" % (label, dt.strftime("%H:%M"))

    # ---------- cron ----------

    @staticmethod
    def _parse_cron_token(token, aliases):
        token = token.strip().upper()
        if aliases and token in aliases:
            return aliases[token]
        if token.isdigit():
            return int(token)
        raise ValueError("'%s' 既不是数字也不是可用名称（星期段支持 MON-SUN 缩写）" % token)

    @classmethod
    def _parse_cron_field(cls, spec, lo, hi, label, aliases=None):
        out = set()
        for part in str(spec).split(","):
            part = part.strip()
            if not part:
                raise ValueError("存在空片段（逗号两侧都要有内容）")
            step = 1
            base = part
            if "/" in part:
                base, _, s = part.partition("/")
                base = base.strip()
                if not s.isdigit() or int(s) < 1:
                    raise ValueError("步长 '%s' 需为不小于 1 的整数" % s)
                step = int(s)
            if base in ("*", "?"):
                start, end = lo, hi
            elif "-" in base:
                a, _, b = base.partition("-")
                start = cls._parse_cron_token(a, aliases)
                end = cls._parse_cron_token(b, aliases)
            else:
                start = cls._parse_cron_token(base, aliases)
                end = hi if step > 1 else start
            if not (lo <= start <= hi and lo <= end <= hi):
                raise ValueError("取值 %d-%d 超出范围 %d-%d" % (start, end, lo, hi))
            if start > end:
                raise ValueError("起始 %d 大于结束 %d，应写成 %d-%d" % (start, end, end, start))
            out.update(range(start, end + 1, step))
        return sorted(out)

    @classmethod
    def parse_cron(cls, expr):
        result = {"valid": False, "minute": [], "hour": [], "day": [], "month": [], "weekday": [], "human": ""}
        if expr is None or not str(expr).strip():
            result["error"] = "cron 表达式为空：请按 5 段 '分 时 日 月 周' 填写，例如 0 9 * * 1-5"
            return result
        parts = str(expr).split()
        if len(parts) != 5:
            result["error"] = ("cron 应为 5 段（分 时 日 月 周），实际 %d 段：'%s'；"
                               "示例：每天 09:00 写作 0 9 * * *" % (len(parts), expr))
            return result
        sets = []
        for i, (label, lo, hi) in enumerate(_CRON_FIELDS):
            try:
                vals = cls._parse_cron_field(parts[i], lo, hi, label,
                                             aliases=_WEEKDAY_ALIASES if label == "weekday" else None)
            except ValueError as e:
                result["error"] = ("cron 第%d段(%s) '%s' 非法：%s；"
                                   "本段取值范围 %d-%d，写法示例：* 或 %s 或 */2 或 1,15"
                                   % (i + 1, label, parts[i], e, lo, hi, parts[i] if parts[i].isdigit() else "1-5"))
                return result
            if label == "weekday":
                vals = sorted({v % 7 for v in vals})
            sets.append(vals)
        result.update({"valid": True, "minute": sets[0], "hour": sets[1], "day": sets[2],
                       "month": sets[3], "weekday": sets[4]})
        result["human"] = _cron_human(sets[0], sets[1], sets[2], sets[3], sets[4])
        return result

    @staticmethod
    def _scan_cron(sets, after, count=1, limit_days=800):
        """从 after（不含）起逐日扫描触发点，最多向前看 limit_days 天。"""
        minute, hour, day, month, weekday = sets
        month_set, day_set, wd_set = set(month), set(day), set(weekday)
        out = []
        start = after.date()
        for i in range(limit_days):
            d = start + timedelta(days=i)
            if d.month not in month_set or d.day not in day_set:
                continue
            if (d.weekday() + 1) % 7 not in wd_set:
                continue
            for h in hour:
                for m in minute:
                    dt = datetime.combine(d, dtime(h, m), tzinfo=store.CN_TZ)
                    if dt > after:
                        out.append(dt)
                        if len(out) >= count:
                            return out
        return out

    def _next_occurrence(self, task, after):
        sch = task.get("schedule") or {}
        stype = sch.get("type")
        if stype == "cron":
            parsed = self.parse_cron(sch.get("cron"))
            if not parsed["valid"]:
                return None
            sets = [parsed["minute"], parsed["hour"], parsed["day"], parsed["month"], parsed["weekday"]]
            found = self._scan_cron(sets, after, count=1)
            return found[0] if found else None
        if stype == "interval":
            n = int(sch.get("interval_minutes") or 0)
            if n < 1:
                return None
            base = self._to_dt(task.get("last_fired_at")) or self._to_dt(task.get("created_at")) or after
            step = timedelta(minutes=n)
            while base <= after:
                base = base + step
            return base
        if stype == "once":
            when = self._to_dt(sch.get("when"))
            return when if when and when > after else None
        return None

    def next_runs(self, task_id, count=5, from_time=None):
        _, t = self._find(self._load(), task_id)
        if t is None or t.get("status") == "removed":
            return {"ok": False, "reason": "找不到任务 %s" % task_id,
                    "manual_steps": ["schedule_list 核对 task_id"]}
        try:
            count = min(50, max(1, int(count)))
        except (TypeError, ValueError):
            count = 5
        after = self._now(from_time)
        ref = store.now()
        sch = t.get("schedule") or {}
        found = []
        if sch.get("type") == "cron":
            parsed = self.parse_cron(sch.get("cron"))
            if not parsed["valid"]:
                return {"ok": False, "reason": parsed["error"], "manual_steps": ["先修正 cron 表达式"]}
            sets = [parsed["minute"], parsed["hour"], parsed["day"], parsed["month"], parsed["weekday"]]
            found = self._scan_cron(sets, after, count=count, limit_days=800)
        elif sch.get("type") == "interval":
            cur = self._to_dt(t.get("last_fired_at")) or self._to_dt(t.get("created_at")) or after
            step = timedelta(minutes=int(sch.get("interval_minutes") or 1))
            while cur <= after:
                cur = cur + step
            for _ in range(count):
                found.append(cur)
                cur = cur + step
        elif sch.get("type") == "once":
            when = self._to_dt(sch.get("when"))
            if when and when > after:
                found.append(when)
        items = [{"iso": self._iso(dt), "desc": self._relative_desc(dt, ref)} for dt in found]
        out = {"ok": True, "task_id": task_id, "from": self._iso(after), "count": len(items), "runs": items}
        if len(items) < count:
            out["note"] = "向前扫描 800 天（或单次任务已过期）内仅这些触发点"
        return out

    # ---------- 台账存取 ----------

    def _load(self):
        rows = store.read_json(SCHEDULE_FILE, default=[])
        return rows if isinstance(rows, list) else []

    def _save(self, rows):
        store.write_json(SCHEDULE_FILE, rows)

    def _find(self, rows, task_id):
        for i, t in enumerate(rows):
            if t.get("task_id") == task_id:
                return i, t
        return -1, None

    def _audit(self, event, **fields):
        rec = {"audit_id": store.new_id("aud"), "event": event}
        rec.update(fields)
        return store.append_jsonl(AUDIT_FILE, rec)

    @staticmethod
    def _unique_task_id(rows):
        # store.new_id 精确到毫秒，固定时钟（测试）下会撞车，撞了就加序号
        base = store.new_id("task")
        if not any(r.get("task_id") == base for r in rows):
            return base
        i = 1
        while any(r.get("task_id") == "%s-%d" % (base, i) for r in rows):
            i += 1
        return "%s-%d" % (base, i)

    # ---------- 生命周期 ----------

    def add_task(self, name, when=None, cron=None, interval_minutes=None, action=None,
                 payload=None, notify=None, priority="normal", due_date=None, tags=None, repeat=True):
        if not (name and str(name).strip()):
            return {"ok": False, "reason": "任务名 name 不能为空",
                    "manual_steps": ["例如 schedule_add(name='每周提交周报', cron='0 17 * * 5')"]}
        given = [x for x in (when, cron, interval_minutes) if x not in (None, "")]
        if len(given) != 1:
            return {"ok": False,
                    "reason": "when / cron / interval_minutes 三种调度方式必须恰好选一个（当前给了 %d 个）" % len(given),
                    "manual_steps": ["周期任务用 cron，如 '0 17 * * 5'",
                                     "单次任务用 when，如 '2026-11-03 15:00'",
                                     "固定间隔用 interval_minutes，如 90"]}
        prio = str(priority or "normal").strip().lower()
        if prio not in PRIORITIES:
            return {"ok": False, "reason": "priority '%s' 不在允许值内" % priority,
                    "manual_steps": ["可选：%s" % " / ".join(PRIORITIES)]}
        schedule = None
        human = ""
        if cron is not None:
            parsed = self.parse_cron(cron)
            if not parsed["valid"]:
                return {"ok": False, "reason": parsed["error"],
                        "manual_steps": ["五段格式：分 时 日 月 周，取值范围 0-59 / 0-23 / 1-31 / 1-12 / 0-6（0 与 7 都是周日）",
                                         "支持 */n、a-b、a,b 与星期名 MON-SUN", "示例：0 9 * * 1-5（每个工作日 09:00）"]}
            schedule = {"type": "cron", "cron": " ".join(str(cron).split())}
            human = parsed["human"]
        elif when is not None:
            dt = self._to_dt(when)
            if dt is None:
                return {"ok": False, "reason": "when '%s' 无法解析为时间" % when,
                        "manual_steps": ["示例：'2026-11-03 15:00' 或 '2026年11月3日'（默认当天 09:00）"]}
            schedule = {"type": "once", "when": self._iso(dt)}
            human = "单次任务"
        else:
            try:
                minutes = int(float(interval_minutes))
            except (TypeError, ValueError):
                return {"ok": False, "reason": "interval_minutes '%s' 不是数字" % interval_minutes,
                        "manual_steps": ["示例：interval_minutes=90"]}
            if minutes < 1:
                return {"ok": False, "reason": "interval_minutes 至少为 1（当前 %d）" % minutes,
                        "manual_steps": ["示例：interval_minutes=90"]}
            schedule = {"type": "interval", "interval_minutes": minutes}
            human = "每 %d 分钟" % minutes
        due_dt = self._to_dt(due_date, end_of_day=True) if due_date not in (None, "") else None
        if due_date not in (None, "") and due_dt is None:
            return {"ok": False, "reason": "due_date '%s' 无法解析为日期" % due_date,
                    "manual_steps": ["示例：'2026-12-31' 或 '2026年12月底'请按 2026-12-31 填"]}
        rows = self._load()
        task = {
            "task_id": self._unique_task_id(rows),
            "name": str(name).strip(),
            "schedule": schedule,
            "action": action,
            "payload": payload if isinstance(payload, dict) else ({"value": payload} if payload is not None else None),
            "notify": notify,
            "priority": prio,
            "due_date": due_dt.date().isoformat() if due_dt else None,
            "tags": [str(t).strip() for t in (tags or []) if str(t).strip()],
            "repeat": bool(repeat),
            "status": "active",
            "next_due_at": None,
            "last_fired_at": None,
            "fire_count": 0,
            "history": [],
            "created_at": store.now_iso(),
            "updated_at": store.now_iso(),
            "completed_at": None,
        }
        if schedule["type"] == "once":
            task["next_due_at"] = schedule["when"]
        else:
            nxt = self._next_occurrence(task, self._now())
            if nxt is None:
                return {"ok": False, "reason": "该调度在未来 800 天内没有触发点（如 2 月 29 日超出扫描范围）",
                        "manual_steps": ["放宽表达式或调大 next_runs 的扫描范围"]}
            task["next_due_at"] = self._iso(nxt)
            human = "%s（下次触发 %s）" % (human, self._relative_desc(nxt))
        rows.append(task)
        self._save(rows)
        self._audit("add", task_id=task["task_id"], name=task["name"], schedule=schedule)
        return {"ok": True, "task_id": task["task_id"], "task": task,
                "next_due_at": task["next_due_at"], "message": human}

    def list_tasks(self, status="all"):
        rows = self._load()
        if status in (None, "all"):
            picked = [t for t in rows if t.get("status") != "removed"]
        else:
            picked = [t for t in rows if t.get("status") == status]
        picked.sort(key=lambda t: (t.get("next_due_at") or "9999", t.get("created_at") or ""))
        return {"ok": True, "count": len(picked), "status_filter": status or "all", "tasks": picked}

    def get_task(self, task_id):
        _, t = self._find(self._load(), task_id)
        if t is None or t.get("status") == "removed":
            return {"ok": False, "reason": "找不到任务 %s（可用 schedule_list 核对 task_id）" % task_id,
                    "manual_steps": ["schedule_list(status='all') 查看现有任务"]}
        return {"ok": True, "task": t}

    _UPDATABLE = ("name", "action", "payload", "notify", "priority", "due_date", "tags", "repeat")

    def update_task(self, task_id, **fields):
        rows = self._load()
        idx, t = self._find(rows, task_id)
        if t is None or t.get("status") == "removed":
            return {"ok": False, "reason": "找不到任务 %s" % task_id,
                    "manual_steps": ["schedule_list 核对 task_id"]}
        if t.get("status") == "completed":
            return {"ok": False, "reason": "任务 %s 已完成，不能直接改；请重新 schedule_add 建一条" % task_id,
                    "manual_steps": ["schedule_add 建新任务", "或 schedule_remove 后重建"]}
        unknown = [k for k in fields if k not in self._UPDATABLE and k not in ("cron", "when", "interval_minutes")]
        changed = {}
        prio = fields.get("priority")
        if prio is not None:
            prio = str(prio).strip().lower()
            if prio not in PRIORITIES:
                return {"ok": False, "reason": "priority '%s' 不在允许值内，可选 %s" % (fields["priority"], "/".join(PRIORITIES)),
                        "manual_steps": ["改成 low/normal/high/urgent 之一"]}
            changed["priority"] = prio
        reschedule = any(k in fields for k in ("cron", "when", "interval_minutes"))
        if reschedule:
            count = sum(1 for k in ("cron", "when", "interval_minutes") if fields.get(k) not in (None, ""))
            if count != 1:
                return {"ok": False, "reason": "改调度时 cron/when/interval_minutes 只能指定一个（当前 %d 个）" % count,
                        "manual_steps": ["示例：schedule_update(task_id=…, cron='30 8 * * *')"]}
            if fields.get("cron") not in (None, ""):
                parsed = self.parse_cron(fields["cron"])
                if not parsed["valid"]:
                    return {"ok": False, "reason": parsed["error"],
                            "manual_steps": ["五段格式：分 时 日 月 周，示例 0 9 * * 1-5"]}
                t["schedule"] = {"type": "cron", "cron": " ".join(str(fields["cron"]).split())}
            elif fields.get("when") not in (None, ""):
                dt = self._to_dt(fields["when"])
                if dt is None:
                    return {"ok": False, "reason": "when '%s' 无法解析" % fields["when"],
                            "manual_steps": ["示例：'2026-11-03 15:00'"]}
                t["schedule"] = {"type": "once", "when": self._iso(dt)}
            else:
                try:
                    mins = int(float(fields.get("interval_minutes")))
                except (TypeError, ValueError):
                    return {"ok": False, "reason": "interval_minutes '%s' 不是数字" % fields.get("interval_minutes"),
                            "manual_steps": ["示例：interval_minutes=90"]}
                if mins < 1:
                    return {"ok": False, "reason": "interval_minutes 至少为 1", "manual_steps": ["示例：interval_minutes=90"]}
                t["schedule"] = {"type": "interval", "interval_minutes": mins}
            changed["schedule"] = t["schedule"]
            if t["schedule"]["type"] == "once":
                t["next_due_at"] = t["schedule"]["when"]
            else:
                t["last_fired_at"] = None
                nxt = self._next_occurrence(t, self._now())
                t["next_due_at"] = self._iso(nxt) if nxt else None
        for k in self._UPDATABLE:
            if k in fields:
                t[k] = changed.get(k, fields[k]) if k == "priority" else fields[k]
                changed[k] = t[k]
        if not changed:
            return {"ok": False, "reason": "没有可更新的字段（%s 均非本任务可改项）" % (unknown or "空"),
                    "manual_steps": ["可改字段：%s，调度字段 cron/when/interval_minutes" % "、".join(self._UPDATABLE)]}
        t["updated_at"] = store.now_iso()
        self._save(rows)
        self._audit("update", task_id=task_id, changed=sorted(changed.keys()))
        return {"ok": True, "task": t, "changed": sorted(changed.keys()),
                "ignored": unknown, "next_due_at": t.get("next_due_at")}

    def _set_status(self, task_id, status, **extra):
        rows = self._load()
        idx, t = self._find(rows, task_id)
        if t is None:
            return {"ok": False, "reason": "找不到任务 %s" % task_id,
                    "manual_steps": ["schedule_list 核对 task_id"]}
        t["status"] = status
        t["updated_at"] = store.now_iso()
        t.update(extra)
        self._save(rows)
        self._audit("status", task_id=task_id, status=status)
        return {"ok": True, "task": t, "status": status}

    def pause_task(self, task_id):
        _, t = self._find(self._load(), task_id)
        if t and t.get("status") == "paused":
            return {"ok": True, "task": t, "status": "paused", "note": "本就是暂停态"}
        return self._set_status(task_id, "paused")

    def resume_task(self, task_id):
        rows = self._load()
        idx, t = self._find(rows, task_id)
        if t is None or t.get("status") == "removed":
            return {"ok": False, "reason": "找不到任务 %s" % task_id,
                    "manual_steps": ["schedule_list 核对 task_id"]}
        if t["schedule"]["type"] == "once":
            t["next_due_at"] = t["schedule"]["when"]
        else:
            nxt = self._next_occurrence(t, self._now())
            t["next_due_at"] = self._iso(nxt) if nxt else None
        return self._set_status(task_id, "active")

    def complete_task(self, task_id):
        return self._set_status(task_id, "completed", next_due_at=None, completed_at=store.now_iso())

    def remove_task(self, task_id, hard=False):
        rows = self._load()
        idx, t = self._find(rows, task_id)
        if t is None:
            return {"ok": False, "reason": "找不到任务 %s" % task_id,
                    "manual_steps": ["schedule_list 核对 task_id"]}
        if hard:
            rows.pop(idx)
            self._save(rows)
            self._audit("remove_hard", task_id=task_id, name=t.get("name"))
            return {"ok": True, "task_id": task_id, "mode": "hard"}
        out = self._set_status(task_id, "removed", next_due_at=None)
        out["mode"] = "soft"
        return out

    # ---------- 到期与触发 ----------

    def due_tasks(self, now=None, include_overdue=True):
        now_dt = self._now(now)
        out = []
        for t in self._load():
            if t.get("status") != "active" or not t.get("next_due_at"):
                continue
            due = self._to_dt(t["next_due_at"])
            if due is None or due > now_dt:
                continue
            overdue = int((now_dt - due).total_seconds() // 60)
            if not include_overdue and overdue > 0:
                continue
            item = dict(t)
            item["due_at"] = t["next_due_at"]
            item["overdue_minutes"] = overdue
            out.append(item)
        out.sort(key=lambda x: x["due_at"])
        return {"ok": True, "count": len(out), "now": self._iso(now_dt), "tasks": out}

    @staticmethod
    def _fmt_span(minutes):
        if minutes >= 60:
            return "%d小时%d分钟" % (minutes // 60, minutes % 60)
        return "%d分钟" % minutes

    def _reminder_text(self, task, overdue=0, due_dt=None, ref=None):
        label = _PRIORITY_LABEL.get(task.get("priority", "normal"), "【提醒】")
        name = task.get("name", "未命名任务")
        if overdue > 0:
            span = self._fmt_span(overdue)
            prio = task.get("priority", "normal")
            if prio == "urgent":
                return "%s%s 已逾期 %s，请立即处理！" % (label, name, span)
            if prio == "high":
                return "%s%s 已逾期 %s，请尽快补处理" % (label, name, span)
            if prio == "low":
                return "%s%s 逾期 %s，有空时处理即可" % (label, name, span)
            return "%s%s 已逾期 %s，建议尽快跟进" % (label, name, span)
        if due_dt is not None:
            return "%s%s 到期（%s），请按计划处理" % (label, name, self._relative_desc(due_dt, ref))
        prio = task.get("priority", "normal")
        tail = {"urgent": "，请马上处理", "high": "，请优先安排", "low": "，空闲时处理即可"}.get(prio, "，请按计划处理")
        return "%s%s 时间到%s" % (label, name, tail)

    def tick(self, now=None, runner=None):
        now_dt = self._now(now)
        due = self.due_tasks(now=now_dt)
        rows = self._load()
        by_id = {t["task_id"]: t for t in rows}
        fired, skipped = [], []
        for item in due["tasks"]:
            t = by_id.get(item["task_id"])
            if t is None:
                skipped.append({"task_id": item["task_id"], "reason": "任务记录缺失，已跳过"})
                continue
            trigger = self._to_dt(item["next_due_at"])
            overdue = item["overdue_minutes"]
            if runner is not None:
                try:
                    result = runner(dict(t))
                except Exception as e:
                    skipped.append({"task_id": item["task_id"], "reason": "runner 执行异常：%s" % config.redact(e)})
                    continue
                if not isinstance(result, dict):
                    result = {"ok": True, "output": str(result)}
            else:
                result = {"ok": True, "executed": False, "note": "未提供 runner，仅生成提醒"}
            try:
                json.dumps(result, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                result = {"ok": bool(result.get("ok")), "output": str(result)[:500]}
            reminder = self._reminder_text(t, overdue=overdue, due_dt=None if overdue else trigger, ref=now_dt)
            fire = {"task_id": t["task_id"], "name": t["name"], "action": t.get("action"),
                    "result": result, "reminder": reminder, "overdue_minutes": overdue}
            # 先推进触发点再落盘：同一触发点绝不重复 firing
            if not t.get("repeat") or t["schedule"]["type"] == "once":
                t["status"] = "completed"
                t["next_due_at"] = None
                t["completed_at"] = self._iso(now_dt)
            else:
                nxt = self._next_occurrence(t, max(now_dt, trigger))
                t["next_due_at"] = self._iso(nxt) if nxt else None
                if nxt is None:
                    t["status"] = "completed"
                    t["completed_at"] = self._iso(now_dt)
            t["last_fired_at"] = self._iso(now_dt)
            t["fire_count"] = int(t.get("fire_count") or 0) + 1
            t["last_result"] = {"ok": bool(result.get("ok")), "at": t["last_fired_at"]}
            hist = t.get("history") or []
            hist.append({"at": self._iso(trigger), "overdue_minutes": overdue, "ok": bool(result.get("ok"))})
            t["history"] = hist[-_HISTORY_CAP:]
            t["updated_at"] = store.now_iso()
            fired.append(fire)
        if fired:
            self._save(rows)
        audit_id = store.new_id("aud")
        store.append_jsonl(AUDIT_FILE, {
            "audit_id": audit_id, "event": "tick", "now": self._iso(now_dt),
            "fired": [{"task_id": f["task_id"], "name": f["name"], "overdue_minutes": f["overdue_minutes"]}
                      for f in fired],
            "skipped": skipped})
        upcoming = self.reminders(now=now_dt)
        _get_log().info("tick @%s fired=%d skipped=%d", self._iso(now_dt), len(fired), len(skipped))
        return {"ok": True, "now": self._iso(now_dt), "fired": fired, "skipped": skipped,
                "reminders": upcoming["items"], "audit_id": audit_id}

    def reminders(self, now=None, window_minutes=60):
        now_dt = self._now(now)
        items = []
        try:
            window = max(1, int(float(window_minutes)))
        except (TypeError, ValueError):
            window = 60
        horizon = now_dt + timedelta(minutes=window)
        for t in self._load():
            if t.get("status") != "active" or not t.get("next_due_at"):
                continue
            due = self._to_dt(t["next_due_at"])
            if due is None or not (now_dt < due <= horizon):
                continue
            left = int((due - now_dt).total_seconds() // 60)
            label = _PRIORITY_LABEL.get(t.get("priority", "normal"), "【提醒】")
            items.append({
                "task_id": t["task_id"], "name": t["name"], "priority": t.get("priority"),
                "due_at": self._iso(due), "due_in_minutes": left,
                "text": "%s%s 将于 %s 触发（还有 %s）" % (label, t["name"], self._relative_desc(due, now_dt),
                                                        self._fmt_span(max(left, 1))),
            })
        items.sort(key=lambda x: x["due_at"])
        return {"ok": True, "count": len(items), "window_minutes": window, "items": items}

    # ---------- 汇总 ----------

    def overdue_report(self, now=None):
        now_dt = self._now(now)
        due = self.due_tasks(now=now_dt)
        items = []
        for t in due["tasks"]:
            if t["overdue_minutes"] <= 0:
                continue
            prio = t.get("priority", "normal")
            advice = {"urgent": "已加急，建议电话/当面催办",
                      "high": "建议今天内补处理并记录原因",
                      "low": "可并入本周批量处理，不必单独占用时间"}.get(prio, "建议尽快安排补处理")
            items.append({"task_id": t["task_id"], "name": t["name"], "priority": prio,
                          "due_at": t["due_at"], "overdue_minutes": t["overdue_minutes"],
                          "overdue_text": self._fmt_span(t["overdue_minutes"]),
                          "reminder": self._reminder_text(t, overdue=t["overdue_minutes"], ref=now_dt),
                          "advice": advice})
        return {"ok": True, "count": len(items), "now": self._iso(now_dt), "items": items}

    def daily_briefing(self, date=None):
        target = None
        if date not in (None, ""):
            dt = self._to_dt(date)
            target = dt.date() if dt else store.parse_date(date)
            if target is None:
                return {"ok": False, "reason": "date '%s' 无法解析" % date,
                        "manual_steps": ["示例：'2026-10-29'，或不传用今天"]}
        target = target or store.now().date()
        now_dt = store.now()
        rows = [t for t in self._load() if t.get("status") != "removed"]
        due_today, week_todo = [], []
        for t in rows:
            nd = self._to_dt(t.get("next_due_at"))
            fired_today = any((self._to_dt(h.get("at")) or now_dt).date() == target for h in t.get("history") or [])
            if t.get("status") == "active" and nd and nd.date() == target:
                due_today.append({"task_id": t["task_id"], "name": t["name"], "priority": t.get("priority"),
                                  "at": nd.strftime("%H:%M"), "state": "待触发" if nd > now_dt else "已到点"})
            elif fired_today:
                due_today.append({"task_id": t["task_id"], "name": t["name"], "priority": t.get("priority"),
                                  "at": nd.strftime("%H:%M") if nd and nd.date() == target else "",
                                  "state": "今日已触发"})
            if t.get("status") == "active" and nd and target <= nd.date() <= target + timedelta(days=6):
                week_todo.append({"task_id": t["task_id"], "name": t["name"],
                                  "due_at": self._iso(nd), "desc": self._relative_desc(nd, now_dt)})
        overdue = self.overdue_report(now=now_dt)["items"]
        yesterday = target - timedelta(days=1)
        completed_yesterday = []
        for t in rows:
            for h in t.get("history") or []:
                hd = self._to_dt(h.get("at"))
                if hd and hd.date() == yesterday:
                    completed_yesterday.append({"task_id": t["task_id"], "name": t["name"],
                                                "at": self._iso(hd), "ok": h.get("ok")})
            ca = self._to_dt(t.get("completed_at"))
            if ca and ca.date() == yesterday and t.get("status") == "completed":
                completed_yesterday.append({"task_id": t["task_id"], "name": t["name"],
                                            "at": self._iso(ca), "ok": True})
        lines = ["# 珅府晨报 · %s" % target.isoformat(), ""]
        lines.append("## 今日到期（%d）" % len(due_today))
        lines += ["- %s %s（%s）" % (x["at"] or "--:--", x["name"], x["state"]) for x in due_today] or ["- （无）"]
        lines.append("")
        lines.append("## 逾期未办（%d）" % len(overdue))
        lines += ["- %s（逾期 %s）" % (x["reminder"], x["overdue_text"]) for x in overdue] or ["- （无）"]
        lines.append("")
        lines.append("## 昨日完成（%d）" % len(completed_yesterday))
        lines += ["- %s（%s）" % (x["name"], x["at"]) for x in completed_yesterday] or ["- （无）"]
        lines.append("")
        lines.append("## 本周待办（%d）" % len(week_todo))
        lines += ["- %s · %s" % (x["desc"], x["name"]) for x in week_todo] or ["- （无）"]
        return {"ok": True, "date": target.isoformat(),
                "markdown": "\n".join(lines),
                "counts": {"due_today": len(due_today), "overdue": len(overdue),
                           "completed_yesterday": len(completed_yesterday), "week_todo": len(week_todo)},
                "due_today": due_today, "overdue": overdue,
                "completed_yesterday": completed_yesterday, "week_todo": week_todo}

    def stats(self, days=30):
        try:
            days = max(1, int(float(days)))
        except (TypeError, ValueError):
            days = 30
        now_dt = store.now()
        cutoff = now_dt - timedelta(days=days)
        rows = self._load()
        by_status = {}
        tag_dist = {}
        for t in rows:
            if t.get("status") == "removed":
                continue
            by_status[t.get("status", "?")] = by_status.get(t.get("status", "?"), 0) + 1
            for tag in t.get("tags") or []:
                tag_dist[tag] = tag_dist.get(tag, 0) + 1
        active_total = sum(by_status.values())
        completed = by_status.get("completed", 0)
        fires, miss_counter, name_by_id = [], {}, {t["task_id"]: t["name"] for t in rows}
        for rec in store.read_jsonl(AUDIT_FILE):
            if rec.get("event") != "tick":
                continue
            ts = self._to_dt(rec.get("now")) or self._to_dt(rec.get("ts"))
            if ts is None or ts < cutoff:
                continue
            for f in rec.get("fired") or []:
                fires.append(f)
                if int(f.get("overdue_minutes") or 0) > 0:
                    tid = f.get("task_id")
                    miss_counter[tid] = miss_counter.get(tid, 0) + 1
        avg_overdue = ("not_applicable" if not fires
                       else round(sum(int(f.get("overdue_minutes") or 0) for f in fires) / float(len(fires)), 1))
        most_missed = ("not_applicable" if not miss_counter else
                       sorted(({"task_id": k, "name": name_by_id.get(k, k), "missed_times": v}
                               for k, v in miss_counter.items()),
                              key=lambda x: -x["missed_times"])[0])
        return {"ok": True, "window_days": days,
                "tasks_total": active_total, "by_status": by_status,
                "completion_rate": round(completed / float(active_total), 3) if active_total else "not_applicable",
                "fired_in_window": len(fires),
                "avg_overdue_minutes": avg_overdue,
                "most_missed": most_missed,
                "tag_distribution": tag_dist,
                "note": "完成率=已完成/在册非删除任务；逾期均值仅统计窗口内触发"}

    # ---------- 智能建议 ----------

    @staticmethod
    def _extract_time(text):
        """返回 (hour, minute, 消耗掉的时间片段列表)。"""
        spans = []
        hour = minute = None
        m = re.search(r"([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})\s*点(半|一刻|[零一二两三四五六七八九十]{1,3}分)?", text)
        if m:
            hour = _cn_int(m.group(1))
            tail = m.group(2)
            if tail == "半":
                minute = 30
            elif tail == "一刻":
                minute = 15
            elif tail:
                v = _cn_int(tail.rstrip("分"))
                minute = v if v is not None else 0
            else:
                minute = 0
            spans.append(m.group(0))
        else:
            m2 = re.search(r"([01]?\d|2[0-3]):([0-5]\d)", text)
            if m2:
                hour, minute = int(m2.group(1)), int(m2.group(2))
                spans.append(m2.group(0))
        if hour is None:
            for word, base in _PERIODS:
                if word in text:
                    hour, minute = base, 0
                    spans.append(word)
                    break
            else:
                if "下班" in text:
                    hour, minute = 17, 0
                elif "开会" not in text and "晨会" in text:
                    hour, minute = 8, 0
        if hour is not None:
            if (("下午" in text or "晚上" in text) and hour < 12 and "点" in text):
                hour += 12
            elif "中午" in text and hour < 11:
                hour += 12
            hour %= 24
        return hour, minute, spans

    def suggest_from_text(self, text):
        if not (text and str(text).strip()):
            return {"ok": False, "reason": "句子为空，无法识别时间与事项",
                    "manual_steps": ["示例：'每周五下班前交周报'、'明天下午3点开会'"]}
        s = str(text).strip()
        hour, minute, time_spans = self._extract_time(s)
        suggestion = {"priority": "normal"}
        notes = []
        if any(w in s for w in ("加急", "十万火急", "尽快", "马上", "立刻")):
            suggestion["priority"] = "urgent" if ("加急" in s or "十万火急" in s) else "high"
            notes.append("措辞含紧急词，priority=%s" % suggestion["priority"])
        h = hour if hour is not None else 9
        mi = minute if minute is not None else 0
        cron = when = interval = None
        m = re.search(r"每\s*(?:个\s*)?(周|星期|礼拜)([一二三四五六日天])", s)
        if m:
            cron = "%d %d * * %d" % (mi, h, _WEEK_CHARS[m.group(2)])
            notes.append("识别为每周重复（%s）" % m.group(0))
            time_spans.append(m.group(0))
        else:
            m = re.search(r"每\s*(?:个\s*)?工作日", s)
            if m:
                cron = "%d %d * * 1-5" % (mi, h)
                notes.append("识别为工作日重复")
                time_spans.append(m.group(0))
            else:
                m = re.search(r"每\s*(?:个\s*)?(天|日)", s)
                if m:
                    cron = "%d %d * * *" % (mi, h)
                    notes.append("识别为每天重复")
                    time_spans.append(m.group(0))
                else:
                    m = re.search(r"每月\s*([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})\s*[日号]", s)
                    if m:
                        dom = _cn_int(m.group(1))
                        if dom and 1 <= dom <= 31:
                            cron = "%d %d %d * *" % (mi, h, dom)
                            notes.append("识别为每月%d日" % dom)
                            time_spans.append(m.group(0))
                    else:
                        m = re.search(r"每\s*([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})\s*个?\s*分钟", s)
                        if m:
                            n = _cn_int(m.group(1))
                            if n and n >= 1:
                                cron = "*/%d * * * *" % n
                                notes.append("识别为每 %d 分钟" % n)
                                time_spans.append(m.group(0))
                        elif re.search(r"每\s*([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})\s*个?\s*小时", s):
                            m = re.search(r"每\s*([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})\s*个?\s*小时", s)
                            n = _cn_int(m.group(1))
                            if n and n >= 1:
                                cron = "0 */%d * * *" % n
                                notes.append("识别为每 %d 小时" % n)
                                time_spans.append(m.group(0))
                        if cron is None:
                            m = re.search(r"(今天|明天|后天|大后天)\s*(凌晨|早上|上午|中午|下午|傍晚|晚上)?", s)
                            if m and (hour is not None or ":" in s or m.group(2)):
                                shift = {"今天": 0, "明天": 1, "后天": 2, "大后天": 3}[m.group(1)]
                                base = store.now() + timedelta(days=shift)
                                period = m.group(2) or ""
                                hh = hour if hour is not None else (9 if period in ("", "上午", "早上", "凌晨") else 14)
                                dt = base.replace(hour=hh % 24, minute=(minute or 0), second=0, microsecond=0)
                                when = self._iso(dt)
                                notes.append("识别为单次任务 %s %02d:%02d" % (m.group(1), hh % 24, minute or 0))
                                time_spans.append(m.group(0))
        if cron is None and when is None:
            interval = None
        suggestion_name = s
        for span in time_spans:
            suggestion_name = suggestion_name.replace(str(span), " ")
        suggestion_name = re.sub(r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*([0-9]{1,2}|[零一二两三四五六七八九十]{1,3})\s*点\s*(半|一刻|[零一二两三四五六七八九十]{1,3}分)?",
                                 " ", suggestion_name)
        suggestion_name = re.sub(r"[01]?\d:[0-5]\d", " ", suggestion_name)
        # "下班前"这类口语时间词也要从事项名里剥掉
        suggestion_name = re.sub(r"下班\s*(?:前|之前)?", " ", suggestion_name)
        suggestion_name = re.sub(r"(凌晨|早上|上午|中午|下午|傍晚|晚上)\s*", " ", suggestion_name)
        suggestion_name = re.sub(r"^(记得|别忘了|提醒我|帮我|要|将|于|在|前|，|,|。|！|！|\s)+", "", suggestion_name)
        suggestion_name = re.sub(r"(记得|别忘了|提醒我)\s*", "", suggestion_name)
        suggestion_name = re.sub(r"[，,。;；\s]+", " ", suggestion_name).strip()
        if not suggestion_name:
            return {"ok": False, "reason": "识别到时间但没认出事项，请补一句要做什么",
                    "manual_steps": ["示例：'每周五 17:00 提交周报'"]}
        suggestion["name"] = suggestion_name
        if cron:
            suggestion["cron"] = cron
        elif when:
            suggestion["when"] = when
        parsed = self.parse_cron(cron) if cron else None
        confidence = 0.9 if (cron or when) else 0.5
        out = {"ok": True, "suggestion": suggestion, "confidence": confidence,
               "read": ("建议调度：%s" % (parsed["human"] if parsed and parsed["valid"] else when or "未识别")) +
                       "；事项：%s" % suggestion_name}
        if notes:
            out["note"] = "；".join(notes)
        return out

    def export_cron_line(self):
        root = str(config.PKG_ROOT)
        line = ("*/5 * * * * cd '%s' && python -c \"from scripts.task_scheduler import TaskScheduler; "
                "TaskScheduler().tick()\"  # 珅府定时任务：外部调度器每 5 分钟敲一次 tick()" % root)
        task_lines = []
        for t in self._load():
            if t.get("status") != "active":
                continue
            sch = t.get("schedule") or {}
            if sch.get("type") == "cron":
                task_lines.append("%s # 任务：%s（%s）" % (sch["cron"], t["name"], t["task_id"]))
            elif sch.get("type") == "interval":
                task_lines.append("*/%d * * * * # 任务：%s（%s，间隔 %d 分钟）"
                                  % (sch["interval_minutes"], t["name"], t["task_id"], sch["interval_minutes"]))
            else:
                task_lines.append("# 单次任务：%s @ %s（%s）" % (t["name"], sch.get("when"), t["task_id"]))
        return {"ok": True, "cron_line": line, "task_lines": task_lines,
                "note": "tick 幂等：调度频率可低于任务频率，不会重复触发",
                "text": "\n".join([line] + task_lines)}
