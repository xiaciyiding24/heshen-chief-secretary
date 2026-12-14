# -*- coding: utf-8 -*-
"""InvoiceCollector 测试：不联网，邮件侧用注入的假 MailBridge。"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import os
import zipfile
from pathlib import Path

import pytest

from scripts.invoice_collector import DOC_KINDS, InvoiceCollector


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    for k in list(os.environ):
        if k.upper().startswith("HESHEN_") and k.upper() != "HESHEN_DATA_DIR":
            monkeypatch.delenv(k, raising=False)
    return tmp_path


FAKE_INVOICE_BODY = (
    "增值税电子普通发票\n"
    "发票代码：011001900111 发票号码：12345678\n"
    "开票日期：2026年1月5日\n"
    "购买方名称：北京某某科技有限公司\n"
    "销售方名称：某某餐饮有限公司\n"
    "合计金额：￥1,165.92 税额：￥68.64\n"
    "价税合计：￥1,234.56\n"
    "校验码：12345678901234567890\n"
)


class FakeMail(object):
    """按 fetch_messages / download_attachments 契约提供假数据。"""

    def __init__(self, by_folder=None, download_ok=True):
        self.by_folder = by_folder or {}
        self.download_ok = download_ok
        self.download_calls = []

    def fetch_messages(self, mailbox="INBOX", **kw):
        if mailbox not in self.by_folder:
            return {"ok": False, "reason": "邮箱未配置（HESHEN_IMAP_HOST/HESHEN_SMTP_HOST）",
                    "manual_steps": ["配置后重试"]}
        msgs = self.by_folder[mailbox]
        return {"ok": True, "count": len(msgs), "messages": msgs}

    def download_attachments(self, uid, dest_dir, only=None, **kw):
        self.download_calls.append((uid, dest_dir, tuple(only or ())))
        if not self.download_ok:
            return {"ok": False, "reason": "邮箱未配置（HESHEN_IMAP_HOST/HESHEN_SMTP_HOST）",
                    "manual_steps": ["手动导出"]}
        name = (only or ["附件_%s.pdf" % uid])[0]
        p = Path(dest_dir) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%PDF-1.4 stub")
        return {"ok": True, "dest": dest_dir, "skipped": [],
                "saved": [{"filename": name, "path": str(p), "bytes": 15}]}


def msg(uid=1, subject="电子发票已开具", sender="fp@example.com", date="2026-01-05T10:00:00+08:00",
        body=None, attachments=None):
    return {"uid": uid, "message_id": "m%d" % uid, "subject": subject, "sender": sender,
            "sender_name": "开票平台", "date": date, "unread": False, "size_bytes": 1000,
            "body_text": body or FAKE_INVOICE_BODY, "body_truncated": False,
            "attachments": attachments if attachments is not None
            else [{"filename": "餐饮发票.pdf", "content_type": "application/pdf", "bytes": 2333}],
            "folder": "INBOX"}


# ---------- classify ----------

@pytest.mark.parametrize("fname,expect", [
    ("电子发票_202601.pdf", "fapiao"),
    ("住宿发票.pdf", "fapiao"),
    ("机票行程单.pdf", "itinerary"),
    ("航空客票行程单.pdf", "itinerary"),
    ("酒店住宿水单.docx", "hotel"),
    ("餐费明细.pdf", "meal"),
    ("高速通行费票据.jpg", "transport"),
    ("滴滴出行行程单.pdf", "itinerary"),
    ("招商银行交易流水.pdf", "flow"),
    ("三月份对账单.pdf", "flow"),
    ("会议纪要.docx", "other"),
])
def test_classify_kinds(fname, expect):
    r = InvoiceCollector.classify(fname)
    assert r["kind"] == expect
    assert r["label_cn"] == DOC_KINDS[expect]["label_cn"]
    assert 0 < r["confidence"] <= 1.0
    json.dumps(r, ensure_ascii=False)


def test_classify_body_evidence():
    r = InvoiceCollector.classify("扫描件001.pdf", body_text="本单为增值税专用发票，价税合计…")
    assert r["kind"] == "fapiao"
    assert "发票" in r["matched"]


# ---------- extract_invoice_fields ----------

def test_extract_cn_date_and_thousand_sep():
    r = InvoiceCollector.extract_invoice_fields(FAKE_INVOICE_BODY)
    f = r["fields"]
    assert f["invoice_code"] == "011001900111"
    assert f["invoice_number"] == "12345678"
    assert f["issue_date"] == "2026-01-05"
    assert f["amount_total"] == 1234.56
    assert f["tax_amount"] == 68.64
    assert f["buyer_name"] == "北京某某科技有限公司"
    assert f["check_code"] == "567890"
    assert f["invoice_type"] == "增值税电子普通发票"
    assert r["missing"] == []
    assert "价税合计" in r["raw_hits"]["amount_total"]
    json.dumps(r, ensure_ascii=False)


def test_extract_iso_date_and_20_digit_number():
    text = "开票日期 2026/03/18\n发票号码 24412000000012345678\n价税合计 ¥980.00"
    f = InvoiceCollector.extract_invoice_fields(text)["fields"]
    assert f["issue_date"] == "2026-03-18"
    assert f["invoice_number"] == "24412000000012345678"
    assert f["amount_total"] == 980.0
    assert "发票代码" not in str(InvoiceCollector.extract_invoice_fields(text)["missing"])


def test_extract_missing_fields_listed():
    r = InvoiceCollector.extract_invoice_fields("这是一封普通邮件，没有票据信息")
    assert r["fields"] == {}
    assert set(r["missing"]) >= {"发票号码", "开票日期", "价税合计"}


# ---------- verify ----------

def good_invoice():
    return {"invoice_code": "011001900111", "invoice_number": "12345678",
            "issue_date": "2026-01-05", "amount_total": 1234.56, "tax_amount": 68.64,
            "check_code": "567890"}


def test_verify_structural_only_offline(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w")
    r = ic.verify(good_invoice())
    assert r["ok"] is True
    assert r["status"] == "structural_only"
    assert r["verify_channel"] == "offline"
    assert all(c["passed"] for c in r["checks"] if c["name"] in ("发票号码位数", "开票日期非未来", "金额为正", "价税勾稽"))
    assert r["manual_steps"]
    json.dumps(r, ensure_ascii=False)


def test_verify_future_date_fails(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w")
    inv = good_invoice()
    inv["issue_date"] = "2099-12-31"
    r = ic.verify(inv)
    assert r["status"] == "failed" and r["ok"] is False


def test_verify_tax_reconciliation_fails(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w")
    inv = good_invoice()
    inv["tax_amount"] = 5000.0
    r = ic.verify(inv)
    assert r["status"] == "failed"
    assert any(c["name"] == "价税勾稽" and not c["passed"] for c in r["checks"])


def test_verify_missing_fields_needs_manual(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w")
    r = ic.verify(invoice_number="12345678", invoice_code="011001900111")
    assert r["status"] == "needs_manual"
    assert "开票日期" in r["missing_required"]
    assert any("查验平台" in s for s in r["manual_steps"])
    json.dumps(r, ensure_ascii=False)


def test_verify_accepts_explicit_kwargs(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w")
    r = ic.verify(invoice=good_invoice(), amount=9999.00)
    assert any(c["name"] == "金额为正" and "9999" in c["detail"] for c in r["checks"])


# ---------- detect_sequential ----------

def test_detect_sequential_groups(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w")
    invoices = [
        {"invoice_code": "011001900111", "invoice_number": "12345678"},
        {"invoice_code": "011001900111", "invoice_number": "12345679"},
        {"invoice_code": "011001900111", "invoice_number": "00000001"},
        {"invoice_code": "031002000411", "invoice_number": "55555555"},
    ]
    groups = ic.detect_sequential(invoices)
    assert len(groups) == 1
    g = groups[0]
    assert g["numbers"] == ["12345678", "12345679"]
    assert g["count"] == 2 and g["invoice_code"] == "011001900111"
    assert ic.detect_sequential([]) == []
    json.dumps(groups, ensure_ascii=False)


# ---------- scan ----------

def test_scan_collects_candidates(clean_env):
    mail = FakeMail(by_folder={"INBOX": [
        msg(1),
        msg(2, subject="高铁行程单",
            attachments=[{"filename": "机票行程单.pdf", "content_type": "application/pdf", "bytes": 500}],
            body="行程单"),
        msg(3, subject="会议纪要", attachments=[], body="讨论了下季度安排"),
    ]})
    ic = InvoiceCollector(work_dir=clean_env / "w", mail=mail)
    r = ic.scan()
    assert r["ok"] is True
    assert r["summary"]["count"] == 2
    assert r["summary"]["by_kind"]["fapiao"] == 1
    assert r["summary"]["by_kind"]["itinerary"] == 1
    c0 = r["candidates"][0]
    assert c0["candidate_id"].startswith("cand-")
    assert c0["files"][0]["path_or_uid"] == 1
    assert c0["amount"] == 1234.56
    assert c0["fields"]["invoice_number"] == "12345678"
    json.dumps(r, ensure_ascii=False)


def test_scan_mail_unconfigured_returns_manual_steps(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w", mail=FakeMail())
    r = ic.scan()
    assert r["ok"] is False
    assert "未配置" in r["reason"]
    assert r["manual_steps"]


def test_scan_kinds_and_min_confidence_filters(clean_env):
    mail = FakeMail(by_folder={"INBOX": [msg(1), msg(2, subject="行程单", body="航空行程单") ]})
    ic = InvoiceCollector(work_dir=clean_env / "w", mail=mail)
    r = ic.scan(kinds=["fapiao"], min_confidence=0.5)
    assert all(c["kind"] == "fapiao" for c in r["candidates"])


# ---------- build_package ----------

def make_candidates(local_file):
    return [
        {"candidate_id": "cand-1", "uid": 1, "subject": "餐饮发票", "sender": "fp@e.com",
         "date": "2026-01-05T10:00:00+08:00", "kind": "fapiao", "label_cn": "增值税发票",
         "files": [{"filename": "餐饮发票.pdf", "path_or_uid": str(local_file), "bytes": 15}],
         "note": "邮件附件", "amount": 1234.56, "fields": good_invoice(), "body_text": "x"},
        {"candidate_id": "cand-2", "uid": 2, "subject": "住宿水单", "sender": "h@e.com",
         "date": "2026-01-20T10:00:00+08:00", "kind": "hotel", "label_cn": "住宿",
         "files": [{"filename": "酒店水单.pdf", "path_or_uid": 2, "bytes": None}],
         "note": "邮件附件", "amount": None, "fields": {}, "body_text": "住宿 房费"},
    ]


def test_build_package_zip_contents_and_no_overwrite(clean_env, tmp_path):
    src = tmp_path / "餐饮发票.pdf"
    src.write_bytes(b"%PDF-1.4 local")
    mail = FakeMail()
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=mail)
    out = tmp_path / "归档"
    r = ic.build_package(make_candidates(src), str(out))
    assert r["ok"] is True
    zip_path = Path(r["zip_path"])
    assert zip_path.parent == out and zip_path.name == "报销材料_20260105_20260120_1.zip"
    assert Path(r["folder_path"]).is_dir()
    assert r["count_by_kind"] == {"fapiao": 1, "hotel": 1}
    assert r["total_amount"] == 1234.56
    assert len(r["manifest_rows"]) == 2
    with zipfile.ZipFile(str(zip_path)) as zf:
        names = zf.namelist()
        assert any(n.endswith("报销清单.csv") for n in names)
        assert any(n.endswith("呈报说明.md") for n in names)
        assert any("住宿" in n for n in names)  # 按 kind 分子目录
        csv_text = zf.read([n for n in names if n.endswith(".csv")][0]).decode("utf-8-sig")
        assert "餐饮发票.pdf" in csv_text
    # 重名不覆盖：再打一次包序号+1
    r2 = ic.build_package(make_candidates(src), str(out))
    assert Path(r2["zip_path"]).name == "报销材料_20260105_20260120_2.zip"
    assert mail.download_calls  # uid 型文件走了 download_attachments
    json.dumps(r, ensure_ascii=False)


def test_build_package_missing_output_dir_and_empty(clean_env, tmp_path):
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=FakeMail())
    assert ic.build_package([], str(tmp_path / "o"))["ok"] is False
    r = ic.build_package(make_candidates(tmp_path / "nofile.pdf"), None)
    assert r["ok"] is False and "output_dir" in r["reason"]


def test_build_package_download_failure_records_missing(clean_env, tmp_path):
    src = tmp_path / "餐饮发票.pdf"
    src.write_bytes(b"%PDF")
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=FakeMail(download_ok=False))
    r = ic.build_package(make_candidates(src), str(tmp_path / "out"))
    assert r["ok"] is True
    assert any("住宿" in m or "uid=2" in m for m in r["missing_required"])


# ---------- reimbursable_check ----------

def test_reimbursable_check_rules(clean_env, monkeypatch):
    monkeypatch.setenv("HESHEN_EXPENSE_LIMIT_MEAL", "200")
    monkeypatch.setenv("HESHEN_COMPANY_NAME", "北京某某科技有限公司")
    ic = InvoiceCollector(work_dir=clean_env / "w", mail=FakeMail())
    cands = [
        dict(candidate_id="c1", kind="meal", label_cn="餐饮", date="2026-01-05T00:00:00+08:00",
             amount=500.0, fields={"invoice_number": "12345678", "buyer_name": "北京某某科技有限公司"}),
        dict(candidate_id="c2", kind="meal", label_cn="餐饮", date="2026-01-06T00:00:00+08:00",
             amount=None, fields={}),
        dict(candidate_id="c3", kind="transport", label_cn="交通", date="2026-01-07T00:00:00+08:00",
             amount=80.0, fields={}),
        dict(candidate_id="c4", kind="fapiao", label_cn="增值税发票", date="2025-12-01T00:00:00+08:00",
             amount=100.0, fields={"invoice_number": "123456", "buyer_name": "别的公司"}),
        dict(candidate_id="c5", kind="itinerary", label_cn="行程单", date="2026-01-08T00:00:00+08:00",
             amount=None, fields={}),
    ]
    r = ic.reimbursable_check(cands)
    assert r["ok"] is True
    by_id = {}
    for bucket, rows in (("reimbursable", r["reimbursable"]), ("doubtful", r["doubtful"]), ("rejected", r["rejected"])):
        for row in rows:
            by_id[row["candidate_id"]] = (bucket, row["reasons"])
    assert by_id["c1"][0] == "doubtful" and any("超过" in x for x in by_id["c1"][1])
    assert by_id["c2"][0] == "doubtful" and any("缺发票" in x for x in by_id["c2"][1])
    assert by_id["c3"][0] == "reimbursable"  # 有行程单佐证
    assert by_id["c4"][0] == "rejected" and any("位数异常" in x for x in by_id["c4"][1])
    json.dumps(r, ensure_ascii=False)


def test_reimbursable_check_no_itinerary_and_head_mismatch(clean_env, monkeypatch):
    monkeypatch.setenv("HESHEN_COMPANY_NAME", "北京甲甲有限公司")
    ic = InvoiceCollector(work_dir=clean_env / "w", mail=FakeMail())
    cands = [
        dict(candidate_id="t1", kind="transport", label_cn="交通", date="2026-01-07T00:00:00+08:00",
             amount=80.0, fields={}),
        dict(candidate_id="f1", kind="fapiao", label_cn="增值税发票", date="2026-01-07T00:00:00+08:00",
             amount=80.0, fields={"invoice_number": "12345678", "buyer_name": "北京乙乙有限公司"}),
    ]
    r = ic.reimbursable_check(cands)
    rows = {x["candidate_id"]: x for x in r["doubtful"] + r["reimbursable"] + r["rejected"]}
    assert any("行程单" in x for x in rows["t1"]["reasons"])
    assert any("抬头" in x for x in rows["f1"]["reasons"])


def test_reimbursable_sequential_flagged(clean_env):
    ic = InvoiceCollector(work_dir=clean_env / "w", mail=FakeMail())
    cands = [
        dict(candidate_id="s1", kind="fapiao", label_cn="增值税发票", date="2026-01-05T00:00:00+08:00",
             amount=100.0, fields={"invoice_code": "011001900111", "invoice_number": "00000007"}),
        dict(candidate_id="s2", kind="fapiao", label_cn="增值税发票", date="2026-01-05T00:00:00+08:00",
             amount=100.0, fields={"invoice_code": "011001900111", "invoice_number": "00000008"}),
    ]
    r = ic.reimbursable_check(cands)
    assert len(r["doubtful"]) == 2
    assert all(any("连号" in x for x in row["reasons"]) for row in r["doubtful"])


def test_build_package_groups_by_date_by_default(clean_env, tmp_path):
    """用户要的是"按日期把材料压缩成 zip"：默认必须真的按日期分目录。"""
    src = tmp_path / "餐饮发票.pdf"
    src.write_bytes(b"%PDF-1.4 local")
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=FakeMail())
    folder = Path(ic.build_package(make_candidates(src), str(tmp_path / "out"))["folder_path"])
    assert (folder / "20260105" / "增值税发票" / "餐饮发票.pdf").exists()
    assert (folder / "20260120" / "住宿").is_dir()
    assert not (folder / "增值税发票").exists(), "默认是日期分层，不该再平铺类别"


def test_build_package_group_by_kind(clean_env, tmp_path):
    src = tmp_path / "餐饮发票.pdf"
    src.write_bytes(b"%PDF-1.4 local")
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=FakeMail())
    r = ic.build_package(make_candidates(src), str(tmp_path / "out2"), group_by="kind")
    assert r["ok"] is True and r["group_by"] == "kind"
    folder = Path(r["folder_path"])
    assert (folder / "增值税发票" / "餐饮发票.pdf").exists()


def test_build_package_undated_material_isolated(clean_env, tmp_path):
    """没有日期的材料不能混进任何一天：单放"未标注日期"，并在返回值里点出来。"""
    src = tmp_path / "无期.pdf"
    src.write_bytes(b"%PDF")
    cands = make_candidates(src)
    cands[0]["date"] = ""
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=FakeMail())
    r = ic.build_package(cands, str(tmp_path / "out3"))
    assert r["ok"] is True
    assert r["undated_count"] == 1
    assert any("未标注日期" in m for m in r["missing_required"])
    assert (Path(r["folder_path"]) / "未标注日期" / "增值税发票").is_dir()


def test_build_package_rejects_unknown_group_by(clean_env, tmp_path):
    src = tmp_path / "餐饮发票.pdf"
    src.write_bytes(b"%PDF")
    ic = InvoiceCollector(work_dir=tmp_path / "w", mail=FakeMail())
    r = ic.build_package(make_candidates(src), str(tmp_path / "out4"), group_by="月份")
    assert r["ok"] is False
    assert "group_by" in r["reason"]
    assert r["manual_steps"]
