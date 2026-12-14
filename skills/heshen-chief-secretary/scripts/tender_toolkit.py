# -*- coding: utf-8 -*-
"""珅府招投标工具：招标解析、材料攥写、一致性合对、自动评分筛标。

合规底线：不围标串标、不拆分规避招标、不编造资质；把真实优势讲充分。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import re
from pathlib import Path

from . import config
from . import store

_METHODS = ("综合评分法", "最低评标价法", "性价比法")


def _num(value, default=0.0):
    """评分字段宽容取数：'85' / '85分' / 85.0 都收，收不下退回 default。"""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(match.group()) if match else default


def _has_number(value):
    """区分"没给分"和"给了 0 分"——_num 两种都退回 0，判弱点时必须先分开。"""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    return re.search(r"-?\d+(?:\.\d+)?", str(value)) is not None


_BREAKDOWN_KEYS = (u"breakdown", u"分项", u"明细")


def _flatten_scoring(rows, bidder=None):
    """把 tender_score_bids 的 ranking 整条展开成逐项分数。

    用户贴回来的通常是 `{"bidder":"甲司","breakdown":[…]}`——逐项分数在 breakdown 里。
    一次贴多家时只取 bidder 匹配的那条，其余如实报出来，不把对手的失分算到我方头上。
    """
    out, others = [], []
    for r in rows:
        inner = None
        for key in _BREAKDOWN_KEYS:
            val = r.get(key)
            if isinstance(val, (list, tuple)) and val and all(isinstance(x, dict) for x in val):
                inner = list(val)
                break
        if inner is None:
            out.append(r)
            continue
        name = str(r.get("bidder") or r.get(u"投标人") or "")
        if bidder and name and name != str(bidder):
            others.append(name)
            continue
        out.extend(inner)
    return out, others



# 招标文件的节通常以 一、/ 1、/ 第X章 起头，节内条件多以 ；。 分条
_SECTION_LABELS = {
    "qualification": r"投标人(?:的)?资格要求|资格要求|资质要求|申请人资格|合格投标人|资格性审查",
    "technical": r"技术(?:需求|要求|参数|规格|指标|部分)|采购需求|服务要求",
    "commercial": r"商务(?:要求|条款|部分|条件)|合同主要条款",
    "disqualification": r"废标(?:条款|情形)?|无效投标(?:情形)?|否决投标|下列情形之一",
}

# analyze_tender 的输出口径。大招标文件一次回传几十条技术条款，
# 只想看废标与评分的人拿到的是一坨噪音；允许点名要节，中文别名也认。
_ANALYZE_SECTIONS = {
    "project": (u"项目", u"采购人", u"预算", u"基本信息"),
    "key_dates": (u"时间", u"日期", u"截止"),
    "qualification": (u"资格", u"资质", u"资格性审查"),
    "technical": (u"技术", u"技术参数", u"采购需求"),
    "commercial": (u"商务", u"合同"),
    "scoring": (u"评分", u"打分", u"评标"),
    "disqualification": (u"废标", u"无效投标", u"否决"),
    "submission": (u"递交", u"投标文件", u"密封"),
    "risks": (u"风险", u"提醒"),
    "ambiguous": (u"含糊", u"歧义", u"不明确"),
}
# 节名之外必须留下的骨架：project 是后续所有工具的输入，gaps 是"没抓到"的诚实交代
_ANALYZE_ALWAYS = ("ok", "project", "gaps", "reason")

_NEXT_HEADING = re.compile(r"(?:\n|^)\s*(?:[一二三四五六七八九十]{1,3}\s*[、.．]|"
                           r"第[一二三四五六七八九十百]{1,3}[章节条]|\d{1,2}\s*[、.．])")


class TenderToolkit:
    """招投标全流程。所有公开方法返回 dict。"""

    def analyze_tender(self, text_or_path, sections=None):
        text = self._load(text_or_path)
        if not text:
            return {"ok": False, "reason": "未读到招标文件内容",
                    "manual_steps": ["把招标文件文本粘贴给我", "确认文件路径与格式"]}
        keep, sel_err = self._select_sections(sections)
        if sel_err:
            return sel_err
        gaps = []
        project = {
            "name": (self._grab(text, r"项目名称[:：]\s*([^\n]+)")
                     or self._grab(text, r"(?:关于)?([^\n《》]{4,60}?(?:项目|工程|采购))(?:的)?(?:公开招标|竞争性|招标|采购)公告")
                     or self._grab(text, r"《([^》]+)》")),
            "purchaser": self._grab(text, r"(?:采购人|招标人|建设单位)[:：]\s*([^\n]+)"),
            # 预算金额与最高限价是两回事，混成一个字段会让人误读可报价上限
            "budget": (self._grab(text, r"(?:项目)?预算金额[:：]?\s*([0-9,，.]+\s*(?:万元|亿元|元))")
                       or self._grab(text, r"(?:预算|控制价|采购预算)[:：]?\s*([0-9,，.]+\s*(?:万元|亿元|元))")),
            "ceiling_price": self._grab(text, r"(?:最高限价|最高投标限价|招标控制价)[:：]?\s*([0-9,，.]+\s*(?:万元|亿元|元))"),
            "funding": self._grab(text, r"(?:资金来源|资金性质)[:：]\s*([^\n]+)"),
            "agent": self._grab(text, r"(?:代理机构|招标代理)[:：]\s*([^\n]+)"),
        }
        if not project["name"]:
            gaps.append("项目名称未识别")

        key_dates = []
        for m in re.finditer(r"(投标截止|开标|递交截止|报名截止|答疑截止|保证金截止)[^\n]{0,20}?(\d{4}[年\-/]\d{1,2}[月\-/]\d{1,2}日?(?:\s*\d{1,2}[:：]\d{2})?)", text):
            key_dates.append({"event": m.group(1), "date": m.group(2), "raw": m.group(0)[:60]})

        qualification = self._collect(text, "qualification", "requirement",
                                      u"具有.{0,10}资质|具备.{0,20}资质|具有.*资格|注册资本|业绩要求|人员要求")
        technical = self._collect(text, "technical", "spec",
                                  u"技术参数|技术指标|性能要求|功能要求|服务要求|工期|质量标准")
        commercial = self._collect(text, "commercial", "detail",
                                   u"付款|质保|售后|违约|保证金|履约|交货期|服务期|合同期限")

        scoring = {"method": None, "criteria": []}
        for meth in _METHODS:
            if meth in text:
                scoring["method"] = meth
                break
        for m in re.finditer(r"(价格|技术|商务|服务|业绩|资质|方案|售后)[^\n]{0,15}?(\d+)\s*分", text):
            scoring["criteria"].append({"item": m.group(1), "max_score": int(m.group(2)),
                                        "weight": None, "note": m.group(0)[:60]})

        disqualification = self._collect(text, "disqualification", "cause",
                                         u"废标|无效投标|不予受理|取消资格|按无效处理|否决")

        submission = {
            "format": self._grab(text, r"(?:投标文件格式|响应文件格式)[:：]\s*([^\n]+)"),
            "copies": self._grab(text, r"(?:正本|副本)\s*(\d+)\s*份"),
            "seal": "盖章" in text or "签字" in text,
            "deadline": key_dates[0]["date"] if key_dates else None,
            "place": self._grab(text, r"(?:递交地点|开标地点|提交地点)[:：]\s*([^\n]+)"),
        }

        risks = [l.strip() for l in text.splitlines() if re.search(r"风险|注意|特别提醒|否则.*废标", l)][:5]
        ambiguous = [l.strip() for l in text.splitlines() if re.search(r"另行通知|另行约定|协商|酌情", l)][:5]

        out = {"ok": True, "project": project, "key_dates": key_dates,
               "qualification": qualification, "technical": technical, "commercial": commercial,
               "scoring": scoring, "disqualification": disqualification, "submission": submission,
               "risks": risks, "ambiguous": ambiguous, "gaps": gaps}
        if keep is not None:
            # 只要用户点名的节；project/gaps 是后续工具和"有没有抓漏"的地基，不给也要留
            out = dict((k, v) for k, v in out.items() if k in keep or k in _ANALYZE_ALWAYS)
            out["sections_reported"] = sorted(k for k in keep)
        return out

    @staticmethod
    def _select_sections(sections):
        """把 sections 参数翻成节名集合；返回 (keep, err)。"""
        names = store.as_list(sections)
        if not names:
            return None, None
        keep, unknown = set(), []
        for raw in names:
            token = str(raw).strip()
            if not token:
                continue
            low = token.lower()
            if low in _ANALYZE_SECTIONS:
                keep.add(low)
                continue
            hit = [name for name, aliases in _ANALYZE_SECTIONS.items()
                   if token in aliases or any(a in token for a in aliases)]
            if hit:
                keep.add(hit[0])
            else:
                unknown.append(token)
        if unknown:
            return None, {"ok": False,
                          "reason": u"没有这一节：%s" % u"、".join(unknown),
                          "need": ["sections"],
                          "valid_sections": sorted(_ANALYZE_SECTIONS),
                          "manual_steps": [u"sections 照 valid_sections 写，中文别名（资格、废标、评分）也认",
                                           u"留空表示全部节都要"]}
        return keep, None

    def _section_body(self, text, kind, max_len=1500):
        """定位某一节的正文：从节标题（含其后冒号）到下一个章节标题为止。

        招标文件常见写法是"二、投标人资格要求：具备……资质；近三年……业绩"，
        条件跟在冒号后、用分号分隔，而不是逐行编号。老的正文只取换行后的编号行，
        这种写法一律抓空。
        """
        m = re.search(_SECTION_LABELS[kind] + r"[^\n]{0,12}?[:：]?", text)
        if not m:
            return u""
        start = m.end()
        nxt = _NEXT_HEADING.search(text, start)
        end = min(nxt.start() if nxt else len(text), start + max_len)
        return text[start:end]

    def _collect(self, text, kind, key, fallback_pattern):
        """先按节抽取；一节都没认出来时，退回逐行关键词扫描。

        两路都跑会把"二、投标人资格要求：具备…"整行也当成一条要求，与节内
        拆出的条目重复，清单和响应大纲就会出现半句废话条目。
        """
        rows = [self._fmt_req(kind, x) for x in self._section_items(text, kind)]
        if not rows:
            rows = [self._fmt_req(kind, line) for line in text.splitlines()
                    if re.search(fallback_pattern, line)]
        return self._dedupe(rows, key)

    def _section_items(self, text, kind):
        body = self._section_body(text, kind)
        if not body:
            return []
        flat = body.replace("\n", u" ")
        flat = re.sub(r"[（(]\s*[一二三四五六七八九十0-9]{1,3}\s*[）)]", u"；", flat)
        flat = re.sub(r"(?<![\d.])\d{1,2}[、]\s*", u"；", flat)
        out = []
        for seg in re.split(u"[；;。]", flat):
            seg = seg.strip(u" ：:，,、")
            if len(seg) >= 6:
                out.append(seg)
        return out

    def _fmt_req(self, kind, line):
        line = str(line).strip().rstrip(u"；;。，,、 ")
        must = bool(re.search(u"必须|应当|须具备|不得|禁止|星号|★|▲", line))
        if kind == u"qualification":
            # 资格条件本身就是门槛，不写"必须"也是必须；明示"优先/加分"才算软性
            must = not bool(re.search(u"优先|鼓励|加分|酌情", line))
            return {u"requirement": line, u"source": line[:80], u"must": must}
        if kind == u"technical":
            return {u"item": line[:60], u"spec": line, u"must": must}
        if kind == u"commercial":
            return {u"term": line[:40], u"detail": line,
                    u"risk": u"高" if re.search(u"违约|保证金|罚|赔偿", line) else u"中"}
        if kind == u"disqualification":
            return {u"cause": line[:80], u"source": line[:80]}
        return {u"item": line[:40], u"detail": line}

    @staticmethod
    def _dedupe(rows, key):
        seen, out = set(), []
        for r in rows:
            k = re.sub(u"\\s", u"", str(r.get(key) or u""))
            if k and k not in seen:
                seen.add(k)
                out.append(r)
        return out

    def _load(self, text_or_path):
        if not text_or_path:
            return ""
        p = Path(str(text_or_path))
        if p.exists() and p.is_file():
            try:
                return p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return ""
        return str(text_or_path)

    def _grab(self, text, pattern):
        m = re.search(pattern, text)
        return m.group(1).strip() if m else None

    def requirement_checklist(self, tender=None, tender_text=None):
        if tender is None and tender_text:
            tender = self.analyze_tender(tender_text)
        if not tender or not tender.get("ok"):
            return {"ok": False, "reason": "缺少招标解析结果", "manual_steps": ["先 tender_analyze 解析招标文件"]}
        items = []
        idx = 1
        for q in tender.get("qualification", []):
            items.append({"id": "Q%03d" % idx, "category": "资格", "requirement": q["requirement"],
                          "must": q["must"], "evidence_needed": "资质证书/营业执照/业绩证明", "status": "pending"})
            idx += 1
        for t in tender.get("technical", []):
            items.append({"id": "T%03d" % idx, "category": "技术", "requirement": t["spec"],
                          "must": t["must"], "evidence_needed": "技术方案/参数响应表", "status": "pending"})
            idx += 1
        for c in tender.get("commercial", []):
            items.append({"id": "C%03d" % idx, "category": "商务", "requirement": c["detail"],
                          "must": True, "evidence_needed": "商务条款响应/承诺函", "status": "pending"})
            idx += 1
        return {"ok": True, "count": len(items), "items": items}

    def collect_materials(self, checklist, available=None):
        # 用户常把已有材料写成 "营业执照、审计报告"，直接 set() 会按字拆开——先切词
        available = {str(x).strip() for x in store.as_list(available) if str(x).strip()}
        rows, err = store.object_rows(
            checklist, "checklist",
            example='{"requirement":"近三年财务审计","evidence_needed":"审计报告"}',
            accept_str="requirement")
        if err:
            return {"ok": False, "reason": err, "need": ["checklist"],
                    "manual_steps": ["checklist 直接传 tender_checklist 的返回（整包或 items 数组）",
                                     "每项含 requirement 与 evidence_needed 才好判缺件"]}
        todo = []
        for it in rows:
            need = it.get("evidence_needed", "") or it.get("材料", "")
            have = bool(need) and any(need in a or a in need for a in available)
            status = "已有" if have else "待办"
            owner = "行政/人事" if "人员" in need or "社保" in need else ("财务" if "财务" in need or "审计" in need else "业务/技术")
            period = "3-5 个工作日" if "审计" in need or "信用" in need else "1-2 个工作日"
            todo.append({"id": it.get("id"), "requirement": it.get("requirement") or it.get("要求"),
                         "material": need, "status": status, "owner": owner, "lead_time": period})
        out = {"ok": True, "total": len(todo), "done": sum(1 for t in todo if t["status"] == "已有"),
               "todo": todo}
        if not todo:
            out = {"ok": False, "total": 0, "done": 0, "todo": [],
                   "reason": "checklist 是空的，归集不出缺件",
                   "need": ["checklist"],
                   "manual_steps": ["先跑 tender_checklist 把招标要求拆成条目"]}
            return out
        return out

    _OURS_ALIASES = {
        "name": ("name", u"名称", u"我方名称", u"投标人", u"投标人名称", u"公司"),
        "qualification": ("qualification", u"资质", u"资格", u"资质证书", u"具备资质"),
        "cases": ("cases", u"业绩", u"同类业绩", u"项目业绩", u"案例"),
        "price": ("price", u"报价", u"投标报价", u"金额"),
        "duration": ("duration", u"工期", u"交货期", u"服务期", u"交付工期"),
        "after_sales": ("after_sales", u"售后", u"质保", u"运维", u"服务承诺"),
        "team": ("team", u"人员", u"团队", u"项目班子"),
        "plan": ("plan", u"技术方案", u"方案", u"实施计划"),
    }

    def _pick(self, ours, key):
        for k in self._OURS_ALIASES[key]:
            v = ours.get(k)
            if v not in (None, "", [], {}):
                return str(v).strip()
        return None

    def draft_response(self, tender, ours, sections=None):
        if not tender or not tender.get("ok"):
            return {"ok": False, "reason": "缺少招标解析结果", "manual_steps": ["先 tender_analyze 解析招标文件"]}
        if not isinstance(ours, dict):
            return {"ok": False, "reason": u"ours 须是对象，形如 "
                    u"{\"名称\":\"…\",\"资质\":\"…\",\"业绩\":\"…\",\"报价\":\"…\",\"工期\":\"…\"}",
                    "need": ["ours"], "manual_steps": [u"把已确定的我方要素填进来；确实没有的留空，我会标成待填"]}
        got = dict((k, self._pick(ours, k)) for k in self._OURS_ALIASES)
        unfilled = []
        outline = []
        idx = 1
        for q in tender.get("qualification", []):
            if got["qualification"]:
                text = u"我方具备%s" % got["qualification"]
                if got["cases"]:
                    text += u"；同类业绩：%s" % got["cases"]
                text += u"。证明材料按招标文件要求附复印件并加盖公章。"
                draft = text
            else:
                draft = u"【待填：我方资质说明】"
                unfilled.append(q["requirement"][:40])
            outline.append({"no": idx, "title": u"资格响应：%s" % q["requirement"][:30],
                            "target_score": None, "points": [u"逐条对应资格条件", u"附证明材料"],
                            "evidence_needed": q.get("source", ""), "draft_text": draft,
                            "filled": bool(got["qualification"])})
            idx += 1
        for t in tender.get("technical", []):
            parts = [p for p in (got["plan"], got["team"], got["duration"]) if p]
            if parts:
                draft = u"；".join(parts) + u"。技术参数逐条对应，正偏离处说明优势。"
            else:
                draft = u"【待填：技术方案】"
                unfilled.append(t["item"][:40])
            outline.append({"no": idx, "title": u"技术响应：%s" % t["item"][:30],
                            "target_score": None, "points": [u"逐条对应技术参数", u"正偏离需说明优势"],
                            "evidence_needed": t.get("spec", ""), "draft_text": draft,
                            "filled": bool(parts)})
            idx += 1
        for c in tender.get("commercial", []):
            parts = [p for p in (got["after_sales"],
                                 got["duration"] if re.search(u"工期|交货|服务期|交付", c["term"]) else None) if p]
            if parts:
                draft = u"；".join(parts) + u"。商务条款无偏离，按招标文件要求执行。"
            else:
                draft = u"【待填：商务承诺】"
                unfilled.append(c["term"][:40])
            outline.append({"no": idx, "title": u"商务响应：%s" % c["term"][:30],
                            "target_score": None, "points": [u"逐条对应商务条款", u"无偏离声明"],
                            "evidence_needed": c.get("detail", ""), "draft_text": draft,
                            "filled": bool(parts)})
            idx += 1
        if got["price"]:
            outline.append({"no": idx, "title": u"报价响应", "target_score": None,
                            "points": [u"确认含税与价税分离口径", u"与大写金额一致"],
                            "evidence_needed": u"报价表", "draft_text": u"投标报价：%s。" % got["price"],
                            "filled": True})
            idx += 1
        out = {"ok": True, "outline": outline,
               "bidder": got["name"],
               "project": (tender.get("project") or {}).get("name"),
               "format_reminders": [u"按招标文件格式排版", u"正副本份数符合要求", u"签字盖章齐全",
                                    u"密封与标记符合规定"],
               "note": u"仅按我方已提供的要素成稿，未提供的保留【待填】，不代拟资质与业绩。"}
        # sections 只保留点名的门类：只想先出技术响应时，不必读整份稿子
        want = store.as_list(sections)
        if want:
            kept = [o for o in outline
                    if any(_SECTION_KEYS.get(w, w) in o["title"] or w in o["title"] for w in want)]
            dropped = [w for w in want if not any(
                _SECTION_KEYS.get(w, w) in o["title"] or w in o["title"] for o in outline)]
            out["outline"] = kept
            out["sections"] = want
            out["section_count"] = len(kept)
            if dropped:
                out["sections_missing"] = dropped
                out["manual_steps"] = (out.get("manual_steps") or []) + \
                    [u"这些门类在本次解析结果里没有对应内容：%s" % u"、".join(dropped)]
        if unfilled:
            out["still_to_fill"] = unfilled
            out["manual_steps"] = [u"补充我方要素后重跑：\n%s" % u"\n".join(u"- " + x for x in unfilled[:12])]
        return out

    def consistency_check(self, tender, response=None, response_text=None):
        if not tender or not tender.get("ok"):
            return {"ok": False, "reason": "缺少招标解析结果", "manual_steps": ["先 tender_analyze 解析招标文件"]}
        resp_text = response_text or ""
        if response and isinstance(response, dict):
            resp_text = "\n".join(o.get("draft_text", "") + " " + o.get("title", "") for o in response.get("outline", []))
        matched, missing, deviated, disq = [], [], [], []
        reqs = tender.get("qualification", []) + tender.get("technical", []) + tender.get("commercial", [])
        for i, req in enumerate(reqs):
            req_text = req.get("requirement") or req.get("spec") or req.get("detail") or ""
            key = req_text[:20]
            if key and key in resp_text:
                matched.append({"id": i, "requirement": req_text[:60]})
            else:
                item = {"id": i, "requirement": req_text[:60],
                        "why_serious": "资格/技术/商务要求未在响应中体现"}
                if req.get("must"):
                    missing.append(item)
                    disq.append({"cause": "必须项未响应", "evidence": req_text[:60],
                                 "advice": "补充响应或放弃投标"})
                else:
                    missing.append(item)
        coverage = round(len(matched) / max(len(reqs), 1), 3)
        verdict = "高风险" if disq else ("需补正" if missing else "可提交")
        return {"ok": True, "matched": matched, "missing": missing, "deviated": deviated,
                "conflicts": [], "disqualification_risk": disq, "format_issues": [],
                "coverage": coverage, "verdict": verdict}

    _QUAL_NEGATIVE = (u"无", u"未", u"不具备", u"缺少", u"没有", u"暂未")
    _QUAL_BOILERPLATE = (u"具备", u"提供", u"需要", u"要求", u"应具有", u"应持有", u"须有",
                         u"近三年", u"近一年", u"相关", u"有效的", u"的",
                         u"缴纳", u"交纳", u"持有", u"依法", u"按照", u"按", u"为",
                         u"及以上", u"以上")

    def _qual_tokens(self, req_text):
        """从资格要求里取出可匹配的片段：去掉套话，按标点切，留 2 字以上。"""
        text = str(req_text or "")
        for word in self._QUAL_BOILERPLATE:
            text = text.replace(word, u" ")
        parts = [p.strip() for p in re.split(r"[，,；;、。/\s]+", text) if p.strip()]
        return [p for p in parts if len(p) >= 2] or ([text.strip()] if text.strip() else [])

    def evaluate_qualification(self, bidder, requirements):
        reqs, err = store.object_rows(
            requirements, "requirements",
            example='{"requirement":"具备建筑工程施工总承包二级及以上资质"}',
            accept_str="requirement")
        if err:
            return {"ok": False, "reason": err, "need": ["requirements"],
                    "manual_steps": ["requirements 传 tender_checklist 里的资格性条款",
                                     "也可传字符串数组，每条一句资格要求"]}
        if not reqs:
            return {"ok": False, "reason": "requirements 是空的，判不出资格性",
                    "need": ["requirements"],
                    "manual_steps": ["先跑 tender_analyze/tender_checklist 取资格条款",
                                     "没有条款清单时不得给'合格'结论"]}
        if isinstance(bidder, dict):
            name = bidder.get("name") or bidder.get(u"投标人") or u""
            evidence = str(bidder.get("evidence") or bidder.get(u"材料") or u"")
        else:
            name, evidence = str(bidder or u""), u""
        segments = [s for s in re.split(u"[，,；;。\n]+", evidence) if s.strip()]
        results = []
        for req in reqs:
            req_text = req.get("requirement", "") if isinstance(req, dict) else str(req)
            tokens = self._qual_tokens(req_text)
            hits = [s for s in segments if any(t in s for t in tokens)]
            if not evidence or not hits:
                status = u"材料未体现"
            elif all(any(neg in h for neg in self._QUAL_NEGATIVE) for h in hits):
                status = u"不符合"
            else:
                status = u"符合"
            results.append({"requirement": str(req_text)[:60], "status": status,
                            "matched_evidence": hits[0][:60] if hits else ""})
        unmet = [r["requirement"] for r in results if r["status"] != u"符合"]
        out = {"ok": True, "bidder": name,
               "results": results, "qualified": not unmet,
               "not_qualified": [r["requirement"] for r in results
                                 if r["status"] == u"不符合"],
               "unproven": unmet,
               "note": u"判定只依据所给材料文本，关键词命中不等于资格具备，"
                       u"材料未体现也不等于不具备；资格性以证照原件与评标委员会认定为准"}
        if not evidence:
            out["manual_steps"] = [u"bidder 里没有 evidence（证照、业绩、人员材料的文本），"
                                   u"全部条款只能判'材料未体现'——把材料文本传进来再判"]
        return out

    def score_bids(self, bids, criteria, scoring_method="综合评分法", price_formula="最低价基准",
                   evaluators=None, drop_abnormal=True):
        if not bids:
            return {"ok": False, "reason": "无投标数据", "manual_steps": ["提供各投标人报价与评分"]}
        bids, bad_b = store.object_rows(
            bids, "bids",
            example='{"bidder":"甲公司","price":"1280000","scores":{"技术":42,"商务":16},"qualification":{"pass":true}}')
        criteria, bad_c = store.object_rows(
            criteria, "criteria", example='{"item":"技术","max_score":50,"note":"方案与业绩"}')
        if bad_b or bad_c:
            return {"ok": False, "reason": bad_b or bad_c, "need": ["bids", "criteria"]}
        prequal = []
        qualified = []
        for b in bids:
            qual = b.get("qualification") or {}
            if not isinstance(qual, dict):
                qual = {"pass": bool(qual)}
            if qual.get("pass") is False:
                prequal.append({"bidder": b.get("bidder"), "pass": False,
                                "reason": qual.get("reason", "资格性/符合性审查未通过")})
            else:
                prequal.append({"bidder": b.get("bidder"), "pass": True, "reason": ""})
                qualified.append(b)

        prices = [float(store.money(b.get("price", 0))) for b in qualified if b.get("price")]
        avg_price = sum(prices) / len(prices) if prices else 0
        low_ratio = float(config.env("ABNORMAL_LOW_RATIO", "0.5"))
        flags = []
        if drop_abnormal and avg_price:
            for b in qualified:
                p = float(store.money(b.get("price", 0)))
                if p and p < avg_price * low_ratio:
                    flags.append({"bidder": b.get("bidder"), "issue": "异常低价", "price": str(store.money(p)),
                                  "advice": "需澄清成本构成，不直接废标"})

        ev_rows = [str(x).strip() for x in store.as_list(evaluators) if str(x).strip()]
        ev_count = len(ev_rows) or None
        score_mismatch = []

        ranking = []
        over_scored = []
        for b in qualified:
            breakdown = []
            total = 0.0
            tech_score = 0.0
            scores = b.get("scores") or {}
            if not isinstance(scores, dict):
                scores = {}
            for c in criteria:
                item = c.get("item") or c.get("name")
                if not item:
                    continue
                # max_score 即该项分值；只给 weight 时按百分制折算，两种写法都收
                max_s = _num(c.get("max_score"), 0)
                if not max_s:
                    w = _num(c.get("weight"), 0)
                    max_s = w * 100 if 0 < w <= 1 else w
                raw = scores.get(item, 0)
                trimmed = False
                if isinstance(raw, (list, tuple)):
                    vals = [_num(x) for x in raw]
                    if ev_count and len(vals) != ev_count:
                        score_mismatch.append({"bidder": b.get("bidder"), "item": str(item),
                                               "评委人数": ev_count, "实际打分": len(vals)})
                    if not vals:
                        raw = 0
                    else:
                        if len(vals) >= 5:
                            # 五位及以上评委按惯例去掉一个最高分、一个最低分再取平均
                            vals = sorted(vals)[1:-1]
                            trimmed = True
                        raw = sum(vals) / float(len(vals))
                score = _num(raw)
                if max_s and score > max_s:
                    over_scored.append({"bidder": b.get("bidder"), "item": str(item),
                                        "scored": score, "max_score": max_s})
                    score = max_s
                weighted = score
                total += weighted
                breakdown.append({"criterion": item, "score": score, "max_score": max_s,
                                  "weighted": weighted, "comment": c.get("note", "")})
                if trimmed:
                    breakdown[-1]["trim"] = u"去掉一个最高分与一个最低分后取平均"
                if item in ("技术", "方案", "服务"):
                    tech_score += score
            price = float(store.money(b.get("price", 0)))
            price_score = 0.0
            if scoring_method == "综合评分法" and prices:
                base = min(prices) if "最低" in price_formula else avg_price
                price_score = round(base / price * 100, 2) if price else 0
                total += price_score * 0.3
            elif scoring_method == "最低评标价法":
                total = -price
            elif scoring_method == "性价比法":
                total = tech_score / price * 10000 if price else 0
            ranking.append({"bidder": b.get("bidder"), "total": round(total, 2),
                            "breakdown": breakdown, "price_score": price_score,
                            "tech_score": round(tech_score, 2), "price": str(store.money(price))})
        ranking.sort(key=lambda x: -x["total"])
        for i, r in enumerate(ranking, 1):
            r["rank"] = i

        sensitivity = {}
        if len(ranking) >= 2:
            lead = ranking[0]["total"] - ranking[1]["total"]
            sensitivity["第一名领先优势"] = round(lead, 2)
            sensitivity["若价格分权重±10%排名变化"] = "第一名优势 %s 分，权重微调通常不改变排名" % round(lead, 2) if lead > 5 else "排名可能随权重微调变化，建议复核"

        conclusion = "建议第一中标候选人为 %s，总分 %s" % (ranking[0]["bidder"], ranking[0]["total"]) if ranking else "无合格投标人"
        out = {"ok": True, "method": scoring_method, "prequalification": prequal,
               "ranking": ranking, "price基准": price_formula, "sensitivity": sensitivity,
               "flags": flags, "conclusion": conclusion,
               "confidence": "indicative",
               "disclaimer": "机器评分仅为初筛参考，正式结果以评标委员会评审与招标文件口径为准。"}
        if over_scored:
            out["评分异常需复核"] = over_scored
            out["manual_steps"] = ["下列单项得分超过该项分值上限，已按上限截断；请核对原始评分表是否录错"]
        if ev_rows:
            out["evaluators"] = {"count": len(ev_rows), "names": ev_rows,
                                 "note": u"评委名单由用户申报，本模块不核验其资格与回避关系"}
        if score_mismatch:
            out["score_count_mismatch"] = score_mismatch
            out.setdefault("manual_steps", []).append(
                u"下列单项的打分数与评委人数不一致，须核对是否漏录评委评分表")
        return out

    _FORM_SETS = {
        "bid": ["投标函", "法定代表人授权书", "报价一览表", "偏离表", "资格声明"],
        "qual": ["资格声明", "业绩一览表", "拟投入人员表"],
    }

    def export_forms(self, tender=None, ours=None, format="markdown", form_set="bid"):
        """投标表格模板：解析结果与我方要素能给到的先填上，给不到的留【待填】。

        只搬运已确定的事实，不替用户编内容——编出来的资质与业绩就是废标风险。
        """
        for key, value, hint in (("tender", tender, u"tender_analyze 的返回对象"),
                                 ("ours", ours, u"{\"名称\":\"…\",\"报价\":\"…\",\"工期\":\"…\"}")):
            if value is not None and not isinstance(value, dict):
                return {"ok": False, "reason": u"%s 须是对象，应形如 %s" % (key, hint),
                        "need": [key],
                        "manual_steps": [u"%s 留空也可以，模板会把对应处标成【待填】" % key]}
        t = tender or {}
        o = ours or {}
        if tender is not None and not t.get("ok", True):
            return {"ok": False, "reason": u"tender 不是有效的解析结果：%s" % t.get("reason", u"缺少 ok 标记"),
                    "manual_steps": [u"先 tender_analyze 解析招标文件，再把返回对象整包传进来"]}
        got = dict((k, self._pick(o, k)) for k in self._OURS_ALIASES) if o else {}
        project = t.get("project") or {}
        purchaser = project.get("purchaser") or u"【待填：采购人】"
        blanks = []

        def slot(value, label):
            if value not in (None, u"", [], {}):
                return str(value).strip()
            blanks.append(label)
            return u"【待填：%s】" % label

        wanted = self._FORM_SETS.get(str(form_set or "bid").strip() or "bid")
        if wanted is None:
            return {"ok": False, "reason": u"没有这套表单: %s" % form_set,
                    "valid_form_sets": sorted(self._FORM_SETS),
                    "manual_steps": [u"form_set 取 %s 之一" % u"、".join(sorted(self._FORM_SETS))]}
        forms = {}
        if u"投标函" in wanted:
            forms[u"投标函"] = (u"致：%s\n\n我方愿按招标文件要求参加 %s 投标，"
                              u"投标报价为 %s 元，工期/交货期 %s，质保期 %s。"
                              u"我方承诺投标文件所载内容真实有效，如有虚假愿承担相应责任。") % (
                purchaser, slot(project.get("name"), u"项目名称"),
                slot(got.get("price"), u"报价"), slot(got.get("duration"), u"工期"),
                slot(got.get("after_sales"), u"质保期"))
        if u"法定代表人授权书" in wanted:
            forms[u"法定代表人授权书"] = (
                u"我方 %s 法定代表人 %s 兹授权 %s 代表我方签署与递交 %s 的投标文件，"
                u"其法律后果由我方承担。授权范围限于本项目投标、澄清与签约。") % (
                slot(got.get("name"), u"投标人名称"),
                slot(None, u"法定代表人姓名"), slot(None, u"被授权人"),
                slot(project.get("name"), u"项目名称"))
        if u"报价一览表" in wanted:
            note = u"最高限价 %s" % project["ceiling_price"] if project.get("ceiling_price") \
                else slot(None, u"备注")
            forms[u"报价一览表"] = (u"| 项目 | 报价（元） | 备注 |\n|---|---|---|\n| %s | %s | %s |"
                                  % (slot(project.get("name"), u"项目名称"),
                                     slot(got.get("price"), u"报价"), note))
        if u"偏离表" in wanted:
            rows = [u"| 条款 | 招标要求 | 投标响应 | 偏离说明 |\n|---|---|---|---|"]
            for group, label in ((t.get("technical"), u"技术"), (t.get("commercial"), u"商务")):
                for item in (group or [])[:8]:
                    if not isinstance(item, dict):
                        continue
                    # 技术条走 item/spec、商务条走 term/detail，历史数据里也有 requirement
                    req = u""
                    for k in ("requirement", "item", "term", "spec", "detail", "text"):
                        if item.get(k):
                            req = str(item[k]).strip()
                            break
                    if req:
                        rows.append(u"| %s | %s | 【待填：我方响应】 | 无偏离/正偏离/负偏离 |"
                                    % (label, req[:40]))
            if len(rows) == 1:
                rows.append(u"| 【待填：条款号】 | 【待填：招标要求】 | 【待填：我方响应】 | 无偏离/正偏离/负偏离 |")
                blanks.append(u"招标条款")
            forms[u"偏离表"] = u"\n".join(rows)
        if u"资格声明" in wanted:
            forms[u"资格声明"] = (
                u"我方声明具备 %s 招标文件要求的全部资格条件：%s。所附材料真实有效。\n"
                u"声明人：%s　日期：【待填：日期】") % (
                slot(project.get("name"), u"项目名称"),
                slot(got.get("qualification"), u"资质"), slot(got.get("name"), u"投标人名称"))
        if u"业绩一览表" in wanted:
            forms[u"业绩一览表"] = (u"| 项目名称 | 委托人 | 合同金额 | 完成时间 | 证明材料 |\n"
                                  u"|---|---|---|---|---|\n| %s | 【待填】 | 【待填】 | 【待填】 | 【待填】 |"
                                  % slot(got.get("cases"), u"同类业绩"))
        if u"拟投入人员表" in wanted:
            forms[u"拟投入人员表"] = (u"| 岗位 | 姓名 | 职称/资格 | 到位时间 |\n|---|---|---|---|\n| %s |"
                                    u"【待填】 |【待填】 | 【待填】 |" % slot(got.get("team"), u"项目班子"))

        plain = str(format or u"markdown").strip().lower() not in (u"markdown", u"md", u"")
        if plain:
            doc = u"\n\n".join(u"%s\n%s" % (k, v.replace(u"|", u"\t")) for k, v in forms.items())
        else:
            doc = u"\n\n".join(u"## %s\n%s" % (k, v) for k, v in forms.items())
        return {"ok": True, "format": format, "form_set": form_set, "forms": forms,
                "document": doc, "prefilled": sorted(k for k in got if got[k]),
                "unfilled": sorted(set(blanks)),
                "fill_notes": u"【待填】处逐项填写不得留空；偏离表逐条对应招标条款；"
                              u"未提供的信息不得凭印象填写。"}

    def bid_review(self, bidder, scoring=None):
        """讲标自查：有 breakdown 就按分找短板，没有就只列待补项。"""
        rows, err = store.object_rows(
            scoring, "scoring",
            example='[{"criterion":"技术方案","score":18,"max_score":25,"weighted":18}]',
            accept_str="criterion")
        if err:
            return {"ok": False, "reason": err, "need": ["scoring"],
                    "manual_steps": ["scoring 传 tender_score_bids 排名里我方那条的 breakdown",
                                     "整包粘贴上一工具返回时保持 JSON 结构，别传成一句话"]}
        items, other_bidders = _flatten_scoring(rows, bidder)
        weak, full, missing, no_max = [], [], [], 0
        for r in items:
            criterion = r.get("criterion") or r.get("item") or r.get("项目")
            mx = _num(r.get("max_score") or r.get("满分") or r.get("max"))
            sc_raw = r.get("score") if r.get("score") is not None else r.get("得分")
            if mx <= 0:
                no_max += 1
                continue
            if not _has_number(sc_raw):
                missing.append(criterion)
                continue
            sc = _num(sc_raw)
            if sc >= mx - 1e-9:
                full.append(criterion)
            elif sc / mx <= 0.8:
                weak.append({"criterion": criterion,
                             "score": round(sc, 2), "max_score": round(mx, 2),
                             "lost": round(mx - sc, 2),
                             "lost_pct": round((mx - sc) / mx * 100, 1)})
        usable = len(weak) + len(full)
        weak.sort(key=lambda x: -x["lost"])
        out = {"ok": True, "bidder": bidder, "weak_points": weak[:5],
               "full_marks": full,
               "可能被追问": ["报价成本构成", "工期保障措施", "售后服务承诺", "类似项目案例"],
               "note": "可能被追问为通用清单；弱项一律以实际扣分数据为准"}
        if missing:
            out["missing_scores"] = missing
            out.setdefault("manual_steps", []).append(
                "%s 没有分数，未计入弱项（缺数据不等于零分，别按满分丢失去讲）" % "、".join(str(x) for x in missing))
        if no_max:
            out["items_without_max_score"] = no_max
        if weak:
            out["讲标重点"] = ["优先解释失分最多的 %s（差 %s 分），说明补救措施与可核验证据" %
                              (weak[0]["criterion"], weak[0]["lost"])]
        elif usable:
            out["讲标重点"] = ["各项均未失分：讲标重点转向差异化的实施细节与过往业绩可核验性"]
        else:
            if items and missing and not no_max:
                out["reason"] = "scoring 的 %d 项都还没打分，无从判断弱点" % len(missing)
                out["need"] = ["scoring"]
                out["manual_steps"] = ["先把各项 score 补齐（评标报告或 tender_score_bids 的 breakdown）",
                                       "没打分之前不要凭印象定讲标重点"]
            elif items:
                out["reason"] = "scoring 里 %d 项都没有 max_score/满分，算不出失分比例" % len(items)
                out["need"] = ["scoring"]
                out["manual_steps"] = ["每项补 max_score（该项满分），失分才有的算",
                                       "直接从 tender_score_bids 的 breakdown 复制，别手抄"]
            elif other_bidders:
                out["reason"] = "scoring 里没有 %s 的分项（贴进来的是 %s 那条）" % (
                    bidder, "、".join(str(x) for x in other_bidders))
                out["need"] = ["scoring"]
                out["manual_steps"] = ["从 ranking 里挑 bidder 等于 %s 的那条整包传进来" % bidder,
                                       "或只传那条的 breakdown 数组"]
            else:
                out["reason"] = "未给 scoring（tender_score_bids 排名里我方那条），算不出失分点"
                out["manual_steps"] = ["先跑 tender_score_bids，把 ranking 里我方那条传 scoring",
                                       "没有评分数据时不要凭感觉写弱点"]
        return out

    def win_loss_review(self, bids, our_bidder=None):
        """开标复盘：用各家分项得分算清差在哪一项、差多少，不空谈'复盘维度'。"""
        rows, err = store.object_rows(bids, "bids",
            example='{"bidder":"甲司","total":86.5,"scores":{"技术方案":30,"商务":20}}',
            accept_str="bidder")
        if err:
            return {"ok": False, "reason": err, "need": ["bids"],
                    "manual_steps": ["bids 传数组，每项形如 {bidder,total,scores}",
                                     "整包粘贴 tender_score_bids 返回时保持 JSON 结构"]}
        rows = [r for r in rows if isinstance(r, dict)]
        if len(rows) < 2:
            return {"ok": False, "reason": "至少两家投标数据才能复盘差距",
                    "need": ["bids"],
                    "manual_steps": ["bids 传各家得分：[{bidder,total,scores}]",
                                     "只有一家时改用 tender_score_bids 先看排名"]}
        totals = [(_num(r.get("total") if r.get("total") is not None else r.get("总分")), r) for r in rows]
        totals.sort(key=lambda x: -x[0])
        top_score, top_row = totals[0]
        ours = None
        if our_bidder:
            for r in rows:
                if str(r.get("bidder") or r.get("投标人") or "") == str(our_bidder):
                    ours = r
                    break
            if ours is None:
                return {"ok": False, "reason": "bids 里找不到 %s" % our_bidder,
                        "need": ["our_bidder"],
                        "manual_steps": ["our_bidder 照 bids 里的 bidder 原样写",
                                         "不确定我方是谁就留空，按第一名当对照并在输出里说明"]}
        else:
            ours = top_row
        our_total_raw = ours.get("total") if ours.get("total") is not None else ours.get("总分")
        if not _has_number(our_total_raw):
            return {"ok": False,
                    "reason": "%s 没有 total（总分），排不出名次" %
                              (ours.get("bidder") or ours.get("投标人") or our_bidder),
                    "need": ["bids"],
                    "manual_steps": ["bids 每条补上 total（各家评标总分）",
                                     "拿不到总分时先看 tender_score_bids 的分项，别猜名次"]}
        missing_totals = [srow.get("bidder") or srow.get("投标人")
                          for srow in rows
                          if srow is not ours
                          and not _has_number(srow.get("total")
                                              if srow.get("total") is not None
                                              else srow.get("总分"))]
        our_total = _num(our_total_raw)
        rank = 1 + sum(1 for s, _ in totals if s > our_total)
        gaps = []
        our_scores = ours.get("scores") or ours.get("得分") or {}
        for srow in rows:
            if srow is ours:
                continue
            ss = srow.get("scores") or srow.get("得分") or {}
            if not isinstance(ss, dict) or not isinstance(our_scores, dict):
                continue
            for item, val in ss.items():
                if not isinstance(our_scores.get(item), (int, float, str)):
                    continue
                diff = _num(val) - _num(our_scores.get(item))
                if diff > 1e-9:
                    gaps.append({"对手": srow.get("bidder") or srow.get("投标人"),
                                 "评分项": item, "对手得分": _num(val),
                                 "我方得分": _num(our_scores.get(item)),
                                 "差距": round(diff, 2)})
        gaps.sort(key=lambda x: -x["差距"])
        out = {"ok": True, "our_bidder": ours.get("bidder") or ours.get("投标人"),
               "our_total": our_total, "our_rank": rank, "field_size": len(rows),
               "top_bidder": top_row.get("bidder") or top_row.get("投标人"),
               "top_total": top_score, "total_gap_to_top": round(top_score - our_total, 2),
               "分项差距": gaps[:8],
               "复盘维度": ["失分集中在哪一项", "对手强项的支撑材料是什么",
                            "我方能否在澄清/答辩环节补证", "下一个标段的模板与资质缺口"],
               "manual_steps": ["差距只说明分数差在哪，不说明评标是否公正；结论需结合评标报告人工判断"]}
        if missing_totals:
            out["missing_totals"] = missing_totals
            out.setdefault("manual_steps", []).append(
                "%s 缺总分，按 0 计入名次基准：our_rank 只会偏乐观，补齐后再看" %
                "、".join(str(x) for x in missing_totals))
        if not gaps:
            out["note"] = "各家未提供分项 scores，只能算总分差；要定位失分项请补分项数据"
        if rank == 1:
            out["note"] = "我方排名第一：复盘重点转为固化中标方案与履约风险（中标不等于好干）"
        return out
