# -*- coding: utf-8 -*-
"""珅府团队管理：人员考核、工作量分析、招聘、跨部门沟通台账。

人事边界：解雇/降薪/处分/绩效强制分布只输出"事实+标准+建议+需人工确认"，
不做自动决定；不因性别/年龄/婚育/地域/学历出身评价人。
"""
import re
import sys as _sys

_sys.dont_write_bytecode = True

from collections import defaultdict

from . import config
from . import store

_DISCRIMINATORY = ("性别", "年龄", "婚育", "已婚", "未婚", "地域", "户籍", "学历出身", "第一学历", "985", "211", "男", "女", "35岁", "30岁")


def _num(v):
    """能当数字用就用，不能就返回 None——考核与筛选的入参一律不许抛异常。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(str(v).strip().replace("%", ""))
    except (TypeError, ValueError):
        return None
    return f


class TeamManager:
    """团队管理。所有公开方法返回 dict。"""

    def _members(self):
        return store.read_json("team.json", default=[])

    def _save(self, rows):
        store.write_json("team.json", rows)

    def upsert_member(self, name, role=None, department=None, level=None, join_date=None,
                      manager=None, skills=None, email=None, phone=None, status="active", notes=None):
        rows = self._members()
        rec = {"name": name, "role": role, "department": department, "level": level,
               "join_date": join_date, "manager": manager, "skills": skills or [],
               "email": email, "phone": phone, "status": status, "notes": notes,
               "updated_at": store.now_iso()}
        for i, r in enumerate(rows):
            if r.get("name") == name and r.get("department") == department:
                merged = dict(r)
                merged.update({k: v for k, v in rec.items() if v is not None})
                rows[i] = merged
                self._save(rows)
                return {"ok": True, "action": "updated", "member": merged}
        rec["member_id"] = store.new_id("emp")
        rec["created_at"] = store.now_iso()
        rows.append(rec)
        self._save(rows)
        return {"ok": True, "action": "created", "member": rec}

    def list_members(self, department=None, status=None, skill=None):
        rows = self._members()
        if department:
            rows = [r for r in rows if r.get("department") == department]
        if status:
            rows = [r for r in rows if r.get("status") == status]
        if skill:
            rows = [r for r in rows if skill in (r.get("skills") or [])]
        return {"ok": True, "count": len(rows), "members": rows}

    def get_member(self, name):
        rows = [r for r in self._members() if name in (r.get("name") or "")]
        if not rows:
            return {"ok": False, "reason": "未找到成员 %s" % name, "manual_steps": ["先 team_upsert_member 建档"]}
        if len(rows) > 1:
            return {"ok": True, "ambiguous": True, "candidates": rows}
        return {"ok": True, "member": rows[0]}

    def org_tree(self):
        rows = self._members()
        by_name = {r.get("name"): r for r in rows}
        children = defaultdict(list)
        has_mgr = set()
        for r in rows:
            mgr = r.get("manager")
            if mgr and mgr in by_name and mgr != r.get("name"):
                children[mgr].append(r.get("name"))
                has_mgr.add(r.get("name"))
        cycles = []
        visited = set()
        def walk(n, path):
            if n in path:
                cycles.append(path[path.index(n):] + [n])
                return
            if n in visited:
                return
            visited.add(n)
            for c in children.get(n, []):
                walk(c, path + [n])
        for r in by_name:
            walk(r, [])
        # 无环节点的森林：根 = 无有效上级的节点
        roots = [n for n in by_name if n not in has_mgr]
        def build(n, seen):
            if n in seen:
                return {"name": n, "role": by_name.get(n, {}).get("role"), "reports": [], "cycle": True}
            seen = seen | {n}
            return {"name": n, "role": by_name.get(n, {}).get("role"),
                    "reports": [build(c, seen) for c in children.get(n, [])]}
        tree = [build(r, set()) for r in roots]
        lines = []
        def render(node, depth):
            lines.append("  " * depth + "- %s（%s）" % (node["name"], node.get("role") or ""))
            for c in node["reports"]:
                render(c, depth + 1)
        for t in tree:
            render(t, 0)
        return {"ok": True, "tree": tree, "text": "\n".join(lines),
                "cycles": cycles, "has_cycle": bool(cycles)}

    def log_workload(self, member, task, hours=None, started=None, finished=None,
                     status=None, complexity=None, priority=None, category=None, note=None):
        rec = {"member": member, "task": task, "hours": hours, "started": started,
               "finished": finished, "status": status or "done", "complexity": complexity or 1,
               "priority": priority or "normal", "category": category, "note": note,
               "ts": store.now_iso()}
        store.append_jsonl("workload.jsonl", rec)
        return {"ok": True, "record": rec}

    def workload_analysis(self, start=None, end=None, department=None):
        rows = store.read_jsonl("workload.jsonl")
        members = {r.get("name"): r for r in self._members()}
        if department:
            rows = [r for r in rows if members.get(r.get("member"), {}).get("department") == department]
        stats = defaultdict(lambda: {"tasks": 0, "hours": 0.0, "on_time": 0, "overdue": 0, "complexity": []})
        for r in rows:
            m = r.get("member")
            if not m:
                continue
            s = stats[m]
            s["tasks"] += 1
            s["hours"] += float(r.get("hours") or 0)
            s["complexity"].append(float(r.get("complexity") or 1))
            if r.get("status") == "done":
                s["on_time"] += 1
            elif r.get("status") == "overdue":
                s["overdue"] += 1
        out = []
        loads = []
        for name, s in stats.items():
            avg_c = sum(s["complexity"]) / max(len(s["complexity"]), 1)
            load = s["hours"] * (1 + avg_c / 10)
            loads.append(load)
            level = "超载" if load > 60 else ("偏高" if load > 40 else ("均衡" if load > 15 else "偏轻"))
            out.append({"name": name, "tasks": s["tasks"], "hours": round(s["hours"], 1),
                        "on_time_rate": round(s["on_time"] / max(s["tasks"], 1), 3),
                        "overdue": s["overdue"], "avg_complexity": round(avg_c, 2),
                        "load_index": round(load, 1), "level": level})
        out.sort(key=lambda x: -x["load_index"])
        gini = self._gini(loads) if loads else 0
        spread = (max(loads) - min(loads)) if loads else 0
        hotspots = [m["name"] for m in out if m["level"] in ("超载", "偏高")]
        idle = [m["name"] for m in out if m["level"] == "偏轻"]
        suggestions = []
        if hotspots and idle:
            suggestions.append({"from": hotspots[0], "to": idle[0], "task": "部分常规事务",
                                "why": "%s 负荷偏高，%s 有余量" % (hotspots[0], idle[0])})
        return {"ok": True, "period": {"start": str(start), "end": str(end)},
                "members": out, "balance": {"gini_like_index": round(gini, 3), "spread": round(spread, 1)},
                "hotspots": hotspots, "idle": idle, "rebalance_suggestions": suggestions,
                "caveat": "负荷指数基于工时与任务数，未衡量质量与难度差异"}

    def _gini(self, values):
        vals = sorted(v for v in values if v >= 0)
        n = len(vals)
        if n < 2 or sum(vals) == 0:
            return 0.0
        cum = 0.0
        for i, v in enumerate(vals, 1):
            cum += i * v
        return (2 * cum) / (n * sum(vals)) - (n + 1) / n

    def performance_cycle(self, name, period, members=None, criteria=None, weights=None):
        cycles = store.read_json("performance_cycles.json", default={})
        cid = store.new_id("cycle")
        criteria = [str(c) for c in store.as_list(criteria)]
        weights = weights or {}
        if not isinstance(weights, dict):
            return {"ok": False, "reason": "weights 须是对象（考核项: 权重）",
                    "need": ["weights"],
                    "manual_steps": ["例如 weights={'业绩': 0.4, '协作': 0.3, '学习': 0.3}"]}
        bad_w = [k for k, v in weights.items() if _num(v) is None]
        if bad_w:
            return {"ok": False, "reason": "权重不是数字：%s" % "、".join(map(str, bad_w)),
                    "manual_steps": ["权重只填数字，说明写在 criteria 里"]}
        if not criteria and not weights:
            return {"ok": False, "reason": "考核周期至少要给 criteria（或带权重的 weights）",
                    "need": ["criteria"],
                    "manual_steps": ["例如 criteria=['业绩','协作'], weights={'业绩': 0.7, '协作': 0.3}"]}
        cycles[cid] = {"cycle_id": cid, "name": name, "period": period,
                       "members": store.as_list(members), "criteria": criteria,
                       "weights": dict((k, _num(v)) for k, v in weights.items()),
                       "ratings": {}, "created_at": store.now_iso()}
        store.write_json("performance_cycles.json", cycles)
        return {"ok": True, "cycle_id": cid, "cycle": cycles[cid],
                "note": "评分只登记事实与权重计算结果，考核结论与用人决定需人工确认"}

    def rate_member(self, cycle, member, scores=None, evidence=None, comments=None):
        cycles = store.read_json("performance_cycles.json", default={})
        c = self._cycle(cycles, cycle)
        if not c:
            return {"ok": False, "reason": "考核周期不存在：%s" % cycle,
                    "manual_steps": ["先 team_performance_cycle 建周期，用返回的 cycle_id 打分"]}
        if scores is not None and not isinstance(scores, dict):
            return {"ok": False, "reason": "scores 须是对象（考核项: 分值）",
                    "need": ["scores"], "manual_steps": ["例如 scores={'业绩': 4, '协作': 3}"]}
        scores = scores or {}
        weights = c.get("weights") or {}
        criteria = c.get("criteria") or list(scores.keys())
        missing = [k for k in criteria if k not in scores]
        unparsed = [k for k, v in scores.items() if _num(v) is None]
        total = 0.0
        wsum = 0.0
        for k in criteria:
            if k in scores and _num(scores[k]) is not None:
                w = _num(weights.get(k, 1))
                w = 1.0 if w is None else w
                total += _num(scores[k]) * w
                wsum += w
        final = round(total / wsum, 2) if wsum else None
        c["ratings"][member] = {"scores": scores, "evidence": evidence, "comments": comments,
                                "missing": missing, "final": final, "rated_at": store.now_iso()}
        cycles[c["cycle_id"]] = c
        store.write_json("performance_cycles.json", cycles)
        note = "缺项未计入总分" if missing else "评分完整"
        if unparsed:
            note += "；%s 不是数字，未参与计算" % "、".join(map(str, unparsed))
        out = {"ok": True, "member": member, "final": final, "missing": missing,
               "unparsed_scores": unparsed, "note": note}
        if final is None:
            out["manual_steps"] = ["至少一个考核项要有数字分值，否则不产出总分"]
        return out

    def _cycle(self, cycles, ref):
        """按 cycle_id 取不到时再按名称取——用户手上通常只有'2026上半年考核'这句话。"""
        c = cycles.get(ref)
        if c:
            return c
        hits = [v for v in cycles.values() if v.get("name") == ref or v.get("cycle_id") == ref]
        return hits[0] if len(hits) == 1 else None

    def assessment_report(self, cycle):
        cycles = store.read_json("performance_cycles.json", default={})
        c = self._cycle(cycles, cycle)
        if not c:
            return {"ok": False, "reason": "考核周期不存在：%s" % cycle,
                    "manual_steps": ["先 team_performance_cycle 建周期"]}
        ratings = c.get("ratings", {})
        # 分档按百分制阈值写死过：1-5 分制打分的人会被整片划进"待改进"甚至 PIP，
        # 那不是绩效问题，是分制问题。先按本次出现的最高分推断分制，再折算百分档。
        finals = [r.get("final") for r in ratings.values() if r.get("final") is not None]
        top = max(finals) if finals else 0
        scale = 100.0 if top > 50 else (10.0 if top > 5 else 5.0)
        ranking = sorted(
            [{"member": m, "final": r.get("final"),
              "score_100": (round(r["final"] / scale * 100, 1) if r.get("final") is not None else None),
              "missing": r.get("missing", [])}
             for m, r in ratings.items() if r.get("final") is not None],
            key=lambda x: -(x["final"] or 0))
        dist = {"优": 0, "良": 0, "合格": 0, "待改进": 0}
        for r in ranking:
            f = r["score_100"] or 0
            if f >= 90:
                dist["优"] += 1
            elif f >= 80:
                dist["良"] += 1
            elif f >= 70:
                dist["合格"] += 1
            else:
                dist["待改进"] += 1
        watchlist = [{"member": r["member"], "signal": "评分偏低", "evidence": "final=%s" % r["final"]}
                     for r in ranking if (r["score_100"] or 0) < 70]
        promotion = [r["member"] for r in ranking if (r["score_100"] or 0) >= 90]
        pip = [r["member"] for r in ranking if (r["score_100"] or 0) < 60]
        talk = []
        for r in ranking:
            m = r["member"]
            f = r["final"] or 0
            pct = r["score_100"] or 0
            if pct >= 90:
                talk.append({"member": m, "how_to_open": "先肯定具体贡献，再谈更高期望",
                             "facts": "本期评分 %s" % f, "expectation": "承担更大责任", "risk": "避免过度承诺"})
            elif pct < 70:
                talk.append({"member": m, "how_to_open": "先听对方说，再摆事实",
                             "facts": "本期评分 %s，具体差距在…" % f, "expectation": "明确改进目标与时限",
                             "risk": "避免羞辱式沟通，聚焦行为而非人格"})
            else:
                talk.append({"member": m, "how_to_open": "肯定稳定输出，探讨突破点",
                             "facts": "本期评分 %s" % f, "expectation": "找到下一台阶", "risk": "避免流于形式"})
        return {"ok": True, "cycle": c.get("name"), "score_scale": scale, "ranking": ranking,
                "distribution": dist,
                "watchlist": watchlist, "promotion_candidates": promotion, "pip_candidates": pip,
                "calibration_issues": [], "draft_talk_points": talk,
                "note": "分档按 %g 分制折算为百分档（score_100）；考核结果需校准会确认，"
                        "晋升/改进名单仅为建议，决定权与签字权在用人主管" % scale}

    def new_requisition(self, title, department, headcount=1, must_have=None, nice_to_have=None,
                        budget_range=None, reason=None):
        if not str(title or "").strip() or not str(department or "").strip():
            return {"ok": False, "reason": "岗位名称与用人部门都不能空",
                    "need": ["title", "department"],
                    "manual_steps": ["例如 team_new_requisition(title='数据分析师', department='数字金融部', headcount=1)"]}
        try:
            headcount = max(1, int(float(str(headcount))))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "headcount '%s' 不是人数" % (headcount,),
                    "manual_steps": ["headcount 填整数，如 2"]}
        must_have = store.as_list(must_have)
        nice_to_have = store.as_list(nice_to_have)
        flagged = [m for m in must_have + nice_to_have
                   if any(d in str(m) for d in _DISCRIMINATORY)]
        reqs = store.read_json("requisitions.json", default=[])
        rid = store.new_id("req")
        rec = {"requisition_id": rid, "title": str(title).strip(), "department": str(department).strip(),
               "headcount": headcount, "must_have": must_have, "nice_to_have": nice_to_have,
               "budget_range": budget_range, "reason": reason, "status": "open",
               "created_at": store.now_iso()}
        reqs.append(rec)
        store.write_json("requisitions.json", reqs)
        out = {"ok": True, "requisition_id": rid, "requisition": rec}
        if flagged:
            out["discriminatory_risk"] = flagged
            out["manual_steps"] = ["以下条目含受保护特征表述，生成 JD 与初筛时会被排除，建议改写为岗位本身的要求：%s"
                                   % "、".join(map(str, flagged))]
        return out

    def generate_jd(self, requisition_id):
        rec, err = self._requisition(requisition_id)
        if err:
            return err
        must = [m for m in rec.get("must_have", []) if not any(d in m for d in _DISCRIMINATORY)]
        removed = [m for m in rec.get("must_have", []) if any(d in m for d in _DISCRIMINATORY)]
        try:
            headcount = int(float(str(rec.get("headcount") or 1)))
        except (TypeError, ValueError):
            headcount = 1
        lines = ["# 招聘岗位：%s" % rec.get("title") or "【待填岗位名】",
                 "", "**部门**：%s　**编制**：%d 人" % (rec.get("department") or "【待填】", headcount), "",
                 "## 岗位价值", "%s" % (rec.get("reason") or "支撑部门核心业务目标"), "",
                 "## 主要职责", "1. 【待填：核心职责一】", "2. 【待填：核心职责二】", "3. 【待填：核心职责三】", "",
                 "## 任职要求"]
        lines += ["- %s" % m for m in must] or ["- 【待填】"]
        if rec.get("nice_to_have"):
            lines += ["", "## 优先条件"] + ["- %s" % n for n in rec["nice_to_have"]]
        lines += ["", "## 汇报关系", "【待填：直接上级/协作部门】", "",
                  "## 我们能给的", "【待填：薪酬区间/发展路径/团队氛围】"]
        note = ""
        if removed:
            note = "已剔除 %d 条含歧视性条件的任职要求（%s）" % (len(removed), "、".join(removed[:3]))
        return {"ok": True, "jd": "\n".join(lines), "removed_discriminatory": removed, "note": note}

    def _requisition(self, requisition_id):
        """按 requisition_id 取；取不到再按岗位名找——用户手上往往只有'数据分析师那个岗'。"""
        reqs = store.read_json("requisitions.json", default=[])
        ref = str(requisition_id or "").strip()
        rec = next((r for r in reqs if r.get("requisition_id") == ref), None)
        if rec is None:
            hits = [r for r in reqs if r.get("title") == ref]
            rec = hits[0] if len(hits) == 1 else None
        if rec is None:
            return None, {"ok": False, "reason": "招聘需求不存在：%s" % (requisition_id or ""),
                          "manual_steps": ["先 team_new_requisition 建需求单，用返回的 requisition_id 继续"]}
        return rec, None

    def screen_resumes(self, candidates, requisition_id):
        rec, err = self._requisition(requisition_id)
        if err:
            return err
        candidates, bad = store.object_rows(
            candidates, "candidates",
            example='{"name":"张三","evidence":"5 年同业经验，持有 CPA"}')
        if bad:
            return {"ok": False, "reason": bad, "need": ["candidates"]}
        must = [m for m in rec.get("must_have", [])
                if not any(d in str(m) for d in _DISCRIMINATORY)]
        skipped = [m for m in rec.get("must_have", [])
                   if any(d in str(m) for d in _DISCRIMINATORY)]
        results = []
        for c in candidates:
            evidence = str(c.get("evidence", "") or c.get("resume", "") or "")
            checks = []
            score = 0
            for m in must:
                status, basis = match_requirement(m, evidence)
                if status == "符合":
                    score += 1
                row = {"requirement": m, "status": status}
                if basis:
                    row["basis"] = basis
                checks.append(row)
            results.append({"candidate": c.get("name"), "score": score, "checks": checks,
                            "qualified": bool(checks) and all(ch["status"] == "符合" for ch in checks),
                            "interview_focus": [ch["requirement"] for ch in checks if ch["status"] != "符合"]})
        results.sort(key=lambda x: -x["score"])
        out = {"ok": True, "count": len(results), "results": results,
               "note": "关键词命中只是初筛线索，不等于胜任；面试与录用决定归用人主管"}
        if skipped:
            out["excluded_requirements"] = skipped
            out["manual_steps"] = ["需求单含歧视性条件已排除不参与打分：%s；建议回需求单改掉"
                                   % "、".join(map(str, skipped))]
        if not must:
            out["manual_steps"] = (out.get("manual_steps") or []) + \
                ["需求单没有可判定的 must_have，全部记为未体现——先补硬性要求再筛"]
        return out

    def interview_questions(self, requisition_id, focus=None):
        return {"ok": True, "requisition_id": requisition_id,
                "modules": {
                    "专业": ["请介绍一个你主导的相关项目，你的具体贡献是什么？", "遇到【专业难题】时你的排查思路？"],
                    "情境": ["如果 deadline 提前一周，你会怎么调整？", "跨部门资源冲突时你如何推进？"],
                    "协作": ["举例说明你如何向上级汇报坏消息", "如何带教新人？"],
                    "动机": ["为什么考虑这个机会？", "未来三年你的职业规划？"],
                },
                "scoring_anchors": {"5分": "有具体案例+数据+反思", "3分": "有案例但缺细节", "1分": "泛泛而谈"},
                "focus": focus}

    def schedule_interview(self, candidate, requisition_id, when=None, interviewers=None):
        people = [str(x).strip() for x in store.as_list(interviewers) if str(x).strip()]
        rec = {"id": store.new_id("itv"), "candidate": candidate,
               "requisition_id": requisition_id, "when": when or "",
               "interviewers": people, "status": "待确认", "ts": store.now_iso()}
        store.append_jsonl("interviews.jsonl", rec)
        steps = ["会议室与日历占用请用 meeting_room_book / schedule_add 落实（本工具不自动占位）"]
        if not when:
            steps.insert(0, "补 when（如 2026-10-08 14:00）再发面试通知")
        if not people:
            steps.append("面试官未指定：至少两人，避免单一视角与利益关联")
        return {"ok": True, "record": rec, "recorded": True,
                "note": "面试安排已登记为'待确认'，未自动占用日历与会议室",
                "manual_steps": steps}

    def make_offer_decision(self, requisition_id, evaluations):
        rows, err = store.object_rows(
            evaluations, "evaluations",
            example='{"candidate":"张三","score":86,"note":"技术扎实，沟通偏被动"}')
        if err:
            return {"ok": False, "reason": err, "need": ["evaluations"],
                    "manual_steps": ["evaluations 传数组，每项形如 {candidate,score,note}",
                                     "整包粘贴上一工具返回时保持 JSON 结构，别传成一句话"]}
        if not rows:
            return {"ok": False, "reason": "无评估数据", "need": ["evaluations"],
                    "manual_steps": ["evaluations 传候选人评估数组：[{candidate,score,note}]",
                                     "缺分数时先完成面试评估，不凭印象排序"]}
        scored, unscored = [], []
        for row in rows:
            raw = row.get("score")
            val = None if isinstance(raw, bool) else store.number(raw)
            if val is None:
                unscored.append(row.get("candidate"))
                continue
            item = dict(row)
            item["score"] = val
            if isinstance(raw, str):
                item["score_from_text"] = raw
            scored.append(item)
        ranked = sorted(scored, key=lambda x: -float(x["score"]))
        out = {"ok": True, "requisition_id": requisition_id,
               "candidates_evaluated": len(rows), "ranking": ranked, "unscored": unscored,
               "risk_notes": "建议复核背调、薪资期望匹配度与竞业限制",
               "decision_note": "录用为建议件：最终决定与签字权在用人部门与 HR",
               "compliance": "不得以性别、年龄、婚育、地域、学历出身作为录用依据"}
        steps = []
        if unscored:
            steps.append("%s 无评分，未参与排序；补齐分数或写明淘汰理由" %
                         "、".join(str(x) for x in unscored))
        if len(ranked) >= 2 and float(ranked[0]["score"]) == float(ranked[1]["score"]):
            out["tie"] = [r.get("candidate") for r in ranked
                          if float(r["score"]) == float(ranked[0]["score"])]
            steps.append("前两名同分（%s）：分数不足以定人，需加一轮或看关键证据" %
                         "、".join(str(x) for x in out["tie"]))
        else:
            out["recommendation"] = ranked[0].get("candidate") if ranked else None
        if steps:
            out["manual_steps"] = steps
        return out

    def onboarding_checklist(self, member_id):
        info = self.get_member(member_id)
        name = member_id
        if info.get("member"):
            name = info["member"].get("name") or member_id
        items = [
            {"item": "入职材料收集（学历/离职证明/体检/银行卡）", "owner": "HR", "by": "入职当日"},
            {"item": "系统账号与邮箱开通", "owner": "IT/行政", "by": "入职 1 日内"},
            {"item": "办公设备与工位准备", "owner": "行政", "by": "入职当日"},
            {"item": "导师指派并告知本人", "owner": "用人部门", "by": "入职 3 日内"},
            {"item": "制度与合规宣讲（含保密与廉洁要求）", "owner": "HR/法务", "by": "入职 1 周内"},
            {"item": "首周 1v1（岗位期望与团队情况对齐）", "owner": "直属上级", "by": "入职 1 周内"},
            {"item": "首月目标对齐并登记为在办事项", "owner": "直属上级", "by": "入职 1 月内"},
            {"item": "试用期评估节点设定", "owner": "HR + 用人部门", "by": "入职 1 月内"},
        ]
        out = {"ok": True, "member_id": member_id, "member": name,
               "total": len(items), "items": items,
               "note": "清单为模板：完成状态需人工登记，本工具不替人确认已办"}
        if info.get("ambiguous"):
            out["manual_steps"] = ["%s 命中多名成员，请用全名重填 member_id" % member_id]
        elif not info.get("member"):
            out["manual_steps"] = ["档案里还没有这个人：先 team_upsert_member 建档，清单责任人才能落到人"]
        return out

    def one_on_one(self, member, topics=None, notes=None, agreements=None):
        rec = {"member": member, "topics": topics or [], "notes": notes,
               "agreements": agreements or [], "ts": store.now_iso()}
        store.append_jsonl("one_on_one.jsonl", rec)
        return {"ok": True, "record": rec}

    def pending_followups(self, member=None):
        rows = store.read_jsonl("one_on_one.jsonl")
        out = []
        for r in rows:
            if member and r.get("member") != member:
                continue
            for a in r.get("agreements", []):
                if isinstance(a, dict) and not a.get("done"):
                    out.append({"member": r.get("member"), "agreement": a.get("text", a),
                                "since": r.get("ts")})
                elif isinstance(a, str):
                    out.append({"member": r.get("member"), "agreement": a, "since": r.get("ts")})
        return {"ok": True, "count": len(out), "followups": out}

    def record_interaction(self, direction, counterpart, channel="email", topic=None,
                           summary=None, outcome=None, follow_up=None, sentiment=None):
        rec = {"direction": direction, "counterpart": counterpart, "channel": channel,
               "topic": topic, "summary": summary, "outcome": outcome,
               "follow_up": follow_up, "sentiment": sentiment, "ts": store.now_iso()}
        store.append_jsonl("interactions.jsonl", rec)
        return {"ok": True, "record": rec}

    def communication_log(self, direction=None, counterpart=None, since=None, until=None):
        rows = store.read_jsonl("interactions.jsonl")
        if direction:
            rows = [r for r in rows if r.get("direction") == direction]
        if counterpart:
            rows = [r for r in rows if counterpart in (r.get("counterpart") or "")]

        bounds = {}
        for name, raw in (("since", since), ("until", until)):
            if raw in (None, ""):
                continue
            day = store.parse_date(raw)
            if day is None:
                return {"ok": False, "reason": "无法识别日期: %s=%s" % (name, str(raw)[:30]),
                        "need": [name],
                        "manual_steps": ["%s 写 2026-10-01 这类日期（'10月1日'也认）" % name,
                                         "看不懂日期时宁可留空，先取全量再自己筛"]}
            bounds[name] = day
        skipped_undated = 0
        if bounds:
            kept = []
            for rec in rows:
                day = store.parse_date(rec.get("ts"))
                if day is None:
                    # 没时间戳的旧记录落在窗口外还是内，我们无法判断——如实计数，不塞进结果也不静默丢
                    skipped_undated += 1
                    continue
                if "since" in bounds and day < bounds["since"]:
                    continue
                if "until" in bounds and day > bounds["until"]:
                    continue
                kept.append(rec)
            rows = kept

        out = {"ok": True, "count": len(rows), "interactions": rows}
        if bounds:
            out["window"] = {"since": str(bounds.get("since") or ""), "until": str(bounds.get("until") or "")}
            if skipped_undated:
                out["skipped_undated"] = skipped_undated
                out["manual_steps"] = [
                    "%d 条记录缺时间戳，无法判断是否在窗口内，已排除；需要它们就别给 since/until" % skipped_undated]
        return out

    def relationship_map(self):
        rows = store.read_jsonl("interactions.jsonl")
        by_cp = defaultdict(lambda: {"count": 0, "topics": set(), "last": None, "pending": 0})
        for r in rows:
            cp = r.get("counterpart")
            if not cp:
                continue
            s = by_cp[cp]
            s["count"] += 1
            if r.get("topic"):
                s["topics"].add(r["topic"])
            s["last"] = r.get("ts")
            if r.get("follow_up"):
                s["pending"] += 1
        out = [{"counterpart": cp, "interactions": s["count"], "topics": sorted(s["topics"]),
                "last_contact": s["last"], "pending_followups": s["pending"]}
               for cp, s in by_cp.items()]
        out.sort(key=lambda x: -x["interactions"])
        return {"ok": True, "stakeholders": out}

    def escalation_draft(self, counterpart, issue, ask, tone="formal"):
        lines = ["%s：" % counterpart, "",
                 "关于【%s】，目前进展如下：" % issue, "",
                 "一、现状：【待填：客观事实与数据】",
                 "二、卡点：【待填：具体阻塞点】",
                 "三、需要贵方支持：%s" % ask, "",
                 "烦请于【待填：时限】前反馈，以便推进后续工作。", "",
                 "此致", "敬礼", "", "【待填：署名/日期】"]
        return {"ok": True, "draft": "\n".join(lines), "tone": tone,
                "note": "正式公文文风，无人设腔"}

    def headcount_plan(self, department=None, horizon_months=12):
        members = [r for r in self._members() if not department or r.get("department") == department]
        active = [m for m in members if m.get("status") == "active"]
        cost_per = config.env_int("SALARY_COST", 15000)
        monthly = len(active) * cost_per
        return {"ok": True, "department": department, "current_headcount": len(active),
                "horizon_months": horizon_months, "monthly_cost_estimate": monthly,
                "total_cost_estimate": monthly * horizon_months,
                "assumptions": "人均成本取 HESHEN_SALARY_COST 或默认 15000 元/月，未含社保公积金与奖金",
                "note": "编制与人力成本为粗算，正式预算以财务口径为准"}

    def team_health(self, department=None):
        wl = self.workload_analysis(department=department)
        followups = self.pending_followups()
        interactions = store.read_jsonl("interactions.jsonl")
        neg = sum(1 for r in interactions if r.get("sentiment") in ("negative", "紧张", "冲突"))
        signals = []
        if wl.get("hotspots"):
            signals.append("负荷集中：%s" % "、".join(wl["hotspots"]))
        if followups.get("count", 0) > 3:
            signals.append("1v1 承诺未兑较多（%d 项）" % followups["count"])
        if neg > 0:
            signals.append("近期互动情绪偏负（%d 次）" % neg)
        return {"ok": True, "department": department, "signals": signals,
                "workload_balance": wl.get("balance"),
                "note": "以上为启发式信号，非诊断结论，需结合实际情况判断"}


def re_split(text):
    import re
    return [w for w in re.split(r"[，,、；;\s]+", text) if w]


_MOD_STRIP = ("及以上", "及以下", "以上", "以下", "至少", "具备", "具有", "持有",
              "获得", "取得", "熟悉", "了解", "精通", "熟练", "能够", "可以",
              "-related", "相关", "优先", "必须", "应当", "须有", "有")
_NEG_WORDS = ("无", "未", "不", "没有", "缺乏", "缺少")
_NOT_YET = ("在读", "未毕业", "肄业", "尚无", "暂无")
# 剥掉修饰后残留的连接尾巴不是词，留着只会让 basis 难看
_TRAILING = ("及", "以", "等", "的", "了", "应", "要")
_YEAR = re.compile(r"(\d+)\s*年")


def _requirement_keys(req):
    """从一条硬性要求里取出可对照简历的关键词。

    "本科及以上" 整段拿去 in 简历永远匹配不上，简历里写的是 "本科"。
    先按标点拆，再逐个剥掉程度/动词修饰，留下真正的名词核；
    长的排前面，命中时报出来的依据才是最能说明问题的那个。
    """
    keys = []
    for seg in re_split(str(req)):
        variants = {seg}
        for m in _MOD_STRIP:
            variants |= {s.replace(m, "") for s in list(variants)}
        for v in variants:
            v = v.strip(" ，,、；;。）(的")
            while v and v[-1] in _TRAILING and len(v) > 2:
                v = v[:-1]
            if len(v) >= 2 and v not in keys:
                keys.append(v)
    keys.sort(key=len, reverse=True)
    return keys


def match_requirement(req, evidence):
    """单条要求对简历文本的判定：返回 (status, matched)。

    status 只用三态：符合 / 不符合 / 未体现。
    "未体现" 是材料没写，不能当成 "不符合"——把没写当成不行，会误杀候选人；
    反过来把沾到边当成行，会误放。年限是这里唯一能硬算的量，单独走数字比较。
    """
    text = str(evidence or "")
    if not text.strip():
        return "未体现", None
    need_years = _YEAR.search(str(req))
    have_years = [int(y) for y in _YEAR.findall(text)]
    year_ok = None
    if need_years is not None:
        if have_years:
            year_ok = max(have_years) >= int(need_years.group(1))
    keys = _requirement_keys(_YEAR.sub("", str(req)))
    # 简历里 "CPA 证书"、"5 年经验" 这种中英混排自带空格，去掉空格再比
    flat = re.sub(r"\s+", "", text)
    matched = None
    pending = None
    seen_negated = False
    if year_ok is False:
        return "不符合", "%s年门槛未达（材料里最多 %d 年）" % (
            need_years.group(1), max(have_years))
    for k in keys:
        kf = re.sub(r"\s+", "", k)
        pos = flat.find(kf)
        while pos >= 0:
            before = flat[max(0, pos - 3):pos]
            after = flat[pos + len(kf):pos + len(kf) + 4]
            if any(neg in before for neg in _NEG_WORDS):
                seen_negated = True
                pos = flat.find(kf, pos + len(kf))
                continue
            if any(after.startswith(ny) for ny in _NOT_YET):
                # "本科在读"：词写到了但证还没拿到，别算成符合
                pending = "%s（%s）" % (k, after.strip(" ,，。;；"))
                pos = flat.find(kf, pos + len(kf))
                continue
            matched = k
            break
        if matched:
            break
    if matched:
        return "符合", matched
    if year_ok:
        return "符合", "%s年年资" % need_years.group(1)
    if pending:
        return "未体现", pending
    if seen_negated:
        return "不符合", None
    return "未体现", None

