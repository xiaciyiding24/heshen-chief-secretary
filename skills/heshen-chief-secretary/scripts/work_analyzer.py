# -*- coding: utf-8 -*-
"""工作分析与任务分派：把一件事拆明白、排明白、交出去、收回来。

分工原则
- 本模块只做"分析与建议"，用人和考核的判断权在用户；分派结果标 `needs_confirmation`。
- 选人只看事项匹配、在办负荷、既往完成质量，禁止以性别、年龄、婚育、地域、学历出身为依据。
- 布置工作的文本一律正式书面语，不含人设腔（双副笔纪律）。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import datetime as dt
import re

from . import store
from .store import CN_TZ

TASKS_FILE = "work_tasks.json"

# 事项类型模板：识别关键词 → 拆解骨架
TASK_TYPES = (
    {"type": "公文撰写", "keys": ("通知", "报告", "讲话", "总结", "汇报", "请示", "函", "纪要", "方案", "制度"),
     "steps": ["明确文种与用途、报送对象", "收集依据（上级文件、数据、事实材料）", "拟制提纲并与交办人确认口径",
               "起草正文", "校对（数字、人名、职务、引用文件全称）", "送审签发", "分发归档"],
     "deliverable": "定稿文件（含签发要素）",
     "risks": ["引用文件或数据口径过期", "领导称谓与排序有误", "数字与报表不一致"],
     "acceptance": ["要素完整、口径与交办要求一致", "数据可追溯", "通过校对与送审"],
     "effort_hours": 6},
    {"type": "数据分析", "keys": ("分析", "统计", "测算", "指标", "同比", "环比", "报表", "经营", "数据"),
     "steps": ["确认分析问题与决策用途", "确定数据来源与口径", "取数并校验完整性",
               "计算指标与趋势", "形成结论与建议", "图表化呈现", "复核口径与结论的对应关系"],
     "deliverable": "分析报告 + 数据底表",
     "risks": ["口径不统一导致结论失真", "样本期不可比", "只罗列数据不给结论"],
     "acceptance": ["口径写明", "结论可被底表复算", "给出可执行建议"],
     "effort_hours": 10},
    {"type": "会议组织", "keys": ("会议", "开会", "座谈", "研讨", "班子会", "动员会", "调度会", "培训"),
     "steps": ["确定会议目的、参会范围、时间地点", "发通知并收齐回执", "准备材料与议程",
               "会场与设备检查", "主持会议并记录", "形成纪要", "行动项跟踪"],
     "deliverable": "会议通知 + 议程 + 纪要 + 任务分工表",
     "risks": ["关键人员时间冲突", "材料未提前送达", "决议无人跟踪"],
     "acceptance": ["通知按时发出", "纪要当天出", "行动项有责任人及时限"],
     "effort_hours": 8},
    {"type": "招标采购", "keys": ("招标", "投标", "采购", "标书", "比价", "供应商", "询价"),
     "steps": ["研读招标/采购要求", "拆解资格与评分条款", "准备响应材料与佐证",
               "内部合规审查", "装订/上传并按时递交", "开标记录与复盘"],
     "deliverable": "投标文件 + 逐条应答核对表",
     "risks": ["资格条款漏项导致废标", "递交超时", "串围标等合规红线"],
     "acceptance": ["逐条应答无遗漏", "签字盖章齐备", "按时递交并有回执"],
     "effort_hours": 24},
    {"type": "财务事项", "keys": ("报销", "付款", "税", "预算", "资金", "对账", "审计", "发票"),
     "steps": ["明确事项所属科目与期间", "收集原始凭证", "编制分录或报表",
               "复核金额与凭证匹配", "走审批流", "归档并留痕"],
     "deliverable": "凭证 + 台账 + 审批记录",
     "risks": ["凭证不全", "跨期入账", "金额与流水不符"],
     "acceptance": ["借贷平衡、账证一致", "审批链完整", "可出稽核底稿"],
     "effort_hours": 8},
    {"type": "人事管理", "keys": ("招聘", "考核", "培训", "入职", "离职", "调岗", "人员", "梯队"),
     "steps": ["明确用人需求与岗位职责", "拟定标准（客观、可验证）", "组织评价并留存事实依据",
               "集体研究或按权限决策", "反馈与改进计划", "资料归档"],
     "deliverable": "岗位说明 / 考核结论 / 培养计划",
     "risks": ["评价标准含主观或歧视性因素", "缺少事实依据", "程序不合规"],
     "acceptance": ["标准客观公开", "结论有事实支撑", "程序留痕"],
     "effort_hours": 12},
    {"type": "调研信息", "keys": ("调研", "了解", "收集", "政策", "信息", "情报", "走访", "对标", "竞品"),
     "steps": ["界定问题与信息边界", "列出权威来源清单", "采集并标注出处",
               "交叉验证关键事实", "归纳结论与不确定项", "形成呈报材料"],
     "deliverable": "信息简报 / 调研报告（含出处）",
     "risks": ["单一来源未核实", "把传闻当事实", "只有材料没有判断"],
     "acceptance": ["关键事实有出处", "区分已核实与待核实", "给出倾向性判断"],
     "effort_hours": 10},
    {"type": "推进协调", "keys": ("协调", "沟通", "对接", "督办", "落实", "推进", "配合", "整改"),
     "steps": ["列出相关方与各自关切", "明确共同目标与分工", "约定节点与反馈方式",
               "过程留痕（函件/纪要）", "障碍升级", "闭环确认"],
     "deliverable": "协调方案 + 往来函件 + 进度台账",
     "risks": ["口头约定无留痕", "问题只在平级之间打转", "无人拍板"],
     "acceptance": ["分工与节点书面确认", "阻塞事项已升级", "结果可验证"],
     "effort_hours": 8},
)

DEFAULT_TYPE = {"type": "综合事务", "keys": (),
                "steps": ["弄清交办目的与验收口径", "列出所需材料与配合方", "拟定工作方案",
                          "执行并按节点回报", "自检", "呈报"],
                "deliverable": "交办成果", "risks": ["要求理解偏差", "中途口径变化"],
                "acceptance": ["与交办要求逐条对应", "成果可交付"], "effort_hours": 6}

_URGENT_KEYS = ("今天", "明天", "尽快", "立即", "紧急", "加急", "马上", "小时内", "截止", "务必",
                "本周内", "明早", "下班前")
_NEGATED_URGENT = ("不急", "不必急于", "不用赶")
_IMPORTANT_KEYS = ("领导", "上级", "考核", "决策", "规划", "重要", "年度", "季度", "签约", "资金",
                   "安全", "合规", "人事", "招标", "报送")

_STATUS = ("pending", "accepted", "in_progress", "blocked", "submitted", "done", "cancelled")

# 排序口径：三种权重各有适用场景，写错名字过去会静默按默认跑、还把用户给的
# 错名字原样回显，看不出口径其实没生效。
_PRIOR_MODES = ("weighted", "eat_the_frog", "cost_first")
_PRIOR_MODE_ALIAS = {
    "默认": "weighted", "加权": "weighted", "四象限": "weighted", "balanced": "weighted",
    "青蛙": "eat_the_frog", "先啃硬骨头": "eat_the_frog", "先难后易": "eat_the_frog", "frog": "eat_the_frog",
    "性价比": "cost_first", "省力": "cost_first", "先易后难": "cost_first", "quick_win": "cost_first",
}
_DELEGATION_LEVELS = (
    {"level": 1, "name": "照办执行", "desc": "对方按既定方案做，遇偏离即请示"},
    {"level": 2, "name": "先议后办", "desc": "对方提方案，经确认后再执行"},
    {"level": 3, "name": "全权办理", "desc": "对方自主决策并事后报告，需明确底线与授权范围"},
)


def _parse_d(value):
    if isinstance(value, dt.date):
        return value
    return store.parse_date(value)


class WorkAnalyzer(object):
    def __init__(self, team=None):
        self._team = team

    # ---------- 存储 ----------
    def _rows(self):
        data = store.read_json(TASKS_FILE, default=[])
        return data if isinstance(data, list) else []

    def _save(self, rows):
        store.write_json(TASKS_FILE, rows)

    def _find(self, task_id):
        rows = self._rows()
        for i, r in enumerate(rows):
            if r.get("id") == task_id:
                return rows, i
        return rows, -1

    # ---------- 一、工作分析 ----------
    def classify(self, text):
        """识别事项类型、紧急重要象限与预估工时。"""
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "reason": "缺少工作描述", "questions_to_ask": ["需要分析的具体工作是什么？"]}
        best, hits = DEFAULT_TYPE, 0
        for t in TASK_TYPES:
            n = sum(1 for k in t["keys"] if k in text)
            if n > hits:
                best, hits = t, n
        urgent = any(k in text for k in _URGENT_KEYS) and not any(k in text for k in _NEGATED_URGENT)
        important = any(k in text for k in _IMPORTANT_KEYS) or hits > 0
        if urgent and important:
            quad, advice = "Q1 重要且紧急", "先做，但要在开始前提炼验收标准，避免返工"
        elif important:
            quad, advice = "Q2 重要不紧急", "安排整块时间做，这是最能出成果的一象限"
        elif urgent:
            quad, advice = "Q3 紧急不重要", "尽量授权或压缩流程，别占用 Q2 时间"
        else:
            quad, advice = "Q4 不紧急不重要", "考虑合并处理、延后或删除"
        hours = best["effort_hours"]
        if len(text) > 120:
            hours = int(hours * 1.3)
        return {"ok": True, "task_type": best["type"], "matched_keywords": hits,
                "quadrant": quad, "urgent": urgent, "important": important,
                "advice": advice, "estimated_hours": hours,
                "estimate_basis": "按类型基线 %d 小时调整，属指示性估算（indicative）" % best["effort_hours"],
                "confidence": "indicative",
                "deliverable_hint": best["deliverable"]}

    def decompose(self, task, objectives=None, deadline=None, constraints=None,
                  stakeholders=None, granularity="标准"):
        """把一件交办事项拆成工作包：目标、交付物、步骤、依赖、风险、验收、工时。"""
        info = self.classify(task)
        if not info.get("ok"):
            return info
        tpl = next((t for t in TASK_TYPES if t["type"] == info["task_type"]), DEFAULT_TYPE)
        steps = list(tpl["steps"])
        if granularity == "精简":
            steps = steps[:4]
        elif granularity == "详细":
            steps = steps + ["每一步设定完成标志", "预留半天缓冲应对口径变化"]
        total = float(info["estimated_hours"])
        per = round(total / max(1, len(steps)), 1)
        deps = []
        for kw, need in (("数据", "财务/业务口径数据"), ("上级", "上级来文或要求原文"),
                         ("审批", "有权审批人时间"), ("签字", "印章与签发权限"),
                         ("配合", "平级部门配合人"), ("供应商", "供应商或外部单位资料"),
                         ("预算", "预算额度与资金计划")):
            if kw in str(task):
                deps.append(need)
        out = {
            "ok": True,
            "task": str(task).strip(),
            "task_type": info["task_type"],
            "quadrant": info["quadrant"],
            "objective": (objectives or ["按要求形成可交付成果，并经交办人认可"]),
            "deliverables": [tpl["deliverable"]],
            "steps": [{"seq": i, "name": s, "estimated_hours": per,
                       "output": "该步完成的书面痕迹"} for i, s in enumerate(steps, 1)],
            "dependencies": sorted(set(deps)) or ["交办人确认可与口径"],
            "stakeholders": [str(s) for s in (stakeholders or []) if str(s).strip()],
            "constraints": [str(c) for c in (constraints or []) if str(c).strip()],
            "risks": [{"risk": r, "mitigation": self._mitigation(r)} for r in tpl["risks"]],
            "acceptance_criteria": list(tpl["acceptance"]),
            "estimated_hours": total,
            "milestones": self._milestones(total, deadline),
            "suggested_checkpoints": ["方案确认", "初稿评审", "终稿交付"],
            "confidence": "indicative",
            "note": "工时为指示性估算，实际按人员熟悉程度与资料齐备度浮动",
            "questions_to_ask": self._gap_questions(task, tpl),
        }
        return out

    @staticmethod
    def _mitigation(risk):
        mapping = (
            ("过期", "取文时核对文号与年份，标注版本"),
            ("口径", "开工前与交办人书面确认口径"),
            ("不一致", "交付前用同一底表复算全部数字"),
            ("废标", "逐条应答核对表，资格条款单列清单"),
            ("超时", "预留 20% 时间缓冲并提前半天完成"),
            ("红线", "涉及合规红线一律上报，不自行变通"),
            ("凭证", "先收齐全套原始凭证再入账"),
            ("依据", "每项结论对应一条事实材料"),
            ("留痕", "口头约定一律补书面确认"),
            ("无人", "把决策人写进分工表并约定时限"),
        )
        for k, v in mapping:
            if k in str(risk):
                return v
        return "在执行节点逐项检查，发现即上报"

    @staticmethod
    def _milestones(hours, deadline):
        d = _parse_d(deadline)
        if not d:
            return []
        days = max(1, (d - store.now().date()).days)
        marks = []
        for name, ratio in (("启动与资料齐备", 0.2), ("方案/提纲确认", 0.35),
                           ("初稿", 0.7), ("终稿自检", 0.9), ("交付", 1.0)):
            offset = min(days, max(1, int(round(days * ratio))))
            marks.append({"milestone": name, "target_date": (store.now().date()
                                                             + dt.timedelta(days=offset)).isoformat()})
        marks = [m for i, m in enumerate(marks) if i == 0 or m["target_date"] != marks[i - 1]["target_date"]]
        marks.append({"milestone": "交付截止", "target_date": d.isoformat(), "hours_budget": hours})
        return marks

    @staticmethod
    def _gap_questions(task, tpl):
        q = []
        if "什么时候" not in str(task) and not re.search(r"(今天|明天|本周|下周|月底|季度|\d+月\d+日|截止)", str(task)):
            q.append("这项工作的交付时点是什么？")
        if not re.search(r"(报告|通知|方案|表|文件|纪要|合同|材料|PPT|ppt)", str(task)):
            q.append("最终交付物是什么形态、交给谁？")
        if "标准" not in str(task) and "要求" not in str(task):
            q.append("验收标准由谁认定？")
        return q[:3]

    def prioritize(self, items, capacity_hours=None, mode="weighted"):
        """多件事排序：影响 × 紧急 × 时限倒推，配合容量给出今日/本周清单。"""
        raw = str(mode if mode is not None else "weighted").strip()
        key = _PRIOR_MODE_ALIAS.get(raw.lower()) or _PRIOR_MODE_ALIAS.get(raw) or raw.lower()
        if key not in _PRIOR_MODES:
            return {"ok": False, "reason": "没有这种排序口径： %r" % mode,
                    "need": ["mode"], "valid_modes": list(_PRIOR_MODES),
                    "valid_aliases": sorted(_PRIOR_MODE_ALIAS),
                    "manual_steps": ["weighted 四象限加权（默认）／eat_the_frog 先啃硬骨头／"
                                     "cost_first 先做省力高收益",
                                     "排序口径会直接改变今天先干哪件，猜不得"]}
        rows = []
        for it in (items or []):
            if isinstance(it, str):
                it = {"task": it}
            task = str(it.get("task") or it.get("text") or "").strip()
            if not task:
                continue
            c = self.classify(task)
            due = _parse_d(it.get("due") or it.get("deadline"))
            days_left = (due - store.now().date()).days if due else None
            urgency = it.get("urgency")
            if urgency is None:
                urgency = 9 if c.get("urgent") else 5
                if days_left is not None:
                    urgency = max(urgency, 10 - min(10, max(0, days_left)))
            importance = it.get("importance", 9 if c.get("important") else 5)
            effort = it.get("hours") or c.get("estimated_hours") or 6
            if key == "eat_the_frog":
                score = importance * 1.4 + urgency * 0.6 + effort * 0.05
            elif key == "cost_first":
                score = (importance * 1.0 + urgency * 1.0) / max(0.5, effort / 8.0)
            else:
                score = importance * 0.45 + urgency * 0.4 + min(10, effort / 3.0) * 0.15
            rows.append({"task": task, "score": round(score, 2), "urgency": urgency,
                         "importance": importance, "estimated_hours": effort,
                         "due": due.isoformat() if due else None,
                         "days_left": days_left, "quadrant": c.get("quadrant"),
                         "task_type": c.get("task_type"),
                         "warning": (None if days_left is None or days_left > 0
                                     else "已逾期 %d 天" % abs(days_left))})
        if not rows:
            return {"ok": False, "reason": "没有可排序的事项", "need": ["items"]}
        rows.sort(key=lambda r: -r["score"])
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        plan = []
        if capacity_hours:
            try:
                left = float(capacity_hours)
            except (TypeError, ValueError):
                left = None
            if left:
                for r in rows:
                    if r["estimated_hours"] <= left:
                        plan.append({"task": r["task"], "remaining_hours": round(left - r["estimated_hours"], 1)})
                        left -= r["estimated_hours"]
                    if left <= 0:
                        break
        return {"ok": True, "mode": key, "count": len(rows), "ranked": rows,
                "capacity_plan": plan or None,
                "deferred": [r["task"] for r in rows[5:]],
                "note": "评分为辅助判断，业务优先级以领导明确要求为准"}

    def delegation_advice(self, task, my_hours_left=None, team_available=None):
        """四象限授权判断：自办 / 授权 / 延后 / 不做。"""
        c = self.classify(task)
        if not c.get("ok"):
            return c
        score_q = c.get("quadrant", "")
        routine = bool(re.search(r"(收集|整理|录入|汇总|预约|通知|预订|订票|打印|报送模板|例行)", str(task)))
        must_self = bool(re.search(r"(审批|签发|决策|定密|对外承诺|谈判|人事处置|考核结果)", str(task)))
        q = score_q.split(" ")[0].strip() if score_q else ""
        if must_self:
            verdict, level = "自办", None
            reason = "涉及决策权、签字权或对外承诺，不能下放"
        elif routine:
            verdict, level = "授权", 1
            reason = "程序性事项，适合照办执行，把标准和时限讲清即可"
        elif q == "Q4":
            verdict, level = "延后或取消", None
            reason = "投入产出比低，建议合并处理或明确不做"
        elif q == "Q2":
            verdict, level = "授权", 2
            reason = "重要但不紧急，适合交给有成长空间的人，先议后办既保质量又带人"
        else:
            verdict, level = "自办", 2
            reason = "紧急且重要，若必须分出则采用先议后办并加密回报节点"
        out = {"ok": True, "task": str(task), "verdict": verdict,
               "quadrant": score_q, "reason": reason,
               "delegation_levels": list(_DELEGATION_LEVELS),
               "suggested_level": level,
               "control_points": ["明确交付标准与时限", "约定中间回报节点",
                                  "留下书面痕迹", "设定不可越界的底线（资金、对外承诺、合规）"],
               "risk_if_delegated": ["下属理解偏差 → 用验收标准对冲",
                                      "过程失控 → 用回报节点对冲",
                                      "越权承诺 → 用书面授权范围对冲"]}
        if my_hours_left is not None:
            try:
                if float(my_hours_left) < float(c.get("estimated_hours") or 0):
                    out["capacity_gap"] = True
                    out["note"] = "剩余工时 %s 小于预估 %s，建议授权或压缩范围" % (
                        my_hours_left, c.get("estimated_hours"))
            except (TypeError, ValueError):
                pass
        if team_available is not None:
            out["candidates_considered"] = int(team_available)
        return out

    # ---------- 二、布置工作 ----------
    def assign(self, task, assignee=None, due=None, brief=None, acceptance=None,
               checkpoints=None, priority="normal", owner=None, dependencies=None,
               estimated_hours=None, notify=False, record=True, context=None):
        """生成《任务交办单》并（可选）登记跟踪；notify 只出文案不自动发送。"""
        task = str(task or "").strip()
        if not task:
            return {"ok": False, "reason": "缺少任务内容", "need": ["task"]}
        if not assignee:
            return {"ok": False, "reason": "缺少承办人", "need": ["assignee"],
                    "questions_to_ask": ["交给谁承办？可先跑 work_select_assignee 按负荷选人"],
                    "manual_steps": ["work_load_board 查看各人在办负荷"]}
        due_d = _parse_d(due)
        if due and not due_d:
            return {"ok": False, "reason": "交付时限无法识别", "value": due,
                    "hint": "示例：2026-10-15 或 本周五"}
        d = self.decompose(task)
        rec = {
            "id": store.new_id("w"),
            "task": task,
            "assignee": str(assignee).strip(),
            "assigner": str(owner or "本人").strip(),
            "due": due_d.isoformat() if due_d else None,
            "brief": brief or (d.get("objective") or [""])[0],
            "acceptance": acceptance or d.get("acceptance_criteria") or [],
            "checkpoints": checkpoints or d.get("suggested_checkpoints") or [],
            "steps": d.get("steps"),
            "dependencies": dependencies or d.get("dependencies") or [],
            "priority": priority,
            "status": "pending",
            "progress": 0,
            "estimated_hours": estimated_hours or d.get("estimated_hours"),
            "log": [],
            "created_at": store.now_iso(),
            "context": context,
        }
        ticket = self.assignment_ticket(rec)
        result = {"ok": True, "task_record": rec, "assignment_ticket": ticket,
                  "decomposition": d,
                  "reminder_suggestion": self._task_reminders(rec),
                  "followup_advice": self._followup_advice(rec)}
        if record:
            rows = self._rows()
            rows.append(rec)
            self._save(rows)
            result["recorded"] = True
            if self._team is not None:
                try:
                    self._team.log_workload(rec["assignee"], rec["task"],
                                             hours=rec.get("estimated_hours"),
                                             note="任务交办 %s" % rec["id"])
                    result["workload_logged"] = True
                except Exception:  # 台账联动失败不影响分派本身
                    result["workload_logged"] = False
        if notify:
            result["notice"] = {"send": "blocked", "reason": "不自动外发，需人工或 mail_send_email 确认后发出",
                                "subject": "关于%s的办理要求" % rec["task"][:20],
                                "body": ticket["body"]}
        result["needs_confirmation"] = not acceptance
        if not acceptance:
            result["note"] = "验收标准取自事项类型模板，建议按本次实际要求改写后再下发"
        return result

    def assignment_ticket(self, record=None, task_id=None, style="正式"):
        """任务交办单文本：目标、要求、节点、回报方式、支持资源。"""
        rec = record or (self._get(task_id) if task_id else None)
        if not rec:
            return {"ok": False, "reason": "任务不存在或缺少参数"}
        due = rec.get("due") or "另行通知"
        cps = rec.get("checkpoints") or []
        acc = rec.get("acceptance") or []
        lines = ["工作交办单", ""]
        lines.append("　　交办人：%s　　承办人：%s　　交办时间：%s" % (
            rec.get("assigner") or "本人", rec.get("assignee"),
            str(rec.get("created_at") or store.now_iso())[:16].replace("T", " ")))
        lines.append("　　一、任务名称：%s" % rec.get("task"))
        if rec.get("brief"):
            lines.append("　　二、工作目的：%s" % rec["brief"])
        lines.append("　　%s、完成时限：%s" % ("三" if rec.get("brief") else "二", due))
        steps = rec.get("steps") or []
        if steps:
            lines.append("　　%s、工作路径（供参考，可结合实际调整）：" % ("四" if rec.get("brief") else "三"))
            for s in steps[:9]:
                lines.append("　　　　%d）%s" % (s.get("seq"), s.get("name")))
        if cps:
            lines.append("　　%s、回报节点：%s" % ("五", "；".join(str(c) for c in cps)))
        if rec.get("dependencies"):
            lines.append("　　%s、需要的支持与配合：%s" % ("六", "；".join(str(x) for x in rec["dependencies"])))
        lines.append("　　%s、验收标准：" % ("七" if rec.get("dependencies") else "六"))
        if acc:
            for i, a in enumerate(acc, 1):
                lines.append("　　　　%d．%s" % (i, a))
        else:
            lines.append("　　　　（待明确）")
        lines.append("　　%s、其他：执行中如遇口径变化或超出授权范围的事项，即时报告，不得自行变通。"
                     % ("八" if rec.get("dependencies") else "七"))
        body = "\n".join(lines)
        style_cn = str(style or "正式").strip()
        if style_cn in ("简洁", "精简", "简短", "brief", "simple", "短"):
            short = ["%s：%s" % (rec.get("assignee"), rec.get("task")),
                     "时限：%s" % due]
            if rec.get("brief"):
                short.append("目的：%s" % rec["brief"])
            if acc:
                short.append("验收：" + "；".join(str(a) for a in acc))
            if cps:
                short.append("节点：" + "；".join(str(c) for c in cps))
            if rec.get("dependencies"):
                short.append("需要支持：" + "；".join(str(x) for x in rec["dependencies"]))
            short.append("口径有变或超出授权，先报告再动手。")
            body = "\n".join(short)
            return {"ok": True, "task_id": rec.get("id"), "assignee": rec.get("assignee"),
                    "subject": "工作交办：%s" % str(rec.get("task"))[:24], "body": body,
                    "style": "简洁", "char_count": len(body), "channel": "即时通讯／口头交代后补文字",
                    "tone_check": "短句，无公文腔"}
        if style_cn not in ("正式", "formal", "公文"):
            body_note = "未识别的 style %r，已按正式公文体输出" % style
        else:
            body_note = None
        out = {"ok": True, "task_id": rec.get("id"), "assignee": rec.get("assignee"),
               "subject": "工作交办：%s" % str(rec.get("task"))[:24], "body": body,
               "style": "正式", "char_count": len(body), "channel": "内部 OA／邮件／当面递送",
               "tone_check": "正式书面语，无人设腔"}
        if body_note:
            out["note"] = body_note
            out["valid_styles"] = ["正式", "简洁"]
        return out

    @staticmethod
    def _task_reminders(rec):
        due = _parse_d(rec.get("due"))
        if not due:
            return []
        out = []
        for lead, label in ((2, "交办次日跟进"), (1, "到期前一天"), (0, "到期日")):
            when = due - dt.timedelta(days=lead)
            if label == "交办次日跟进":
                created = store.parse_date(rec.get("created_at"))
                if created and created >= when:
                    continue
            hour = 9 if label.endswith("前一天") or label == "到期日" else 10
            out.append({"label": label,
                        "task_spec": {"name": "任务跟进：%s" % str(rec.get("task"))[:20],
                                      "when": "%s %02d:00" % (when.isoformat(), hour),
                                      "priority": "high" if label == "到期日" else "normal",
                                      "notes": "承办人 %s，验收标准 %d 条" % (
                                          rec.get("assignee"), len(rec.get("acceptance") or []))},
                        "tool": "schedule_add_task"})
        return out

    @staticmethod
    def _followup_advice(rec):
        due = _parse_d(rec.get("due"))
        days = (due - store.now().date()).days if due else None
        if days is None:
            return {"advice": "未设定交付时限，建议补齐", "risk": "无时限任务最容易悬空"}
        if days < 0:
            return {"advice": "已逾期 %d 天，先问阻塞在哪，再定补救时限" % abs(days), "risk": "high"}
        if days == 0:
            return {"advice": "今日到期，上午确认进度，下午留出返工时间", "risk": "high"}
        if days <= 2:
            return {"advice": "临近期，检查是否已给出初稿", "risk": "medium"}
        return {"advice": "按回报节点跟进即可，不必每日催问", "risk": "low"}

    def _get(self, task_id):
        _, i = self._find(task_id)
        return None if i < 0 else self._rows()[i]

    def select_assignee(self, task, candidates=None, department=None, weights=None,
                       exclude=None, now=None):
        """按事项匹配 + 在办负荷 + 完成质量推荐承办人；只给建议，不替用户决定。"""
        c = self.classify(task)
        if not c.get("ok"):
            return c
        task_type = c.get("task_type")
        exclude = {str(x).strip() for x in (exclude or []) if str(x).strip()}
        names = [str(x).strip() for x in (candidates or []) if str(x).strip()]
        members = {}
        if self._team is not None:
            listed = self._team.list_members(department=department, status="active")
            for m in (listed.get("members") or []):
                nm = m.get("name")
                if nm and nm not in exclude:
                    members[nm] = m
            if not names:
                names = list(members.keys())
        if not names:
            return {"ok": False, "reason": "没有可选承办人",
                    "manual_steps": ["先用 team_upsert_member 维护成员台账，或直接传入 candidates"]}
        today = None if now in (None, "") else _parse_d(now)
        if now not in (None, "") and today is None:
            return {"ok": False, "reason": "无法识别判定时钟: %s" % str(now)[:30],
                    "need": ["now"], "manual_steps": ["给日期（2026-10-05），缺省按现在"]}
        today = today or store.now().date()
        load = {}
        behind = {}
        for r in self._rows():
            if r.get("status") in ("done", "cancelled"):
                continue
            who = r.get("assignee")
            hrs = float(r.get("estimated_hours") or 6)
            load[who] = load.get(who, 0) + hrs
            due = _parse_d(r.get("due"))
            if due and due < today:
                # 逾期未办结的事更占精力；不加倍计负荷，最该减负的人反而排名最高
                behind[who] = behind.get(who, 0) + hrs
        w = {"match": 0.4, "capacity": 0.35, "quality": 0.25}
        w.update(weights or {})
        scored = []
        for nm in names:
            if nm in exclude:
                continue
            m = members.get(nm) or {}
            skills = {str(s) for s in (m.get("skills") or [])}
            role = str(m.get("role") or "")
            match = 5.0
            if task_type in skills or task_type in role:
                match = 10.0
            elif any(k in task_type for k in (x[:2] for x in skills if x)):
                match = 8.0
            hours = load.get(nm, 0.0)
            overdue_hours = behind.get(nm, 0.0)
            capacity = max(0.0, 10.0 - min(10.0, (hours + overdue_hours) / 8.0 * 10.0))
            ratings = m.get("rating_history") or []
            quality = (sum(r.get("total", 0) for r in ratings if isinstance(r, dict)) /
                       max(1, len(ratings)) / 10.0) if ratings else 6.0
            score = match * w["match"] + capacity * w["capacity"] + quality * w["quality"]
            basis = ["事项类型匹配", "在办负荷", "既往完成质量"]
            if overdue_hours:
                basis.append("逾期未办结工时加倍计入负荷（判定时钟 %s）" % today.isoformat())
            scored.append({"name": nm, "score": round(score, 2), "task_type": task_type,
                           "match_score": match, "current_load_hours": round(hours, 1),
                           "overdue_load_hours": round(overdue_hours, 1),
                           "capacity_score": round(capacity, 1),
                           "quality_score": round(quality, 1),
                           "role": role or None,
                           "basis": basis})
        if not scored:
            return {"ok": False, "reason": "候选人在排除名单或台账中不可用"}
        scored.sort(key=lambda x: -x["score"])
        top = scored[0]
        caveats = []
        if top["current_load_hours"] >= 24:
            caveats.append("推荐对象在办工时已高，建议改派或延后其他事项")
        if top.get("overdue_load_hours"):
            caveats.append("推荐对象有逾期未办结事项（约 %s 工时），建议先清旧账再派新活"
                           % top["overdue_load_hours"])
        if len(scored) > 1 and scored[1]["score"] >= top["score"] - 0.5:
            caveats.append("前两名分差不明显，属可互换区间，宜结合本人专长判断")
        if not members:
            caveats.append("无成员台账数据，匹配与质量按中性值估计，仅反映在办负荷")
        return {"ok": True, "task_type": task_type, "estimated_hours": c.get("estimated_hours"),
                "recommended": top, "ranking": scored[:8], "weights": w,
                "caveats": caveats,
                "decision": "人选由用户确定；本结果仅为建议，不得作为考核或岗位安排依据",
                "protected_factors": "不以性别、年龄、婚育、地域、学历出身作为分派依据"}

    # ---------- 三、跟踪与闭环 ----------
    def track(self, assignee=None, status="open", keyword=None, include_done=False, limit=50):
        rows = self._rows()
        today = store.now().date()
        out = []
        for r in rows:
            st = r.get("status")
            if not include_done and st in ("done", "cancelled") and status == "open":
                continue
            if status not in ("open", "all") and st != status:
                continue
            if assignee and r.get("assignee") != assignee:
                continue
            if keyword and keyword not in str(r.get("task")):
                continue
            due = _parse_d(r.get("due"))
            overdue = bool(due and due < today and st not in ("done", "cancelled"))
            out.append({"id": r.get("id"), "task": r.get("task"), "assignee": r.get("assignee"),
                        "due": r.get("due"), "status": st, "progress": r.get("progress", 0),
                        "overdue": overdue,
                        "days_overdue": (today - due).days if overdue else 0,
                        "priority": r.get("priority"),
                        "estimated_hours": r.get("estimated_hours")})
        out.sort(key=lambda x: (not x["overdue"], x.get("due") or "9999", -x["progress"]))
        return {"ok": True, "count": len(out), "tasks": out[:int(limit or 50)],
                "overdue": sum(1 for x in out if x["overdue"]),
                "no_due": sum(1 for x in out if not x.get("due")),
                "by_assignee": self._group_by_assignee(out)}

    @staticmethod
    def _group_by_assignee(rows):
        g = {}
        for r in rows:
            k = r.get("assignee") or "未指派"
            b = g.setdefault(k, {"assignee": k, "count": 0, "overdue": 0, "hours": 0.0, "ids": []})
            b["count"] += 1
            b["overdue"] += 1 if r["overdue"] else 0
            b["hours"] += float(r.get("estimated_hours") or 0)
            b["ids"].append(r["id"])
        for b in g.values():
            b["hours"] = round(b["hours"], 1)
            b["ids"] = b["ids"][:20]
        return sorted(g.values(), key=lambda x: (-x["overdue"], -x["count"]))

    def load_board(self, department=None):
        """任务看板：按承办人汇总在办、逾期、负荷，用于布置工作前看盘子。"""
        board = self.track(status="open")
        rows = board.get("by_assignee") or []
        roster = {}
        team_extra = {}
        if self._team is not None:
            try:
                for nm in (self._team.list_members().get("members") or []):
                    roster[nm.get("name")] = nm
            except Exception:
                roster = {}
            try:
                wl = self._team.workload_analysis()
                for m in (wl.get("members") or []):
                    team_extra[m.get("name")] = m
            except Exception:
                team_extra = {}
        for b in rows:
            info = roster.get(b["assignee"]) or {}
            if info.get("department"):
                b["department"] = info["department"]
            if b["assignee"] in team_extra:
                b["team_workload"] = {k: team_extra[b["assignee"]].get(k)
                                      for k in ("task_count", "hours", "utilization")
                                      if k in team_extra[b["assignee"]]}
            b["suggestion"] = ("逾期项多，建议优先清障或改派" if b["overdue"] >= 2 else
                               "负荷偏高，新任务建议另择人选" if b["hours"] >= 32 else
                               "可承接新任务")
        dept = str(department).strip() if department else ""
        total_open = board.get("count")
        total_overdue = board.get("overdue")
        unknown_dept = []
        if dept:
            kept = []
            for b in rows:
                if b.get("department") == dept:
                    kept.append(b)
                elif not b.get("department"):
                    unknown_dept.append(b["assignee"])
            rows = kept
            # 过滤后必须重算：沿用全局汇总会让人以为这个部门还压着那么多活
            total_open = sum(int(b.get("count") or 0) for b in rows)
            total_overdue = sum(int(b.get("overdue") or 0) for b in rows)

        empty = []
        if self._team is not None and (rows or dept):
            busy = {b["assignee"] for b in rows}
            for nm in (self._team.list_members(status="active").get("members") or []):
                if dept and nm.get("department") != dept:
                    continue
                if nm.get("name") not in busy:
                    empty.append(nm.get("name"))

        note = "负荷数据来自任务台账，不等同于工作量考核结论"
        if dept:
            note = "已按部门 %s 过滤，汇总只含该部门；%s" % (dept, note)
        out = {"ok": True, "board": rows, "unassigned_members": [x for x in empty if x],
               "total_open": total_open, "total_overdue": total_overdue, "note": note}
        if dept:
            out["department"] = dept
        if unknown_dept:
            out["unknown_department"] = unknown_dept
        if dept and not rows:
            out["manual_steps"] = [
                "确认部门名与成员台账一致（team_upsert_member 可补 department）",
                "去掉 department 参数看全部门看板"]
        return out

    def update(self, task_id, status=None, progress=None, note=None, due=None,
                assignee=None, acceptance=None):
        rows, i = self._find(task_id)
        if i < 0:
            return {"ok": False, "reason": "任务不存在", "task_id": task_id,
                    "manual_steps": ["先跑 work_track 查任务编号"]}
        rec = rows[i]
        if status:
            if status not in _STATUS:
                return {"ok": False, "reason": "状态取值非法", "allowed": list(_STATUS)}
            rec["status"] = status
        if progress is not None:
            try:
                raw = int(progress)
            except (TypeError, ValueError):
                return {"ok": False, "reason": "progress 需为 0-100 整数", "value": progress}
            rec["progress"] = max(0, min(100, raw))
            if rec["progress"] != raw:
                rec["progress_clamped"] = True
        if due is not None:
            d = _parse_d(due)
            if not d:
                return {"ok": False, "reason": "时限无法识别", "value": due}
            rec["due"] = d.isoformat()
        if assignee:
            rec["assignee"] = str(assignee).strip()
        if acceptance is not None:
            rec["acceptance"] = [str(a).strip() for a in acceptance if str(a).strip()]
        if note:
            rec.setdefault("log", []).append({"ts": store.now_iso(), "note": str(note),
                                              "status": rec.get("status")})
        rec["updated_at"] = store.now_iso()
        rows[i] = rec
        self._save(rows)
        out = {"ok": True, "task": rec}
        if rec.get("status") == "done":
            out["next"] = "可用 work_review 做验收与复盘，并把结论并入周报"
        return out

    def chase_text(self, task_id, tone="提醒", channel="im"):
        """催办话术：先问阻塞、再确认时限，避免一味施压。"""
        rec = self._get(task_id)
        if not rec:
            return {"ok": False, "reason": "任务不存在", "task_id": task_id}
        due = _parse_d(rec.get("due"))
        overdue_days = (store.now().date() - due).days if due and due < store.now().date() else 0
        who = rec.get("assignee") or "承办人"
        if str(tone) == "提醒":
            body = ("%s：\n　　%s 交办的《%s》，时限 %s，现在到哪一步了？"
                    "如资料或协调上有困难，把需要的支持说清楚，我来想办法。"
                    "方便的话今天下班前给个进度。" % (who, rec.get("assigner") or "我",
                                                     rec.get("task"), rec.get("due") or "待定"))
        elif str(tone) == "严肃":
            head = ("现已逾期 %d 天" % overdue_days) if overdue_days > 0 else "已到约定时限"
            body = ("%s：\n　　《%s》约定时限为 %s，%s，至今未见进展反馈。"
                    "请于今日 17 时前书面说明：当前状态、逾期原因、新的完成时限及所需支持。"
                    "后续按节点逐项核销。" % (who, rec.get("task"), rec.get("due") or "待定", head))
        else:
            body = "%s：\n　　《%s》按期交付，已收到。按验收标准核对后同步结论。" % (
                who, rec.get("task"))
        return {"ok": True, "task_id": task_id, "assignee": who, "tone": tone,
                "overdue_days": overdue_days, "body": body, "channel": channel,
                "advice": "先解决阻塞再谈时限；涉及考核或处分的表述需人工确认",
                "requires_human_review": str(tone) == "严肃"}

    def review(self, task_id, outcome=None, criteria_results=None, quality_score=None,
               self_notes=None):
        """验收：逐条对照验收标准判定，不做主观整体评价。"""
        rec = self._get(task_id)
        if not rec:
            return {"ok": False, "reason": "任务不存在", "task_id": task_id}
        acc = rec.get("acceptance") or []
        results = []
        supplied = criteria_results or {}
        for i, a in enumerate(acc, 1):
            if isinstance(supplied, dict):
                verdict = supplied.get(a) or supplied.get(i) or "未体现"
            elif isinstance(supplied, list) and i <= len(supplied):
                verdict = supplied[i - 1]
            else:
                verdict = "未体现"
            results.append({"criterion": a, "verdict": verdict})
        passed = [r for r in results if str(r["verdict"]) in ("通过", "符合", "pass", "done")]
        failed = [r for r in results if str(r["verdict"]) in ("不通过", "不符合", "fail")]
        unknown = [r for r in results if r["verdict"] == "未体现"]
        if not acc:
            verdict = "无法判定"
            reason = "该任务未设定验收标准"
        elif failed:
            verdict = "未通过"
            reason = "有 %d 条标准未满足" % len(failed)
        elif unknown:
            verdict = "待补充证据"
            reason = "有 %d 条标准缺少核对结果" % len(unknown)
        elif len(passed) == len(acc):
            verdict = "通过"
            reason = "全部验收标准均满足"
        else:
            verdict = "部分通过"
            reason = "存在中间结论，需逐条明确"
        due = _parse_d(rec.get("due"))
        done_late = None
        if due:
            done_late = (store.now().date() - due).days
        out = {"ok": True, "task_id": task_id, "task": rec.get("task"),
               "assignee": rec.get("assignee"), "verdict": verdict, "reason": reason,
               "criteria_results": results,
               "timeliness": {"due": rec.get("due"), "days_vs_due": done_late,
                              "note": "按期/逾期天数仅作事实记录，不单独构成能力评价"},
               "quality_score": quality_score,
               "outcome": outcome,
               "next_actions": (["退回修改，附具体条款与改法"] if verdict == "未通过" else
                                ["补齐核对证据后重判" if verdict == "待补充证据" else
                                 "确认归档并在周报中记为闭环"])}
        rec["review"] = {"verdict": verdict, "reason": reason, "at": store.now_iso(),
                         "criteria_results": results, "outcome": outcome,
                         "self_notes": self_notes}
        if verdict == "通过":
            rec["status"] = "done"
        rows, i = self._find(task_id)
        if i >= 0:
            rows[i] = rec
            self._save(rows)
        return out

    def retrospective(self, task_id=None, period_days=7, audience="本人"):
        """复盘：目标—结果—偏差—原因—改进，数据来自任务台账与日志。"""
        since = store.now() - dt.timedelta(days=int(period_days or 7))
        rows = self._rows()
        scope = [r for r in rows
                 if _parse_d(r.get("created_at")) and since.date() <= _parse_d(r.get("created_at"))]
        if task_id:
            one = self._get(task_id)
            if not one:
                return {"ok": False, "reason": "任务不存在", "task_id": task_id}
            scope = [one]
        if not scope:
            return {"ok": True, "count": 0,
                    "conclusion": "该期间没有任务记录，建议先补齐台账",
                    "manual_steps": ["用 work_assign 登记交办事项"]}
        done = [r for r in scope if r.get("status") == "done"]
        overdue = [r for r in scope if r.get("status") not in ("done", "cancelled")
                   and _parse_d(r.get("due")) and _parse_d(r.get("due")) < store.now().date()]
        blocked = [r for r in scope if r.get("status") == "blocked"]
        rejected = [r for r in scope if (r.get("review") or {}).get("verdict") == "未通过"]
        hours = sum(float(r.get("estimated_hours") or 0) for r in scope)
        lines = ["工作复盘（%s 起 %d 天）" % (since.date().isoformat(), int(period_days or 7)), ""]
        lines.append("　　一、总体情况：交办 %d 项，闭环 %d 项，逾期 %d 项，受阻 %d 项，一次验收未通过 %d 项，"
                     "预估工时合计 %.1f 小时。" % (len(scope), len(done), len(overdue),
                                                  len(blocked), len(rejected), hours))
        lines.append("　　二、做得到的地方")
        lines.append("　　　　%s" % ("；".join(str(r.get("task"))[:18] for r in done[:5])
                                     if done else "本期暂无完全闭环事项"))
        if overdue or blocked:
            lines.append("　　三、偏差与原因（原因需承办人补充确认）")
            for r in (overdue + blocked)[:8]:
                lines.append("　　　　· %s｜承办 %s｜时限 %s｜状态 %s｜待说明原因" % (
                    str(r.get("task"))[:24], r.get("assignee"), r.get("due") or "未设",
                    r.get("status")))
        lines.append("　　四、改进措施")
        fixes = []
        if any(not r.get("due") for r in scope):
            fixes.append("交办时同步设定时限，杜绝无时限任务")
        if any(not r.get("acceptance") for r in scope):
            fixes.append("交办前把验收标准写清，减少返工")
        if rejected:
            fixes.append("增加中途回报节点，早期发现方向偏差")
        if len(overdue) > len(done):
            fixes.append("分派前先看负荷盘子，避免压给已在超负荷的人")
        if not fixes:
            fixes.append("保持现有节奏，重点做成果沉淀")
        for f in fixes:
            lines.append("　　　　· %s" % f)
        return {"ok": True, "count": len(scope), "done": len(done), "overdue": len(overdue),
                "blocked": len(blocked), "rejected": len(rejected),
                "estimated_hours": round(hours, 1), "improvements": fixes,
                "body": "\n".join(lines), "audience": audience,
                "confidence": "indicative",
                "caveat": "台账不完整则结论不完整；未采集承办人访谈，原因栏不作定论"}

    def daily_plan(self, date=None, capacity_hours=8, include_meetings=True):
        """生成当日工作安排：结合在办任务、会议与提醒。"""
        day = _parse_d(date) or store.now().date()
        rows = self.track(status="open").get("tasks") or []
        picked = []
        left = float(capacity_hours or 8)
        for r in sorted(rows, key=lambda x: (not x["overdue"], x.get("due") or "9999")):
            need = float(r.get("estimated_hours") or 4)
            if need > left and picked:
                continue
            picked.append({"id": r["id"], "task": r["task"], "assignee": r.get("assignee"),
                           "hours": need, "overdue": r["overdue"], "due": r.get("due")})
            left -= need
            if left <= 0:
                break
        meetings = []
        if include_meetings:
            try:
                from .meeting_manager import MeetingManager
                mm = MeetingManager()
                meetings = [m for m in (mm.list_meetings(scope="upcoming", limit=50).get("meetings") or [])
                            if _parse_d(str(m.get("start_at"))[:10]) == day]
            except Exception:
                meetings = []
        lines = ["工作安排（%s）" % day.isoformat(), ""]
        if meetings:
            lines.append("　　一、既定会议")
            for m in meetings:
                lines.append("　　　　· %s %s（%s）" % (m.get("start_at"), m.get("topic"),
                                                       m.get("room") or "地点待定"))
        lines.append("　　%s、待办安排" % ("二" if meetings else "一"))
        if picked:
            for i, p in enumerate(picked, 1):
                lines.append("　　　　%d．%s%s（承办 %s，预留 %.1f 小时）" % (
                    i, p["task"], "　【已逾期】" if p["overdue"] else "",
                    p.get("assignee") or "本人", p["hours"]))
        else:
            lines.append("　　　　（台账无在办事项）")
        deferred = [r for r in rows if r["id"] not in {p["id"] for p in picked}][:6]
        if deferred:
            lines.append("　　%s、本期未排入（需明确是延后还是改派）" % ("三" if meetings else "二"))
            for r in deferred:
                lines.append("　　　　· %s（承办 %s）" % (str(r["task"])[:24], r.get("assignee")))
        return {"ok": True, "date": day.isoformat(), "capacity_hours": capacity_hours,
                "planned": picked, "meetings": meetings, "deferred": deferred,
                "unplanned_hours": round(max(0.0, left), 1),
                "body": "\n".join(lines),
                "tip": "预留时间后仍空的话，用来做重要不紧急的事"}
