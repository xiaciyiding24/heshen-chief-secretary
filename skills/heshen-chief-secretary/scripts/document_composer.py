# -*- coding: utf-8 -*-
"""珅府文稿与 PPT 产出：提纲、HTML/Markdown 放映、公文骨架、SVG 图表、文稿体检。

主路径只用标准库；python-pptx / python-docx 仅在函数内 try import，缺失走降级。
产物只写用户指定路径，绝不落包目录；SVG 是文本允许，PNG 二进制禁止。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import html as _html
import json
import math
import re
import zipfile
from pathlib import Path

from . import config
from . import store
from .logger_util import get_logger

_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("composer")
    return _log


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

THEMES = {
    "政务蓝": {"primary": "#1a4f8b", "accent": "#c8a45c", "bg": "#f7f9fc", "ink": "#1f2a3a", "muted": "#5b6b7f"},
    "党建红": {"primary": "#9e1b1b", "accent": "#d4af6a", "bg": "#fbf7f4", "ink": "#33231f", "muted": "#7a6a63"},
    "墨绿": {"primary": "#1f5c4d", "accent": "#c2a35e", "bg": "#f5f9f7", "ink": "#20302b", "muted": "#5f726b"},
}

# 结论先行叙事骨架：现状→问题→原因→方案→资源→风险→计划→诉求
_NARRATIVE = [
    ("cover", "封面", None),
    ("conclusion", "核心结论", "先说结论：让听众 30 秒内抓住要拍板的事"),
    ("status", "现状与进展", "用数据交代家底，结论先行"),
    ("problem", "问题与差距", "问题讲透，不回避"),
    ("cause", "原因分析", "归因到可行动的层面"),
    ("solution", "对策方案", "方案与问题一一对应"),
    ("resource", "资源需求", "要人要钱要政策，一次说清"),
    ("risk", "风险与预案", "主动亮风险，给预案"),
    ("plan", "下一步计划", "时间表、责任人、里程碑"),
    ("ask", "请示与诉求", "明确请领导定什么"),
    ("end", "结束页", None),
]

_CHART_FOR = {
    "status": ("bar", "关键指标本期/上年同期对比"),
    "problem": ("bar", "目标 vs 实际差距"),
    "cause": ("pie", "原因构成占比"),
    "solution": ("progress", "各方案预期达成度"),
    "resource": ("stacked_bar", "资源需求分项构成"),
    "risk": ("radar", "风险维度评估"),
    "plan": ("waterfall", "阶段目标累计推进"),
}

_KINDS = {
    "通知": {"need": ["title", "to", "body_points", "sign"], "has_date": True},
    "公告": {"need": ["title", "body_points", "sign"], "has_date": True},
    "请示": {"need": ["title", "to", "matter", "ask", "sign"], "has_date": True},
    "报告": {"need": ["title", "to", "body_points", "sign"], "has_date": True},
    "纪要": {"need": ["meeting", "date", "attendees", "decisions"], "has_date": False},
    "讲话稿": {"need": ["occasion", "audience", "points"], "has_date": False},
    "函": {"need": ["title", "to", "matter", "sign"], "has_date": True},
    "党建材料": {"need": ["theme", "body_points", "sign"], "has_date": True},
    "公文": {"need": ["title", "to", "body_points", "sign"], "has_date": True},
}

_NEED_QUESTIONS = {
    "title": "文件标题（事由）是什么？",
    "to": "主送机关/对象是谁？",
    "body_points": "正文要写明哪几层意思（事实、依据、要求）？",
    "sign": "落款单位全称是什么？",
    "matter": "请示/函商的具体事项是什么？",
    "ask": "请上级具体批准或明确什么？",
    "meeting": "会议名称与时间？",
    "date": "会议/成文日期？",
    "attendees": "出席、列席人员范围？",
    "decisions": "会议议定了哪些事项、责任分工？",
    "occasion": "讲话场合（会议名称、活动）？",
    "audience": "听众是谁？",
    "points": "讲话要传达哪几个核心观点？",
    "theme": "党建材料主题（如专题党课、组织生活会）？",
}

_CONFUSED = [
    (re.compile(r"[^的地得]的[一二三四五六七八九十\w]{0,4}(得|地)"), "的地得", "「的/地/得」可能混用：定语用「的」、状语用「地」、补语用「得」"),
]
_PAIRS = [
    ("帐号", "账号"), ("其它", "其他"), ("做帐", "做账"), ("身分证", "身份证"),
    ("再接再励", "再接再厉"), ("一如继往", "一如既往"), ("按排", "安排"),
    ("布署", "部署"), ("松驰", "松弛"), ("渡假", "度假"),
]
_COLLOQUIAL = ["搞", "弄", "咋", "啥", "挺", "蛮", "杠杠的", "给力", "靠谱", "yyds", "说白了", "老实说"]
_FILLERS = ["进一步", "切实", "深入", "全面", "大力", "扎实"]
_ABSOLUTE = ["最佳", "第一", "绝对", "百分之百", "百分百", "史无前例", "空前绝后", "最优秀", "顶级"]
_CONNECTIVES = ["因此", "同时", "此外", "然而", "为此", "综上", "另一方面", "与此", "进而"]


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _esc(text):
    return _html.escape(str(text), quote=True)


def _cn_width(text):
    """中文按 2、其余按 1 估算显示宽度。"""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(text))


def _fmt_num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return ("%.2f" % f).rstrip("0").rstrip(".")


class DocumentComposer(object):
    """PPT 与文稿的程序化产出器。所有方法返回 dict 或纯文本，不抛业务异常。"""

    # ------------------------------------------------------------------
    # 提纲
    # ------------------------------------------------------------------
    def build_outline(self, topic, brief=None, audience="领导班子", purpose="汇报",
                      pages=12, style="务实", data=None):
        """结论先行叙事骨架提纲；pages 超 20 压缩到 20。"""
        brief = brief or {}
        data = data or {}
        requested = int(pages or 12)
        compressed = requested > 20
        pages = max(4, min(requested, 20))

        slots = [s for s in _NARRATIVE if s[0] not in ("cover", "end")]
        # 页数分配：封面1+结束1，其余按叙事段截取/补足
        body_n = pages - 2
        chosen = list(slots)
        if body_n < len(chosen):
            keep_head = {"conclusion", "status", "solution", "ask"}
            head = [s for s in chosen if s[0] in keep_head]
            tail = [s for s in chosen if s[0] not in keep_head][: max(0, body_n - len(head))]
            chosen = sorted(head + tail, key=lambda s: [x[0] for x in slots].index(s[0]))
        elif body_n > len(chosen):
            extra = body_n - len(chosen)
            for i in range(extra):
                key, title, why = slots[2 + (i % (len(slots) - 4))]
                chosen.insert(3 + i, ("%s_detail%d" % (key, i), "%s（%d）" % (title, i + 2), why))

        topic = str(topic or "工作汇报").strip() or "工作汇报"
        ctx = {"topic": topic, "audience": audience, "purpose": purpose, "style": style}
        slides = [{"no": 1, "title": topic,
                   "key_message": brief.get("headline", "%s——%s" % (purpose, topic)),
                   "bullets": ["汇报人：%s" % brief.get("speaker", "（填姓名/职务）"),
                                "日期：%s" % brief.get("date", store.now().strftime("%Y年%m月%d日"))],
                   "chart_suggestion": {"type": "none", "data_hint": ""},
                   "speaker_notes": "开场一句话交代汇报目的与时长，面向%s。" % audience,
                   "why": "封面定调，先给身份与主题"}]
        for i, (key, title, why) in enumerate(chosen, start=2):
            chart = _CHART_FOR.get(key.split("_")[0], ("none", ""))
            d_hint = data.get(key) if isinstance(data, dict) else None
            slides.append({
                "no": i,
                "title": title,
                "key_message": brief.get(key, brief.get("headline", "%s：%s" % (title, topic))),
                "bullets": self._bullets_for(key, topic, brief),
                "chart_suggestion": {"type": chart[0], "data_hint": d_hint or chart[1]},
                "speaker_notes": "本页讲给%s听：%s。控制在 1 分钟内。" % (audience, (why or title)),
                "why": why or title,
            })
        slides.append({"no": len(slides) + 1, "title": "谢谢聆听 请批评指正",
                       "key_message": brief.get("ask", "恳请领导审议并指示"),
                       "bullets": [], "chart_suggestion": {"type": "none", "data_hint": ""},
                       "speaker_notes": "留足提问时间，记录意见不打断。",
                       "why": "收束并转入互动"})
        return {"ok": True, "topic": topic, "audience": audience, "purpose": purpose,
                "style": style, "pages": len(slides), "compressed_to_20": compressed,
                "slides": slides, "context": ctx}

    def _bullets_for(self, key, topic, brief):
        base = key.split("_")[0]
        custom = brief.get("bullets", {}).get(base) if isinstance(brief.get("bullets"), dict) else None
        if custom:
            return [str(x) for x in custom][:5]
        table = {
            "conclusion": ["一句话结论：%s总体可控/需决策" % topic, "三个关键数字支撑结论", "本次需领导拍板的事项"],
            "status": ["主要指标完成情况（同比/环比）", "重点工作阶段性进展", "亮点与可复制经验"],
            "problem": ["差距一：目标 vs 实际", "差距二：横向对比短板", "问题的影响面与紧迫度"],
            "cause": ["主观原因：机制与能力", "客观原因：环境与约束", "根因落到可改进环节"],
            "solution": ["方案A：立竿见影的止血措施", "方案B：治本的中长期安排", "两方案投入产出对比"],
            "resource": ["人员编制与专业力量需求", "资金预算与用途明细", "需要协调的政策与权限"],
            "risk": ["风险清单与发生概率", "影响程度分级", "对应预案与责任人"],
            "plan": ["30 天：快速动作清单", "90 天：里程碑节点", "全年：目标与考核口径"],
            "ask": ["请审议事项一", "请协调事项二", "请明确时限与口径"],
        }
        return table.get(base, ["要点一", "要点二", "要点三"])

    # ------------------------------------------------------------------
    # Markdown deck
    # ------------------------------------------------------------------
    def render_markdown_deck(self, outline):
        """Marp / reveal 兼容 Markdown：--- 分页，notes 用 HTML 注释。"""
        slides = (outline or {}).get("slides", [])
        parts = ["---\nmarp: true\ntheme: default\npaginate: true\n---\n"]
        for s in slides:
            parts.append("# %s\n" % s.get("title", ""))
            km = s.get("key_message")
            if km:
                parts.append("**%s**\n" % km)
            for b in s.get("bullets", []):
                parts.append("- %s" % b)
            chart = s.get("chart_suggestion") or {}
            if chart.get("type") and chart["type"] != "none":
                parts.append("\n> 图表建议：%s（%s）" % (chart["type"], chart.get("data_hint", "")))
            if s.get("speaker_notes"):
                parts.append("\n<!-- notes: %s -->" % s["speaker_notes"])
            parts.append("\n---\n")
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # HTML deck
    # ------------------------------------------------------------------
    def render_html_deck(self, outline, theme="政务蓝", include_notes=True):
        """单个自包含 HTML 幻灯片：键盘翻页、进度条、notes 折叠，无外部依赖。"""
        t = THEMES.get(theme, THEMES["政务蓝"])
        slides = (outline or {}).get("slides", [])
        deck_title = _esc((outline or {}).get("topic", "汇报演示"))
        sections = []
        for i, s in enumerate(slides):
            bullets = "".join("<li>%s</li>" % _esc(b) for b in s.get("bullets", []))
            chart = s.get("chart_suggestion") or {}
            chart_html = ""
            if chart.get("type") and chart["type"] != "none":
                chart_html = ('<div class="chart-hint">图表建议 · %s<br><span>%s</span></div>'
                              % (_esc(chart["type"]), _esc(chart.get("data_hint", ""))))
            notes_html = ""
            if include_notes and s.get("speaker_notes"):
                notes_html = ('<details class="notes"><summary>演讲备注</summary><p>%s</p></details>'
                              % _esc(s["speaker_notes"]))
            why = '<div class="why">%s</div>' % _esc(s.get("why", "")) if s.get("why") else ""
            sections.append(
                '<section class="slide" data-no="%d">'
                '<div class="kicker">%02d / %02d</div>'
                "<h2>%s</h2>"
                '<p class="key">%s</p>'
                '<div class="grid"><ul>%s</ul><div>%s%s</div></div>'
                "%s"
                "</section>"
                % (i + 1, i + 1, len(slides), _esc(s.get("title", "")),
                   _esc(s.get("key_message", "")), bullets, chart_html, why, notes_html))
        css = """
:root{--primary:%(primary)s;--accent:%(accent)s;--bg:%(bg)s;--ink:%(ink)s;--muted:%(muted)s}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC","Source Han Sans SC",sans-serif;background:var(--bg);color:var(--ink);overflow:hidden}
.slide{display:none;height:100vh;padding:8vh 9vw 12vh;flex-direction:column;justify-content:center}
.slide.active{display:flex}
.kicker{color:var(--accent);font-size:14px;letter-spacing:.2em;margin-bottom:2vh}
h2{font-size:44px;color:var(--primary);border-left:8px solid var(--accent);padding-left:24px;line-height:1.25;margin-bottom:2.5vh}
.key{font-size:22px;color:var(--ink);font-weight:600;margin-bottom:4vh;max-width:60em}
.grid{display:grid;grid-template-columns:3fr 2fr;gap:4vw;align-items:start}
ul{list-style:none}
li{font-size:20px;line-height:1.9;padding-left:1.4em;position:relative;color:var(--ink)}
li::before{content:"";position:absolute;left:0;top:.85em;width:.6em;height:.6em;background:var(--accent);border-radius:2px}
.chart-hint{border:1px dashed var(--primary);border-radius:10px;padding:18px 22px;color:var(--primary);font-size:16px;background:#fff}
.chart-hint span{color:var(--muted);font-size:14px}
.why{margin-top:14px;color:var(--muted);font-size:13px}
.notes{margin-top:5vh;max-width:70em}
.notes summary{cursor:pointer;color:var(--primary);font-size:14px}
.notes p{margin-top:8px;color:var(--muted);font-size:15px;line-height:1.8;background:#fff;border-radius:8px;padding:14px 18px}
#bar{position:fixed;top:0;left:0;height:4px;background:var(--accent);width:0;transition:width .25s}
#pager{position:fixed;bottom:18px;right:26px;color:var(--muted);font-size:13px}
#tip{position:fixed;bottom:18px;left:26px;color:var(--muted);font-size:12px}
""" % t
        js = """
var i=0,ss=document.querySelectorAll('.slide');
function show(n){i=Math.max(0,Math.min(ss.length-1,n));ss.forEach(function(s,k){s.classList.toggle('active',k===i)});
document.getElementById('bar').style.width=((i+1)/ss.length*100)+'%';
document.getElementById('pager').textContent=(i+1)+' / '+ss.length;}
document.addEventListener('keydown',function(e){
if(['ArrowRight','ArrowDown','PageDown',' '].indexOf(e.key)>=0){e.preventDefault();show(i+1);}
if(['ArrowLeft','ArrowUp','PageUp'].indexOf(e.key)>=0){e.preventDefault();show(i-1);}
if(e.key==='Home')show(0);if(e.key==='End')show(ss.length-1);});
document.addEventListener('click',function(){show(i+1);});
show(0);
"""
        return ("<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
                "<title>%s</title>\n<style>%s</style>\n</head>\n<body>\n"
                "<div id=\"bar\"></div>\n%s\n"
                "<div id=\"pager\"></div><div id=\"tip\">方向键/空格翻页 · Home/End 首尾</div>\n"
                "<script>%s</script>\n</body>\n</html>"
                % (deck_title, css, "\n".join(sections), js))

    def _output_blocked(self, output_path):
        """产物目录校验：包目录里出现 pptx/docx/zip 就是二进制，平台上传直接判失败。"""
        return config.writable_dir(Path(str(output_path or "")).parent, param="output_path")[1]

    # ------------------------------------------------------------------
    # PPTX
    # ------------------------------------------------------------------
    def render_pptx(self, outline, output_path, theme="政务蓝", fonts=None):
        """python-pptx 可用则生成真 .pptx；否则降级并自动落 HTML 兜底。"""
        blocked = self._output_blocked(output_path)
        if blocked:
            return {"ok": False, "reason": blocked,
                    "manual_steps": ["换到包外目录，如 D:/演示/方案.pptx"]}
        try:
            from pptx import Presentation
            from pptx.util import Inches, Pt
            from pptx.dml.color import RGBColor
            from pptx.enum.text import PP_ALIGN
        except ImportError:
            out = Path(output_path)
            html_path = out.with_suffix(".html")
            try:
                html_path.parent.mkdir(parents=True, exist_ok=True)
                html_path.write_text(self.render_html_deck(outline, theme=theme), encoding="utf-8")
            except OSError as exc:
                _get_log().warning("HTML 兜底写入失败: %s", exc)
            return {"ok": False, "reason": "python-pptx 未安装",
                    "manual_steps": [
                        "pip install python-pptx 后重试本方法",
                        "或直接用已生成的 HTML 兜底文件浏览器放映：%s" % html_path,
                        "或用 deck_markdown 拿 Markdown 大纲，粘进 Marp/Typora 导出 PPT",
                    ],
                    "fallback": "render_html_deck/render_markdown_deck 已生成",
                    "html_fallback": str(html_path)}

        t = THEMES.get(theme, THEMES["政务蓝"])
        font_title = (fonts or {}).get("title", "微软雅黑")
        font_body = (fonts or {}).get("body", "微软雅黑")
        primary = RGBColor.from_string(t["primary"].lstrip("#"))
        accent = RGBColor.from_string(t["accent"].lstrip("#"))
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        blank = prs.slide_layouts[6]
        for s in (outline or {}).get("slides", []):
            slide = prs.slides.add_slide(blank)
            bar = slide.shapes.add_shape(1, Inches(0.6), Inches(0.9), Inches(0.12), Inches(0.9))
            bar.fill.solid()
            bar.fill.fore_color.rgb = accent
            bar.line.fill.background()
            tb = slide.shapes.add_textbox(Inches(0.9), Inches(0.75), Inches(11.5), Inches(1.2))
            p = tb.text_frame.paragraphs[0]
            run = p.add_run()
            run.text = str(s.get("title", ""))
            run.font.size = Pt(32)
            run.font.bold = True
            run.font.color.rgb = primary
            run.font.name = font_title
            run.font._rPr.set("lang", "zh-CN")
            km = slide.shapes.add_textbox(Inches(0.9), Inches(1.9), Inches(11.5), Inches(0.8))
            p = km.text_frame.paragraphs[0]
            run = p.add_run()
            run.text = str(s.get("key_message", ""))
            run.font.size = Pt(18)
            run.font.color.rgb = RGBColor.from_string(t["ink"].lstrip("#"))
            run.font.name = font_body
            body = slide.shapes.add_textbox(Inches(0.9), Inches(2.8), Inches(11.5), Inches(3.8))
            tf = body.text_frame
            tf.word_wrap = True
            for j, b in enumerate(s.get("bullets", [])):
                p = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
                run = p.add_run()
                run.text = "• " + str(b)
                run.font.size = Pt(16)
                run.font.name = font_body
                p.space_after = Pt(8)
            if s.get("speaker_notes"):
                slide.notes_slide.notes_text_frame.text = str(s["speaker_notes"])
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(out))
        return {"ok": True, "path": str(out), "slides": len((outline or {}).get("slides", [])),
                "theme": theme}

    # ------------------------------------------------------------------
    # DOCX（标准库 zip + OOXML）
    # ------------------------------------------------------------------
    def docx_from_markdown(self, md_text, output_path, title=None):
        """Markdown → 公文 Word。python-docx 缺失时用标准库手写 OOXML zip。"""
        blocked = self._output_blocked(output_path)
        if blocked:
            return {"ok": False, "reason": blocked,
                    "manual_steps": ["换到包外目录，如 D:/文稿/通知.docx"]}
        blocks = self._md_blocks(md_text or "")
        try:
            import docx  # noqa: F401
            used = self._docx_via_lib(blocks, output_path, title)
            if used:
                return used
        except ImportError:
            pass
        return self._docx_via_stdlib(blocks, output_path, title)

    def _md_blocks(self, md_text):
        blocks = []
        for raw in str(md_text).splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            m = re.match(r"^(#{1,6})\s+(.*)$", line)
            if m:
                blocks.append({"t": "h", "level": len(m.group(1)), "text": m.group(2).strip()})
                continue
            m = re.match(r"^\s*[-*+]\s+(.*)$", line)
            if m:
                blocks.append({"t": "ul", "text": m.group(1).strip()})
                continue
            m = re.match(r"^\s*\d+[.、]\s*(.*)$", line)
            if m:
                blocks.append({"t": "ol", "text": m.group(1).strip()})
                continue
            if "|" in line and line.strip().startswith("|"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", c or "---") for c in cells):
                    continue
                blocks.append({"t": "tr", "cells": cells})
                continue
            blocks.append({"t": "p", "text": line.strip()})
        return blocks

    def _runs_xml(self, text):
        """粗体 **x** 拆 run，其余普通文本。"""
        out = []
        for i, seg in enumerate(re.split(r"\*\*(.+?)\*\*", str(text))):
            if not seg:
                continue
            bold = "<w:b/>" if i % 2 == 1 else ""
            out.append('<w:r><w:rPr>%s<w:rFonts w:ascii="SimSun" w:eastAsia="SimSun"/></w:rPr>'
                       "<w:t xml:space=\"preserve\">%s</w:t></w:r>" % (bold, _esc(seg)))
        return "".join(out) or '<w:r><w:t xml:space="preserve"></w:t></w:r>'

    def _docx_via_stdlib(self, blocks, output_path, title):
        body = []
        if title:
            body.append('<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
                        '<w:r><w:rPr><w:b/><w:sz w:val="44"/>'
                        '<w:rFonts w:ascii="SimHei" w:eastAsia="SimHei"/></w:rPr>'
                        "<w:t>%s</w:t></w:r></w:p>" % _esc(title))
        table_buf = []
        list_no = {"n": 0}

        def flush_table():
            if not table_buf:
                return
            cols = max(len(r) for r in table_buf)
            grid = "".join('<w:gridCol w:w="%d"/>' % int(9000 / cols) for _ in range(cols))
            rows = []
            for r in table_buf:
                cells = "".join(
                    '<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/></w:tcPr>'
                    "<w:p>%s</w:p></w:tc>" % (int(9000 / cols), self._runs_xml(c))
                    for c in r + [""] * (cols - len(r)))
                rows.append("<w:tr>%s</w:tr>" % cells)
            body.append('<w:tbl><w:tblPr><w:tblBorders>'
                        + "".join('<w:%s w:val="single" w:sz="4"/>' % e
                                  for e in ("top", "left", "bottom", "right", "insideH", "insideV"))
                        + "</w:tblBorders></w:tblPr><w:tblGrid>%s</w:tblGrid>%s</w:tbl>"
                        % (grid, "".join(rows)))
            table_buf.clear()

        for b in blocks:
            if b["t"] == "tr":
                table_buf.append(b["cells"])
                continue
            flush_table()
            if b["t"] == "h":
                size = max(22, 36 - b["level"] * 2)
                body.append('<w:p><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr>'
                            '<w:r><w:rPr><w:b/><w:sz w:val="%d"/>'
                            '<w:rFonts w:ascii="SimHei" w:eastAsia="SimHei"/></w:rPr>'
                            "<w:t>%s</w:t></w:r></w:p>" % (size, _esc(b["text"])))
            elif b["t"] in ("ul", "ol"):
                prefix = "• " if b["t"] == "ul" else ""
                if b["t"] == "ol":
                    list_no["n"] += 1
                    prefix = "%d．" % list_no["n"]
                else:
                    list_no["n"] = 0
                body.append('<w:p><w:pPr><w:ind w:left="420"/></w:pPr>'
                            '<w:r><w:rPr><w:rFonts w:ascii="SimSun" w:eastAsia="SimSun"/></w:rPr>'
                            "<w:t xml:space=\"preserve\">%s</w:t></w:r>%s</w:p>"
                            % (_esc(prefix), self._runs_xml(b["text"])))
            else:
                list_no["n"] = 0
                body.append('<w:p><w:pPr><w:ind w:firstLineChars="200" w:firstLine="560"/>'
                            '<w:spacing w:line="360" w:lineRule="auto"/></w:pPr>%s</w:p>'
                            % self._runs_xml(b["text"]))
        flush_table()
        document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body>%s"
                    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                    '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
                    "</w:body></w:document>" % "".join(body))
        content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                         "</Types>")
        rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                "</Relationships>")
        doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(str(out), "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", rels)
            zf.writestr("word/document.xml", document)
            zf.writestr("word/_rels/document.xml.rels", doc_rels)
        return {"ok": True, "path": str(out), "engine": "stdlib-ooxml",
                "blocks": len(blocks), "note": "标准库 OOXML 写出，Word 可直接打开"}

    def _docx_via_lib(self, blocks, output_path, title):
        from docx import Document
        from docx.shared import Pt
        from docx.oxml.ns import qn

        doc = Document()
        style = doc.styles["Normal"]
        style.font.name = "SimSun"
        style.font.size = Pt(12)
        style.element.rPr.rFonts.set(qn("w:eastAsia"), "SimSun")
        if title:
            doc.add_heading(str(title), level=0)
        table_buf = []

        def flush_table():
            if not table_buf:
                return
            cols = max(len(r) for r in table_buf)
            tb = doc.add_table(rows=len(table_buf), cols=cols)
            tb.style = "Table Grid"
            for ri, row in enumerate(table_buf):
                for ci in range(cols):
                    tb.cell(ri, ci).text = row[ci] if ci < len(row) else ""
            table_buf.clear()

        for b in blocks:
            if b["t"] == "tr":
                table_buf.append(b["cells"])
                continue
            flush_table()
            if b["t"] == "h":
                doc.add_heading(b["text"], level=min(b["level"], 4))
            elif b["t"] == "ul":
                doc.add_paragraph(b["text"], style="List Bullet")
            elif b["t"] == "ol":
                doc.add_paragraph(b["text"], style="List Number")
            else:
                para = doc.add_paragraph()
                for i, seg in enumerate(re.split(r"\*\*(.+?)\*\*", b["text"])):
                    if not seg:
                        continue
                    run = para.add_run(seg)
                    run.bold = (i % 2 == 1)
        flush_table()
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(out))
        return {"ok": True, "path": str(out), "engine": "python-docx", "blocks": len(blocks)}

    # ------------------------------------------------------------------
    # 公文骨架
    # ------------------------------------------------------------------
    def compose(self, kind, brief, **kw):
        """公文正文骨架：缺关键要素返回 need + questions_to_ask，齐全则成文 + 自检。"""
        kind = str(kind or "公文")
        spec = _KINDS.get(kind, _KINDS["公文"])
        brief = dict(brief or {})
        brief.update(kw)
        missing = [f for f in spec["need"] if not brief.get(f)]
        if missing:
            return {"ok": False, "kind": kind, "need": missing,
                    "questions_to_ask": [_NEED_QUESTIONS[f] for f in missing],
                    "reason": "关键要素缺失，补齐后一次成文，不用「XX单位」糊弄"}
        text = self._compose_text(kind, brief, spec)
        checklist = self._self_check(kind, brief, text)
        return {"ok": True, "kind": kind, "text": text, "self_check": checklist,
                "confidence": "indicative",
                "note": "骨架供起草参考，正式行文以本单位公文规范与审核流程为准"}

    def _compose_text(self, kind, brief, spec):
        date = brief.get("date") or store.now().strftime("%Y年%m月%d日")
        sign = brief.get("sign", "")
        points = brief.get("body_points") or brief.get("points") or []
        if isinstance(points, str):
            points = [points]
        lines = []
        if kind == "纪要":
            lines = ["【会议纪要】%s" % brief["meeting"], "",
                     "时间：%s" % brief["date"], "出席：%s" % brief["attendees"], "",
                     "一、会议议定事项"]
            lines += ["%d．%s" % (i + 1, d) for i, d in enumerate(brief["decisions"])]
            lines += ["", "二、落实要求", "各责任单位按分工抓好落实，进展情况及时反馈。"]
        elif kind == "讲话稿":
            lines = ["在%s上的讲话" % brief["occasion"], "（供%s参考）" % brief["audience"], "",
                     "同志们：", "今天，我们召开%s，主要任务是统一思想、部署工作。" % brief["occasion"], ""]
            for i, p in enumerate(points):
                lines.append("%s、%s" % ("一二三四五六七八"[i], p))
                lines.append("要围绕这一要求，明确责任、细化措施、抓好落实。")
            lines += ["", "同志们，目标已经明确，关键在于落实。希望大家真抓实干，确保各项任务落地见效。"]
        else:
            lines = [brief.get("title", ""), ""]
            if brief.get("to"):
                lines.append("%s：" % brief["to"])
            opener = {
                "请示": "现就%s有关事项请示如下：",
                "函": "现就%s有关事宜函告如下：",
                "公告": "现将有关事项公告如下：",
                "通知": "现将有关事项通知如下：",
                "报告": "现将有关情况报告如下：",
                "党建材料": "现将%s有关情况报告如下：",
            }.get(kind, "现将有关事项通知如下：")
            matter = brief.get("matter") or brief.get("theme") or ""
            lines.append(opener % matter if "%s" in opener else opener)
            for i, p in enumerate(points):
                lines.append("%s、%s" % ("一二三四五六七八九十"[i], p))
            if kind == "请示":
                lines.append("妥否，请批示。")
                if brief.get("ask"):
                    lines.append("恳请批准：%s。" % brief["ask"])
            elif kind == "函":
                lines.append("专此函达，盼复。")
            elif kind == "报告":
                lines.append("特此报告。")
            else:
                lines.append("请遵照执行。" if kind == "通知" else "特此公告。")
            lines += ["", sign, date]
            if brief.get("attachments"):
                att = brief["attachments"]
                att = [att] if isinstance(att, str) else att
                lines.append("附件：%s" % "；".join(str(a) for a in att))
        return "\n".join(lines)

    def _self_check(self, kind, brief, text):
        checks = [
            {"item": "标题要素齐全（发文事由+文种）", "pass": bool(brief.get("title") or kind in ("纪要", "讲话稿"))},
            {"item": "主送机关明确", "pass": bool(brief.get("to")) or kind in ("公告", "纪要", "讲话稿", "党建材料")},
            {"item": "正文层次序号规范（一、→（一）→1．）", "pass": "一、" in text or "1．" in text or kind in ("纪要", "讲话稿")},
            {"item": "落款单位全称", "pass": bool(brief.get("sign"))},
            {"item": "成文日期中文规范（YYYY年M月D日）", "pass": bool(re.search(r"\d{4}年\d{1,2}月\d{1,2}日", text)) or not _KINDS.get(kind, {}).get("has_date")},
            {"item": "请示一文一事、结尾「妥否，请批示」", "pass": (kind != "请示") or ("妥否，请批示" in text)},
            {"item": "无含糊占位（XX/某单位）", "pass": ("XX" not in text and "某单位" not in text)},
        ]
        return checks

    # ------------------------------------------------------------------
    # SVG 图表
    # ------------------------------------------------------------------
    def render_chart(self, chart_spec, output_path=None):
        """数据可视化，只输出 SVG 文本；PNG 二进制禁止。"""
        spec = dict(chart_spec or {})
        ctype = spec.get("type", "bar")
        labels = [str(x) for x in spec.get("labels", [])]
        values = spec.get("values", [])
        series = spec.get("series")  # 堆叠柱用 [[...],[...]]
        if not labels or (not values and not series):
            return {"ok": False, "reason": "缺少 labels/values",
                    "manual_steps": ["按 {'type':'bar','labels':[...],'values':[...]} 提供数据后重试"]}
        try:
            values = [float(v) for v in values] if values else []
            series = [[float(v) for v in s] for s in series] if series else None
        except (TypeError, ValueError):
            return {"ok": False, "reason": "values 含非数字",
                    "manual_steps": ["把数值清洗为数字后重试"]}

        label_w = max(_cn_width(x) for x in labels)
        margin_l = max(56, min(160, label_w * 7 + 16))
        w = int(spec.get("width", 720))
        h = int(spec.get("height", 420))
        margin = {"l": margin_l, "r": 24, "t": 40, "b": 56}
        plot_w = w - margin["l"] - margin["r"]
        plot_h = h - margin["t"] - margin["b"]
        title = _esc(spec.get("title", ""))
        parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
                 'font-family="Microsoft YaHei,PingFang SC,sans-serif">' % (w, h),
                 '<rect width="%d" height="%d" fill="#ffffff"/>' % (w, h),
                 '<text x="%d" y="24" font-size="16" font-weight="bold" fill="#1f2a3a">%s</text>'
                 % (margin["l"], title)]
        render_fn = {
            "bar": self._svg_bar, "line": self._svg_line, "pie": self._svg_pie,
            "radar": self._svg_radar, "waterfall": self._svg_waterfall,
            "progress": self._svg_progress, "stacked_bar": self._svg_stacked,
        }.get(ctype)
        if render_fn is None:
            return {"ok": False, "reason": "不支持的图表类型 %s" % ctype,
                    "manual_steps": ["type 取 bar/line/pie/radar/waterfall/progress/stacked_bar"]}
        if ctype in ("pie", "radar", "progress"):
            parts += render_fn(labels, values, w, h, margin)
        elif ctype == "stacked_bar":
            parts += self._svg_stacked(labels, series or [values], plot_w, plot_h, margin)
        else:
            parts += render_fn(labels, values, plot_w, plot_h, margin)
        parts.append("</svg>")
        svg = "\n".join(parts)
        result = {"ok": True, "type": ctype, "svg": svg, "viewBox": "0 0 %d %d" % (w, h),
                  "confidence": "indicative"}
        if output_path:
            out = Path(output_path)
            if out.suffix.lower() == ".png":
                return {"ok": False, "reason": "PNG 是二进制，包规范禁止产出",
                        "manual_steps": ["改传 .svg 路径；SVG 是文本，浏览器与 Word 均可打开"]}
            blocked = self._output_blocked(output_path)
            if blocked:
                return {"ok": False, "reason": blocked,
                        "manual_steps": ["图表落包外，如 D:/图表/趋势.svg",
                                         "或不传 output_path，直接用返回的 svg 文本"]}
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(svg, encoding="utf-8")
            result["path"] = str(out)
        return result

    def _axis(self, plot_w, plot_h, margin, vmax):
        """y 轴 5 刻度 + x 轴线，返回 (元素列表, 刻度值列表)。"""
        els = []
        ticks = []
        for i in range(6):
            v = vmax * i / 5.0
            y = margin["t"] + plot_h - plot_h * i / 5.0
            ticks.append(v)
            els.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e3e8ef" stroke-width="1"/>'
                       % (margin["l"], y, margin["l"] + plot_w, y))
            els.append('<text x="%d" y="%.1f" font-size="11" fill="#5b6b7f" text-anchor="end">%s</text>'
                       % (margin["l"] - 6, y + 4, _fmt_num(v)))
        els.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9aa7b5" stroke-width="1.2"/>'
                   % (margin["l"], margin["t"] + plot_h, margin["l"] + plot_w, margin["t"] + plot_h))
        return els, ticks

    def _svg_bar(self, labels, values, plot_w, plot_h, margin):
        vmax = max(values) if values else 1
        vmax = vmax * 1.1 or 1
        els, _ = self._axis(plot_w, plot_h, margin, vmax)
        n = len(values)
        slot = plot_w / n
        bw = min(slot * 0.6, 64)
        for i, (lab, v) in enumerate(zip(labels, values)):
            bh = plot_h * v / vmax
            x = margin["l"] + slot * i + (slot - bw) / 2
            y = margin["t"] + plot_h - bh
            els.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#1a4f8b" rx="2"/>'
                       % (x, y, bw, bh))
            els.append('<text x="%.1f" y="%.1f" font-size="11" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (x + bw / 2, y - 5, _fmt_num(v)))
            # 中文标签按宽度居中，slot 均分保证互不重叠
            els.append('<text x="%.1f" y="%d" font-size="12" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (margin["l"] + slot * i + slot / 2, margin["t"] + plot_h + 20, _esc(lab)))
        return els

    def _svg_line(self, labels, values, plot_w, plot_h, margin):
        vmax = (max(values) if values else 1) * 1.1 or 1
        els, _ = self._axis(plot_w, plot_h, margin, vmax)
        n = len(values)
        step = plot_w / max(n - 1, 1)
        pts = [(margin["l"] + step * i, margin["t"] + plot_h - plot_h * v / vmax)
               for i, v in enumerate(values)]
        els.append('<polyline points="%s" fill="none" stroke="#1a4f8b" stroke-width="2.2"/>'
                   % " ".join("%.1f,%.1f" % p for p in pts))
        for (x, y), lab, v in zip(pts, labels, values):
            els.append('<circle cx="%.1f" cy="%.1f" r="3.5" fill="#c8a45c"/>' % (x, y))
            els.append('<text x="%.1f" y="%.1f" font-size="11" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (x, y - 8, _fmt_num(v)))
            els.append('<text x="%.1f" y="%d" font-size="12" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (x, margin["t"] + plot_h + 20, _esc(lab)))
        return els

    def _svg_pie(self, labels, values, w, h, margin):
        total = sum(values) or 1
        cx, cy = w * 0.38, h / 2 + 8
        r = min(w, h) * 0.32
        palette = ["#1a4f8b", "#c8a45c", "#1f5c4d", "#9e1b1b", "#5b6b7f", "#7a9cc6"]
        els = []
        a0 = -math.pi / 2
        for i, v in enumerate(values):
            a1 = a0 + 2 * math.pi * v / total
            large = 1 if (a1 - a0) > math.pi else 0
            x0, y0 = cx + r * math.cos(a0), cy + r * math.sin(a0)
            x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
            els.append('<path d="M%.1f %.1f L%.1f %.1f A%.1f %.1f 0 %d 1 %.1f %.1f Z" fill="%s"/>'
                       % (cx, cy, x0, y0, r, r, large, x1, y1, palette[i % len(palette)]))
            mid = (a0 + a1) / 2
            lx, ly = cx + r * 0.62 * math.cos(mid), cy + r * 0.62 * math.sin(mid)
            els.append('<text x="%.1f" y="%.1f" font-size="11" fill="#ffffff" text-anchor="middle">%.0f%%</text>'
                       % (lx, ly, v / total * 100))
            a0 = a1
        for i, lab in enumerate(labels):
            ly = margin["t"] + 24 + i * 24
            els.append('<rect x="%d" y="%d" width="12" height="12" fill="%s" rx="2"/>'
                       % (int(w * 0.72), ly - 10, palette[i % len(palette)]))
            els.append('<text x="%d" y="%d" font-size="12" fill="#1f2a3a">%s</text>'
                       % (int(w * 0.72) + 18, ly, _esc(lab)))
        return els

    def _svg_radar(self, labels, values, w, h, margin):
        vmax = max(values) or 1
        cx, cy = w / 2, h / 2 + 12
        r = min(w, h) * 0.32
        n = len(labels)
        els = []
        for ring in range(1, 5):
            rr = r * ring / 4
            pts = [(cx + rr * math.cos(-math.pi / 2 + 2 * math.pi * i / n),
                    cy + rr * math.sin(-math.pi / 2 + 2 * math.pi * i / n)) for i in range(n)]
            els.append('<polygon points="%s" fill="none" stroke="#e3e8ef"/>'
                       % " ".join("%.1f,%.1f" % p for p in pts))
        pts = []
        for i, v in enumerate(values):
            ang = -math.pi / 2 + 2 * math.pi * i / n
            rr = r * v / vmax
            pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
            lx = cx + (r + 26) * math.cos(ang)
            ly = cy + (r + 26) * math.sin(ang)
            anchor = "start" if lx > cx + 4 else ("end" if lx < cx - 4 else "middle")
            els.append('<text x="%.1f" y="%.1f" font-size="12" fill="#1f2a3a" text-anchor="%s">%s</text>'
                       % (lx, ly + 4, anchor, _esc(labels[i])))
        els.append('<polygon points="%s" fill="rgba(26,79,139,0.25)" stroke="#1a4f8b" stroke-width="2"/>'
                   % " ".join("%.1f,%.1f" % p for p in pts))
        return els

    def _svg_waterfall(self, labels, values, plot_w, plot_h, margin):
        cum = [0.0]
        for v in values:
            cum.append(cum[-1] + v)
        vmax = max(abs(c) for c in cum) * 1.15 or 1
        els, _ = self._axis(plot_w, plot_h, margin, vmax)
        n = len(values)
        slot = plot_w / n
        bw = min(slot * 0.6, 64)
        base_y = margin["t"] + plot_h
        run = 0.0
        for i, (lab, v) in enumerate(zip(labels, values)):
            y_top = base_y - plot_h * (run + max(v, 0)) / vmax
            bh = plot_h * abs(v) / vmax
            x = margin["l"] + slot * i + (slot - bw) / 2
            color = "#1f5c4d" if v >= 0 else "#9e1b1b"
            els.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" rx="2"/>'
                       % (x, y_top, bw, bh, color))
            els.append('<text x="%.1f" y="%.1f" font-size="11" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (x + bw / 2, y_top - 5, _fmt_num(v)))
            els.append('<text x="%.1f" y="%d" font-size="12" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (x + bw / 2, margin["t"] + plot_h + 20, _esc(lab)))
            run += v
        return els

    def _svg_progress(self, labels, values, w, h, margin):
        els = []
        row_h = min(48, (h - margin["t"] - margin["b"]) / max(len(labels), 1))
        bar_max_w = w - margin["l"] - margin["r"] - 70
        for i, (lab, v) in enumerate(zip(labels, values)):
            pct = max(0.0, min(100.0, v))
            y = margin["t"] + i * row_h
            els.append('<text x="%d" y="%.1f" font-size="12" fill="#1f2a3a" text-anchor="end">%s</text>'
                       % (margin["l"] - 8, y + row_h / 2 + 4, _esc(lab)))
            els.append('<rect x="%d" y="%.1f" width="%d" height="16" fill="#eef2f7" rx="8"/>'
                       % (margin["l"], y + row_h / 2 - 8, bar_max_w))
            els.append('<rect x="%d" y="%.1f" width="%.1f" height="16" fill="#1a4f8b" rx="8"/>'
                       % (margin["l"], y + row_h / 2 - 8, bar_max_w * pct / 100.0))
            els.append('<text x="%.1f" y="%.1f" font-size="12" fill="#1f2a3a">%.0f%%</text>'
                       % (margin["l"] + bar_max_w + 10, y + row_h / 2 + 4, pct))
        return els

    def _svg_stacked(self, labels, series, plot_w, plot_h, margin):
        totals = [sum(s[i] for s in series) for i in range(len(labels))]
        vmax = max(totals) * 1.1 or 1
        els, _ = self._axis(plot_w, plot_h, margin, vmax)
        palette = ["#1a4f8b", "#c8a45c", "#1f5c4d", "#9e1b1b", "#5b6b7f"]
        n = len(labels)
        slot = plot_w / n
        bw = min(slot * 0.6, 64)
        for i, lab in enumerate(labels):
            x = margin["l"] + slot * i + (slot - bw) / 2
            acc = 0.0
            for si, s in enumerate(series):
                v = s[i]
                bh = plot_h * v / vmax
                y = margin["t"] + plot_h - plot_h * (acc + v) / vmax
                els.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
                           % (x, y, bw, bh, palette[si % len(palette)]))
                acc += v
            els.append('<text x="%.1f" y="%d" font-size="12" fill="#1f2a3a" text-anchor="middle">%s</text>'
                       % (x + bw / 2, margin["t"] + plot_h + 20, _esc(lab)))
        for si in range(len(series)):
            lx = margin["l"] + si * 90
            els.append('<rect x="%d" y="10" width="12" height="12" fill="%s" rx="2"/>'
                       % (lx, palette[si % len(palette)]))
            els.append('<text x="%d" y="21" font-size="11" fill="#5b6b7f">系列%d</text>' % (lx + 16, si + 1))
        return els

    # ------------------------------------------------------------------
    # 文稿体检
    # ------------------------------------------------------------------
    def proofread(self, text, style="公文"):
        """文稿体检：错别字、口语、虚词、长句、重复、数字用法、标点、绝对化用词。"""
        issues = []
        lines = str(text or "").splitlines()
        seen_words = {}
        for ln, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            for wrong, right in _PAIRS:
                if wrong in line:
                    issues.append({"line": ln, "issue": "错别字/混淆词「%s」" % wrong,
                                   "severity": "error", "suggest": "改为「%s」" % right,
                                   "why": "公文用字规范写法是「%s」" % right})
            for m in re.finditer(r"[一-龥]{1,4}(?:的|地|得)[一-龥]{1,4}", line):
                seg = m.group(0)
                mid = re.search(r"的|地|得", seg).group(0)
                head, tail = seg.split(mid, 1)
                # 动词+的+形/动（应「地」）、动词+地+形/名词（应「得/的」）等典型混用
                verb_like = head and head[-1] in "做抓干办搞弄写说讲唱跳跑走吃干落推压提改管建带"
                if (mid == "的" and verb_like) or (mid == "地" and verb_like and tail and tail[0] in "实细好快稳准深透"):
                    issues.append({"line": ln, "issue": "「的/地/得」疑似混用：%s" % seg,
                                   "severity": "warning", "suggest": "定语用「的」、状语用「地」、补语用「得」",
                                   "why": "三者分工不同，公文混用属硬伤"})
            for w in _COLLOQUIAL:
                if w in line:
                    issues.append({"line": ln, "issue": "口语词「%s」" % w, "severity": "warning",
                                   "suggest": "换书面表达（如「开展/落实/较好」）",
                                   "why": "%s文体忌口语化" % style})
            fillers = [w for w in _FILLERS if w in line]
            if len(fillers) >= 2:
                issues.append({"line": ln, "issue": "虚词堆砌：%s" % "、".join(fillers),
                               "severity": "info", "suggest": "每句至多保留一个修饰副词",
                               "why": "副词连排稀释信息量"})
            for sent in re.split(r"[。！？；]", line):
                if _cn_width(sent) > 60:
                    issues.append({"line": ln, "issue": "长句（%d 字宽）" % _cn_width(sent),
                                   "severity": "warning", "suggest": "拆成两句，主语提前",
                                   "why": "超过 60 字宣读与阅读都吃力"})
            for w in _ABSOLUTE:
                if w in line:
                    issues.append({"line": ln, "issue": "绝对化/敏感用词「%s」" % w,
                                   "severity": "error", "suggest": "改为「位居前列/成效显著」等有据表述",
                                   "why": "绝对化表述无法举证，宣传与公文均受限"})
            if style == "公文":
                for m in re.finditer(r"[一二三四五六七八九零〇]{2,}年", line):
                    issues.append({"line": ln, "issue": "年份用了汉字数字「%s」" % m.group(0),
                                   "severity": "warning", "suggest": "公文年份用阿拉伯数字，如 2026年",
                                   "why": "《党政机关公文格式》规定成文日期用阿拉伯数字"})
            half = re.findall(r"[A-Za-z0-9一-龥][,.;?!()][一-龥]", line)
            if half:
                issues.append({"line": ln, "issue": "半角标点混入中文语境：%s" % half[0],
                               "severity": "info", "suggest": "中文行文用全角标点",
                               "why": "全半角混排影响版面与严肃性"})
            for w in re.findall(r"[一-龥]{2,4}", line):
                if len(w) >= 2 and w not in ("的", "了"):
                    seen_words.setdefault(w, []).append(ln)
        for w, lns in seen_words.items():
            if len(lns) >= 4 and len(w) >= 3:
                issues.append({"line": lns[0], "issue": "「%s」全文出现 %d 次" % (w, len(lns)),
                               "severity": "info", "suggest": "换同义表达或改用指代",
                               "why": "高频重复暴露词汇贫乏"})
        full = str(text or "")
        sentences = [s for s in re.split(r"[。！？]", full) if _cn_width(s) > 12]
        if len(sentences) >= 3 and not any(c in full for c in _CONNECTIVES):
            issues.append({"line": 1, "issue": "全文缺少逻辑连接词", "severity": "info",
                           "suggest": "在段首补「因此/同时/此外/为此」等衔接",
                           "why": "无连接词的多句并列读起来像清单而非论述"})
        weights = {"error": 8, "warning": 4, "info": 1}
        deduct = sum(weights.get(i["severity"], 1) for i in issues)
        score = max(0, 100 - deduct)
        return {"ok": True, "style": style, "score": score, "issue_count": len(issues),
                "issues": issues, "confidence": "indicative",
                "note": "机器初检仅供参考，定稿前请人工复核"}

    # ------------------------------------------------------------------
    # 讲稿工具
    # ------------------------------------------------------------------
    def word_cloud_ready(self, text, top=30):
        """词频统计（中文按 2-4 字滑窗词组 + 英文单词），供词云直接用。"""
        text = str(text or "")
        stop = set("的了和是在我有他这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞")
        counts = {}
        for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]{1,}", text):
            lw = w.lower()
            if len(lw) > 2:
                counts[lw] = counts.get(lw, 0) + 1
        chars = re.findall(r"[一-龥]", text)
        for n in (2, 3, 4):
            for i in range(len(chars) - n + 1):
                gram = "".join(chars[i:i + n])
                # 两字皆虚的散片不成词；长词组靠频次与包含去重收敛
                if n == 2 and gram[0] in stop and gram[1] in stop:
                    continue
                counts[gram] = counts.get(gram, 0) + 1
        # 短词被长词包含且频次相同则去重，避免「工作/工作汇报」双计
        items = sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))
        pruned = []
        for w, c in items:
            if c <= 1 and len(w) > 2:
                continue
            if any(w != pw and w in pw and pc == c for pw, pc in pruned):
                continue
            pruned.append((w, c))
            if len(pruned) >= int(top or 30):
                break
        return {"ok": True, "top": [{"word": w, "count": c} for w, c in pruned],
                "total_tokens": sum(counts.values())}

    def estimate_speaking_time(self, text, wpm=200):
        """讲稿时长核算：中文按字、英文按词，默认每分钟 200 字。"""
        text = str(text or "")
        cn = len(re.findall(r"[一-龥]", text))
        en = len(re.findall(r"[A-Za-z]+", text))
        wpm = max(60, min(int(wpm or 200), 400))
        minutes = (cn + en) / float(wpm)
        return {"ok": True, "cn_chars": cn, "en_words": en, "wpm": wpm,
                "minutes": round(minutes, 1),
                "readable": "%d 分 %02d 秒" % (int(minutes), int((minutes % 1) * 60)),
                "pace_hint": "正式汇报建议 180-220 字/分钟；超过 15 分钟应拆段设互动"}
