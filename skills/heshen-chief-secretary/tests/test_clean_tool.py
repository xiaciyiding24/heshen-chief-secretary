# -*- coding: utf-8 -*-
"""clean.py 的残留识别：--check 说"干净"就不能让 zip/pdf 混过去。

clean.py 是专家包根的上传前清理工具，不入包；解压副本里按理由跳过。
"""
import pytest

clean = pytest.importorskip("clean", reason="clean.py 是开发期工具，仅存在于专家包根")


def test_check_flags_binaries_that_build_would_reject(tmp_path, monkeypatch):
    monkeypatch.setattr(clean, "ROOT", tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "报销材料.zip").write_bytes(b"PK\x03\x04")
    (tmp_path / "x.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "稿.docx").write_bytes(b"PK\x03\x04")
    (tmp_path / "ok.py").write_text("print(1)", encoding="utf-8")

    _, files = clean.collect()
    names = {p.name for p in files}
    assert "报销材料.zip" in names, "包内 zip 会被 clean --check 判成干净"
    assert "x.pdf" in names and "稿.docx" in names
    assert "ok.py" not in names


def test_avatar_png_is_flagged_like_any_other_binary(tmp_path, monkeypatch):
    """上传入口实测连 expert.png 都按二进制拒收，avatars/ 不再有豁免。"""
    monkeypatch.setattr(clean, "ROOT", tmp_path)
    (tmp_path / "avatars").mkdir()
    (tmp_path / "avatars" / "expert.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "refs").mkdir()
    (tmp_path / "refs" / "截图.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    dirs, files = clean.collect()
    names = {p.name for p in files}
    assert "expert.png" in names, "头像 PNG 会被上传入口拒收，必须清掉"
    assert "截图.png" in names
    assert any(d.name == "avatars" for d in dirs), "头像目录整体应清理"


def test_runtime_data_dir_is_flagged(tmp_path, monkeypatch):
    monkeypatch.setattr(clean, "ROOT", tmp_path)
    (tmp_path / "data" / "logs").mkdir(parents=True)
    (tmp_path / "data" / "logs" / "mcp.log").write_text("x", encoding="utf-8")

    dirs, _ = clean.collect()
    assert any(d.name == "data" for d in dirs)
