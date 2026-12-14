# -*- coding: utf-8 -*-
"""MailBridge 测试：不联网，IMAP/SMTP 全部用假连接或 dry-run 替身。"""
import sys as _sys

_sys.dont_write_bytecode = True

import base64
import email
import json
import os
from email.message import EmailMessage
from email.policy import default as default_policy
from email.utils import formataddr

import imaplib
import pytest

from scripts import mail_bridge
from scripts.mail_bridge import MailBridge


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    for k in list(os.environ):
        if k.upper().startswith("HESHEN_") and k.upper() != "HESHEN_DATA_DIR":
            monkeypatch.delenv(k, raising=False)
    return tmp_path


def make_raw(subject="月度费用报告", sender_name="张三", sender_addr="zhang@example.com",
             body="请查收本月发票与明细。", date="Mon, 05 Jan 2026 10:00:00 +0800",
             attachments=(), mid="<m1@example.com>", refs=None):
    m = EmailMessage()
    m["From"] = formataddr((sender_name, sender_addr))
    m["To"] = "boss@example.com"
    if mid:
        m["Message-ID"] = mid
    if refs:
        m["References"] = refs
    if date:
        m["Date"] = date
    m["Subject"] = subject
    m.set_content(body)
    for name, payload in attachments:
        m.add_attachment(payload, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes(policy=default_policy)


class FakeIMAP(object):
    def __init__(self, messages):
        # messages: {uid: (raw_bytes, flags_str)}
        self.messages = dict(messages)
        self.selected = None
        self.stored = []
        self.moved = []
        self.appended = []
        self.logged_out = False

    def select(self, mailbox):
        self.selected = mailbox
        return ("OK", [b"1"])

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return ("OK", [b" ".join(str(u).encode() for u in sorted(self.messages))])
        if cmd == "FETCH":
            uid = int(args[0])
            raw, flags = self.messages[uid]
            meta = ("%d (FLAGS (%s) RFC822 {%d}" % (uid, flags, len(raw))).encode()
            return ("OK", [(meta, raw)])
        if cmd == "STORE":
            self.stored.append(args)
            return ("OK", [(b"1 (FLAGS (\\Seen))")])
        if cmd in ("MOVE", "COPY"):
            self.moved.append(args)
            return ("OK", [b""])
        raise AssertionError("unexpected uid cmd %s" % cmd)

    def expunge(self):
        return ("OK", [b""])

    def list(self):
        return ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren) "/" "SENT"'])

    def append(self, mailbox, flags, date_str, message):
        self.appended.append(mailbox)
        return ("OK", b"APPEND completed")

    def close(self):
        return ("OK", b"")

    def logout(self):
        self.logged_out = True
        return ("BYE", b"")


def use_fake(bridge, monkeypatch, fake):
    monkeypatch.setattr(bridge, "_imap_connect", lambda acct: fake)


# ---------- 未配置降级 ----------

def test_unconfigured_all_methods_ok_false(clean_env):
    bridge = MailBridge()
    results = [
        bridge.fetch_messages(),
        bridge.search("发票"),
        bridge.get_thread(1),
        bridge.download_attachments(1, str(clean_env / "x")),
        bridge.list_folders(),
        bridge.mark_seen(1),
        bridge.move_message(1, "SENT"),
        bridge.unread_summary(),
    ]
    for r in results:
        assert isinstance(r, dict)
        assert r["ok"] is False
        assert r["reason"]
        assert r.get("manual_steps")
        json.dumps(r, ensure_ascii=False)


def test_unconfigured_send_is_dry_run(clean_env):
    bridge = MailBridge()
    r = bridge.send_email("a@b.com", "主题", "正文")
    assert r["ok"] is True and r["dry_run"] is True
    assert r["rendered"]["body"] == "正文"
    assert r["smtp_host_used"] is None
    json.dumps(r, ensure_ascii=False)


def test_list_accounts_no_password(clean_env, monkeypatch):
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "s3cr3t-pass")
    monkeypatch.setenv("HESHEN_FINANCE_IMAP_HOST", "imap.fin.com")
    r = MailBridge().list_accounts()
    assert r["ok"] is True
    names = [a["name"] for a in r["accounts"]]
    assert "default" in names and "finance" in names
    blob = json.dumps(r, ensure_ascii=False)
    assert "s3cr3t-pass" not in blob
    assert all("password" not in a for a in r["accounts"])


# ---------- MIME 解码 ----------

def test_parse_message_utf8_headers_and_attachment():
    raw = make_raw(subject="三月费用审批", sender_name="李四",
                   attachments=[("费用明细.pdf", b"%PDF-1.4 xx")])
    m = MailBridge._parse_message(raw, 7, "INBOX", "\\Seen")
    assert m["subject"] == "三月费用审批"
    assert m["sender_name"] == "李四"
    assert m["sender"] == "zhang@example.com"
    assert m["uid"] == 7 and m["unread"] is False
    assert m["attachments"][0]["filename"] == "费用明细.pdf"
    assert m["attachments"][0]["bytes"] == len(b"%PDF-1.4 xx")
    assert m["date"].startswith("2026-01-05")
    json.dumps(m, ensure_ascii=False)


def test_parse_message_gbk_encoded_headers():
    subj = base64.b64encode("费用审批".encode("gbk")).decode()
    name = base64.b64encode("王五".encode("gbk")).decode()
    raw = ("Subject: =?GBK?B?%s?=\r\n"
           "From: =?GBK?B?%s?= <wang@example.com>\r\n"
           "Date: Mon, 05 Jan 2026 09:00:00 +0800\r\n"
           "Message-ID: <gbk-1@example.com>\r\n"
           "Content-Type: text/plain; charset=gbk\r\n\r\n"
           "正文内容" % (subj, name)).encode()
    raw = raw.replace("正文内容".encode("utf-8"), "正文内容".encode("gbk"))
    m = MailBridge._parse_message(raw, 3, "INBOX", "")
    assert m["subject"] == "费用审批"
    assert m["sender_name"] == "王五"
    assert m["body_text"].startswith("正文内容")
    assert m["unread"] is True


def test_body_truncated_and_html_fallback():
    raw = ("From: a@example.com\r\n"
           "Subject: html only\r\n"
           "Date: Mon, 05 Jan 2026 10:00:00 +0800\r\n"
           "Content-Type: text/html; charset=\"utf-8\"\r\n"
           "Content-Transfer-Encoding: 8bit\r\n\r\n"
           "<h1>标题</h1><p>" + "报销" * 3000 + "</p>").encode("utf-8")
    parsed = MailBridge._parse_message(raw, 1, "INBOX", "\\Seen")
    assert parsed["body_truncated"] is True
    assert len(parsed["body_text"]) <= 4000
    assert "<h1>" not in parsed["body_text"]
    assert "标题" in parsed["body_text"]


# ---------- fetch_messages（假连接） ----------

def test_fetch_messages_filters_keyword_and_dates(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "pw")
    monkeypatch.setenv("HESHEN_USERNAME", "me@example.com")
    fake = FakeIMAP({
        1: (make_raw(subject="发票报销", body="明细见附件", mid="<a@x>"), "\\Seen"),
        2: (make_raw(subject="会议通知", body="周五开会", mid="<b@x>"), ""),
        3: (make_raw(subject="差旅发票", body="高铁票", date="Mon, 02 Feb 2026 10:00:00 +0800",
                     attachments=[("发票.pdf", b"xx")], mid="<c@x>"), ""),
    })
    use_fake(bridge, monkeypatch, fake)
    r = bridge.fetch_messages()
    assert r["ok"] is True and r["count"] == 3
    k = bridge.fetch_messages(keyword="发票")
    assert k["count"] == 2 and {m["uid"] for m in k["messages"]} == {1, 3}
    dr = bridge.fetch_messages(since="2026-01-01", until="2026-01-31")
    assert dr["count"] == 2
    un = bridge.fetch_messages(unread_only=True)
    assert {m["uid"] for m in un["messages"]} == {1, 2, 3}  # UNSEEN 走服务器条件，假连接返回全部后本地按 flags 标注
    assert [m["unread"] for m in sorted(un["messages"], key=lambda x: x["uid"])] == [False, True, True]
    json.dumps(r, ensure_ascii=False)


def test_fetch_imap_error_redacts_secret(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "topsecret")

    def boom(acct):
        raise imaplib.IMAP4.error("LOGIN failed password=topsecret")
    monkeypatch.setattr(bridge, "_imap_connect", boom)
    r = bridge.fetch_messages()
    assert r["ok"] is False
    assert "topsecret" not in r["reason"]
    assert r["manual_steps"]


# ---------- search / get_thread ----------

def test_search_merges_folders(clean_env, monkeypatch):
    bridge = MailBridge()

    def fake_fetch(mailbox="INBOX", **kw):
        if mailbox == "INBOX":
            return {"ok": True, "count": 2, "messages": [{"uid": 1, "date": "2026-01-05T10:00:00+08:00", "subject": "发票"},
                                                        {"uid": 2, "date": "2026-01-06T10:00:00+08:00", "subject": "发票2"}]}
        if mailbox == "ARCHIVE":
            return {"ok": True, "count": 1, "messages": [{"uid": 3, "date": "2026-01-01T10:00:00+08:00", "subject": "发票3"}]}
        return {"ok": False, "reason": "不存在", "manual_steps": []}
    monkeypatch.setattr(bridge, "fetch_messages", fake_fetch)
    r = bridge.search("发票", folders=("INBOX", "ARCHIVE", "NOPE"))
    assert r["ok"] is True and r["total"] == 3
    assert r["by_folder"] == {"INBOX": 2, "ARCHIVE": 1}
    assert r["messages"][0]["uid"] == 2  # 按日期倒序
    assert "NOPE" in (r["errors"] or [""])[0]
    json.dumps(r, ensure_ascii=False)


def test_get_thread_by_subject_and_references(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "pw")
    fake = FakeIMAP({
        1: (make_raw(subject="预算审批", mid="<a@x>"), "\\Seen"),
        2: (make_raw(subject="回复：预算审批", mid="<b@x>", refs="<a@x>"), "\\Seen"),
        3: (make_raw(subject="Re: 预算审批", mid="<c@x>", refs="<b@x>"), "\\Seen"),
        4: (make_raw(subject="无关主题", mid="<d@x>"), "\\Seen"),
    })
    use_fake(bridge, monkeypatch, fake)
    r = bridge.get_thread(3)
    assert r["ok"] is True
    uids = {m["uid"] for m in r["messages"]}
    assert uids == {1, 2, 3}
    assert r["subject"] == "Re: 预算审批"
    miss = bridge.get_thread(999)
    assert miss["ok"] is False


# ---------- download_attachments ----------

def test_download_attachments_sanitizes_and_no_overwrite(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "pw")
    fake = FakeIMAP({1: (make_raw(attachments=[("费用/明细:报告.pdf", b"PDFDATA")]), "\\Seen")})
    use_fake(bridge, monkeypatch, fake)
    dest = clean_env / "att"
    r = bridge.download_attachments(1, str(dest))
    assert r["ok"] is True and len(r["saved"]) == 1
    saved = r["saved"][0]
    assert "/" not in saved["filename"] and ":" not in saved["filename"]
    assert saved["bytes"] == len(b"PDFDATA")
    assert "PDFDATA" not in json.dumps(r, ensure_ascii=False)
    r2 = bridge.download_attachments(1, str(dest))
    assert r2["saved"][0]["path"] != saved["path"]  # 冲突加序号不覆盖
    assert r2["saved"][0]["filename"].endswith("_1.pdf")
    skip = bridge.download_attachments(1, str(dest), skip=["费用_明细_报告.pdf"])
    assert skip["ok"] is True and skip["saved"] == []
    json.dumps(r, ensure_ascii=False)


# ---------- send_email ----------

def test_send_dry_run_flag_never_connects(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "pw")
    monkeypatch.setenv("HESHEN_MAIL_DRY_RUN", "true")

    def boom(*a, **k):
        raise AssertionError("dry_run 下不允许真实连接 SMTP")
    monkeypatch.setattr(mail_bridge.smtplib, "SMTP_SSL", boom)
    monkeypatch.setattr(mail_bridge.smtplib, "SMTP", boom)
    r = bridge.send_email(["a@b.com", "c@d.com"], "呈批：合同用印", "请领导批示。",
                          cc="e@f.com", in_reply_to="<x@y>")
    assert r["ok"] is True and r["dry_run"] is True
    assert r["rendered"]["subject"] == "呈批：合同用印"
    assert r["rendered"]["body"] == "请领导批示。"
    assert r["rendered"]["in_reply_to"] == "<x@y>"
    assert set(r["delivered_to"]) == {"a@b.com", "c@d.com", "e@f.com"}
    json.dumps(r, ensure_ascii=False)


def test_send_missing_recipient(clean_env):
    r = MailBridge().send_email([], "主题", "正文")
    assert r["ok"] is False and r["manual_steps"]


# ---------- 其他 IMAP 操作 ----------

def test_folders_mark_seen_move(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "pw")
    fake = FakeIMAP({1: (make_raw(), "\\Seen")})
    use_fake(bridge, monkeypatch, fake)
    lf = bridge.list_folders()
    assert lf["ok"] is True and any(f["name"] == "INBOX" for f in lf["folders"])
    ms = bridge.mark_seen(1)
    assert ms["ok"] is True and fake.stored
    mv = bridge.move_message(1, "SENT")
    assert mv["ok"] is True and mv["method"] in ("MOVE", "COPY+EXPUNGE")
    for r in (lf, ms, mv):
        json.dumps(r, ensure_ascii=False)


def test_unread_summary_scores_urgent(clean_env, monkeypatch):
    bridge = MailBridge()
    monkeypatch.setenv("HESHEN_IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("HESHEN_PASSWORD", "pw")
    monkeypatch.setenv("HESHEN_BOSS_ADDRS", "boss@example.com")
    today = email.utils.formatdate(localtime=True)
    fake = FakeIMAP({
        1: (make_raw(subject="紧急：今日请批复付款申请", date=today, mid="<u1@x>"), ""),
        2: (make_raw(subject="周报", date=today, mid="<u2@x>"), ""),
        3: (make_raw(subject="合同文本", sender_addr="boss@example.com", date=today, mid="<u3@x>"), ""),
    })
    use_fake(bridge, monkeypatch, fake)
    r = bridge.unread_summary(since_days=7)
    assert r["ok"] is True
    assert r["total"] == 3
    top = r["urgent"][0]
    assert top["uid"] == 1 and top["score"] >= 6
    assert "紧急" in top["why"]
    boss = [u for u in r["urgent"] if u["uid"] == 3]
    assert boss and boss[0]["score"] == 5 and "领导名单" in boss[0]["why"]
    assert not any(u["uid"] == 2 for u in r["urgent"])
    assert sum(s["count"] for s in r["by_sender"]) == 3
    json.dumps(r, ensure_ascii=False)
