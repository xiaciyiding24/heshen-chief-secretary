# -*- coding: utf-8 -*-
"""DocumentComposer 测试：提纲、deck、公文骨架、SVG 图表、体检、时长。"""
import json
import re
import zipfile

import pytest

from scripts.document_composer import DocumentComposer


@pytest.fixture()
def dc():
    return DocumentComposer()


@pytest.fixture()
def outline(dc):
    return dc.build_outline("三季度经营分析", pages=8)


def _jdump(obj):
    return json.dumps(obj, ensure_ascii=False)


# ---------------------------------------------------------------- outline

class TestOutline:
    def test_structure_complete(self, dc, outline):
        assert outline["ok"] is True
        assert outline["pages"] == len(outline["slides"]) == 8
        for i, s in enumerate(outline["slides"], start=1):
            assert s["no"] == i
            for key in ("title", "key_message", "bullets", "chart_suggestion",
                        "speaker_notes", "why"):
                assert key in s, key
            assert isinstance(s["bullets"], list)
            assert set(s["chart_suggestion"].keys()) == {"type", "data_hint"}
        _jdump(outline)

    def test_pages_cap_at_20(self, dc):
        r = dc.build_outline("年度工作", pages=50)
        assert r["pages"] <= 20
        assert r["compressed_to_20"] is True
        assert len(r["slides"]) == r["pages"]

    def test_pages_floor(self, dc):
        r = dc.build_outline("简报", pages=2)
        assert r["pages"] >= 4

    def test_narrative_order(self, dc):
        r = dc.build_outline("改革汇报", pages=12)
        titles = [s["title"] for s in r["slides"]]
        assert titles[0] == "改革汇报"  # 封面
        i_con = titles.index("核心结论")
        i_status = titles.index("现状与进展")
        i_ask = titles.index("请示与诉求")
        assert i_con < i_status < i_ask  # 结论先行，诉求收尾
        assert titles[-1].startswith("谢谢")

    def test_custom_bullets_and_data(self, dc):
        r = dc.build_outline("专项", brief={"bullets": {"status": ["自定义要点甲", "自定义要点乙"]}},
                             data={"status": "营收 1.2 亿"})
        status = [s for s in r["slides"] if s["title"] == "现状与进展"][0]
        assert status["bullets"] == ["自定义要点甲", "自定义要点乙"]
        assert status["chart_suggestion"]["data_hint"] == "营收 1.2 亿"


# ---------------------------------------------------------------- decks

class TestDecks:
    def test_markdown_deck_pagination(self, dc, outline):
        md = dc.render_markdown_deck(outline)
        assert md.count("\n---\n") >= len(outline["slides"])
        assert "marp: true" in md
        assert "# 三季度经营分析" in md
        assert "<!-- notes:" in md
        _jdump({"md": md})

    def test_html_deck_readable_and_complete(self, dc, outline):
        html = dc.render_html_deck(outline)
        assert html.startswith("<!DOCTYPE html>")
        assert "</html>" in html
        assert "http" not in re.sub(r"xmlns=\"[^\"]*\"", "", html.split("<body")[0])  # 无外部 CDN
        for s in outline["slides"]:
            assert s["title"] in html
            if s["speaker_notes"]:
                assert s["speaker_notes"] in html
        assert html.count('class="slide"') == len(outline["slides"])
        assert "ArrowRight" in html and "id=\"bar\"" in html  # 键盘翻页 + 进度条
        assert "--primary" in html  # 配色变量
        assert "background:#fff" not in html.split("body{")[1].split("}")[0]  # 不是灰底蓝字糊弄
        _jdump({"html": html})

    def test_html_theme_switch(self, dc, outline):
        red = dc.render_html_deck(outline, theme="党建红")
        assert "#9e1b1b" in red
        no_notes = dc.render_html_deck(outline, include_notes=False)
        assert "演讲备注" not in no_notes


# ---------------------------------------------------------------- pptx

class TestPptx:
    def test_render_or_fallback(self, dc, outline, tmp_path, monkeypatch):
        out = tmp_path / "deck.pptx"
        try:
            import pptx  # noqa: F401
            has = True
        except ImportError:
            has = False
        if not has:
            import builtins
            real_import = builtins.__import__

            def fake(name, *a, **kw):
                if name == "pptx" or name.startswith("pptx."):
                    raise ImportError("blocked")
                return real_import(name, *a, **kw)
            monkeypatch.setattr(builtins, "__import__", fake)
        r = dc.render_pptx(outline, str(out))
        _jdump(r)
        if has and not r.get("reason"):
            assert r["ok"] is True
            assert out.exists() and out.stat().st_size > 1000
            with zipfile.ZipFile(str(out)) as zf:
                assert "ppt/presentation.xml" in zf.namelist()
        else:
            assert r["ok"] is False
            assert r["reason"] == "python-pptx 未安装"
            assert r["fallback"] == "render_html_deck/render_markdown_deck 已生成"
            assert len(r["manual_steps"]) >= 2
            html_fb = tmp_path / "deck.html"
            assert html_fb.exists()  # 自动落 HTML 兜底
            assert "<!DOCTYPE html>" in html_fb.read_text(encoding="utf-8")


# ---------------------------------------------------------------- docx

class TestDocx:
    MD = "# 关于安全生产的通知\n\n各科室：\n\n近期**事故多发**，务必重视。\n\n- 排查隐患\n- 建立台账\n\n1. 第一条\n2. 第二条\n\n| 项目 | 金额 |\n| ---- | ---- |\n| 培训 | 3万 |\n"

    def test_stdlib_docx_valid_zip(self, dc, tmp_path, monkeypatch):
        import builtins
        real_import = builtins.__import__

        def fake(name, *a, **kw):
            if name == "docx" or name.startswith("docx."):
                raise ImportError("blocked")
            return real_import(name, *a, **kw)
        monkeypatch.setattr(builtins, "__import__", fake)
        out = tmp_path / "公文.docx"
        r = dc.docx_from_markdown(self.MD, str(out), title="安全生产专报")
        _jdump(r)
        assert r["ok"] is True
        assert r["engine"] == "stdlib-ooxml"
        assert out.exists()
        with zipfile.ZipFile(str(out)) as zf:
            names = zf.namelist()
            assert "[Content_Types].xml" in names
            assert "_rels/.rels" in names
            assert "word/document.xml" in names
            assert "word/_rels/document.xml.rels" in names
            doc = zf.read("word/document.xml").decode("utf-8")
        assert "关于安全生产的通知" in doc
        assert "<w:b/>" in doc  # 粗体
        assert "<w:tbl>" in doc and "培训" in doc  # 表格
        assert "•" in doc and "1．" in doc  # 无序/有序列表
        import xml.dom.minidom as minidom
        minidom.parseString(doc)  # XML 合法

    def test_docx_never_in_pkg_dir(self, dc, tmp_path):
        out = tmp_path / "a.docx"
        dc.docx_from_markdown("正文一段", str(out))
        assert str(tmp_path) in str(out.resolve())


# ---------------------------------------------------------------- compose

class TestCompose:
    def test_missing_fields_returns_need(self, dc):
        r = dc.compose("请示", {"title": "关于购置公务用车的请示"})
        assert r["ok"] is False
        assert set(r["need"]) == {"to", "matter", "ask", "sign"}
        assert len(r["questions_to_ask"]) == 4
        assert any("主送" in q for q in r["questions_to_ask"])
        _jdump(r)

    def test_full_qingshi(self, dc):
        r = dc.compose("请示", {
            "title": "关于购置公务用车的请示", "to": "市机关事务管理局",
            "matter": "购置公务用车", "ask": "批准购置预算 25 万元",
            "body_points": ["现有车辆服役超 12 年，维修费用逐年上升", "拟购置国产新能源轿车一辆"],
            "sign": "县人民政府办公室", "date": "2026年3月5日"})
        assert r["ok"] is True
        text = r["text"]
        assert "市机关事务管理局：" in text
        assert "一、现有车辆" in text
        assert "妥否，请批示。" in text
        assert "县人民政府办公室" in text and "2026年3月5日" in text
        assert "XX" not in text and "某单位" not in text
        checks = {c["item"]: c["pass"] for c in r["self_check"]}
        assert all(checks.values()), checks
        _jdump(r)

    def test_jiyao_and_jianghua(self, dc):
        r1 = dc.compose("纪要", {"meeting": "第 5 次办公会", "date": "2026年3月1日",
                                "attendees": "班子成员", "decisions": ["通过预算方案", "成立专项组"]})
        assert r1["ok"] and "1．通过预算方案" in r1["text"]
        r2 = dc.compose("讲话稿", {"occasion": "年度总结大会", "audience": "全体员工",
                                   "points": ["肯定成绩", "正视差距", "部署来年"]})
        assert r2["ok"] and "同志们：" in r2["text"] and "三、部署来年" in r2["text"]

    def test_unknown_kind_falls_back(self, dc):
        r = dc.compose("决议", {"title": "t", "to": "x", "body_points": ["a"], "sign": "s"})
        assert r["ok"] is True


# ---------------------------------------------------------------- charts

class TestCharts:
    def test_bar_geometry(self, dc):
        r = dc.render_chart({"type": "bar", "labels": ["一季度", "二季度"],
                             "values": [50, 100], "title": "营收"})
        assert r["ok"] is True
        svg = r["svg"]
        assert r["viewBox"] == "0 0 720 420"
        rects = re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)" fill="#1a4f8b"', svg)
        assert len(rects) == 2
        h1, h2 = float(rects[0][3]), float(rects[1][3])
        y1, y2 = float(rects[0][1]), float(rects[1][1])
        assert abs(h2 / h1 - 2.0) < 0.01  # 高度与数据成比例
        assert abs((y1 + h1) - (y2 + h2)) < 0.5  # 底边对齐基线
        # 中文标签 x 均分不重叠（标签行 y = margin_t + plot_h + 20 = 384）
        label_xs = [float(x) for x in re.findall(
            r'<text x="([\d.]+)" y="384" font-size="12"[^>]*>[^<]+</text>', svg)]
        assert len(label_xs) == 2 and label_xs[1] - label_xs[0] > 100
        assert "一季度" in svg and "二季度" in svg
        _jdump(r)

    def test_bar_cn_label_margin(self, dc):
        short = dc.render_chart({"type": "bar", "labels": ["甲"], "values": [1]})
        long = dc.render_chart({"type": "bar", "labels": ["超长中文标签名"], "values": [1]})
        m = lambda s: int(re.search(r'viewBox="0 0 (\d+) ', s["svg"]).group(1))
        # 左 margin 随中文标签宽度加大：首根柱 x 右移
        x = lambda s: float(re.findall(r'<rect x="([\d.]+)" y="[\d.]+" width="[\d.]+" height="[\d.]+" fill="#1a4f8b"', s["svg"])[0])
        assert x(long) > x(short)

    def test_all_types_render(self, dc):
        cases = [
            {"type": "line", "labels": ["一月", "二月", "三月"], "values": [3, 7, 5]},
            {"type": "pie", "labels": ["甲", "乙", "丙"], "values": [30, 50, 20]},
            {"type": "radar", "labels": ["质量", "进度", "成本", "安全", "协同"], "values": [4, 3, 5, 4, 2]},
            {"type": "waterfall", "labels": ["期初", "增收", "减值", "期末"], "values": [100, 40, -25, 15]},
            {"type": "progress", "labels": ["任务甲", "任务乙"], "values": [80, 45]},
            {"type": "stacked_bar", "labels": ["去年", "今年"], "series": [[20, 30], [10, 15]]},
        ]
        for spec in cases:
            r = dc.render_chart(spec)
            assert r["ok"] is True, spec["type"]
            assert r["svg"].startswith("<svg") and r["svg"].endswith("</svg>")
            _jdump(r)

    def test_write_svg_and_reject_png(self, dc, tmp_path):
        out = tmp_path / "chart.svg"
        r = dc.render_chart({"type": "bar", "labels": ["甲"], "values": [5]}, str(out))
        assert r["ok"] and out.exists()
        assert out.read_text(encoding="utf-8").startswith("<svg")
        bad = dc.render_chart({"type": "bar", "labels": ["甲"], "values": [5]},
                              str(tmp_path / "chart.png"))
        assert bad["ok"] is False and "二进制" in bad["reason"]

    def test_bad_input(self, dc):
        r = dc.render_chart({"type": "bar", "labels": [], "values": []})
        assert r["ok"] is False and r["manual_steps"]
        r2 = dc.render_chart({"type": "unknown", "labels": ["a"], "values": [1]})
        assert r2["ok"] is False


# ---------------------------------------------------------------- proofread

class TestProofread:
    def test_de_di_de_and_pairs(self, dc):
        r = dc.proofread("我们要把这项工作抓的实、抓地细，帐号信息要核准，其它事项另行安排。")
        kinds = [i["issue"] for i in r["issues"]]
        assert any("的/地/得" in k for k in kinds)
        assert any("帐号" in k for k in kinds)
        assert any("其它" in k for k in kinds)
        assert r["score"] < 100
        _jdump(r)

    def test_long_sentence(self, dc):
        long_sent = "我们要" + "认真" * 40 + "抓落实。"
        r = dc.proofread(long_sent)
        long_issues = [i for i in r["issues"] if "长句" in i["issue"]]
        assert long_issues and long_issues[0]["severity"] == "warning"
        assert "拆成两句" in long_issues[0]["suggest"]

    def test_absolute_and_cn_year(self, dc):
        r = dc.proofread("本产品是全国最佳方案，二零二六年绝对实现翻番。")
        issues = r["issues"]
        assert any("绝对化" in i["issue"] and i["severity"] == "error" for i in issues)
        assert any("汉字数字" in i["issue"] for i in issues)

    def test_clean_text_scores_high(self, dc):
        r = dc.proofread("会议研究了预算安排。会议要求各单位抓好落实。特此通知。")
        assert r["score"] >= 90
        assert r["ok"] is True


# ---------------------------------------------------------------- misc

class TestMisc:
    def test_speaking_time(self, dc):
        text = "同志们好。" * 100  # 400 个中文字
        r = dc.estimate_speaking_time(text, wpm=200)
        assert r["ok"] is True
        assert r["cn_chars"] == 400
        assert abs(r["minutes"] - 2.0) < 0.05
        assert "2 分 00 秒" == r["readable"]
        _jdump(r)

    def test_speaking_time_wpm_clamp(self, dc):
        r = dc.estimate_speaking_time("字" * 400, wpm=99999)
        assert r["wpm"] == 400

    def test_word_cloud(self, dc):
        text = "工作汇报工作汇报工作汇报安全生产安全生产预算执行"
        r = dc.word_cloud_ready(text, top=10)
        assert r["ok"] is True
        assert len(r["top"]) <= 10
        words = {t["word"] for t in r["top"]}
        assert "工作汇报" in words or "安全生产" in words
        counts = [t["count"] for t in r["top"]]
        assert counts == sorted(counts, reverse=True)
        _jdump(r)
