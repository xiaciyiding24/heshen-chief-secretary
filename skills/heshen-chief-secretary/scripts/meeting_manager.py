# -*- coding: utf-8 -*-
"""会议全流程：预定、议程、主持、纪要、决议闭环。

边界说明
- 不接入任何真实日历/会议系统 API（平台无此凭证），本模块负责"把会安排明白"：
  冲突检测、时段建议、通知文案、提醒建议；实际发出由 mail_* 工具或人工完成。
- 纪要正文一律走正式书面语，不含任何人设腔调（双副笔纪律）。
- 语音转写由上层（对话或外部工具）提供文本，本模块只做结构化抽取，
  抽取结果标 `confidence`， owner / due 拿不准时返回 `needs_confirmation`。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import datetime as dt
import re

from . import config, store
from .store import CN_TZ

MEETINGS_FILE = "meetings.json"
ROOMS_FILE = "meeting_rooms.json"

DEFAULT_ROOMS = (
    {"room": "第一会议室", "capacity": 20, "equipment": ["投影", "白板", "视频会议终端"]},
    {"room": "第二会议室", "capacity": 10, "equipment": ["电视", "白板"]},
    {"room": "洽谈室", "capacity": 6, "equipment": ["电视"]},
)

# 议题时长配比：开场/主体讨论/决议/收尾
_AGENDA_SHAPE = (
    ("开场与议程确认", 0.06, "主持人"),
    ("上次会议决议落实情况", 0.12, "各责任人"),
    ("议题逐项讨论", 0.55, "议题汇报人"),
    ("决议与分工", 0.17, "主持人"),
    ("其他事项与散会", 0.10, "主持人"),
)

_DECISION_PATTERNS = (
    r"(?:会议决定|经(研究|讨论)?决定|一致通过|通过了|原则同意|同意|批准|作出如下决定|形成如下决议)",
    r"(?:确定|明确|要求)(?P<obj>[^。；]{6,60})",
)
_ACTION_PATTERNS = (
    r"(?:由|请|希望|责成)\s*(?P<owner>[\u4e00-\u9fa5]{2,4}(?:同志|总|经理|主任|处长|科长)?)\s*(?:牵头|负责|同志负责|落实|跟进|督办)?(?P<task>[^。；]{4,80})",
    r"(?P<owner>[\u4e00-\u9fa5]{2,4})(?:同志)?(要|须|应|需在)(?P<task>[^。；]{4,80})",
)
_DUE_PATTERNS = (    (r"(?P<y>20\d{2})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日?", "absolute"),
    (r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*(?:日|号)?(?:前|之前|以前)", "month_day"),
    (r"(?:本|这)?(?:周|星期)(?P<w>[一二三四五六日天])", "weekday"),
    (r"(?P<n>\d+)\s*(?:天|日|个工作日)(?:内|之?)?", "offset_days"),
    (r"(?P<n>\d+)\s*(?:个)?(?:月|周)(?:内|之?)", "offset_unit"),
    (r"(?:月底|月末|本月底|下个月初|年初)", "fuzzy"),
)

_STATUS_FLOW = ("draft", "scheduled", "confirmed", "in_progress", "done", "cancelled")
_ACTION_STATUS = ("pending", "in_progress", "done", "blocked", "cancelled")


def _parse_dt(value, default_hour=9, default_minute=0):
    """宽容解析会议时间，返回 aware datetime；解析不了返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=CN_TZ)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day, default_hour, default_minute, tzinfo=CN_TZ)
    text = str(value).strip().replace("／", "/").replace("：", ":")
    text = text.replace("年", "-").replace("月", "-").replace("日", "").replace("号", "")
    text = re.sub(r"\s+", " ", text)
    m = re.match(r"^(\d{4}-\d{1,2}-\d{1,2})(?:[ T](\d{1,2})(?::(\d{2}))?)?", text)
    if m:
        d = store.parse_date(m.group(1))
        if d:
            if m.group(2) is None:
                return dt.datetime(d.year, d.month, d.day, default_hour, default_minute, tzinfo=CN_TZ)
            hh = int(m.group(2))
            mm = int(m.group(3) or default_minute)
            if m.group(3) is None and hh > 23:  # "930" 之类当作 9:30
                hh, mm = int(str(hh)[:-1]), int(str(hh)[-2:])
            if hh <= 23 and mm <= 59:
                return dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=CN_TZ)
            return None
    d = store.parse_date(text)
    if d:
        return dt.datetime(d.year, d.month, d.day, default_hour, default_minute, tzinfo=CN_TZ)
    return None


def _fmt(value):
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value or "")


def _weekday_cn(value):
    return "周" + "一二三四五六日"[value.weekday()] if isinstance(value, dt.datetime) else ""


def _cn_num(n):
    n = int(n)
    if n <= 0:
        return "零"
    digits = "零一二三四五六七八九"
    if n < 10:
        return digits[n]
    if n < 20:
        return "十" + (digits[n % 10] if n % 10 else "")
    if n < 100:
        return digits[n // 10] + "十" + (digits[n % 10] if n % 10 else "")
    return str(n)


_OWNER_NOISE = ("牵头", "负责", "同志", "落实", "跟进", "督办", "组织", "立即", "尽快", "要", "须", "应")


def _clean_owner(raw, roster=None):
    """把 '由李四负责' 这类匹配结果收敛成人名；能对上花名册就用花名册写法。"""
    owner = str(raw or "").strip()
    for _ in range(3):
        for noise in _OWNER_NOISE:
            if owner.endswith(noise) and len(owner) > len(noise) + 1:
                owner = owner[: -len(noise)]
    if not owner:
        return None
    for name in (roster or []):
        if name and (name in owner or owner in name):
            return name
    return owner if len(owner) >= 2 else None


class MeetingManager(object):
    # ---------- 存储 ----------
    def _rows(self):
        data = store.read_json(MEETINGS_FILE, default=[])
        return data if isinstance(data, list) else []

    def _save(self, rows):
        store.write_json(MEETINGS_FILE, rows)

    def _find(self, meeting_id):
        rows = self._rows()
        for i, r in enumerate(rows):
            if r.get("id") == meeting_id:
                return rows, i
        return rows, -1

    def _rooms(self):
        custom = config.env_list("MEETING_ROOMS")
        if custom:
            out = []
            for item in custom:
                parts = [p.strip() for p in item.split("|")]
                out.append({
                    "room": parts[0],
                    "capacity": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 10,
                    "equipment": parts[2:] if len(parts) > 2 else [],
                })
            return out
        rooms = store.read_json(ROOMS_FILE, default=None)
        if isinstance(rooms, list) and rooms:
            return rooms
        return list(DEFAULT_ROOMS)

    # ---------- 一、会议预定 ----------
    def plan_meeting(self, topic, start=None, duration_min=60, attendees=None, room=None,
                     organizer=None, purpose=None, agenda=None, materials=None,
                     require_room=True, confirm=False, now=None):
        """排一场会：校验要素、查冲突、给时段建议、出通知草稿。不 confirm 不落库。"""
        topic = str(topic or "").strip()
        attendees = [str(a).strip() for a in (attendees or []) if str(a).strip()]
        if not topic:
            return {"ok": False, "reason": "缺少会议主题", "need": ["topic"],
                    "questions_to_ask": ["会议主题是什么？"]}
        missing = []
        if not attendees:
            missing.append("attendees")
        if not organizer:
            missing.append("organizer")
        if missing:
            return {"ok": False, "reason": "缺少必要要素", "need": missing,
                    "questions_to_ask": ["请补充：" + "、".join(
                        {"attendees": "参会人名单", "organizer": "组织者/主持人"}.get(m, m) for m in missing)]}

        start_dt = _parse_dt(start)
        try:
            duration = max(15, min(int(duration_min or 60), 480))
        except (TypeError, ValueError):
            duration = 60
        if start_dt is None:
            return {"ok": False, "reason": "会议时间未提供或无法识别", "need": ["start"],
                    "questions_to_ask": ["会议定在什么时候？例如 2026-10-08 09:30"],
                    "suggested_slots": self.suggest_slots(attendees=attendees, room=room,
                                                          duration_min=duration, now=now)}

        end_dt = start_dt + dt.timedelta(minutes=duration)
        conflicts = self._detect_conflicts(start_dt, end_dt, attendees, room, topic)
        rooms_info = self.pick_room(headcount=len(attendees) + 1, room=room)
        if require_room and not rooms_info.get("ok") and not room:
            conflicts.append({"type": "room", "detail": "未指定会议室且自动匹配失败",
                              "candidates": rooms_info.get("candidates", [])})

        meeting = {
            "id": store.new_id("mt"),
            "topic": topic,
            "start_at": _fmt(start_dt),
            "end_at": _fmt(end_dt),
            "duration_min": duration,
            "weekday": _weekday_cn(start_dt),
            "attendees": attendees,
            "organizer": organizer,
            "room": room or rooms_info.get("room"),
            "purpose": purpose,
            "agenda": agenda or [],
            "materials": materials or [],
            "status": "scheduled",
            "actions": [],
            "minutes": None,
            "created_at": store.now_iso(),
            "updated_at": store.now_iso(),
        }
        notice = self.invitation_draft(meeting=meeting)
        out = {
            "ok": True,
            "meeting": meeting,
            "conflicts": conflicts,
            "has_conflict": bool(conflicts),
            "suggested_slots": self.suggest_slots(duration_min=duration, avoid_start=start_dt,
                                                  attendees=attendees, room=room, now=now)
                                 if conflicts else [],
            "room_advice": rooms_info,
            "invitation_draft": notice,
            "reminder_suggestion": self._reminder_spec(meeting),
        }
        if confirm is False:
            out["confirm_required"] = True
            out["note"] = "要素齐备后传 confirm=True 正式登记；当前只做校验与草稿，未落库。"
            if conflicts:
                out["ok"] = True
                out["reason"] = "存在时间冲突，建议改期或调整参会人"
            return out
        rows = self._rows()
        rows.append(meeting)
        self._save(rows)
        out["confirm_required"] = False
        out["recorded"] = True
        return out

    def _detect_conflicts(self, start_dt, end_dt, attendees, room, topic, exclude_id=None):
        out = []
        for m in self._rows():
            if m.get("status") in ("cancelled", "done"):
                continue
            if exclude_id and m.get("id") == exclude_id:
                continue
            m_start = _parse_dt(m.get("start_at"))
            m_end = _parse_dt(m.get("end_at"))
            if not m_start or not m_end:
                continue
            if start_dt < m_end and m_start < end_dt:
                overlap_people = sorted(set(attendees) & {str(x) for x in (m.get("attendees") or [])})
                organizer_clash = str(m.get("organizer") or "") in {str(a) for a in attendees}
                if room and m.get("room") == room:
                    out.append({"type": "room", "meeting_id": m.get("id"), "topic": m.get("topic"),
                                "start_at": m.get("start_at"), "detail": "会议室已被占用"})
                if overlap_people or organizer_clash:
                    names = sorted(set(overlap_people) | ({m.get("organizer")} if organizer_clash else set()))
                    out.append({"type": "person", "meeting_id": m.get("id"), "topic": m.get("topic"),
                                "start_at": m.get("start_at"), "people": names,
                                "detail": "、".join(names) + " 在该时段已有安排"})
        return out

    def suggest_slots(self, attendees=None, room=None, duration_min=60, work_start="09:00",
                      work_end="18:00", days=5, count=5, avoid_start=None, now=None):
        """按工作时段给出空闲建议（避开已有会议、午休 12:00-13:30）。"""
        attendees = [str(a).strip() for a in (attendees or []) if str(a).strip()]
        try:
            duration = max(15, min(int(duration_min or 60), 480))
        except (TypeError, ValueError):
            duration = 60
        base = _parse_dt(now) or store.now()
        avoid = _parse_dt(avoid_start)
        if avoid_start not in (None, "") and avoid is None:
            return {"ok": False, "reason": "无法识别要避开的时间: %s" % str(avoid_start)[:40],
                    "need": ["avoid_start"],
                    "manual_steps": ["给日期（2026-10-05）或日期时间（2026-10-05 14:00）"]}
        sh, sm = self._hm(work_start, 9, 0)
        eh, em = self._hm(work_end, 18, 0)
        slots = []
        cursor = base.replace(hour=sh, minute=sm, second=0, microsecond=0)
        if cursor <= base:
            cursor += dt.timedelta(days=1)
        guard = 0
        while len(slots) < int(count) and guard < days * 20:
            guard += 1
            day_end = cursor.replace(hour=eh, minute=em, second=0, microsecond=0)
            while cursor <= day_end - dt.timedelta(minutes=duration) and len(slots) < int(count):
                end = cursor + dt.timedelta(minutes=duration)
                lunch = cursor.replace(hour=12, minute=0)
                lunch_end = cursor.replace(hour=13, minute=30)
                if not (cursor < lunch_end and lunch < end):
                    clashes = self._detect_conflicts(cursor, end, attendees, room, "", exclude_id=None)
                    if avoid and cursor.date() == avoid.date():
                        clashes.append({"type": "avoid"})
                    if not clashes:
                        slots.append({"start_at": _fmt(cursor), "end_at": _fmt(end),
                                      "weekday": _weekday_cn(cursor), "available_room": room})
                cursor = cursor + dt.timedelta(minutes=30)
            cursor = (cursor + dt.timedelta(days=1)).replace(hour=sh, minute=sm, second=0, microsecond=0)
        return slots

    @staticmethod
    def _hm(text, dh, dm):
        m = re.match(r"^(\d{1,2}):(\d{2})$", str(text or "").strip())
        return (int(m.group(1)), int(m.group(2))) if m else (dh, dm)

    @staticmethod
    def _agenda_rows(value):
        """议程统一收成对象数组：客户端发 ["听取安全汇报", …] 是常态。

        下游按 `a.get("title")` 取字段，字符串进来会把参数问题变成裸异常。
        """
        return store.object_rows(
            value, "agenda",
            example='{"title":"议题名","minutes":15,"owner":"承办人"}', accept_str="title")

    def _reminder_spec(self, meeting):
        """给出可直接交给 schedule_add_task 的提醒建议（会前一天 + 会前 15 分钟）。"""
        start = _parse_dt(meeting.get("start_at"))
        if not start:
            return []
        specs = []
        for lead, label in ((1440, "提前一天"), (60, "提前一小时"), (15, "会前十五分钟")):
            when = start - dt.timedelta(minutes=lead)
            if when <= store.now():
                continue
            specs.append({
                "label": label,
                "fire_at": _fmt(when),
                "task_spec": {
                    "name": "会议提醒：%s" % meeting.get("topic"),
                    "when": _fmt(when),
                    "priority": "high" if lead <= 60 else "normal",
                    "notes": "时间 %s，地点 %s，参会 %d 人" % (
                        meeting.get("start_at"), meeting.get("room") or "待定",
                        len(meeting.get("attendees") or [])),
                },
                "tool": "schedule_add_task",
            })
        return specs

    def invitation_draft(self, meeting=None, meeting_id=None, tone="formal", extra_note=None):
        """会议通知正文（正式书面语，无人设腔）。"""
        m = meeting or self._get_row(meeting_id)
        if not m:
            return {"ok": False, "reason": "会议不存在或参数缺失", "meeting_id": meeting_id}
        if isinstance(m, dict) and "topic" not in m:
            return {"ok": False, "reason": "会议记录不完整"}
        lines = []
        lines.append("关于召开%s的通知" % m["topic"])
        lines.append("")
        lines.append("各有关人员：")
        if m.get("purpose"):
            lines.append("　　%s" % m["purpose"])
        else:
            lines.append("　　经研究，定于近期召开专题会议，现将有关事项通知如下。")
        lines.append("")
        lines.append("　　一、会议时间：%s（%s），会约 %s 分钟" % (
            m.get("start_at"), m.get("weekday") or "", m.get("duration_min")))
        lines.append("　　二、会议地点：%s" % (m.get("room") or "待定"))
        lines.append("　　三、主 持 人：%s" % (m.get("organizer") or "待定"))
        lines.append("　　四、参会人员：%s" % ("、".join(m.get("attendees") or []) or "另行通知"))
        agenda = m.get("agenda") or []
        if agenda:
            lines.append("　　五、会议议程：")
            for i, item in enumerate(agenda, 1):
                if isinstance(item, dict):
                    lines.append("　　　　（%d）%s%s" % (
                        i, item.get("title") or item.get("item") or "",
                        "　[%s]" % item.get("owner") if item.get("owner") else ""))
                else:
                    lines.append("　　　　（%d）%s" % (i, item))
        else:
            lines.append("　　五、会议议程：详见会议材料")
        if m.get("materials"):
            lines.append("　　六、会议材料：%s" % "、".join(str(x) for x in m["materials"]))
        lines.append("　　%s请相关人员提前安排工作，准时出席；确不能参加者，须提前向%s请假并指定代理人。" % (
            "七、其他事项：" if m.get("materials") else "　　六、其他事项：",
            m.get("organizer") or "会议组织者"))
        if extra_note:
            lines.append("　　%s" % extra_note)
        lines.append("")
        lines.append("%s" % (m.get("organizer") or "会议组织者"))
        lines.append(store.now().strftime("%Y年%m月%d日"))
        return {"ok": True, "meeting_id": m.get("id"), "topic": m.get("topic"),
                "subject": "关于召开%s的通知" % m["topic"], "body": "\n".join(lines),
                "tone": tone, "channel_suggestion": "mail_send_email 或内部 OA"}

    def _get_row(self, meeting_id):
        if not meeting_id:
            return None
        _, i = self._find(meeting_id)
        return None if i < 0 else self._rows()[i]

    def book_room(self, room=None, headcount=None, equipment=None, update=False):
        """维护会议室台账。"""
        rooms = self._rooms()
        if room is None:
            return {"ok": True, "rooms": rooms, "count": len(rooms)}
        existing = next((r for r in rooms if r.get("room") == room), None)
        if existing and not update:
            return {"ok": False, "reason": "会议室已存在，如需修改请传 update=True", "room": existing}
        rec = existing or {"room": room}
        if headcount is not None:
            try:
                rec["capacity"] = int(headcount)
            except (TypeError, ValueError):
                return {"ok": False, "reason": "headcount 需为整数"}
        if equipment is not None:
            rec["equipment"] = [str(e).strip() for e in equipment if str(e).strip()]
        if not existing:
            rooms.append(rec)
        store.write_json(ROOMS_FILE, rooms)
        return {"ok": True, "action": "updated" if existing else "created", "room": rec,
                "total_rooms": len(rooms)}

    def pick_room(self, headcount=10, room=None, equipment=None):
        rooms = self._rooms()
        if room:
            hit = next((r for r in rooms if r.get("room") == room), None)
            if not hit:
                return {"ok": False, "reason": "指定会议室不在台账中", "requested": room,
                        "candidates": [r.get("room") for r in rooms]}
            fits = int(hit.get("capacity") or 0) >= int(headcount)
            return {"ok": True, "room": hit["room"], "capacity": hit.get("capacity"),
                    "headcount": headcount, "fits": fits,
                    "warning": None if fits else "容量 %s 小于应到 %s 人" % (hit.get("capacity"), headcount)}
        need = [str(e) for e in (equipment or []) if str(e)]
        cands = []
        for r in rooms:
            if int(r.get("capacity") or 0) < int(headcount):
                continue
            have = {str(x) for x in (r.get("equipment") or [])}
            if need and not set(need) <= have:
                continue
            cands.append(r)
        if not cands:
            return {"ok": False, "reason": "无满足条件的会议室", "headcount": headcount,
                    "required_equipment": need,
                    "candidates": [{"room": r.get("room"), "capacity": r.get("capacity")} for r in rooms],
                    "manual_steps": ["调整人数分组或分批召开", "或联系行政加开场地"]}
        cands.sort(key=lambda r: int(r.get("capacity") or 0))
        best = cands[0]
        return {"ok": True, "room": best["room"], "capacity": best.get("capacity"),
                "headcount": headcount, "candidates": [c.get("room") for c in cands[:5]]}

    def update_meeting(self, meeting_id, **fields):
        rows, i = self._find(meeting_id)
        if i < 0:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id}
        allowed = ("topic", "duration_min", "room", "organizer", "purpose", "agenda",
                   "materials", "status", "notes")
        changed = {}
        for k in allowed:
            if k in fields and fields[k] is not None:
                value = fields[k]
                if k == "agenda":
                    value, ag_err = self._agenda_rows(value)
                    if ag_err:
                        return {"ok": False, "reason": ag_err, "need": ["agenda"]}
                rows[i][k] = value
                changed[k] = True
        if fields.get("start"):
            ns = _parse_dt(fields["start"])
            if not ns:
                return {"ok": False, "reason": "新的会议时间无法识别", "value": fields.get("start")}
            dur = int(rows[i].get("duration_min") or 60)
            rows[i]["start_at"] = _fmt(ns)
            rows[i]["end_at"] = _fmt(ns + dt.timedelta(minutes=dur))
            rows[i]["weekday"] = _weekday_cn(ns)
            changed["start_at"] = True
            rows[i]["conflict_check"] = self._detect_conflicts(
                ns, ns + dt.timedelta(minutes=dur),
                rows[i].get("attendees") or [], rows[i].get("room"),
                rows[i].get("topic") or "", exclude_id=meeting_id)
        if fields.get("attendees") is not None:
            rows[i]["attendees"] = [str(a).strip() for a in fields["attendees"] if str(a).strip()]
            changed["attendees"] = True
        if fields.get("status"):
            if fields["status"] not in _STATUS_FLOW:
                return {"ok": False, "reason": "状态取值非法", "allowed": list(_STATUS_FLOW)}
        rows[i]["updated_at"] = store.now_iso()
        self._save(rows)
        return {"ok": True, "meeting": rows[i], "changed": sorted(changed)}

    def cancel_meeting(self, meeting_id, reason=None, notify=None):
        rows, i = self._find(meeting_id)
        if i < 0:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id}
        if rows[i].get("status") == "cancelled":
            return {"ok": True, "already_cancelled": True, "meeting": rows[i]}
        pending = [a for a in (rows[i].get("actions") or []) if a.get("status") == "pending"]
        rows[i]["status"] = "cancelled"
        rows[i]["cancel_reason"] = reason or "未说明"
        rows[i]["updated_at"] = store.now_iso()
        self._save(rows)
        notice = None
        if notify:
            notice = {"subject": "关于取消%s的通知" % rows[i].get("topic"),
                      "body": "\n".join([
                          "各有关人员：",
                          "　　原定于 %s 在 %s 召开的《%s》，因%s，现予以取消。" % (
                              rows[i].get("start_at"), rows[i].get("room") or "待定",
                              rows[i].get("topic"), reason or "工作安排调整"),
                          "　　由此带来的不便，敬请谅解。相关议题将另行安排时间研究。",
                          "",
                          notify])}
        return {"ok": True, "meeting": rows[i], "notice_draft": notice,
                "pending_actions_warning": [{"count": len(pending), "ids": [p.get("id") for p in pending][:20]}]
                if pending else None,
                "manual_steps": ["已下发的会议通知需同步撤回或补发取消通知"]}

    def list_meetings(self, scope="upcoming", person=None, keyword=None,
                      start=None, end=None, limit=30):
        rows = self._rows()
        now = store.now()
        out = []
        for m in rows:
            st = _parse_dt(m.get("start_at"))
            if scope == "upcoming" and st and st < now.replace(hour=0, minute=0):
                continue
            if scope == "today" and (not st or st.date() != now.date()):
                continue
            if scope == "week":
                if not st or not (now.date() <= st.date() <= (now + dt.timedelta(days=7)).date()):
                    continue
            if scope == "past" and not (st and st < now):
                continue
            if scope == "open_minutes":
                if m.get("status") == "cancelled" or m.get("minutes"):
                    continue
            if person and person not in {str(x) for x in (m.get("attendees") or [])} \
                    and person != m.get("organizer"):
                continue
            if keyword and keyword not in str(m.get("topic", "")) + str(m.get("purpose", "")):
                continue
            if start and st and st < (_parse_dt(start) or st):
                continue
            if end and st and st > (_parse_dt(end) or st):
                continue
            out.append({
                "id": m.get("id"), "topic": m.get("topic"), "start_at": m.get("start_at"),
                "room": m.get("room"), "organizer": m.get("organizer"),
                "attendee_count": len(m.get("attendees") or []), "status": m.get("status"),
                "has_minutes": bool(m.get("minutes")),
                "action_summary": self._action_summary(m),
            })
        out.sort(key=lambda x: x.get("start_at") or "")
        return {"ok": True, "scope": scope, "count": len(out), "meetings": out[:int(limit or 30)],
                "truncated": len(out) > int(limit or 30)}

    @staticmethod
    def _action_summary(m):
        acts = m.get("actions") or []
        if not acts:
            return None
        today = store.now().date()
        overdue = 0
        for a in acts:
            if a.get("status") in ("done", "cancelled"):
                continue
            d = store.parse_date(a.get("due"))
            if d and d < today:
                overdue += 1
        return {"total": len(acts), "pending": sum(1 for a in acts if a.get("status") == "pending"),
                "done": sum(1 for a in acts if a.get("status") == "done"), "overdue": overdue}

    def get_meeting(self, meeting_id):
        m = self._get_row(meeting_id)
        if not m:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id,
                    "manual_steps": ["先用 meeting_list 确认会议编号"]}
        return {"ok": True, "meeting": m, "action_summary": self._action_summary(m)}

    def confirm_meeting(self, meeting_id, attendees_confirmed=None):
        rows, i = self._find(meeting_id)
        if i < 0:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id}
        rows[i]["status"] = "confirmed"
        if attendees_confirmed is not None:
            rows[i]["attendees_confirmed"] = [str(a).strip() for a in attendees_confirmed if str(a).strip()]
        rows[i]["confirmed_at"] = store.now_iso()
        rows[i]["updated_at"] = store.now_iso()
        self._save(rows)
        return {"ok": True, "meeting": rows[i]}

    # ---------- 二、议程与主持 ----------
    def generate_agenda(self, topic, duration_min=60, items=None, attendees=None,
                        purposes=None, save_to=None):
        """把会议拆成时间盒议程；未给 items 时用通用五段式。"""
        try:
            total = max(15, min(int(duration_min or 60), 480))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "duration_min 需为整数分钟"}
        people = [str(a).strip() for a in (attendees or []) if str(a).strip()]
        raw_items = items or []
        agenda = []
        if raw_items:
            cleaned = []
            for it in raw_items:
                if isinstance(it, dict):
                    cleaned.append(it)
                else:
                    cleaned.append({"title": str(it).strip()})
            share = max(3, int(total * 0.72 / max(1, len(cleaned))))
            head = {"title": "开场：说明会议目的与议事规则", "minutes": max(3, int(total * 0.06)),
                    "owner": (people[0] if people else "主持人"), "type": "opening"}
            agenda.append(head)
            for idx, it in enumerate(cleaned, 1):
                node = {"title": it.get("title") or it.get("item") or ("议题%d" % idx),
                        "minutes": int(it.get("minutes") or share),
                        "owner": it.get("owner") or "汇报人",
                        "expected_output": it.get("expected_output") or "形成结论或明确分歧点",
                        "type": "item"}
                if purposes:
                    node["purpose"] = purposes[idx - 1] if idx - 1 < len(purposes) else None
                agenda.append(node)
            tail_min = total - sum(a["minutes"] for a in agenda)
            if tail_min >= 5:
                agenda.append({"title": "决议与分工确认", "minutes": max(5, int(tail_min * 0.7)),
                               "owner": people[0] if people else "主持人",
                               "expected_output": "逐项明确责任人、完成时限", "type": "decision"})
                rest = total - sum(a["minutes"] for a in agenda)
                if rest > 0:
                    agenda.append({"title": "其他事项", "minutes": rest, "owner": "全体",
                                   "type": "closing"})
            else:
                agenda[-1]["minutes"] = max(3, agenda[-1]["minutes"] + tail_min)
        else:
            used = 0
            for name, ratio, owner in _AGENDA_SHAPE[:-1]:
                minutes = max(2, int(total * ratio))
                agenda.append({"title": name, "minutes": minutes, "owner": owner, "type": name})
                used += minutes
            agenda.append({"title": _AGENDA_SHAPE[-1][0], "minutes": max(2, total - used),
                           "owner": _AGENDA_SHAPE[-1][2], "type": "closing"})
        for i, a in enumerate(agenda, 1):
            a["seq"] = i
        warnings = []
        s = sum(a["minutes"] for a in agenda)
        if s != total:
            warnings.append("议程时长合计 %d 分钟，与会议总时长 %d 分钟不一致，已按合计值展示" % (s, total))
        if total < 20 and len(agenda) > 3:
            warnings.append("会议不足 20 分钟，建议议题不超过 2 项，否则难以形成决议")
        result = {"ok": True, "topic": topic, "total_min": total, "agenda": agenda,
                  "agenda_total_min": s, "warnings": warnings,
                  "tips": ["每项议题须有明确汇报人与预期结论", "决议要落到责任人和时限"]}
        if save_to:
            result["meeting_id"] = save_to
            updated = self.update_meeting(save_to, agenda=agenda)
            result["saved"] = updated.get("ok", False)
        return result

    def host_script(self, meeting_id=None, topic=None, agenda=None, organizer=None,
                    opening_note=None, style="简洁"):
        """主持词：开场、串场、控场提醒、收口。"""
        m = self._get_row(meeting_id) if meeting_id else None
        topic = topic or (m or {}).get("topic")
        if not topic:
            return {"ok": False, "reason": "缺少会议主题", "need": ["topic"]}
        ag, ag_err = self._agenda_rows(agenda or (m or {}).get("agenda"))
        if ag_err:
            return {"ok": False, "reason": ag_err, "need": ["agenda"],
                    "manual_steps": ['每项写成 {"title":"议题名","minutes":15,"owner":"承办人"}，'
                                     "或直接给议题名的数组"]}
        who = organizer or (m or {}).get("organizer") or "主持人"
        seg = []
        if opening_note:
            seg.append("　　今天会议的起因是：%s。" % opening_note)
        seg.append("　　一、开场")
        seg.append("　　同志们，现在开始开会。今天议定事项较多，时间按 %s 分钟控制，"
                   "请各位汇报简明扼要，重点讲问题、讲需要决策的事项。" % ((m or {}).get("duration_min") or 60))
        if ag:
            seg.append("　　议程共 %d 项：%s。" % (len(ag), "、".join(
                "%s（%s分钟）" % (a.get("title"), a.get("minutes")) for a in ag)))
        seg.append("　　二、逐项主持")
        for i, a in enumerate(ag, 1):
            seg.append("　　第%d项 %s。请%s汇报。" % (i, a.get("title"), a.get("owner") or "相关同志"))
            seg.append("　　　　——过渡语：这一项刚才讨论的要点是……议定如下……（现场填写）")
        seg.append("　　三、收口")
        seg.append("　　现在把今天的决定事项逐项复述一遍，请确认责任人和完成时限；"
                   "有不同意见现在提出。会后由 %s 整理纪要，当天发出。" % who)
        seg.append("　　四、控场提示")
        seg.append("　　（1）发言超时的处理：先记下要点，请其会后书面补充；")
        seg.append("　　（2）议题跑题：拉回本项预期结论；")
        seg.append("　　（3）僵持不下：转为个别沟通或下次会议专题研究，不当场硬定。")
        return {"ok": True, "topic": topic, "script": "\n".join(seg), "style": style,
                "attention": "主持词仅供口头使用，不得混入纪要正文"}

    # ---------- 三、纪要 ----------
    def extract_from_transcript(self, transcript, meeting_id=None, attendees=None,
                                base_date=None, speaker_hints=None):
        """从转写文本抽取决议、行动项、讨论要点。抽取结果需人工确认。"""
        text = str(transcript or "").strip()
        if len(text) < 20:
            return {"ok": False, "reason": "转写文本过短，无法可靠抽取", "input_len": len(text),
                    "manual_steps": ["请提供更完整的会议记录或转写文本"]}
        m = self._get_row(meeting_id) if meeting_id else {}
        m = m or {}
        base = _parse_dt(base_date) or _parse_dt(m.get("start_at")) or store.now()
        people = [str(a).strip() for a in (attendees or m.get("attendees") or []) if str(a).strip()]
        extra = [str(s).strip() for s in (speaker_hints or []) if str(s).strip()]
        roster = sorted({p for p in people + extra if p})

        sentences = re.split(r"(?<=[。；！\n])", text)
        sentences = [s.strip() for s in sentences if s and len(s.strip()) > 4]

        decisions = []
        for s in sentences:
            for pat in _DECISION_PATTERNS:
                if re.search(pat.replace("(?P<obj>", "("), s):
                    decisions.append({"text": s[:200], "evidence": s[:200],
                                      "confidence": 0.75 if "决定" in s or "通过" in s else 0.55})
                    break

        actions = []
        for s in sentences:
            for pat in _ACTION_PATTERNS:
                mm = re.search(pat, s)
                if not mm:
                    continue
                gd = mm.groupdict()
                owner = _clean_owner(gd.get("owner"), roster)
                task = (gd.get("task") or "").strip()
                if not task:
                    continue
                due, due_conf = self._extract_due(s, base)
                actions.append({"text": task[:160], "owner": owner, "due": due,
                                "due_confidence": due_conf, "evidence": s[:200],
                                "confidence": 0.8 if owner and due else 0.6 if owner or due else 0.45})

        actions = self._dedupe(actions, key=lambda a: (a.get("owner"), a.get("text")[:24]))
        decisions = self._dedupe(decisions, key=lambda a: a.get("text", "")[:24])

        speakers = {}
        for line in text.splitlines():
            sm = re.match(r"^\s*[【\[]?(.{1,8}?)[】\]]?\s*[:：]\s*(.+)$", line)
            if sm and len(sm.group(1)) <= 8 and " " not in sm.group(1):
                speakers.setdefault(sm.group(1).strip(), 0)
                speakers[sm.group(1).strip()] += 1
        discussion = [{"speaker": k, "mentions": v} for k, v in
                      sorted(speakers.items(), key=lambda kv: -kv[1])[:15]]

        unresolved = [s[:160] for s in sentences
                      if re.search(r"(再研究|另行|待定|没有结论|意见不一|还需要|尚未明确)", s)]

        needs = []
        if not decisions:
            needs.append("未识别到明确决议：请确认本次会议是否形成决定，或手工补充")
        for a in actions:
            if not a.get("owner"):
                needs.append("行动项缺少责任人：%s" % a.get("text", "")[:40])
            elif not a.get("due"):
                needs.append("行动项缺少完成时限：%s（责任人 %s）" % (a.get("text", "")[:30], a.get("owner")))
        return {"ok": True, "meeting_id": meeting_id, "input_len": len(text),
                "decisions": decisions, "action_items": actions,
                "speakers_detected": discussion, "unresolved_points": unresolved[:15],
                "roster_used": roster, "needs_confirmation": needs,
                "confidence_note": "抽取基于关键词与规则，非语义理解；请逐条核对后落库",
                "warning": "不得直接作为正式纪要发出"}

    @staticmethod
    def _extract_due(sentence, base):
        for pat, kind in _DUE_PATTERNS:
            m = re.search(pat, sentence)
            if not m:
                continue
            gd = m.groupdict()
            try:
                if kind == "absolute":
                    return dt.date(int(gd["y"]), int(gd["m"]), int(gd["d"])).isoformat(), 0.95
                if kind == "month_day":
                    d = dt.date(base.year, int(gd["m"]), int(gd["d"]))
                    if d < base.date():
                        d = dt.date(base.year + 1, int(gd["m"]), int(gd["d"]))
                    return d.isoformat(), 0.85
                if kind == "weekday":
                    idx = "一二三四五六日".find(gd["w"])
                    if idx < 0:
                        idx = 6
                    delta = (idx - base.weekday()) % 7 or 7
                    return (base + dt.timedelta(days=delta)).date().isoformat(), 0.75
                if kind == "offset_days":
                    n = int(gd["n"])
                    if "工作日" in sentence[max(0, m.start() - 2):m.end()]:
                        added, spans = 0, 0
                        while added < n:
                            spans += 1
                            if (base + dt.timedelta(days=spans)).weekday() < 5:
                                added += 1
                        return (base + dt.timedelta(days=spans)).date().isoformat(), 0.7
                    return (base + dt.timedelta(days=n)).date().isoformat(), 0.7
                if kind == "offset_unit":
                    n = int(gd["n"])
                    unit = "月" if "月" in sentence[m.start():m.end()] else "周"
                    days = 30 * n if unit == "月" else 7 * n
                    return (base + dt.timedelta(days=days)).date().isoformat(), 0.6
                if kind == "fuzzy":
                    word = m.group(0)
                    if "底" in word or "末" in word:
                        y, mth = base.year, base.month
                        if "下" in word:
                            mth += 1
                            if mth > 12:
                                mth, y = 1, y + 1
                        nxt = dt.date(y + (1 if mth == 12 else 0), 1 if mth == 12 else mth + 1, 1)
                        return (nxt - dt.timedelta(days=1)).isoformat(), 0.5
                    if "初" in word:
                        mth = base.month + (1 if "下" in word else 0)
                        y = base.year + (1 if mth > 12 else 0)
                        return dt.date(y, 1 if mth > 12 else mth, 5).isoformat(), 0.5
                    return (base + dt.timedelta(days=14)).date().isoformat(), 0.35
            except (ValueError, TypeError):
                continue
        return None, 0.0

    @staticmethod
    def _dedupe(items, key):
        seen = set()
        out = []
        for it in items:
            k = key(it)
            if k in seen:
                continue
            seen.add(k)
            out.append(it)
        return out

    def draft_minutes(self, meeting_id=None, topic=None, start=None, room=None, organizer=None,
                      attendees=None, absent=None, recorder=None, decisions=None,
                      discussion=None, action_items=None, agenda=None, materials=None,
                      save=False, summary=None, participants_detail=None):
        """生成正式《会议纪要》全文（无人设腔）。"""
        m = self._get_row(meeting_id) if meeting_id else {}
        m = m or {}
        topic = topic or m.get("topic")
        if not topic:
            return {"ok": False, "reason": "缺少会议主题", "need": ["topic"],
                    "questions_to_ask": ["会议主题是什么？"]}
        start_at = m.get("start_at") or _fmt(_parse_dt(start)) or "未记录"
        room = room or m.get("room") or "未记录"
        organizer = organizer or m.get("organizer") or "未记录"
        attendees = attendees if attendees is not None else (m.get("attendees") or [])
        decisions = decisions if decisions is not None else [
            d.get("text") for d in (m.get("minutes") or {}).get("decisions", [])]
        action_items = action_items if action_items is not None else (m.get("actions") or [])
        discussion = discussion if discussion is not None else (m.get("minutes") or {}).get("discussion", [])
        agenda, ag_err = self._agenda_rows(agenda or m.get("agenda"))
        if ag_err:
            return {"ok": False, "reason": ag_err, "need": ["agenda"]}
        doc_no = m.get("minutes_no") or ("%s〔%d〕%d 号" % (
            re.sub(r"[（(].*?[)）]", "", topic)[:8], store.now().year,
            len([x for x in self._rows() if x.get("minutes_no")]) + 1))

        lines = ["%s 会议纪要" % topic, "", "　　时间：%s" % start_at,
                 "　　地点：%s" % room,
                 "　　主持人：%s" % organizer,
                 "　　出席人：%s" % ("、".join(attendees) if attendees else "见签到表"),
                 "　　列席人：%s" % ("、".join(
                     [str(x) for x in (participants_detail or [])]) if participants_detail else "无"),
                 "　　缺席人：%s" % ("、".join(absent) if absent else "无"),
                 "　　记录人：%s" % (recorder or organizer), ""]
        if summary:
            lines.append("　　%s" % summary)
        else:
            if agenda:
                names = "、".join(str(a.get("title")) for a in agenda[:5])
                lines.append("　　会议听取了%s的相关汇报，逐项进行了研究，形成以下纪要。" % names)
            else:
                lines.append("　　会议围绕%s进行了研究，形成以下纪要。" % topic)
        lines.append("")
        if agenda or discussion:
            lines.append("　　一、会议讨论情况")
            if discussion:
                for i, d in enumerate(discussion, 1):
                    if isinstance(d, dict):
                        lines.append("　　　　（%d）%s%s：%s" % (
                            i, d.get("speaker") or "与会人员",
                            "指出" if d.get("stance") in (None, "指出") else d.get("stance"),
                            d.get("point") or d.get("text") or ""))
                    else:
                        lines.append("　　　　（%d）%s" % (i, d))
            else:
                for i, a in enumerate(agenda, 1):
                    lines.append("　　　　（%d）关于%s：%s" % (
                        i, a.get("title"), a.get("note") or "与会人员作了汇报和讨论"))
            lines.append("")
        lines.append("　　%s、会议决定事项" % ("二" if (agenda or discussion) else "一"))
        if decisions:
            for i, d in enumerate(decisions, 1):
                txt = d.get("text") if isinstance(d, dict) else str(d)
                lines.append("　　　　%d．%s" % (i, txt))
        else:
            lines.append("　　　　（本次未形成决定事项）")
            lines.append("")
            lines.append("　　　　提示：未形成决定事项的会议，建议补充讨论结论或明确下次研究安排。")
        idx = ("三" if (agenda or discussion) else "二")
        lines.append("")
        lines.append("　　%s、任务分工与时限" % idx)
        if action_items:
            lines.append("　　　　%s" % "序号｜事项｜责任人｜完成时限｜状态")
            for i, a in enumerate(action_items, 1):
                if isinstance(a, dict):
                    lines.append("　　　　%d．%s（责任人：%s；时限：%s；状态：%s）" % (
                        i, a.get("text") or a.get("title"), a.get("owner") or "待明确",
                        a.get("due") or "待明确", a.get("status") or "pending"))
                else:
                    lines.append("　　　　%d．%s" % (i, a))
        else:
            lines.append("　　　　无")
        tail = "四" if (agenda or discussion) else "三"
        lines.append("")
        lines.append("　　%s、其他" % tail)
        lines.append("　　　　本纪要自发出之日起执行，任务分工表由%s负责督办，落实情况于下次会议报告。"
                     % (m.get("organizer") or organizer))
        if materials:
            lines.append("　　　　附件：%s" % "、".join(str(x) for x in materials))
        lines.append("")
        lines.append("　　　　　　　　　　　　　　　　　　%s" % organizer)
        lines.append("　　　　　　　　　　　　　　　　　　%s" % store.now().strftime("%Y年%m月%d日"))
        body = "\n".join(lines)
        result = {"ok": True, "meeting_id": meeting_id, "title": "%s 会议纪要" % topic,
                  "doc_no": doc_no, "body": body, "char_count": len(body),
                  "sections": ["会议讨论情况", "会议决定事项", "任务分工与时限", "其他"],
                  "review_checklist": [
                      "核对出席人是否与实际签到一致",
                      "核对每条决定是否有对应责任人与时限",
                      "核对时限表述是否可验收（避免‘尽快’‘适时’）",
                      "涉及金额、人事、对外承诺的表述须经领导审定"]}
        if save:
            if not meeting_id:
                result["saved"] = False
                result["save_warning"] = "未提供 meeting_id，纪要文本已生成但未落库"
            else:
                rows, i = self._find(meeting_id)
                if i < 0:
                    result["saved"] = False
                    result["save_warning"] = "会议不存在，未落库"
                else:
                    rows[i]["minutes"] = {"body": body, "title": result["title"],
                                          "decisions": [{"text": d.get("text") if isinstance(d, dict) else str(d)}
                                                        for d in (decisions or [])],
                                          "discussion": discussion or [],
                                          "created_at": store.now_iso()}
                    rows[i]["minutes_no"] = doc_no
                    if rows[i].get("status") in ("scheduled", "confirmed", "in_progress"):
                        rows[i]["status"] = "done"
                    rows[i]["updated_at"] = store.now_iso()
                    self._save(rows)
                    result["saved"] = True
        return result

    def minutes_template(self, topic=None, style="标准"):
        topic = topic or "（会议主题）"
        return {"ok": True, "topic": topic, "style": style,
                "template": "\n".join([
                    "%s 会议纪要" % topic, "",
                    "时间：　　　　地点：　　　　主持人：　　　　记录人：",
                    "出席：", "列席：", "缺席及原因：", "",
                    "一、议题与汇报要点", "　　（一）……", "　　（二）……",
                    "二、会议决定事项", "　　1．决定……（责任部门／责任人）",
                    "三、任务分工与时限", "　　1．事项｜责任人｜完成时限｜验收标准",
                    "四、需要上级明确的事项", "　　……",
                    "", "　（主持人审签）　　　　年　　月　　日"]),
                "usage": "填完结构后调用 meeting_draft_minutes 生成正式文本"}

    def attach_actions(self, meeting_id, actions=None, decisions=None, replace=False):
        """把确认过的行动项/决议写入会议记录（可来自 extract_from_transcript 的人工修订结果）。"""
        rows, i = self._find(meeting_id)
        if i < 0:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id}
        added = []
        existing = rows[i].get("actions") or []
        for a in (actions or []):
            if isinstance(a, str):
                a = {"text": a}
            if not (a.get("text") or "").strip():
                continue
            rec = {"id": store.new_id("act"), "text": str(a["text"]).strip(),
                   "owner": a.get("owner"), "due": a.get("due") or a.get("deadline"),
                   "status": a.get("status") if a.get("status") in _ACTION_STATUS else "pending",
                   "acceptance": a.get("acceptance"), "source": a.get("source") or "会议",
                   "created_at": store.now_iso()}
            added.append(rec)
        rows[i]["actions"] = added if replace else (existing + added)
        if decisions is not None:
            mins = rows[i].get("minutes") or {}
            mins["decisions"] = [{"text": d.get("text") if isinstance(d, dict) else str(d)}
                                 for d in decisions]
            rows[i]["minutes"] = mins
        rows[i]["updated_at"] = store.now_iso()
        self._save(rows)
        missing = [a["id"] for a in added if not a.get("owner") or not a.get("due")]
        return {"ok": True, "meeting_id": meeting_id, "added": len(added),
                "total_actions": len(rows[i]["actions"]),
                "incomplete": missing,
                "note": "缺少责任人或时限的行动项建议补齐后再下发" if missing else None}

    def update_action(self, meeting_id, action_id, status=None, note=None, owner=None,
                      due=None, acceptance=None):
        rows, i = self._find(meeting_id)
        if i < 0:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id}
        acts = rows[i].get("actions") or []
        for j, a in enumerate(acts):
            if a.get("id") != action_id:
                continue
            if status:
                if status not in _ACTION_STATUS:
                    return {"ok": False, "reason": "状态非法", "allowed": list(_ACTION_STATUS)}
                a["status"] = status
            for k, v in (("owner", owner), ("due", due), ("note", note),
                         ("acceptance", acceptance)):
                if v is not None:
                    a[k] = v
            a["updated_at"] = store.now_iso()
            acts[j] = a
            rows[i]["actions"] = acts
            rows[i]["updated_at"] = store.now_iso()
            self._save(rows)
            return {"ok": True, "action": a, "history_appended": bool(note)}
        return {"ok": False, "reason": "行动项不存在", "action_id": action_id,
                "available": [a.get("id") for a in acts][:20]}

    def action_items(self, meeting_id=None, owner=None, status="open", overdue_only=False,
                     limit=100):
        rows = self._rows()
        today = store.now().date()
        out = []
        for m in rows:
            if meeting_id and m.get("id") != meeting_id:
                continue
            if m.get("status") == "cancelled":
                continue
            for a in (m.get("actions") or []):
                if status == "open" and a.get("status") in ("done", "cancelled"):
                    continue
                if status not in ("open", "all") and a.get("status") != status:
                    continue
                if owner and a.get("owner") != owner:
                    continue
                d = store.parse_date(a.get("due"))
                is_overdue = bool(d and d < today and a.get("status") not in ("done", "cancelled"))
                if overdue_only and not is_overdue:
                    continue
                out.append({"action_id": a.get("id"), "meeting_id": m.get("id"),
                            "meeting_topic": m.get("topic"), "meeting_date": m.get("start_at"),
                            "text": a.get("text"), "owner": a.get("owner"), "due": a.get("due"),
                            "status": a.get("status"), "overdue": is_overdue,
                            "days_overdue": (today - d).days if is_overdue else 0})
        out.sort(key=lambda x: (not x["overdue"], x.get("due") or "9999"))
        return {"ok": True, "count": len(out), "items": out[:int(limit or 100)],
                "overdue_count": sum(1 for x in out if x["overdue"]),
                "no_owner_count": sum(1 for x in out if not x.get("owner"))}

    def followup_report(self, meeting_id=None, as_of=None, audience="领导"):
        """决议落实情况汇总：可呈报的正式文本 + 结构化统计。"""
        items = self.action_items(meeting_id=meeting_id, status="all")["items"]
        if not items:
            return {"ok": True, "count": 0, "conclusion": "未找到需跟踪的行动项",
                    "note": "该会议尚未登记行动项，或会议不存在",
                    "manual_steps": ["先用 meeting_extract 抽取，再用 meeting_attach_actions 落库"]}
        done = [x for x in items if x["status"] == "done"]
        overdue = [x for x in items if x["overdue"]]
        blocked = [x for x in items if x["status"] == "blocked"]
        pending = [x for x in items if x["status"] in ("pending", "in_progress")]
        rate = round(100.0 * len(done) / len(items), 1) if items else 0.0
        lines = ["会议决议落实情况报告", ""]
        lines.append("　　截至 %s，纳入跟踪的事项共 %d 项，已完成 %d 项，办理中 %d 项，"
                     "受阻 %d 项，逾期 %d 项，完成率 %s%%。" % (
                         _fmt(_parse_dt(as_of) or store.now()), len(items), len(done),
                         len(pending), len(blocked), len(overdue), rate))
        if done:
            lines.append("　　一、已完成事项")
            for i, x in enumerate(done, 1):
                lines.append("　　　　%d．%s（%s，责任人 %s，原时限 %s）" % (
                    i, x.get("text"), x.get("meeting_topic"), x.get("owner") or "待明确",
                    x.get("due") or "未设定"))
        if pending:
            lines.append("　　%s、正在办理事项" % ("二" if done else "一"))
            for i, x in enumerate(pending, 1):
                lines.append("　　　　%d．%s（责任人 %s；时限 %s；状态 %s）" % (
                    i, x.get("text"), x.get("owner") or "待明确", x.get("due") or "未设定",
                    "办理中" if x["status"] == "in_progress" else "尚未启动"))
        if overdue:
            lines.append("　　%s、逾期及原因" % ("三" if done or pending else "一"))
            for i, x in enumerate(overdue, 1):
                lines.append("　　　　%d．%s 已逾期 %d 天（责任人 %s），需说明原因和新的完成时限" % (
                    i, x.get("text"), x.get("days_overdue"), x.get("owner") or "待明确"))
        if blocked:
            lines.append("　　%s、需要协调解决的事项" % ("四" if (done or pending or overdue) else "一"))
            for i, x in enumerate(blocked, 1):
                lines.append("　　　　%d．%s（受阻，需 %s 协调）" % (
                    i, x.get("text"), x.get("owner") or "上级"))
        lines.append("")
        lines.append("　　下一步：逾期与受阻事项由责任人于 3 个工作日内书面说明，"
                     "办理情况纳入下次会前报告。")
        no_owner = sum(1 for x in items if not x.get("owner"))
        risk_flags = []
        if rate < 50:
            risk_flags.append("完成率低于 50%，建议专题督办")
        if no_owner:
            risk_flags.append("存在无责任人事项 %d 项" % no_owner)
        return {"ok": True, "total": len(items), "done": len(done), "pending": len(pending),
                "overdue": len(overdue), "blocked": len(blocked), "completion_rate": rate,
                "body": "\n".join(lines), "audience": audience,
                "risk_flags": risk_flags}

    def export_minutes(self, meeting_id, output_dir, format="md", include_actions=True):
        """导出纪要到用户指定目录（禁止写包目录）。"""
        from pathlib import Path
        m = self._get_row(meeting_id)
        if not m:
            return {"ok": False, "reason": "会议不存在", "meeting_id": meeting_id}
        mins = m.get("minutes") or {}
        if not mins.get("body"):
            return {"ok": False, "reason": "该会议尚无纪要正文", "meeting_id": meeting_id,
                    "manual_steps": ["先调用 meeting_draft_minutes 并传 save=True"]}
        fmt = str(format or "md").lower().lstrip(".")
        if fmt not in ("md", "markdown", "txt", "csv"):
            return {"ok": False, "reason": "暂不支持该导出格式", "format": fmt,
                    "supported": ["md", "txt", "csv"],
                    "manual_steps": ["需要 docx/pptx 请用 deck_docx 或 deck_pptx（只写用户目录）"]}
        if fmt == "csv" and not (m.get("actions") or []):
            return {"ok": False, "reason": "无行动项，不生成空 CSV"}
        out, bad = config.writable_dir(output_dir, create=True)
        if bad:
            return {"ok": False, "reason": bad, "output_dir": str(output_dir),
                    "manual_steps": ["例如 output_dir=D:/会议纪要/2026-10"]}
        safe = re.sub(r"[\\/:*?\"<>|]", "_", str(m.get("topic") or "会议纪要"))[:60]
        if fmt in ("md", "markdown", "txt"):
            suffix = ".md" if fmt != "txt" else ".txt"
            p = out / ("%s%s%s" % (m.get("start_at", "").split(" ")[0] or "", "_", safe + suffix))
            text = mins["body"]
            if include_actions:
                acts = m.get("actions") or []
                if acts:
                    text += "\n\n附：任务分工表\n\n| 序号 | 事项 | 责任人 | 完成时限 | 状态 |\n|---|---|---|---|---|\n"
                    for i, a in enumerate(acts, 1):
                        text += "| %d | %s | %s | %s | %s |\n" % (
                            i, str(a.get("text", "")).replace("|", "｜"),
                            a.get("owner") or "待明确", a.get("due") or "待明确",
                            a.get("status") or "pending")
            p.write_text(text, encoding="utf-8")
        elif fmt == "csv":
            acts = m.get("actions") or []
            rows = [{"序号": i, "事项": a.get("text"), "责任人": a.get("owner") or "待明确",
                     "完成时限": a.get("due") or "待明确", "状态": a.get("status") or "pending",
                     "验收标准": a.get("acceptance") or "", "来源会议": m.get("topic")}
                    for i, a in enumerate(acts, 1)]
            p = out / ("%s_任务分工表.csv" % safe)
            p.write_text(store.to_csv(rows), encoding="utf-8")
        return {"ok": True, "path": str(p), "format": fmt, "meeting_id": meeting_id,
                "bytes": p.stat().st_size}

    # ---------- 四、周期性会议 ----------
    def recurring_plan(self, topic, weekday="一", hour=9, minute=0, duration_min=60,
                       attendees=None, room=None, organizer=None, weeks=4):
        """生成未来若干周的例会安排建议（含每场的登记参数，便于批量 confirm）。"""
        names = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
        wd = names.get(str(weekday or "一").strip(), 0)
        base = store.now()
        cursor = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        while cursor.weekday() != wd or cursor <= base:
            cursor += dt.timedelta(days=1)
        items = []
        for w in range(max(1, min(int(weeks or 4), 52))):
            st = cursor + dt.timedelta(days=7 * w)
            items.append({"seq": w + 1, "start_at": _fmt(st), "weekday": _weekday_cn(st),
                          "topic": "%s（第%d次）" % (topic, w + 1),
                          "plan_args": {"topic": "%s（第%d次）" % (topic, w + 1),
                                        "start": _fmt(st), "duration_min": duration_min,
                                        "attendees": attendees or [], "room": room,
                                        "organizer": organizer}})
        return {"ok": True, "pattern": "每周%s %02d:%02d" % ("一二三四五六日"[wd], hour, minute),
                "occurrences": items,
                "cron_suggestion": {"cron": "%d %d * * %d" % (minute, hour, (wd + 1) % 7),
                                    "note": "可用 schedule_add 挂 cron 做会前提醒；"
                                            "实际每场会议仍需逐次 meeting_plan 登记"},
                "manual_steps": ["如需节假日顺延，请在登记时人工调整当次时间"]}
