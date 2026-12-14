# -*- coding: utf-8 -*-
"""珅府票据归集：从邮箱扫描发票/行程单/住宿/餐饮/交通/流水，结构化抽取、验真、按期间打包成 zip。

诚实原则：离线只做结构校验，联网验真仅在配置 HESHEN_TAX_VERIFY_URL 时尝试，绝不伪造结果、绝不落凭证。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import re
import shutil
import urllib.error
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

from . import config
from . import store
from .logger_util import get_logger
from .mail_bridge import MailBridge, as_date

_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("invoice")
    return _log


DOC_KINDS = {
    "fapiao": {"label_cn": "增值税发票", "keywords": ["发票", "增值税", "全电", "数电", "开票", "invoice"]},
    "itinerary": {"label_cn": "行程单", "keywords": ["行程单", "机票", "登机牌", "火车票", "高铁", "车票", "航空", "航班", "itinerary", "boarding"]},
    "hotel": {"label_cn": "住宿", "keywords": ["住宿", "酒店", "宾馆", "入住", "房费", "hotel"]},
    "meal": {"label_cn": "餐饮", "keywords": ["餐饮", "餐费", "餐厅", "饭店", "用餐", "工作餐", "聚餐", "meal", "catering"]},
    "transport": {"label_cn": "交通", "keywords": ["交通", "出租", "打车", "网约车", "滴滴", "高速", "过路", "通行费", "停车", "公交", "地铁", "taxi", "出行"]},
    "flow": {"label_cn": "银行流水", "keywords": ["流水", "对账单", "交易明细", "银行回单", "statement"]},
    "other": {"label_cn": "其他", "keywords": []},
}
# 文件名里出现这些"凭证本体"名词时按强证据计
_STRONG = {"发票", "行程单"}
# 同分时按此优先级裁决（"凭证本体"类优先于消费场景类）
_KIND_PRIORITY = ["flow", "fapiao", "itinerary", "hotel", "meal", "transport"]

# 单笔限额兜底（元），可用 HESHEN_EXPENSE_LIMIT_* 覆盖
_DEFAULT_LIMITS = {"meal": 300, "hotel": 600, "transport": 300}

FIELD_LABELS = {
    "invoice_code": "发票代码",
    "invoice_number": "发票号码",
    "issue_date": "开票日期",
    "amount_total": "价税合计",
    "amount_net": "金额(不含税)",
    "tax_amount": "税额",
    "buyer_name": "购买方名称",
    "seller_name": "销售方名称",
    "check_code": "校验码后6位",
    "invoice_type": "发票类型",
}

_PATTERNS = [
    ("invoice_code", r"发票代码\s*[:：]?\s*(\d{10,12})\b"),
    ("invoice_number", r"(?:发票号码|数电票号码)\s*[:：]?\s*(\d{8,20})\b"),
    ("issue_date", r"开票日期\s*[:：]?\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}[-/.]\d{1,2}[-/.]\d{1,2})"),
    ("amount_total", r"价税合计[^\n]{0,40}?[¥￥]?\s*([\d,]+\.\d{1,2}|\d+)"),
    ("tax_amount", r"(?:合计税额|税额)\s*[:：]?\s*[¥￥]?\s*([\d,]+\.\d{1,2})"),
    ("amount_net", r"(?:合计金额|金额)\s*[:：]?\s*[¥￥]?\s*([\d,]+\.\d{1,2})"),
    ("buyer_name", r"(?:购\s*买\s*方\s*名\s*称|购买方名\s*称|购\s*买\s*方|购买方)\s*[:：]?\s*([^\s，,。；;:：()（）]{2,40})"),
    ("seller_name", r"(?:销\s*售\s*方\s*名\s*称|销售方名\s*称|销\s*售\s*方|销售方)\s*[:：]?\s*([^\s，,。；;:：()（）]{2,40})"),
    ("check_code", r"校\s*验\s*码\s*[:：]?\s*(\d{6,20})"),
]

_MANUAL_VERIFY_STEPS = [
    "打开全国增值税发票查验平台 https://inv-veri.chinatax.gov.cn",
    "录入发票代码、发票号码、开票日期、价税合计、校验码后6位",
    "完成滑块验证后核对查验结果与销售方、购买方抬头",
    "查验通过截图存档，与报销单一并附卷",
]

_SCAN_MANUAL_STEPS = [
    "配置 HESHEN_IMAP_HOST 等邮箱环境变量后重试",
    "或把发票邮件另存为 .eml / 附件导出为 PDF 交我离线解析归集",
]


class InvoiceCollector(object):
    """票据归集器。mail 可注入 MailBridge（或鸭子类型替身）便于测试。"""

    def __init__(self, work_dir=None, mail=None):
        self.work_dir = Path(work_dir) if work_dir else config.data_dir("expense")
        self.mail = mail if mail is not None else MailBridge()

    # ---------- 分类 ----------

    @staticmethod
    def classify(filename, body_text=None):
        fname = (filename or "").lower()
        body = body_text or ""
        scores, matched = {}, {}
        for kind, spec in DOC_KINDS.items():
            if kind == "other":
                continue
            for kw in spec["keywords"]:
                if kw.lower() in fname:
                    scores[kind] = scores.get(kind, 0) + (4 if kw in _STRONG else 2)
                    matched.setdefault(kind, []).append(kw)
                elif body and kw in body:
                    scores[kind] = scores.get(kind, 0) + 1
                    matched.setdefault(kind, []).append(kw)
        if not scores:
            return {"kind": "other", "label_cn": DOC_KINDS["other"]["label_cn"], "matched": [], "confidence": 0.1}
        best = max(scores.items(),
                   key=lambda kv: (kv[1], -_KIND_PRIORITY.index(kv[0])))
        confidence = round(min(1.0, 0.4 + 0.2 * best[1]), 2)
        return {"kind": best[0], "label_cn": DOC_KINDS[best[0]]["label_cn"],
                "matched": matched[best[0]], "confidence": confidence}

    # ---------- 扫描 ----------

    def scan(self, since=None, until=None, folders=("INBOX",), account=None, kinds=None, min_confidence=0.0):
        candidates = []
        for folder in folders or ("INBOX",):
            r = self.mail.fetch_messages(mailbox=folder, since=since, until=until, limit=200, account=account)
            if not r.get("ok"):
                return {"ok": False, "reason": r.get("reason"),
                        "manual_steps": list(r.get("manual_steps") or _SCAN_MANUAL_STEPS)}
            for m in r.get("messages", []):
                body = m.get("body_text") or ""
                picked = []
                for att in m.get("attachments") or []:
                    fname = att.get("filename") or ""
                    # 文件名信息不足时借正文关键词佐证
                    info = self.classify(fname, body if len(fname) < 6 else None)
                    if info["kind"] != "other":
                        picked.append((fname, info, "邮件附件"))
                if not picked:
                    info = self.classify(m.get("subject") or "", body)
                    if info["kind"] != "other":
                        picked.append(((m.get("subject") or "(无题邮件)") + ".eml", info, "正文型票据（无匹配附件）"))
                for filename, info, note in picked:
                    if kinds and info["kind"] not in kinds:
                        continue
                    if info["confidence"] < float(min_confidence):
                        continue
                    fields = self.extract_invoice_fields(body).get("fields", {}) if info["kind"] == "fapiao" else {}
                    candidates.append({
                        "candidate_id": store.new_id("cand"),
                        "uid": m.get("uid"),
                        "subject": m.get("subject"),
                        "sender": m.get("sender"),
                        "date": m.get("date"),
                        "folder": m.get("folder") or folder,
                        "kind": info["kind"],
                        "label_cn": info["label_cn"],
                        "confidence": info["confidence"],
                        "matched": info["matched"],
                        "files": [{"filename": filename, "path_or_uid": m.get("uid"),
                                   "bytes": att_bytes(att_list=m.get("attachments") or [], filename=filename)}],
                        "note": note,
                        "amount": fields.get("amount_total"),
                        "fields": fields,
                        "body_text": body[:800] if body else "",
                    })
        by_kind = {}
        for c in candidates:
            by_kind[c["kind"]] = by_kind.get(c["kind"], 0) + 1
        return {"ok": True, "candidates": candidates,
                "summary": {"by_kind": by_kind, "count": len(candidates)}}

    # ---------- 抽取 ----------

    @staticmethod
    def extract_invoice_fields(text):
        text = text or ""
        fields, raw_hits = {}, {}
        for name, pat in _PATTERNS:
            m = re.search(pat, text)
            if not m:
                continue
            value = m.group(1).strip()
            if name in ("amount_total", "tax_amount", "amount_net"):
                value = float(store.money(value))
            elif name == "issue_date":
                d = store.parse_date(value)
                if d:
                    value = d.isoformat()
            elif name == "check_code":
                digits = re.sub(r"\D", "", value)
                value = digits[-6:] if len(digits) >= 6 else digits
            fields[name] = value
            raw_hits[name] = m.group(0).strip()[:120]
        itype = None
        for probe, label in (("电子普通发票", "增值税电子普通发票"), ("电子专用发票", "增值税电子专用发票"),
                             ("增值税专用发票", "增值税专用发票"), ("专用发票", "增值税专用发票"),
                             ("机动车销售统一发票", "机动车销售统一发票"),
                             ("数电", "电子发票（数电票）"), ("全电", "电子发票（数电票）"),
                             ("电子发票", "电子发票"), ("普通发票", "增值税普通发票")):
            if probe in text:
                itype = label
                break
        if itype:
            fields["invoice_type"] = itype
            raw_hits["invoice_type"] = itype
        required = ("invoice_number", "issue_date", "amount_total")
        missing = [FIELD_LABELS[k] for k in required if k not in fields]
        if "invoice_code" not in fields and len(str(fields.get("invoice_number", ""))) != 20:
            missing.append(FIELD_LABELS["invoice_code"])
        return {"fields": fields, "missing": missing, "raw_hits": raw_hits}

    # ---------- 验真 ----------

    def verify(self, invoice=None, invoice_code=None, invoice_number=None,
               issue_date=None, amount=None, check_code=None):
        src = {}
        if isinstance(invoice, dict):
            if isinstance(invoice.get("fields"), dict):
                src.update(invoice["fields"])
            for k in ("invoice_code", "invoice_number", "issue_date", "amount_total",
                      "tax_amount", "check_code"):
                if invoice.get(k) is not None:
                    src[k] = invoice[k]
        for k, v in (("invoice_code", invoice_code), ("invoice_number", invoice_number),
                     ("issue_date", issue_date), ("amount_total", amount), ("check_code", check_code)):
        	# 显式入参覆盖 invoice 里的值
            if v is not None:
                src[k] = v

        checks = []
        state = {"hard": False, "soft": False}

        def add(name, passed, detail, hard=False):
            checks.append({"name": name, "passed": bool(passed), "detail": detail})
            if not passed:
                state["hard" if hard else "soft"] = True

        number = str(src.get("invoice_number") or "").strip()
        code = str(src.get("invoice_code") or "").strip()
        date_val = src.get("issue_date")
        av = tv = None
        if src.get("amount_total") is not None:
            try:
                av = float(store.money(src["amount_total"]))
            except (TypeError, ValueError):
                av = None
        if src.get("tax_amount") is not None:
            try:
                tv = float(store.money(src["tax_amount"]))
            except (TypeError, ValueError):
                tv = None

        missing_items = []
        if not number:
            missing_items.append("发票号码")
        if not date_val:
            missing_items.append("开票日期")
        if av is None:
            missing_items.append("价税合计")

        if number:
            ok_len = len(number) in (8, 20)
            add("发票号码位数", ok_len, "号码 %d 位（合规为 8 位旧票或 20 位数电票）" % len(number), hard=not ok_len)
            if len(number) == 8 and not code:
                add("代码配套", False, "8 位号码旧式发票应附 10-12 位发票代码")
        else:
            add("发票号码位数", False, "缺少发票号码")

        if code:
            ok_code = code.isdigit() and len(code) in (10, 12)
            add("发票代码结构", ok_code,
                "代码 %d 位纯数字" % len(code) if ok_code else "发票代码应为 10 或 12 位纯数字", hard=not ok_code)
            if ok_code and len(code) == 10:
                yy = int(code[4:6])
                future = yy > (date.today().year % 100) + 1
                add("代码年份位", not future,
                    "第5-6位年份码 %s%s" % (code[4:6], "，晚于当前年度，可疑" if future else ""))
        elif number and len(number) != 20:
            add("发票代码结构", False, "非数电票却缺少发票代码")

        if date_val:
            d = as_date(date_val)
            if d is None:
                add("开票日期可解析", False, "日期格式无法识别: %s" % date_val, hard=True)
            else:
                add("开票日期非未来", d <= date.today(),
                    "%s（今天 %s）" % (d.isoformat(), date.today().isoformat()), hard=d > date.today())

        if av is not None:
            add("金额为正", av > 0, "价税合计 %.2f" % av, hard=av <= 0)
        if src.get("amount_total") is not None and av is None:
            add("金额为正", False, "金额无法解析", hard=True)

        if av is not None and tv is not None:
            ok = 0 <= tv <= av
            add("价税勾稽", ok, "税额 %.2f / 价税合计 %.2f%s" % (tv, av, "" if ok else "，税额不应大于价税合计"),
                hard=tv > av if not ok else False)
            if ok and av > 0:
                ratio = tv / av
                add("税率合理性", ratio <= 0.45, "税额占比 %.1f%%" % (ratio * 100))
        elif av is not None:
            add("价税勾稽", False, "缺税额，离线无法勾稽（联网查验需要）")

        cc = re.sub(r"\D", "", str(src.get("check_code") or ""))
        if cc:
            add("校验码格式", len(cc) >= 6, "已记录后6位 %s，校验码真值须查验平台核验" % cc[-6:])
        else:
            add("校验码格式", False, "未提供校验码后6位（联网查验需要）")

        endpoint = config.env("TAX_VERIFY_URL")
        channel = "endpoint" if endpoint else "offline"
        endpoint_ok = None
        if endpoint and not state["hard"] and not missing_items:
            payload = {
                "invoiceCode": code or None,
                "invoiceNumber": number or None,
                "invoiceDate": str(store.parse_date(date_val) or date_val),
                "totalAmount": av,
                "checkCode": cc[-6:] if cc else None,
            }
            try:
                req = urllib.request.Request(
                    endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8", "replace"))
                endpoint_ok = (data.get("success") is True
                               or str(data.get("code", "")) in ("0", "200")
                               or (isinstance(data.get("result"), dict) and data["result"].get("valid")))
                add("联网查验", bool(endpoint_ok), "接口返回判读为%s（字段按通用约定解析）" % ("通过" if endpoint_ok else "未通过"))
            except (urllib.error.URLError, OSError, ValueError) as e:
                _get_log().warning("联网查验失败: %s", config.redact(e))
                return {"ok": False, "status": "needs_manual",
                        "reason": "联网查验请求失败: %s" % config.redact(e),
                        "checks": checks, "verify_channel": "endpoint",
                        "manual_steps": list(_MANUAL_VERIFY_STEPS)}
        elif endpoint:
            channel = "endpoint"

        if state["hard"]:
            status = "failed"
        elif missing_items:
            status = "needs_manual"
        elif channel == "endpoint" and endpoint_ok:
            status = "passed"
        else:
            status = "structural_only"
        out = {"ok": status != "failed", "status": status, "checks": checks, "verify_channel": channel,
               "missing_required": missing_items}
        if status != "passed":
            out["manual_steps"] = list(_MANUAL_VERIFY_STEPS)
        if state["soft"]:
            out["note"] = "存在结构层面疑点，详见 checks"
        return out

    def detect_sequential(self, invoices):
        """同代码（或同为数电无代码）下号码连号 >=2 张的分组——虚开/拆单风险信号。"""
        by_code = {}
        for inv in invoices or []:
            fields = inv.get("fields") if isinstance(inv.get("fields"), dict) else inv
            number = str(fields.get("invoice_number") or "").strip()
            if not number.isdigit():
                continue
            code = str(fields.get("invoice_code") or "").strip()
            by_code.setdefault(code, []).append((number, inv))
        runs_out = []
        for code, items in by_code.items():
            items.sort(key=lambda x: int(x[0]))
            run = [items[0]]
            for prev, cur in zip(items, items[1:]):
                if len(cur[0]) == len(prev[0]) and int(cur[0]) == int(prev[0]) + 1:
                    run.append(cur)
                else:
                    if len(run) >= 2:
                        runs_out.append((code, run))
                    run = [cur]
            if len(run) >= 2:
                runs_out.append((code, run))
        return [{"invoice_code": code or None,
                 "numbers": [n for n, _ in run],
                 "count": len(run),
                 "risk": "连号发票多为同批开具，需核验业务真实性（虚开风险信号）",
                 "invoices": [inv for _, inv in run]}
                for code, run in runs_out]

    # ---------- 打包 ----------

    def _gather_file(self, cand, file_entry, dest_dir, missing):
        """把候选文件落到 dest_dir，返回落盘路径；取不到则记入 missing。"""
        name = file_entry.get("filename") or "未命名"
        por = file_entry.get("path_or_uid")
        target_dir = Path(dest_dir)
        # 已是本地路径（或可解析为绝对/相对存在的文件）直接复制
        p = Path(str(por))
        if p.is_file():
            dest = MailBridge._unique_path(target_dir, name)
            shutil.copy2(str(p), str(dest))
            return dest
        r = self.mail.download_attachments(por, str(target_dir), only=[name])
        if r.get("ok"):
            for saved in r.get("saved", []):
                if saved.get("filename") == name or not saved.get("filename"):
                    return Path(saved["path"])
            if r.get("saved"):
                return Path(r["saved"][0]["path"])
        missing.append("%s（uid=%s）: %s" % (cand.get("label_cn"), por, r.get("reason") or "未取得附件"))
        return None

    def build_package(self, candidates, output_dir, period_label=None, group_by="date",
                      date_span="month", include_manifest=True, include_body_texts=False):
        if not candidates:
            return {"ok": False, "reason": "没有可打包的候选（请先 scan）",
                    "manual_steps": ["调用 scan 归集候选后再打包"]}
        candidates, bad = store.object_rows(
            candidates, "candidates",
            example='{"uid":"inv-1","kind":"fapiao","label_cn":"发票","date":"2026-06-15","saved":[{"path":"D:/x.pdf"}]}')
        if bad:
            return {"ok": False, "reason": bad, "need": ["candidates"]}
        out_root, bad_dir = config.writable_dir(output_dir, param="output_dir")
        if bad_dir:
            return {"ok": False, "reason": bad_dir,
                    "manual_steps": ["例如 output_dir=D:/报销归档/2026-01"]}
        dates = [as_date(c.get("date")) for c in candidates]
        dates = [d for d in dates if d]
        start = min(dates) if dates else None
        end = max(dates) if dates else None
        if period_label:
            label = str(period_label)
        elif start and end and date_span == "month" and (start.year, start.month) == (end.year, end.month):
            label = start.strftime("%Y-%m")
        elif start and end:
            label = "%s_%s" % (start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
        else:
            label = "未分类期间"
        gb = str(group_by or "date").strip().lower()
        if gb not in ("date", "kind"):
            return {"ok": False,
                    "reason": "group_by 只支持 date（按票据日期分目录）或 kind（按类别分目录），收到 %r" % group_by,
                    "manual_steps": ["报销归档一般用 group_by=date，配合 date_span=month 一层一月"]}
        base = out_root / label
        base.mkdir(parents=True, exist_ok=True)

        missing, count_by_kind, total, undated = [], {}, 0.0, 0
        manifest_rows = []
        for cand in candidates:
            kind = cand.get("kind") or "other"
            kind_label = DOC_KINDS.get(kind, {}).get("label_cn", kind)
            cdate = as_date(cand.get("date"))
            if gb == "date":
                # 日期缺失的材料单独归到"未标注日期"，不混进任何一天，免得对不上账
                if cdate is None:
                    undated += 1
                leaf = base / (cdate.strftime("%Y%m%d") if cdate else "未标注日期") / kind_label
            else:
                leaf = base / kind_label
            leaf.mkdir(parents=True, exist_ok=True)
            count_by_kind[kind] = count_by_kind.get(kind, 0) + 1
            amount = cand.get("amount")
            if amount:
                total += float(amount)
            for fe in cand.get("files") or [{"filename": cand.get("subject"), "path_or_uid": cand.get("uid")}]:
                got = self._gather_file(cand, fe, leaf, missing)
                saved_path = str(got) if got else ""
                if got is None:
                    continue
                manifest_rows.append({
                    "类别": DOC_KINDS.get(kind, {}).get("label_cn", kind),
                    "日期": str(as_date(cand.get("date")) or ""),
                    "文件": Path(saved_path).name,
                    "金额": "%.2f" % float(amount) if amount else "",
                    "验真状态": cand.get("verify_status") or "未验真",
                    "来源邮件主题": cand.get("subject") or "",
                    "发件人": cand.get("sender") or "",
                    "备注": cand.get("note") or "",
                })
            if include_body_texts and cand.get("body_text"):
                (leaf / ("%s_正文.txt" % MailBridge._safe_filename(str(cand.get("uid"))))).write_text(
                    cand["body_text"], encoding="utf-8")
        seq_groups = self.detect_sequential([c for c in candidates if c.get("kind") == "fapiao"])
        seq_invoices = sum(g["count"] for g in seq_groups)

        if not manifest_rows:
            missing.append("所有附件均未能取得（邮箱未配置或 uid 失效）")
        if not count_by_kind.get("增值税发票"):
            missing.append("未见任何增值税发票材料")
        if seq_invoices:
            missing.append("发现 %d 张连号发票，建议重点核验" % seq_invoices)
        if undated:
            missing.append("%d 份材料没有可解析的日期，已单独放入 未标注日期 目录，请人工补日期" % undated)

        period_start = start or date.today().replace(day=1)
        period_end = end or date.today()
        if include_manifest:
            csv_text = store.to_csv(manifest_rows, columns=list(manifest_rows[0].keys()) if manifest_rows else
                                    ["类别", "日期", "文件", "金额", "验真状态", "来源邮件主题", "发件人", "备注"])
            (base / "报销清单.csv").write_text(csv_text or "﻿类别,日期,文件,金额,验真状态,来源邮件主题,发件人,备注\n",
                                               encoding="utf-8")
        verify_summary = {}
        for cand in candidates:
            st = cand.get("verify_status") or "未验真"
            verify_summary[st] = verify_summary.get(st, 0) + 1
        kinds_txt = "、".join("%s %d 张" % (DOC_KINDS.get(k, {}).get("label_cn", k), v)
                             for k, v in count_by_kind.items()) or "无"
        lines = ["# 报销材料呈报说明", "",
                 "- 期间：%s 至 %s（标签：%s）" % (period_start.isoformat(), period_end.isoformat(), label),
                 "- 材料类别与张数：%s" % kinds_txt,
                 "- 目录分层：%s" % ("按票据日期（未标注日期的另置）" if gb == "date" else "按材料类别"),
                 "- 合计金额：%.2f 元" % total,
                 "- 验真状态汇总：%s" % ("、".join("%s %d" % (k, v) for k, v in verify_summary.items()) or "未验真"),
                 "- 连号发票组：%d 组" % len(seq_groups), ""]
        if missing:
            lines += ["## 待补材料"] + ["- %s" % m for m in missing]
        (base / "呈报说明.md").write_text("\n".join(lines), encoding="utf-8")

        # zip 命名：报销材料_<起>_<止>_<序号>.zip，存在则序号+1，绝不覆盖
        stem = "报销材料_%s_%s" % (period_start.strftime("%Y%m%d"), period_end.strftime("%Y%m%d"))
        seq = 1
        zip_path = out_root / ("%s_%d.zip" % (stem, seq))
        while zip_path.exists():
            seq += 1
            zip_path = out_root / ("%s_%d.zip" % (stem, seq))
        out_root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    zf.write(str(p), arcname=str(p.relative_to(base.parent)))

        return {"ok": True, "zip_path": str(zip_path), "folder_path": str(base),
                "period_label": label, "group_by": gb, "undated_count": undated,
                "count_by_kind": count_by_kind,
                "total_amount": round(total, 2), "missing_required": missing,
                "manifest_rows": manifest_rows, "sequential_groups": seq_groups}

    # ---------- 报销合规 ----------

    def reimbursable_check(self, candidates):
        buckets = {"reimbursable": [], "doubtful": [], "rejected": []}
        cands, bad = store.object_rows(
            candidates, "candidates",
            example='{"kind":"fapiao","date":"2026-06-15","fields":{"amount":1200,"invoice_code":"...","payee":"公司名"}}')
        if bad:
            return {"ok": False, "reason": bad, "need": ["candidates"]}
        limits = {
            "meal": config.env_int("EXPENSE_LIMIT_MEAL", _DEFAULT_LIMITS["meal"]),
            "hotel": config.env_int("EXPENSE_LIMIT_HOTEL", _DEFAULT_LIMITS["hotel"]),
            "transport": config.env_int("EXPENSE_LIMIT_TRANSPORT", _DEFAULT_LIMITS["transport"]),
        }
        company = config.env("COMPANY_NAME")
        current_year = store.now().year
        has_itinerary = any(c.get("kind") == "itinerary" for c in cands)
        fapiao_fields = [c.get("fields") or {} for c in cands if c.get("kind") == "fapiao"]
        seq_numbers = set()
        for g in self.detect_sequential(fapiao_fields):
            for n in g["numbers"]:
                seq_numbers.add(n)

        for c in cands:
            kind = c.get("kind") or "other"
            fields = c.get("fields") or {}
            if not fields and c.get("body_text") and kind == "fapiao":
                fields = self.extract_invoice_fields(c["body_text"]).get("fields", {})
            amount = c.get("amount") if c.get("amount") is not None else fields.get("amount_total")
            d = as_date(fields.get("issue_date") or c.get("date"))
            reasons = []
            status = "reimbursable"

            number = str(fields.get("invoice_number") or "")
            if kind == "fapiao" and number and len(number) not in (8, 20):
                reasons.append("发票号码位数异常（%d 位），不予受理" % len(number))
                buckets["rejected"].append(self._row(c, amount, reasons))
                continue
            if kind == "fapiao" and d and d.year < current_year:
                reasons.append("发票开票日期为 %d 年，跨年报销超时限" % d.year)
                status = "doubtful"
            if amount is not None and kind in limits and float(amount) > limits[kind]:
                reasons.append("单笔 %.2f 元超过%s标准上限 %s 元" % (float(amount), DOC_KINDS[kind]["label_cn"], limits[kind]))
                status = "doubtful"
            if amount is None and kind in ("meal", "hotel", "transport"):
                reasons.append("缺发票或金额不明，无法入账")
                status = "doubtful"
            if kind == "transport" and not has_itinerary:
                reasons.append("无行程单佐证出差事实")
                status = "doubtful"
            if number and number in seq_numbers:
                reasons.append("与其他发票号码连号，存在虚开风险，需重点核验")
                status = "doubtful"
            if kind == "fapiao" and company and fields.get("buyer_name"):
                buyer = str(fields["buyer_name"])
                if company not in buyer and buyer not in company:
                    reasons.append("抬头“%s”与公司“%s”不符" % (buyer, company))
                    status = "doubtful"
            buckets[status].append(self._row(c, amount, reasons or ["符合常见报销规则"]))
        return {"ok": True,
                "counts": {k: len(v) for k, v in buckets.items()},
                "reimbursable": buckets["reimbursable"],
                "doubtful": buckets["doubtful"],
                "rejected": buckets["rejected"],
                "limits_used": limits, "company_name": company}

    @staticmethod
    def _row(cand, amount, reasons):
        return {"candidate_id": cand.get("candidate_id"), "kind": cand.get("kind"),
                "label_cn": cand.get("label_cn") or DOC_KINDS.get(cand.get("kind") or "other", {}).get("label_cn"),
                "date": cand.get("date"), "amount": float(amount) if amount is not None else None,
                "subject": cand.get("subject"), "reasons": list(reasons)}


def att_bytes(att_list, filename):
    for a in att_list:
        if a.get("filename") == filename:
            return a.get("bytes")
    return None
