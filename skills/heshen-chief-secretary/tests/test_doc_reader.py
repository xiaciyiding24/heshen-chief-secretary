# -*- coding: utf-8 -*-
import io
import json
import zipfile
import zlib
from pathlib import Path

import pytest

from scripts.doc_reader import DocReader


def make_docx(path, title="测试文档"):
    document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>一、总体情况</w:t></w:r></w:p>
<w:p><w:r><w:t>上半年实现营业收入 1,250 万元，同比增长 12.5%。</w:t></w:r></w:p>
<w:p><w:r><w:t>净利润 320 万元，完成年度目标的 64%。</w:t></w:r></w:p>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>项目</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>金额</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>收入</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1250</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl>
</w:body></w:document>"""
    core = """<?xml version="1.0"?><cp:coreProperties xmlns:cp="x" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>%s</dc:title></cp:coreProperties>""" % title
    styles = """<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:styleId="Heading1"><w:name w:val="heading 1"/></w:style></w:styles>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", document)
        zf.writestr("docProps/core.xml", core)
        zf.writestr("word/styles.xml", styles)
    return path


def make_pptx(path):
    def slide(n, title, body):
        return """<?xml version="1.0"?><p:sld xmlns:p="x" xmlns:a="y"><p:cSld><p:spTree>
<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>%s</a:t></a:r></a:p></p:txBody></p:sp>
<p:sp><p:txBody><a:p><a:r><a:t>%s</a:t></a:r></a:p></p:txBody></p:sp>
</p:spTree></p:cSld></p:sld>""" % (title, body)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", slide(1, "封面", "年度经营分析"))
        zf.writestr("ppt/slides/slide2.xml", slide(2, "目录", "一 二 三"))
        zf.writestr("ppt/slides/slide10.xml", slide(10, "结论", "完成目标"))
        zf.writestr("docProps/core.xml", '<?xml version="1.0"?><cp:coreProperties xmlns:cp="x" xmlns:dc="d"><dc:title>经营分析</dc:title></cp:coreProperties>')
    return path


def make_pdf(path, text="Hello 2026 营业收入"):
    stream = "BT /F1 12 Tf 72 720 Td (%s) Tj ET" % text
    comp = zlib.compress(stream.encode("latin-1", errors="ignore"))
    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>")
    objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(comp), comp))
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(("%d 0 obj\n" % i).encode())
        out.write(o + b"\nendobj\n")
    xref = out.tell()
    out.write(("xref\n0 %d\n" % (len(objs) + 1)).encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(("%010d 00000 n \n" % off).encode())
    out.write(("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)).encode())
    path.write_bytes(out.getvalue())
    return path


def make_scanned_pdf(path):
    stream = "BT /F1 12 Tf 72 720 Td (\x01\x02\x03\x04\x05) Tj ET"
    comp = zlib.compress(stream.encode("latin-1", errors="ignore"))
    body = (b"%PDF-1.4\n1 0 obj\n<< /Type /Page >>\nendobj\n2 0 obj\n<< /Length "
            + str(len(comp)).encode() + b" >>\nstream\n" + comp + b"\nendstream\nendobj")
    path.write_bytes(body)
    return path


@pytest.fixture
def dr():
    return DocReader()


def test_read_missing_file(dr, tmp_path):
    r = dr.read(tmp_path / "nope.docx")
    assert r["ok"] is False
    assert "manual_steps" in r


def test_read_unsupported(dr, tmp_path):
    p = tmp_path / "a.xyz"
    p.write_text("x", encoding="utf-8")
    r = dr.read(p)
    assert r["ok"] is False


def test_read_docx(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    r = dr.read(p)
    assert r["ok"] is True
    assert r["kind"] == "docx"
    assert "营业收入" in r["text"]
    assert any(h["text"].startswith("一、") for h in r["headings"])
    assert r["tables"] and r["tables"][0][0][0] == "项目"
    assert r["title"] == "测试文档"


def test_read_pptx_slide_order(dr, tmp_path):
    p = make_pptx(tmp_path / "a.pptx")
    r = dr.read(p)
    assert r["ok"] is True
    assert r["pages"] == 3
    heads = [h["text"] for h in r["headings"]]
    assert heads == ["封面", "目录", "结论"]


def test_read_pdf_text(dr, tmp_path):
    p = make_pdf(tmp_path / "a.pdf")
    r = dr.read(p)
    assert r["ok"] is True
    assert r["pages"] >= 1


def test_read_scanned_pdf_warns(dr, tmp_path):
    p = make_scanned_pdf(tmp_path / "s.pdf")
    r = dr.read(p)
    assert r["ok"] is True
    assert r["warnings"]
    assert "扫描" in r["warnings"][0] or "文本层" in r["warnings"][0]
    assert r["text"] == ""


def test_decode_key_points_have_evidence(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    d = dr.decode(p)
    assert d["ok"] is True
    text = dr.read(p)["text"]
    for kp in d["key_points"]:
        assert kp["evidence"][:20] in text or kp["text"][:20] in text


def test_decode_focus(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    d = dr.decode(p, focus="营业收入")
    assert d["ok"] is True
    assert any("营业收入" in kp["text"] for kp in d["key_points"])


def test_decode_scanned_returns_empty_points(dr, tmp_path):
    p = make_scanned_pdf(tmp_path / "s.pdf")
    d = dr.decode(p)
    assert d["ok"] is True
    assert d["key_points"] == []
    assert d.get("manual_steps")


def test_extract_numbers(dr):
    nums = dr.extract_numbers("收入 1,250 万元，同比增长 12.5%，目标 2000 万")
    vals = [n["value"] for n in nums]
    assert any("1,250" in v or "1250" in v for v in vals)
    assert any("12.5" in v for v in vals)


def test_extract_contacts(dr):
    c = dr.extract_contacts("联系人张三 13800138000 邮箱 zhang@example.com 某某集团有限公司")
    assert "13800138000" in c["phones"]
    assert "zhang@example.com" in c["emails"]
    assert any("集团" in o for o in c["orgs"])


def test_keyword_density(dr):
    kd = dr.keyword_density("招标 招标 招标 投标 投标 资质 资质 财务")
    top = {k["word"]: k["count"] for k in kd}
    assert top.get("招标") == 3


def test_diff(dr):
    r = dr.diff(text_a="第一段\n第二段\n第三段", text_b="第一段\n第二段改\n第四段")
    assert r["ok"] is True
    assert any("第四段" in c["after"] for c in r["changed"])
    assert any("第三段" in c["before"] for c in r["changed"])


def test_to_memo(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    m = dr.to_memo(p)
    assert m["ok"] is True
    assert "结论" in m["markdown"]
    assert "拍板" in m["markdown"]


def test_summarize_many(dr, tmp_path):
    p1 = make_docx(tmp_path / "a.docx")
    p2 = tmp_path / "b.txt"
    p2.write_text("这是纯文本，包含 100 万元。", encoding="utf-8")
    s = dr.summarize_many([p1, p2])
    assert s["ok"] is True
    assert s["count"] == 2
    assert s["ok_count"] == 2


def test_json_serializable(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    for r in (dr.read(p), dr.decode(p), dr.to_memo(p), dr.extract_tables(p)):
        json.dumps(r, ensure_ascii=False)


def test_read_txt_gbk(dr, tmp_path):
    p = tmp_path / "g.txt"
    p.write_bytes("中文内容 100 元".encode("gbk"))
    r = dr.read(p)
    assert r["ok"] is True
    assert "中文" in r["text"]


def test_read_csv_table(dr, tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("项目,金额\n收入,1250\n", encoding="utf-8")
    r = dr.read(p)
    assert r["ok"] is True
    assert r["tables"] and r["tables"][0][0] == ["项目", "金额"]


# ---------- decode 的 mode 镜片 ----------
def test_decode_mode_risk_lens_cuts_the_rest(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    d = dr.decode(p, mode="risk")
    assert d["ok"] is True and d["mode"] == "risk"
    assert "risks_or_gaps" in d and "next_questions" in d
    assert "key_points" not in d and "numbers" not in d and "facts" not in d
    assert "key_points" in d["omitted"]
    assert d["coverage"]["chars"] > 0


def test_decode_mode_chinese_alias(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    d = dr.decode(p, mode="提纲")
    assert d["mode"] == "outline"
    assert "sections" in d and "one_line" not in d


def test_decode_unknown_mode_falls_back_to_full(dr, tmp_path):
    p = make_docx(tmp_path / "a.docx")
    d = dr.decode(p, mode="感情色彩")
    assert d["mode"] == "full" and "未识别" in d["note"]
    assert "risk" in d["valid_modes"] and "outline" in d["valid_modes"]
    assert d["key_points"] and "omitted" not in d


def test_decode_mode_keeps_the_emptiness_explanation(dr, tmp_path):
    """镜片再窄也不能把"为什么抽不到文本"裁掉。"""
    p = make_scanned_pdf(tmp_path / "s.pdf")
    d = dr.decode(p, mode="risk")
    assert d["ok"] is True and d["risks_or_gaps"] == []
    assert d["warnings"] and d["manual_steps"]
    assert d["coverage"]["chars"] == 0


# ---------- 批量摘要分组 / 批量对比维度（v1.1.0 暴露） ----------

def test_summarize_many_groups_by_extension_with_chinese_alias(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    b = make_docx(tmp_path / "b.docx")
    r = dr.summarize_many([a, b], group_by="后缀")
    assert r["ok"] is True
    assert r["group_by"] == "extension"
    assert r["groups"] == {"docx": 2}
    assert r["items"][0]["group"] == "docx"
    assert "by_kind" not in r, "只有按类型分组时才回 by_kind"


def test_summarize_many_group_by_folder_and_none(dr, tmp_path):
    sub = tmp_path / "子目录"
    sub.mkdir()
    a = make_docx(sub / "a.docx")
    b = make_pptx(tmp_path / "b.pptx")
    folder = dr.summarize_many([a, b], group_by="目录")
    assert folder["groups"] == {str(sub): 1, str(tmp_path): 1}
    none = dr.summarize_many([a, b], group_by="不分组")
    assert none["group_by"] == "none" and none["groups"] == {"全部": 2}


def test_summarize_many_rejects_unknown_group_by(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    r = dr.summarize_many([a], group_by="按作者")
    assert r["ok"] is False
    assert "不认识的分组维度" in r["reason"]
    assert set(r["valid_group_by"]) == {"kind", "extension", "folder", "none"}
    assert r["manual_steps"]


def test_summarize_many_default_group_is_kind(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    r = dr.summarize_many([a])
    assert r["group_by"] == "kind" and r["by_kind"] == r["groups"] == {"docx": 1}


def test_summarize_many_reports_truncation(dr, tmp_path):
    paths = [make_docx(tmp_path / ("%d.docx" % i)) for i in range(4)]
    r = dr.summarize_many(paths, max_files=2)
    assert r["count"] == 2
    assert r["truncated"]["scanned"] == 2 and r["truncated"]["given"] == 4
    assert "truncated" not in dr.summarize_many(paths, max_files=10)


def test_summarize_many_rejects_unparseable_max_files(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    r = dr.summarize_many([a], max_files="多读点")
    assert r["ok"] is False and r["need"] == ["max_files"]


def test_summarize_many_accepts_single_string_path(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    r = dr.summarize_many(str(a))
    assert r["ok"] is True and r["count"] == 1


def test_summarize_many_empty_paths_is_a_friendly_error(dr):
    r = dr.summarize_many([])
    assert r["ok"] is False and r["need"] == ["paths"]
    assert any("doc_decode" in s for s in r["manual_steps"])


def test_compare_many_trims_dimensions(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    b = make_docx(tmp_path / "b.docx")
    r = dr.compare_many([a, b], dimensions=["篇幅"])
    assert r["dimensions_compared"] == ["chars"]
    row = r["rows"][0]
    assert row["chars"] > 0
    assert "numbers" not in row and "keywords" not in row
    assert "path" in row and "ok" in row, "path/ok 任何维度下都保留"
    assert "任何维度" in r["note"]


def test_compare_many_without_dimensions_keeps_all(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    b = make_docx(tmp_path / "b.docx")
    r = dr.compare_many([a, b])
    assert "dimensions_compared" not in r
    assert {"title", "chars", "numbers", "keywords"} <= set(r["rows"][0])


def test_compare_many_rejects_unknown_dimension(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    r = dr.compare_many([a], dimensions=["作者", "情感"])
    assert r["ok"] is False
    assert "作者" in r["reason"] and "情感" in r["reason"]
    assert r["valid_dimensions"] == ["chars", "keywords", "numbers", "title"]


def test_compare_many_accepts_single_string_path(dr, tmp_path):
    a = make_docx(tmp_path / "a.docx")
    r = dr.compare_many(str(a))
    assert r["ok"] is True and r["count"] == 1
