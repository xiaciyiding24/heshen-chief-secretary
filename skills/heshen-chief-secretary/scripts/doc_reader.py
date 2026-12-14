# -*- coding: utf-8 -*-
"""珅府文档解读：PDF / docx / pptx / txt / md / csv / eml 抽文本、出要点、汇总呈报。

纯标准库，且诚实——抽不出文字就明说，绝不输出乱码或编造事实。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import csv
import difflib
import io
import re
import zipfile
import zlib
from pathlib import Path

from . import config
from . import store

SUPPORTED = {".pdf", ".docx", ".pptx", ".txt", ".md", ".csv", ".eml"}

_STOPWORDS = set("的 了 和 是 在 我 有 和 就 不 人 都 一 一个 上 也 很 到 说 要 去 你 会 着 没有 看 好 自己 这 他 她 它 们 那 些 什么 怎么 如何 因为 所以 但是 如果 我们 你们 他们 以及 或者 与 及 等 对 为 之 其 或 且 而 于 由 从 向 被 把 让 使 得 地 得 之 乎 者 也 矣 焉 哉".split())

_SENT_SPLIT = re.compile(r"[。！？；\n\r]+")
_NUM_RE = re.compile(r"[0-9０-９]+(?:[.,，][0-9０-９]+)*(?:\s*(?:%|％|元|万元|亿元|万|亿|个|项|条|人|次|天|月|年|倍|起|批|台|套|公里|平方米))?")

# mode 选镜片：呈报场景往往只要风险或只要数字，整篇拆解塞回上下文很贵。
_LENS = {
    "summary": ("one_line", "key_points", "facts", "sections", "numbers", "risks_or_gaps", "next_questions"),
    "full": ("one_line", "key_points", "facts", "sections", "numbers", "risks_or_gaps", "next_questions"),
    "points": ("one_line", "key_points"),
    "outline": ("sections",),
    "facts": ("facts", "numbers"),
    "risk": ("risks_or_gaps", "next_questions"),
}
_MODE_ALIAS = {"摘要": "summary", "全文": "full", "完整": "full", "要点": "points", "提纲": "outline",
               "目录": "outline", "事实": "facts", "数字": "facts", "风险": "risk", "疑点": "risk"}


def _read_bytes(path):
    p = Path(path)
    if not p.exists():
        return None
    try:
        return p.read_bytes()
    except OSError:
        return None


def _decode_text(data):
    for enc in ("utf-8-sig", "utf-8", "gbk", "cp936", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, ValueError):
            continue
    return data.decode("utf-8", errors="ignore")


def _strip_xml(xml_text):
    return re.sub(r"<[^>]+>", "", xml_text)


def _xml_unescape(s):
    return (s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
             .replace("&apos;", "'").replace("&amp;", "&"))


def _readability(text):
    if not text:
        return 0.0
    good = sum(1 for ch in text if ('一' <= ch <= '鿿') or ch.isalnum() or ch in "，。、；：？！（）《》\"' \n\t")
    return good / max(len(text), 1)


class DocReader:
    """文档解读器。所有公开方法返回 dict，不因解析失败抛异常。"""

    def read(self, path, max_pages=None, keep_layout=False):
        p = Path(path)
        if not p.exists():
            return {"ok": False, "reason": "文件不存在: %s" % path,
                    "manual_steps": ["确认路径", "把文件拖进对话让我直接看"]}
        ext = p.suffix.lower()
        if ext not in SUPPORTED:
            return {"ok": False, "reason": "暂不支持的格式 %s" % ext,
                    "manual_steps": ["另存为 PDF/Word/txt 后再给我", "把关键内容粘贴给我"]}
        data = _read_bytes(p)
        if data is None:
            return {"ok": False, "reason": "读取失败", "manual_steps": ["检查文件是否被占用或损坏"]}

        if ext == ".docx":
            return self._read_docx(p, data, max_pages, keep_layout)
        if ext == ".pptx":
            return self._read_pptx(p, data, max_pages)
        if ext == ".pdf":
            return self._read_pdf(p, data, max_pages)
        if ext == ".eml":
            return self._read_eml(p, data)
        return self._read_plain(p, data, ext)

    def _read_plain(self, p, data, ext):
        text = _decode_text(data)
        tables = []
        if ext == ".csv":
            try:
                rows = list(csv.reader(io.StringIO(text)))
                if rows:
                    tables.append(rows)
            except csv.Error:
                pass
        return {"ok": True, "kind": ext.lstrip("."), "path": str(p), "bytes": len(data),
                "pages": 1, "text": text, "headings": self._md_headings(text) if ext == ".md" else [],
                "tables": tables, "title": p.stem, "warnings": []}

    def _md_headings(self, text):
        out = []
        for line in text.splitlines():
            m = re.match(r"^(#{1,6})\s+(.*)$", line)
            if m:
                out.append({"level": len(m.group(1)), "text": m.group(2).strip(), "page": 1})
        return out

    def _read_docx(self, p, data, max_pages, keep_layout):
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return {"ok": False, "reason": "不是有效的 docx（zip 损坏）", "manual_steps": ["用 Word 另存为"]}
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            return {"ok": False, "reason": "docx 缺少 document.xml", "manual_steps": ["文件可能损坏"]}
        xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")

        title = p.stem
        if "docProps/core.xml" in names:
            core = zf.read("docProps/core.xml").decode("utf-8", errors="ignore")
            m = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", core, re.S)
            if m and m.group(1).strip():
                title = _xml_unescape(m.group(1).strip())

        headings, paragraphs, tables = [], [], []
        body = re.search(r"<w:body[^>]*>(.*)</w:body>", xml, re.S)
        body_xml = body.group(1) if body else xml

        for block in re.split(r"(?=<w:tbl[ >])", body_xml):
            if block.lstrip().startswith("<w:tbl"):
                tbl = []
                for tr in re.findall(r"<w:tr[^>]*>(.*?)</w:tr>", block, re.S):
                    row = []
                    for tc in re.findall(r"<w:tc[^>]*>(.*?)</w:tc>", tr, re.S):
                        cell = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", tc))
                        row.append(_xml_unescape(cell).strip())
                    if row:
                        tbl.append(row)
                if tbl:
                    tables.append(tbl)
                continue
            for para in re.findall(r"<w:p[ >].*?</w:p>", block, re.S):
                style = ""
                sm = re.search(r'<w:pStyle[^>]*w:val="([^"]+)"', para)
                if sm:
                    style = sm.group(1)
                parts = []
                for t in re.findall(r"<w:t[^>]*>([^<]*)</w:t>", para):
                    parts.append(_xml_unescape(t))
                text = "".join(parts).strip()
                if not text:
                    continue
                paragraphs.append(text)
                lvl = self._heading_level(style)
                if lvl:
                    headings.append({"level": lvl, "text": text, "page": 1})

        text = "\n".join(paragraphs)
        return {"ok": True, "kind": "docx", "path": str(p), "bytes": len(data),
                "pages": 1, "text": text, "headings": headings, "tables": tables,
                "title": title, "warnings": []}

    def _heading_level(self, style):
        m = re.match(r"(?:Heading|标题)\s*(\d)", style or "", re.I)
        if m:
            return int(m.group(1))
        return 0

    def _read_pptx(self, p, data, max_pages):
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return {"ok": False, "reason": "不是有效的 pptx", "manual_steps": ["用 PowerPoint 另存为"]}
        slide_names = [n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
        slide_names.sort(key=lambda n: int(re.search(r"slide(\d+)", n).group(1)))
        if max_pages:
            slide_names = slide_names[: int(max_pages)]

        title = p.stem
        if "docProps/core.xml" in zf.namelist():
            core = zf.read("docProps/core.xml").decode("utf-8", errors="ignore")
            m = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", core, re.S)
            if m and m.group(1).strip():
                title = _xml_unescape(m.group(1).strip())

        pages_text, headings = [], []
        for idx, name in enumerate(slide_names, 1):
            xml = zf.read(name).decode("utf-8", errors="ignore")
            chunks = []
            for sp in re.findall(r"<p:sp[ >].*?</p:sp>", xml, re.S):
                is_title = bool(re.search(r'type="(?:title|ctrTitle)"', sp))
                txts = [_xml_unescape(t) for t in re.findall(r"<a:t[^>]*>([^<]*)</a:t>", sp)]
                joined = "".join(txts).strip()
                if not joined:
                    continue
                chunks.append(joined)
                if is_title:
                    headings.append({"level": 1, "text": joined, "page": idx})
            pages_text.append("\n".join(chunks))

        text = "\n\n".join(t for t in pages_text if t)
        return {"ok": True, "kind": "pptx", "path": str(p), "bytes": len(data),
                "pages": len(slide_names), "text": text, "headings": headings, "tables": [],
                "title": title, "warnings": []}

    def _read_pdf(self, p, data, max_pages):
        raw = data
        if b"/Encrypt" in raw[:4096] or b"/Encrypt" in raw:
            return {"ok": False, "reason": "PDF 已加密（/Encrypt）", "manual_steps": ["解密后再给我", "把关键内容粘贴给我"]}
        pages = len(re.findall(rb"/Type\s*/Page[^s]", raw)) or 1
        text_parts = []
        streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S)
        for s in streams[: (max_pages or len(streams)) * 3]:
            chunk = s
            try:
                chunk = zlib.decompress(s)
            except (zlib.error, ValueError):
                pass
            text_parts.append(self._pdf_text_from_stream(chunk))
        text = "\n".join(t for t in text_parts if t)
        warnings = []
        if _readability(text) < 0.5 or not text.strip():
            warnings.append("疑似扫描件或字体子集编码，未抽到可用文本层")
            return {"ok": True, "kind": "pdf", "path": str(p), "bytes": len(data), "pages": pages,
                    "text": "", "headings": [], "tables": [], "title": p.stem, "warnings": warnings,
                    "manual_steps": ["用 OCR 识别后再给我", "把关键内容粘贴/口述给我"]}
        return {"ok": True, "kind": "pdf", "path": str(p), "bytes": len(data), "pages": pages,
                "text": text, "headings": [], "tables": [], "title": p.stem, "warnings": warnings}

    def _pdf_text_from_stream(self, chunk):
        try:
            s = chunk.decode("latin-1", errors="ignore")
        except Exception:
            return ""
        out = []
        for m in re.finditer(r"\[(.*?)\]\s*TJ", s, re.S):
            inner = m.group(1)
            parts = re.findall(r"\((?:\\.|[^\\()])*\)", inner)
            out.append("".join(self._pdf_unescape(x[1:-1]) for x in parts))
        for m in re.finditer(r"\((?:\\.|[^\\()])*\)\s*Tj", s):
            out.append(self._pdf_unescape(m.group(0)[1:m.group(0).rfind(")")]))
        return "\n".join(t for t in out if t.strip())

    def _pdf_unescape(self, s):
        s = s.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
        s = re.sub(r"\\([0-7]{1,3})", lambda m: chr(int(m.group(1), 8)), s)
        return s

    def _read_eml(self, p, data):
        import email
        from email import policy
        try:
            msg = email.message_from_bytes(data, policy=policy.default)
        except Exception:
            return {"ok": False, "reason": "eml 解析失败", "manual_steps": ["用邮件客户端另存"]}
        body = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    try:
                        body = part.get_content()
                        break
                    except Exception:
                        pass
        else:
            try:
                body = msg.get_content()
            except Exception:
                body = ""
        text = "主题: %s\n发件人: %s\n日期: %s\n\n%s" % (
            msg.get("Subject", ""), msg.get("From", ""), msg.get("Date", ""), body)
        return {"ok": True, "kind": "eml", "path": str(p), "bytes": len(data), "pages": 1,
                "text": text, "headings": [], "tables": [], "title": msg.get("Subject", p.stem),
                "warnings": []}

    def decode(self, path, mode="summary", max_points=12, focus=None):
        r = self.read(path)
        if not r.get("ok"):
            return r
        base = {"ok": True, "kind": r.get("kind"), "title": r.get("title")}
        text = r.get("text", "")
        if not text.strip():
            base.update({"one_line": "未抽到可用文本", "key_points": [], "facts": {}, "sections": [],
                         "numbers": [], "risks_or_gaps": [], "next_questions": [],
                         "coverage": {"pages_scanned": r.get("pages", 0), "chars": 0, "truncated": False},
                         "warnings": r.get("warnings", []), "manual_steps": r.get("manual_steps", [])})
            return self._apply_lens(base, mode)
        sentences = self._split_sentences(text)
        scored = self._score_sentences(sentences, focus)
        key_points = self._pick_points(scored, max_points)
        numbers = self.extract_numbers(text, with_context=True)
        facts = self._facts(text, numbers)
        sections = self._sections(r)
        risks = self._risks(sentences)
        questions = self._questions(r, key_points, focus)
        one_line = key_points[0]["text"] if key_points else (sentences[0] if sentences else "")[:80]
        base.update({"one_line": one_line,
                     "key_points": key_points, "facts": facts, "sections": sections,
                     "numbers": numbers[:20],
                     "risks_or_gaps": risks, "next_questions": questions,
                     "coverage": {"pages_scanned": r.get("pages", 1), "chars": len(text), "truncated": False},
                     "warnings": r.get("warnings", [])})
        return self._apply_lens(base, mode)

    def _apply_lens(self, full, mode):
        """按 mode 只留那一副镜片要看的字段：呈报场景常常只要风险，不必吞下整篇拆解。"""
        key = _MODE_ALIAS.get(str(mode or "").strip().lower(), str(mode or "").strip().lower())
        lens = _LENS.get(key)
        if lens is None:
            full["mode"] = "full"
            full["note"] = "未识别的 mode %r，已按全文返回" % mode
            full["valid_modes"] = sorted(_LENS)
            return full
        kept = {"ok", "kind", "title", "coverage", "warnings", "manual_steps"} | set(lens)
        out = {k: v for k, v in full.items() if k in kept}
        out["mode"] = key
        out["omitted"] = [k for k in _LENS["full"] if k not in kept]
        return out

    def _split_sentences(self, text):
        parts = [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]
        return [s for s in parts if len(s) >= 4]

    def _score_sentences(self, sentences, focus):
        kw = ("应当", "必须", "不得", "负责", "责任", "工期", "完成", "目标", "同比", "环比", "截止", "逾期", "风险", "要求", "指标", "金额", "预算", "合同", "审批")
        out = []
        for i, s in enumerate(sentences):
            score = 0.0
            if _NUM_RE.search(s):
                score += 2.0
            score += sum(1.2 for k in kw if k in s)
            n = len(s)
            if 12 <= n <= 80:
                score += 1.0
            if i < 3:
                score += 0.8
            if focus and focus in s:
                score += 3.0
            out.append({"idx": i, "text": s, "score": score})
        return out

    def _pick_points(self, scored, max_points):
        chosen, seen_grams = [], []
        for item in sorted(scored, key=lambda x: -x["score"]):
            grams = self._grams(item["text"])
            if any(self._overlap(grams, g) > 0.7 for g in seen_grams):
                continue
            chosen.append(item)
            seen_grams.append(grams)
            if len(chosen) >= max_points:
                break
        chosen.sort(key=lambda x: x["idx"])
        return [{"text": c["text"], "evidence": c["text"][:60], "score": round(c["score"], 2)} for c in chosen]

    def _grams(self, s, n=3):
        s = re.sub(r"\s+", "", s)
        return set(s[i:i + n] for i in range(max(len(s) - n + 1, 1)))

    def _overlap(self, a, b):
        if not a or not b:
            return 0.0
        return len(a & b) / max(len(a | b), 1)

    def _facts(self, text, numbers):
        dates = re.findall(r"\d{4}[年\-/]\d{1,2}[月\-/]\d{1,2}日?", text)
        orgs = re.findall(r"[一-鿿]{2,}(?:公司|集团|委员会|办公室|局|部|中心|院|所)", text)
        return {"dates": sorted(set(dates))[:10], "orgs": sorted(set(orgs))[:10],
                "number_count": len(numbers)}

    def _sections(self, r):
        heads = r.get("headings") or []
        if not heads:
            return []
        text = r.get("text", "")
        lines = text.splitlines()
        sections = []
        for h in heads[:20]:
            sections.append({"heading": h["text"], "summary": h["text"]})
        return sections

    def _risks(self, sentences):
        kw = ("风险", "逾期", "违约", "争议", "投诉", "亏损", "超支", "延期", "处罚", "整改", "隐患")
        return [s for s in sentences if any(k in s for k in kw)][:8]

    def _questions(self, r, key_points, focus):
        qs = []
        if focus:
            qs.append("关于「%s」是否需要我单独拉一份对照清单？" % focus)
        if not r.get("headings"):
            qs.append("这份文件没有清晰章节，要不要我先帮你立提纲？")
        if len(key_points) < 3:
            qs.append("要点偏少，是否需要我换 outline/facts 模式再解一遍？")
        return qs

    def extract_numbers(self, text, with_context=True):
        out = []
        for m in _NUM_RE.finditer(text):
            val = m.group(0)
            if not val or val in ("0",):
                continue
            ctx = text[max(0, m.start() - 20): m.end() + 20] if with_context else ""
            out.append({"value": val, "context": ctx.strip(), "page": 1})
        return out

    def extract_contacts(self, text):
        phones = re.findall(r"(?:1[3-9]\d{9})|(?:0\d{2,3}-?\d{7,8})", text)
        emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
        orgs = re.findall(r"[一-鿿]{2,}(?:公司|集团|委员会|办公室|局|部|中心|院|所)", text)
        return {"phones": sorted(set(phones)), "emails": sorted(set(emails)), "orgs": sorted(set(orgs))}

    def extract_tables(self, path):
        r = self.read(path)
        if not r.get("ok"):
            return r
        return {"ok": True, "tables": r.get("tables", []), "count": len(r.get("tables", []))}

    def keyword_density(self, text, top=20):
        words = re.findall(r"[一-鿿]{2,4}", text)
        freq = {}
        for w in words:
            if w in _STOPWORDS or len(w) < 2:
                continue
            freq[w] = freq.get(w, 0) + 1
        items = sorted(freq.items(), key=lambda x: -x[1])[: int(top)]
        return [{"word": w, "count": c} for w, c in items]

    def estimate_pages(self, path):
        r = self.read(path)
        if not r.get("ok"):
            return r
        chars = len(r.get("text", ""))
        return {"ok": True, "pages": r.get("pages", 1), "chars": chars,
                "estimated_reading_minutes": max(1, chars // 400)}

    _GROUP_KEYS = {
        "kind": (u"类型", u"文件类型"),
        "extension": (u"后缀", u"扩展名", "ext", "extension"),
        "folder": (u"目录", u"文件夹", "dir", "folder"),
        "none": (u"不分组", u"无", "none"),
    }

    def summarize_many(self, paths, group_by="kind", max_files=50):
        paths = store.as_list(paths)
        if not paths:
            return {"ok": False, "reason": "未给出文件路径", "need": ["paths"],
                    "manual_steps": ["paths 传文件路径数组", "单个文件用 doc_decode"]}
        gb = str(group_by if group_by not in (None, "") else "kind").strip()
        gkey = None
        for key, aliases in self._GROUP_KEYS.items():
            if gb.lower() == key or gb in aliases:
                gkey = key
                break
        if gkey is None:
            return {"ok": False, "reason": "不认识的分组维度: %s" % gb,
                    "valid_group_by": sorted(self._GROUP_KEYS),
                    "manual_steps": ["group_by 照 valid_group_by 写（'类型''后缀''目录''不分组'也认）",
                                     "留空即按类型分组"]}
        try:
            cap = max(1, int(max_files))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "max_files 看不懂: %s" % str(max_files)[:20],
                    "need": ["max_files"], "manual_steps": ["给文件个数上限的整数，如 50"]}
        items, total_chars, groups = [], 0, {}
        for p in list(paths)[:cap]:
            r = self.read(p)
            if not r.get("ok"):
                items.append({"path": str(p), "ok": False, "reason": r.get("reason")})
                continue
            text = r.get("text", "")
            total_chars += len(text)
            kind = r.get("kind")
            if gkey == "kind":
                gval = kind
            elif gkey == "extension":
                gval = (Path(str(p)).suffix.lower().lstrip(".") or "（无后缀）")
            elif gkey == "folder":
                gval = str(Path(str(p)).parent)
            else:
                gval = "全部"
            groups[gval] = groups.get(gval, 0) + 1
            first = next((s for s in self._split_sentences(text)), "")
            items.append({"path": str(p), "ok": True, "kind": kind, "group": gval,
                          "title": r.get("title"), "chars": len(text), "one_line": first[:80]})
        ok_items = [i for i in items if i.get("ok")]
        out = {"ok": True, "count": len(items), "ok_count": len(ok_items),
               "total_chars": total_chars, "items": items,
               "group_by": gkey, "groups": groups}
        if len(paths) > cap:
            out["truncated"] = {"scanned": cap, "given": len(paths),
                                "note": "只读了前 %d 个，其余 %d 个未读" % (cap, len(paths) - cap)}
        if gkey == "kind":
            out["by_kind"] = groups
        return out

    _COMPARE_DIMS = {
        "title": ("title", u"标题", u"题名"),
        "chars": ("chars", u"篇幅", u"字数", u"长度"),
        "numbers": ("numbers", u"数字", u"金额", u"数据"),
        "keywords": ("keywords", u"关键词", u"词频"),
    }

    def compare_many(self, paths, dimensions=None):
        paths = store.as_list(paths)
        if not paths:
            return {"ok": False, "reason": "未给出文件路径",
                    "need": ["paths"],
                    "manual_steps": ["paths 传文件路径数组，如 ['D:/a.docx','D:/b.docx']",
                                     "只有一份文件用 doc_decode"]}
        wanted = [str(d).strip() for d in store.as_list(dimensions) if str(d).strip()]
        keep = None
        if wanted:
            keep = set()
            bad = []
            for w in wanted:
                lw = w.lower()
                for key, aliases in self._COMPARE_DIMS.items():
                    if lw == key or w in aliases:
                        keep.add(key)
                        break
                else:
                    bad.append(w)
            if bad:
                return {"ok": False, "reason": "不认识的对比维度: %s" % "、".join(bad),
                        "valid_dimensions": sorted(self._COMPARE_DIMS),
                        "manual_steps": ["维度照 valid_dimensions 写（中文别名'字数''关键词'也认）",
                                         "留空表示四个维度都比"]}
        rows = []
        for p in paths:
            r = self.read(p)
            row = {"path": str(p), "ok": r.get("ok", False), "title": r.get("title", Path(p).stem)}
            if r.get("ok"):
                text = r.get("text", "")
                row["chars"] = len(text)
                row["numbers"] = self.extract_numbers(text)[:5]
                row["keywords"] = [k["word"] for k in self.keyword_density(text, top=5)]
            if keep is not None:
                row = dict((k, v) for k, v in row.items()
                           if k in keep | {"path", "ok"} or k not in self._COMPARE_DIMS)
            rows.append(row)
        out = {"ok": True, "count": len(rows), "rows": rows}
        if keep is not None:
            out["dimensions_compared"] = sorted(keep)
            out["note"] = "path 与 ok 任何维度下都保留；未列出的维度本次未计算"
        return out

    def diff(self, path_a=None, text_a=None, path_b=None, text_b=None):
        a = text_a if text_a is not None else (self.read(path_a).get("text", "") if path_a else "")
        b = text_b if text_b is not None else (self.read(path_b).get("text", "") if path_b else "")
        a_lines = [l for l in a.splitlines() if l.strip()]
        b_lines = [l for l in b.splitlines() if l.strip()]
        sm = difflib.SequenceMatcher(None, a_lines, b_lines)
        added, removed, changed = [], [], []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "insert":
                added.extend(b_lines[j1:j2])
            elif tag == "delete":
                removed.extend(a_lines[i1:i2])
            elif tag == "replace":
                for x, y in zip(a_lines[i1:i2], b_lines[j1:j2]):
                    changed.append({"before": x, "after": y})
        return {"ok": True, "added": added, "removed": removed, "changed": changed,
                "unchanged_sections": sum(1 for t, *_ in sm.get_opcodes() if t == "equal"),
                "summary": "新增 %d 段 / 删除 %d 段 / 修改 %d 段" % (len(added), len(removed), len(changed))}

    def to_memo(self, path, audience="领导", focus=None):
        d = self.decode(path, mode="summary", focus=focus)
        if not d.get("ok"):
            return d
        points = [p["text"] for p in d.get("key_points", [])][:5]
        risks = d.get("risks_or_gaps", [])[:3]
        md = ["# 呈报备忘", "", "**文件**：%s" % d.get("title", path),
              "**呈报对象**：%s" % audience, "", "## 一句话结论", d.get("one_line", ""), "",
              "## 要点"]
        md += ["%d. %s" % (i + 1, p) for i, p in enumerate(points)]
        if risks:
            md += ["", "## 我瞅见的风险"] + ["- %s" % r for r in risks]
        md += ["", "## 需要您拍板的", "- （待补：请确认口径/时限/资源）"]
        return {"ok": True, "markdown": "\n".join(md), "title": d.get("title"),
                "one_line": d.get("one_line"), "key_points": points, "risks": risks}
