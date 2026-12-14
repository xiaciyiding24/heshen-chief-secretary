# -*- coding: utf-8 -*-
"""珅府邮件直连：imaplib / smtplib / email 标准库收发与检索。

所有公开方法不因未配置/网络异常抛错，统一返回 ok=False + reason + manual_steps。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import email
import email.header
import email.policy
import email.utils
import html as html_std
import imaplib
import os
import re
import smtplib
from datetime import timedelta
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from . import config
from . import store
from .logger_util import get_logger

BODY_LIMIT = 4000
URGENT_SUBJECT_WORDS = ("紧急", "催", "截止", "逾期", "请批复", "签字", "盖章", "今日", "deadline", "urgent")
NOT_CONFIGURED_REASON = "邮箱未配置（HESHEN_IMAP_HOST/HESHEN_SMTP_HOST）"
DEFAULT_MANUAL_STEPS = [
    "在邮箱网页端把相关邮件另存为 .eml 文件发我，我直接离线解析",
    "配置环境变量 HESHEN_IMAP_HOST / HESHEN_SMTP_HOST / HESHEN_USERNAME / HESHEN_PASSWORD 后重试",
]

# 延迟建 logger：让测试里 monkeypatch 的 HESHEN_DATA_DIR 生效
_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("mail")
    return _log


def as_date(value):
    """store.parse_date 吃不消带时区偏移的 ISO 串，先剥时间再回落日期。"""
    d = store.parse_date(value)
    if d is None and value:
        text = str(value).strip()
        if "T" in text:
            d = store.parse_date(text.split("T", 1)[0])
    return d


class MailBridge(object):
    """邮件桥。account_name 对应 config.account() 的多账户命名段。"""

    def __init__(self, account_name="default", config=None):
        self.account_name = account_name or "default"
        # 允许直接传入账户字典覆盖环境变量；模块名冲突故存 _cfg_override
        self._cfg_override = config if isinstance(config, dict) else None

    # ---------- 基础 ----------

    def _acct(self, account=None):
        if isinstance(account, dict):
            acc = dict(account)
            acc.setdefault("name", account.get("name") or self.account_name)
            acc.setdefault("configured", bool(acc.get("imap_host") or acc.get("smtp_host")))
            return acc
        if self._cfg_override:
            return dict(self._cfg_override)
        return config.account(account or self.account_name)

    def _not_configured(self):
        return {"ok": False, "reason": NOT_CONFIGURED_REASON, "manual_steps": list(DEFAULT_MANUAL_STEPS)}

    def _fail(self, exc, extra_steps=None):
        reason = config.redact("%s: %s" % (exc.__class__.__name__, exc))
        _get_log().warning(reason)
        steps = list(DEFAULT_MANUAL_STEPS)
        if extra_steps:
            steps += list(extra_steps)
        return {"ok": False, "reason": reason, "manual_steps": steps}

    def _imap_connect(self, acct):
        """建立并登录 IMAP 连接（测试通过替换本方法注入假连接）。"""
        port = int(acct.get("imap_port") or 993)
        if acct.get("use_ssl", True):
            conn = imaplib.IMAP4_SSL(acct["imap_host"], port)
        else:
            conn = imaplib.IMAP4(acct["imap_host"], port)
            try:
                conn.starttls()
            except (imaplib.IMAP4.error, OSError):
                pass
        conn.login(acct.get("username") or "", acct.get("password") or "")
        return conn

    # ---------- MIME 解析 ----------

    @staticmethod
    def _decode_header(value):
        """解 MIME 编码头，兼容 GBK/GB18030/UTF-8/base64 的人名与主题。"""
        if not value:
            return ""
        out = []
        try:
            parts = email.header.decode_header(str(value))
        except (ValueError, UnicodeDecodeError):
            return str(value)
        for text, enc in parts:
            if isinstance(text, bytes):
                done = False
                for cand in (enc, "utf-8", "gb18030", "gbk", "big5"):
                    if not cand:
                        continue
                    try:
                        out.append(text.decode(cand))
                        done = True
                        break
                    except (UnicodeDecodeError, LookupError):
                        continue
                if not done:
                    out.append(text.decode("utf-8", "replace"))
            else:
                out.append(text or "")
        return "".join(out).strip()

    @staticmethod
    def _decode_payload(part):
        raw = part.get_payload(decode=True)
        if raw is None:
            return ""
        charset = part.get_content_charset() or "utf-8"
        for cand in (charset, "utf-8", "gb18030"):
            try:
                return raw.decode(cand)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("utf-8", "replace")

    @staticmethod
    def _strip_tags(text):
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text or "")
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        return html_std.unescape(re.sub(r"[ \t]{2,}", " ", text)).strip()

    @classmethod
    def _extract_body(cls, msg):
        """正文优先 text/plain，回落 text/html 去标签。返回 (文本, 是否截断前长度)。"""
        plain, html = None, None
        if msg.is_multipart():
            for part in msg.walk():
                if part.is_multipart():
                    continue
                cd = (part.get("Content-Disposition") or "").lower()
                if "attachment" in cd:
                    continue
                ct = part.get_content_type()
                if ct == "text/plain" and plain is None:
                    plain = cls._decode_payload(part)
                elif ct == "text/html" and html is None:
                    html = cls._decode_payload(part)
        else:
            ct = msg.get_content_type()
            if ct == "text/html":
                html = cls._decode_payload(msg)
            else:
                plain = cls._decode_payload(msg)
        text = plain if (plain and plain.strip()) else cls._strip_tags(html or "")
        return (text or "").strip()

    @classmethod
    def _parse_message(cls, raw, uid, folder, flags=""):
        """把 RFC822 字节流解析成契约里的 message dict（无网络，可单测）。"""
        try:
            msg = email.message_from_bytes(raw, policy=email.policy.default)
        except Exception:
            msg = email.message_from_bytes(raw)
        disp, addr = email.utils.parseaddr(cls._decode_header(msg.get("From")))
        if not addr:
            addr = cls._decode_header(msg.get("From"))
        sender_name = disp or addr
        date_iso = ""
        try:
            dh = msg.get("Date")
            dt = getattr(dh, "datetime", None)  # 默认策略下 Date 头自带 datetime
            if dt is None and dh is not None:
                dt = email.utils.parsedate_to_datetime(str(dh))
            if dt:
                date_iso = dt.isoformat()
        except (TypeError, ValueError):
            pass
        body = cls._extract_body(msg)
        truncated = len(body) > BODY_LIMIT
        attachments = []
        for part in msg.walk():
            if part.is_multipart():
                continue
            fname = part.get_filename()
            if fname:
                fname = cls._decode_header(fname)
            cd = (part.get("Content-Disposition") or "").lower()
            if not fname and "attachment" not in cd:
                continue
            payload = part.get_payload(decode=True) or b""
            attachments.append({
                "filename": fname or "未命名附件",
                "content_type": part.get_content_type(),
                "bytes": len(payload),
            })
        mid = (msg.get("Message-ID") or "").strip("<> \t")
        refs = (msg.get("References") or "").strip()
        return {
            "uid": int(uid) if str(uid).isdigit() else uid,
            "message_id": mid,
            "subject": cls._decode_header(msg.get("Subject")) or "(无主题)",
            "sender": addr,
            "sender_name": sender_name,
            "date": date_iso,
            "unread": "\\Seen" not in str(flags),
            "size_bytes": len(raw),
            "body_text": body[:BODY_LIMIT],
            "body_truncated": truncated,
            "attachments": attachments,
            "folder": folder,
            "_references": refs,
        }

    # ---------- 账户 ----------

    def list_accounts(self):
        """从环境变量发现所有已配置账户名，返回值不含任何密码。"""
        names = set()
        for key in os.environ:
            if not key.upper().startswith(config.PREFIX):
                continue
            tail = key.upper()[len(config.PREFIX):]
            for suffix in ("_IMAP_HOST", "_SMTP_HOST"):
                if tail.endswith(suffix):
                    field = tail[: -len(suffix)]
                    if field:
                        names.add(field.lower())
        if config.env("IMAP_HOST") or config.env("SMTP_HOST"):
            names.add("default")
        accounts = []
        for name in sorted(names):
            acc = config.account(name)
            accounts.append({
                "name": name,
                "imap_host": acc.get("imap_host"),
                "smtp_host": acc.get("smtp_host"),
                "username": acc.get("username"),
                "configured": bool(acc.get("configured")),
            })
        return {"ok": True, "accounts": accounts, "default": "default"}

    # ---------- 收信 ----------

    @staticmethod
    def _search_uids(conn, mailbox, criteria):
        typ, data = conn.uid("SEARCH", None, " ".join(criteria) if criteria else "ALL")
        if typ != "OK" or not data or not data[0]:
            return []
        return [int(u) for u in data[0].split()]

    @staticmethod
    def _fetch_item(resp):
        """从 FETCH 响应里取 (flags字符串, 原始字节)。"""
        raw, flags = None, ""
        for item in resp or []:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                raw = item[1]
                meta = item[0] if isinstance(item[0], bytes) else b""
                m = re.search(rb"FLAGS\s+\(([^)]*)\)", meta)
                if m:
                    flags = m.group(1).decode("ascii", "replace")
        return flags, raw

    def _imap_fetch(self, acct, mailbox, criteria, limit, parse):
        """通用 IMAP 抓取流程；异常统一收敛为 ok=False。"""
        try:
            conn = self._imap_connect(acct)
        except (imaplib.IMAP4.error, OSError, ValueError) as e:
            return self._fail(e)
        try:
            typ, _ = conn.select(mailbox)
            if typ != "OK":
                return {"ok": False, "reason": "邮箱箱 %s 不存在或无法选中" % mailbox,
                        "manual_steps": list(DEFAULT_MANUAL_STEPS)}
            uids = self._search_uids(conn, mailbox, criteria)
            uids = uids[-int(limit):] if limit else uids
            results = []
            for uid in uids:
                typ, resp = conn.uid("FETCH", str(uid), "(RFC822 FLAGS)")
                if typ != "OK":
                    continue
                flags, raw = self._fetch_item(resp)
                if raw is None:
                    continue
                try:
                    results.append(parse(raw, uid, flags))
                except Exception as e:  # 单封解析失败不该拖垮整批
                    _get_log().warning("uid=%s 解析失败 %s", uid, e)
            return {"ok": True, "count": len(results), "messages": results}
        except (imaplib.IMAP4.error, OSError) as e:
            return self._fail(e)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    def fetch_messages(self, mailbox="INBOX", since=None, until=None, subject_contains=None,
                       from_contains=None, keyword=None, unread_only=False, limit=50, account=None):
        acct = self._acct(account)
        if not acct.get("configured") or not acct.get("imap_host"):
            return self._not_configured()
        criteria = []
        if unread_only:
            criteria.append("UNSEEN")
        d1 = store.parse_date(since)
        d2 = store.parse_date(until)
        if d1:
            criteria.append('SINCE "%s"' % d1.strftime("%d-%b-%Y"))
        if d2:
            # IMAP UNTIL 不含当天，本地再按 <= 过滤，这里放宽一天
            criteria.append('UNTIL "%s"' % (d2 + timedelta(days=1)).strftime("%d-%b-%Y"))
        kw = (keyword or "").strip().lower()
        sc = (subject_contains or "").strip().lower()
        fc = (from_contains or "").strip().lower()

        def parse(raw, uid, flags):
            m = self._parse_message(raw, uid, mailbox, flags)
            m["_subject_l"] = m["subject"].lower()
            m["_sender_l"] = (m["sender"] + " " + m["sender_name"]).lower()
            m["_body_l"] = m["body_text"].lower()
            if d1 or d2:
                dt = as_date(m["date"]) if m["date"] else None
                if dt:
                    if d1 and dt < d1:
                        m["_drop"] = True
                    if d2 and dt > d2:
                        m["_drop"] = True
            if kw and not (kw in m["_subject_l"] or kw in m["_body_l"] or kw in m["_sender_l"]):
                m["_drop"] = True
            if sc and sc not in m["_subject_l"]:
                m["_drop"] = True
            if fc and fc not in m["_sender_l"]:
                m["_drop"] = True
            return m

        out = self._imap_fetch(acct, mailbox, criteria, limit, parse)
        if out.get("ok"):
            kept = [m for m in out["messages"] if not m.pop("_drop", False)]
            for m in kept:
                for k in ("_subject_l", "_sender_l", "_body_l"):
                    m.pop(k, None)
            out["messages"] = kept
            out["count"] = len(kept)
            out["mailbox"] = mailbox
        return out

    def search(self, keyword, since=None, until=None, folders=("INBOX",), limit=30, account=None):
        merged, by_folder = [], {}
        errors = []
        for folder in folders or ("INBOX",):
            r = self.fetch_messages(mailbox=folder, since=since, until=until,
                                    keyword=keyword, limit=limit, account=account)
            if not r.get("ok"):
                errors.append("%s: %s" % (folder, r.get("reason")))
                continue
            msgs = r.get("messages", [])
            by_folder[folder] = len(msgs)
            merged.extend(msgs)
        if not by_folder and errors:
            return {"ok": False, "reason": "; ".join(errors), "manual_steps": list(DEFAULT_MANUAL_STEPS)}
        merged.sort(key=lambda m: m.get("date") or "", reverse=True)
        return {"ok": True, "keyword": keyword, "total": len(merged),
                "by_folder": by_folder, "messages": merged[:limit],
                "errors": errors or None}

    @staticmethod
    def _norm_subject(subject):
        """剥掉层层 回复/转发/Re:/Fwd: 前缀得到线程根主题。"""
        s = subject or ""
        pattern = re.compile(r"^\s*(?:回复|转发|答复|re|fw|fwd)\s*[（(:：】>\]]?\s*[:：>\]]?\s*", re.I)
        prev = None
        while prev != s:
            prev = s
            s = pattern.sub("", s, count=1)
        return s.strip().lower()

    def get_thread(self, uid, mailbox="INBOX", account=None):
        target_uid = str(uid)
        acct = self._acct(account)
        if not acct.get("configured") or not acct.get("imap_host"):
            return self._not_configured()
        r = self.fetch_messages(mailbox=mailbox, limit=200, account=account)
        if not r.get("ok"):
            return r
        msgs = r.get("messages", [])
        target = None
        for m in msgs:
            if str(m.get("uid")) == target_uid:
                target = m
                break
        if target is None:
            return {"ok": False, "reason": "未找到 uid=%s 的邮件" % uid,
                    "manual_steps": ["先用 mail_fetch 或 mail_search 确认可用 uid"]}
        refs = (target.get("_references") or "") + " " + (target.get("message_id") or "")
        norm = self._norm_subject(target.get("subject"))
        thread = []
        for m in msgs:
            mine = (m.get("message_id") or "") + " " + (m.get("_references") or "")
            hit = False
            if target.get("message_id") and target["message_id"] in mine:
                hit = True
            for token in refs.split():
                if token and token in mine:
                    hit = True
                    break
            if not hit and self._norm_subject(m.get("subject")) == norm and norm:
                hit = True
            if hit:
                m = dict(m)
                m.pop("_references", None)
                thread.append(m)
        thread.sort(key=lambda m: m.get("date") or "")
        return {"ok": True, "subject": target.get("subject"), "mailbox": mailbox, "messages": thread}

    @staticmethod
    def _safe_filename(name):
        cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", str(name or "附件")).strip(" .")
        return (cleaned or "附件")[:120]

    @classmethod
    def _unique_path(cls, dest_dir, filename):
        """冲突不覆盖：追加 _1/_2… 直到未占用。"""
        p = Path(dest_dir) / cls._safe_filename(filename)
        if not p.exists():
            return p
        stem, suffix = p.stem, p.suffix
        i = 1
        while True:
            cand = p.with_name("%s_%d%s" % (stem, i, suffix))
            if not cand.exists():
                return cand
            i += 1

    def download_attachments(self, uid, dest_dir, only=None, skip=None, mailbox="INBOX",
                             account=None, save_body_as_eml=False):
        # 附件是二进制：落进包目录会让专家包上传直接判失败。目录先于凭证校验，
        # 免得没配 IMAP 时把一个注定要落错地方的路径当成"未配置"糊弄过去。
        dest, bad = config.writable_dir(dest_dir, create=True, param="dest_dir")
        if bad:
            return {"ok": False, "reason": bad,
                    "manual_steps": ["例如 dest_dir=D:/报销附件/2026-01"]}
        acct = self._acct(account)
        if not acct.get("configured") or not acct.get("imap_host"):
            return self._not_configured()
        only_set = set(only) if only else None
        skip_set = set(skip) if skip else set()
        try:
            conn = self._imap_connect(acct)
        except (imaplib.IMAP4.error, OSError, ValueError) as e:
            return self._fail(e)
        try:
            conn.select(mailbox)
            typ, resp = conn.uid("FETCH", str(uid), "(RFC822)")
            flags, raw = self._fetch_item(resp)
            if typ != "OK" or raw is None:
                return {"ok": False, "reason": "未取到 uid=%s 的邮件原文" % uid,
                        "manual_steps": ["确认 uid 与邮箱箱 %s 是否正确" % mailbox]}
            try:
                dest.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                return self._fail(e)
            if save_body_as_eml:
                eml_path = self._unique_path(dest, "邮件_%s.eml" % uid)
                eml_path.write_bytes(raw)
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            saved, skipped = [], list(skip_set and [{"filename": s, "reason": "按参数跳过"} for s in skip_set] or [])
            for part in msg.walk():
                if part.is_multipart():
                    continue
                fname = part.get_filename()
                cd = (part.get("Content-Disposition") or "").lower()
                if not fname and "attachment" not in cd:
                    continue
                fname = self._decode_header(fname) or "未命名附件"
                safe = self._safe_filename(fname)
                if only_set is not None and fname not in only_set and safe not in only_set:
                    skipped.append({"filename": safe, "reason": "不在 only 名单"})
                    continue
                if fname in skip_set or safe in skip_set:
                    continue
                payload = part.get_payload(decode=True) or b""
                path = self._unique_path(dest, fname)
                try:
                    path.write_bytes(payload)
                except OSError as e:
                    skipped.append({"filename": safe, "reason": config.redact(str(e))})
                    continue
                saved.append({"filename": path.name, "path": str(path), "bytes": len(payload)})
            return {"ok": True, "uid": uid, "dest": str(dest), "saved": saved, "skipped": skipped}
        except (imaplib.IMAP4.error, OSError) as e:
            return self._fail(e)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    def list_folders(self, account=None):
        acct = self._acct(account)
        if not acct.get("configured") or not acct.get("imap_host"):
            return self._not_configured()
        try:
            conn = self._imap_connect(acct)
        except (imaplib.IMAP4.error, OSError, ValueError) as e:
            return self._fail(e)
        try:
            typ, lines = conn.list()
            folders = []
            for line in lines or []:
                if not isinstance(line, bytes):
                    continue
                text = line.decode("utf-8", "replace")
                m = re.match(r"^\(([^)]*)\)\s+(?:\"[^\"]*\"|[^\s]+)\s+(.*)$", text)
                if m:
                    folders.append({"name": m.group(2).strip('" '), "flags": m.group(1), "raw": text})
                else:
                    folders.append({"name": text.strip('" '), "flags": "", "raw": text})
            return {"ok": typ == "OK", "folders": folders}
        except (imaplib.IMAP4.error, OSError) as e:
            return self._fail(e)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    def mark_seen(self, uid, mailbox="INBOX", account=None):
        return self._store_flag(uid, mailbox, "+FLAGS", "(\\Seen)", account)

    def _store_flag(self, uid, mailbox, op, flags, account):
        acct = self._acct(account)
        if not acct.get("configured") or not acct.get("imap_host"):
            return self._not_configured()
        try:
            conn = self._imap_connect(acct)
        except (imaplib.IMAP4.error, OSError, ValueError) as e:
            return self._fail(e)
        try:
            conn.select(mailbox)
            typ, _ = conn.uid("STORE", str(uid), op, flags)
            return {"ok": typ == "OK", "uid": uid, "mailbox": mailbox,
                    "reason": None if typ == "OK" else "STORE 返回 %s" % typ}
        except (imaplib.IMAP4.error, OSError) as e:
            return self._fail(e)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    def move_message(self, uid, dest_mailbox, account=None):
        acct = self._acct(account)
        if not acct.get("configured") or not acct.get("imap_host"):
            return self._not_configured()
        mailbox = "INBOX"
        try:
            conn = self._imap_connect(acct)
        except (imaplib.IMAP4.error, OSError, ValueError) as e:
            return self._fail(e)
        try:
            conn.select(mailbox)
            try:
                typ, _ = conn.uid("MOVE", str(uid), dest_mailbox)
                if typ == "OK":
                    return {"ok": True, "uid": uid, "dest": dest_mailbox, "method": "MOVE"}
            except imaplib.IMAP4.error:
                pass
            # 服务器不支持 MOVE 时回落 COPY+删除+expunge
            typ, _ = conn.uid("COPY", str(uid), dest_mailbox)
            if typ != "OK":
                return {"ok": False, "reason": "COPY 到 %s 失败" % dest_mailbox,
                        "manual_steps": ["在邮箱网页端手动移动该邮件"]}
            conn.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)")
            conn.expunge()
            return {"ok": True, "uid": uid, "dest": dest_mailbox, "method": "COPY+EXPUNGE"}
        except (imaplib.IMAP4.error, OSError) as e:
            return self._fail(e)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    # ---------- 发信 ----------

    def _build_message(self, acct, to, subject, body, cc, bcc, attachments, html, in_reply_to):
        msg = EmailMessage()
        sender = acct.get("from_addr") or acct.get("username") or ""
        if sender:
            msg["From"] = sender
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        msg["Subject"] = subject or "(无主题)"
        mid = make_msgid(domain=(sender.split("@")[-1] if "@" in str(sender) else None))
        msg["Message-ID"] = mid
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg["Date"] = email.utils.formatdate(localtime=True)
        if html:
            msg.set_content(body or "", subtype="html")
        else:
            msg.set_content(body or "")
        warnings = []
        for item in attachments or []:
            p = Path(item)
            if not p.is_file():
                warnings.append("附件缺失，已忽略: %s" % item)
                continue
            import mimetypes
            ctype, _ = mimetypes.guess_type(p.name)
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)
        return msg, mid, warnings

    def send_email(self, to, subject, body, cc=None, bcc=None, attachments=None, html=False,
                   account=None, in_reply_to=None, save_to_sent=True):
        acct = self._acct(account)
        to_list = [to] if isinstance(to, str) else list(to or [])
        cc_list = [cc] if isinstance(cc, str) else list(cc or [])
        bcc_list = [bcc] if isinstance(bcc, str) else list(bcc or [])
        if not to_list:
            return {"ok": False, "reason": "收件人为空", "manual_steps": ["提供至少一个收件地址"]}
        if not acct.get("smtp_host") or not acct.get("password"):
            dry = self._dry_run_result(acct, to_list, cc_list, bcc_list, subject, body, html, in_reply_to,
                                       reason="SMTP 未配置（需 HESHEN_SMTP_HOST/HESHEN_PASSWORD）")
            return dry
        if config.env_bool("MAIL_DRY_RUN", False):
            return self._dry_run_result(acct, to_list, cc_list, bcc_list, subject, body, html, in_reply_to,
                                        reason="HESHEN_MAIL_DRY_RUN=true，未真实发送")
        msg, mid, warns = self._build_message(acct, to_list, subject, body, cc_list, bcc_list,
                                              attachments, html, in_reply_to)
        all_rcpts = to_list + cc_list + bcc_list
        try:
            port = int(acct.get("smtp_port") or 465)
            if acct.get("use_ssl", True):
                server = smtplib.SMTP_SSL(acct["smtp_host"], port, timeout=30)
            else:
                server = smtplib.SMTP(acct["smtp_host"], port, timeout=30)
                try:
                    server.starttls()
                except smtplib.SMTPException:
                    pass
            try:
                server.login(acct.get("username") or "", acct["password"])
                server.sendmail(acct.get("from_addr") or acct.get("username"), all_rcpts, msg.as_string())
            finally:
                try:
                    server.quit()
                except Exception:
                    pass
        except (smtplib.SMTPException, OSError, ValueError) as e:
            return self._fail(e, ["抄送正文到备用渠道，或稍后重试"])
        if save_to_sent:
            self._save_to_sent(acct, msg)
        out = {"ok": True, "message_id": mid.strip("<>"), "delivered_to": all_rcpts,
               "smtp_host_used": acct["smtp_host"], "dry_run": False}
        if warns:
            out["attachment_warnings"] = warns
        return out

    def _dry_run_result(self, acct, to_list, cc_list, bcc_list, subject, body, html, in_reply_to, reason):
        rendered = {
            "from": acct.get("from_addr") or acct.get("username"),
            "to": to_list, "cc": cc_list, "bcc": bcc_list,
            "subject": subject, "html": html, "in_reply_to": in_reply_to,
            "body": body,
        }
        return {"ok": True, "dry_run": True, "reason": reason,
                "message_id": None, "delivered_to": to_list + cc_list + bcc_list,
                "smtp_host_used": acct.get("smtp_host"),
                "rendered": rendered,
                "manual_steps": ["正文已渲染，请过目后在邮箱客户端手动发送，或配置 SMTP 后重试"]}

    def _save_to_sent(self, acct, msg):
        """尽力而为地把已发邮件追加到发件箱，失败不影响发送结果。"""
        if not acct.get("imap_host"):
            return
        sent_box = config.env("SENT_MAILBOX") or "INBOX"
        try:
            conn = self._imap_connect(acct)
            try:
                conn.append(sent_box, None, imaplib.Time2Internaldate(store.now()),
                            msg.as_bytes())
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except (imaplib.IMAP4.error, OSError) as e:
            _get_log().warning("存发件箱失败: %s", config.redact(e))

    # ---------- 概览 ----------

    def unread_summary(self, since_days=7, account=None):
        since = (store.now() - timedelta(days=int(since_days))).date().isoformat()
        r = self.fetch_messages(unread_only=True, since=since, limit=200, account=account)
        if not r.get("ok"):
            return r
        boss = [a.lower() for a in config.env_list("BOSS_ADDRS")]
        by_sender = {}
        urgent = []
        for m in r.get("messages", []):
            key = m.get("sender") or m.get("sender_name") or "未知"
            slot = by_sender.setdefault(key, {"sender": key, "name": m.get("sender_name"), "count": 0})
            slot["count"] += 1
            subject = (m.get("subject") or "").lower()
            score, why = 0, []
            for w in URGENT_SUBJECT_WORDS:
                if w.lower() in subject:
                    score += 2
                    why.append("主题含“%s”(+2)" % w)
            if (m.get("sender") or "").lower() in boss or (m.get("sender_name") or "").lower() in boss:
                score += 5
                why.append("发件人在领导名单(+5)")
            if score > 0:
                urgent.append({"uid": m.get("uid"), "subject": m.get("subject"),
                               "sender": m.get("sender"), "date": m.get("date"),
                               "score": score, "why": "；".join(why)})
        urgent.sort(key=lambda x: x["score"], reverse=True)
        return {"ok": True, "since_days": since_days, "total": len(r.get("messages", [])),
                "by_sender": sorted(by_sender.values(), key=lambda x: -x["count"]),
                "urgent": urgent}
