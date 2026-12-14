# -*- coding: utf-8 -*-
"""产物落盘守门：包目录里出现 zip/pptx/docx/pdf 就是二进制，平台上传直接判失败。

压测发现这类漏洞全是同一个形状——工具各自 mkdir 完再想起来校验，或者压根没校验
（invoice 的 build_package、mail 的 download_attachments 都漏过）。所以规则只写
在 config.writable_dir 一处，这里逐个入口验证"确实经过了那一处"。
"""
import json
import shutil

import pytest

from scripts import config
from scripts.document_composer import DocumentComposer
from scripts.finance_ledger import FinanceLedger
from scripts.invoice_collector import InvoiceCollector
from scripts.mail_bridge import MailBridge
from scripts.meeting_manager import MeetingManager

BLOCKED_WORDS = ("包目录", "不许写")


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    yield


def pkg_path(rel):
    """包目录下的产物路径；也用来拼包内子目录（老写法用字符串前缀判会漏）。"""
    return str(config.PKG_ROOT / rel)


def assert_blocked(r, param):
    assert r["ok"] is False, r
    assert any(w in r["reason"] for w in BLOCKED_WORDS), r["reason"]
    assert param in r["reason"], "报错要点名是哪个参数，不能让人猜"
    assert r.get("manual_steps"), "拒绝必须给出替代路径"
    json.dumps(r, ensure_ascii=False)


def _candidate():
    return [{"candidate_id": "cand-1", "uid": 1, "subject": "餐饮发票", "sender": "a@b.c",
             "date": "2026-01-05T10:00:00+08:00", "kind": "fapiao", "label_cn": "增值税发票",
             "files": [{"filename": "发票.pdf", "path_or_uid": "1", "bytes": 10}],
             "note": "邮件附件", "amount": 100.0, "fields": {}, "body_text": "x"}]


def _meeting_with_minutes():
    mm = MeetingManager()
    a = mm.plan_meeting(topic="外派协调会", start="2026-10-08 09:30",
                        attendees=["张三"], organizer="李四", confirm=True)
    mid = a["meeting"]["id"]
    mm.draft_minutes(meeting_id=mid, decisions=["同意"], save=True)
    return mid


# ---------------------------------------------------------------- 发票打包

def test_invoice_build_package_rejects_pkg_dir(tmp_path):
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=MailBridge())
    assert_blocked(ic.build_package(_candidate(), pkg_path("报销归档")), "output_dir")
    assert_blocked(ic.build_package(_candidate(), pkg_path("报销归档/2026-01")), "output_dir")
    assert not (config.PKG_ROOT / "报销归档").exists(), "拒绝之前就已经把目录建出来了"


def test_invoice_build_package_allows_user_dir(tmp_path):
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=MailBridge())
    r = ic.build_package(_candidate(), str(tmp_path / "归档"))
    assert not any(w in r.get("reason", "") for w in BLOCKED_WORDS), r
    assert (tmp_path / "归档").is_dir()


# ---------------------------------------------------------------- 邮件附件

def test_mail_download_rejects_pkg_dir():
    """附件是二进制，dest_dir 由调用方给，必须在连 IMAP 之前就挡住。"""
    mb = MailBridge()
    assert_blocked(mb.download_attachments("1", pkg_path("附件")), "dest_dir")
    assert_blocked(mb.download_attachments("1", pkg_path("附件/子目录")), "dest_dir")
    assert not (config.PKG_ROOT / "附件").exists()


def test_mail_download_rejects_empty_dest():
    r = MailBridge().download_attachments("1", "")
    assert r["ok"] is False and "dest_dir" in r["reason"]


# ---------------------------------------------------------------- 台账导出

def test_ledger_export_rejects_pkg_dir():
    ledger = FinanceLedger()
    ledger.auto_create = True
    ledger.record_entry("2026-01-05", "办公费", "100")
    assert_blocked(ledger.export_path(pkg_path("流水.csv")), "path")
    assert_blocked(ledger.export_path(pkg_path("导出/流水.csv")), "path")
    assert not (config.PKG_ROOT / "导出").exists()


# ---------------------------------------------------------------- 文档产物

def test_composer_docx_rejects_pkg_dir():
    dc = DocumentComposer()
    assert_blocked(dc.docx_from_markdown("# 通知\n\n正文。", pkg_path("通知.docx")), "output_path")
    assert_blocked(dc.docx_from_markdown("# 通知", pkg_path("文稿/通知.docx")), "output_path")
    assert not (config.PKG_ROOT / "文稿").exists()


def test_composer_pptx_rejects_pkg_dir():
    dc = DocumentComposer()
    outline = dc.build_outline("三季度经营分析", pages=4)
    assert_blocked(dc.render_pptx(outline, pkg_path("汇报.pptx")), "output_path")
    assert_blocked(dc.render_pptx(outline, pkg_path("演示/汇报.pptx")), "output_path")
    assert not (config.PKG_ROOT / "演示").exists()


def test_composer_chart_rejects_pkg_dir():
    dc = DocumentComposer()
    spec = {"type": "bar", "labels": ["一季度", "二季度"], "values": [50, 100]}
    assert_blocked(dc.render_chart(spec, pkg_path("趋势.svg")), "output_path")
    assert_blocked(dc.render_chart(spec, pkg_path("图表/趋势.svg")), "output_path")
    assert not (config.PKG_ROOT / "图表").exists()
    # 守门不能把正常出口一起堵死：不传路径照样拿得到 SVG 文本
    assert dc.render_chart(spec)["ok"] is True


# ---------------------------------------------------------------- 纪要导出

def test_meeting_export_rejects_pkg_dir():
    mid = _meeting_with_minutes()
    mm = MeetingManager()
    assert_blocked(mm.export_minutes(mid, pkg_path("纪要")), "output_dir")
    assert_blocked(mm.export_minutes(mid, pkg_path("纪要/2026-10")), "output_dir")
    assert not (config.PKG_ROOT / "纪要").exists()


# ---------------------------------------------------------------- 边界

def test_backup_sibling_dir_is_not_pkg_dir(tmp_path):
    """`专家包名-备份` 不是包目录的子路径，用字符串 startswith 判会误杀。"""
    near = str(config.GUARD_ROOT) + "-备份"
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=MailBridge())
    try:
        r = ic.build_package(_candidate(), near)
        assert not any(w in r.get("reason", "") for w in BLOCKED_WORDS), r
    finally:
        shutil.rmtree(near, ignore_errors=True)


# ---------------------------------------------------------------- 打包前清源

def test_clean_source_reports_files_it_could_not_remove(tmp_path, monkeypatch):
    """清不掉的运行期文件必须报出来，不能算进"已清理"。

    实测踩到的形状：还开着的 mcp_server 子进程握着 data/logs/mcp.log，
    rmtree(ignore_errors=True) 静默跳过它，打包脚本照样报 80 项自检全过，
    源目录却留着残留，clean.py --check 当场打脸。
    """
    import os as _os

    build = pytest.importorskip(
        "build_expert_package",
        reason="打包脚本是构建期文件、不入包；这两条守门只在源目录里跑")

    (tmp_path / "data" / "logs").mkdir(parents=True)
    locked = tmp_path / "data" / "logs" / "mcp.log"
    locked.write_text("运行中", encoding="utf-8")
    (tmp_path / "data" / "cache.json").write_text("{}", encoding="utf-8")
    (tmp_path / "scripts" / "__pycache__").mkdir(parents=True)
    (tmp_path / "scripts" / "__pycache__" / "m.pyc").write_text("x", encoding="utf-8")
    (tmp_path / "stray.log").write_text("y", encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("# 入口", encoding="utf-8")
    monkeypatch.setattr(build, "ROOT", str(tmp_path))

    real_rmtree = shutil.rmtree

    def windows_like_rmtree(path, *a, **kw):
        """模拟 Windows：目录里被占用的文件删不掉，其余照删，且不抛异常。"""
        if _os.path.basename(str(path)) == "data":
            for sub, _dirs, files in _os.walk(str(path), topdown=False):
                for fn in files:
                    if fn != "mcp.log":
                        _os.remove(_os.path.join(sub, fn))
            return
        real_rmtree(path, *a, **kw)

    monkeypatch.setattr(build.shutil, "rmtree", windows_like_rmtree)

    real_remove = _os.remove

    def remove_that_fails_on_stray(path, *a, **kw):
        if str(path).endswith("stray.log"):
            raise PermissionError(13, "另一个程序正在使用此文件")
        return real_remove(path, *a, **kw)

    monkeypatch.setattr(build.os, "remove", remove_that_fails_on_stray)

    removed, stuck = build.clean_source()

    joined = "|".join(removed)
    assert "__pycache__" in joined, removed
    assert any("mcp.log" in s for s in stuck), stuck
    assert any("stray.log" in s for s in stuck), stuck
    assert not any("mcp.log" in r for r in removed), removed
    assert not any("stray.log" in r for r in removed), removed
    assert locked.exists(), "占用中的文件不该被硬删"
    assert (tmp_path / "SKILL.md").exists(), "正常源文件不能被清源波及"
    assert not (tmp_path / "scripts" / "__pycache__").exists()


def test_clean_source_returns_empty_stuck_on_a_clean_tree(tmp_path, monkeypatch):
    """没残留时不该误报，否则每次打包都喊狼来了。"""
    build = pytest.importorskip(
        "build_expert_package",
        reason="打包脚本是构建期文件、不入包；这两条守门只在源目录里跑")

    (tmp_path / "SKILL.md").write_text("# 入口", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "store.py").write_text("# -*- coding: utf-8 -*-\n", encoding="utf-8")
    monkeypatch.setattr(build, "ROOT", str(tmp_path))

    removed, stuck = build.clean_source()
    assert removed == [] and stuck == []

