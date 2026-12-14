# -*- coding: utf-8 -*-
"""珅府账房：科目/分录入账、CSV 导入导出、对账、报税测算。

合规底线：不做虚假发票、不做阴阳账、不偷逃税筹划。所有测算类输出
带 "confidence": "indicative"，仅供内部参考，正式申报以凭证与主管机关口径为准。
金额一律走 store.money()（Decimal），禁止 float 直接相加。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import csv
import io
import json
import re
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from . import config
from . import store
from .logger_util import get_logger

_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("ledger")
    return _log


LEDGER_FILE = "ledger.json"
ENTRIES_FILE = "entries.jsonl"

KINDS = ("asset", "liability", "equity", "income", "expense")
DIRECTIONS = ("income", "expense")

DISCLAIMER = "仅供内部参考，正式申报以凭证与主管机关口径为准"

# 科目编码段约定（小企业会计准则风格，仅作默认建议）
_KIND_CODE_PREFIX = {"asset": "1", "liability": "2", "equity": "3", "income": "6", "expense": "5"}

# 默认增值税征收口径（HESHEN_TAXPAYER_TYPE=general/small 控制）
_DEFAULT_OUTPUT_RATES = ("0.13", "0.09", "0.06")
_SMALL_LEVY_RATE = Decimal("0.03")


def _d(value):
    """统一 Decimal 两位；None -> None。"""
    if value is None:
        return None
    return store.money(value)


def _s(value):
    """Decimal -> '0.00' 字符串，保证 json.dumps 可序列化。"""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return str(store.money(value))


def _today():
    return store.now().date()


def _parse_date(value):
    return store.parse_date(value)


class FinanceLedger(object):
    """账房先生。数据落在 data/ledger.json（科目）与 data/entries.jsonl（分录）。"""

    def __init__(self, data_dir=None, auto_create=False):
        self._dir = Path(data_dir) if data_dir else None
        self.auto_create = bool(auto_create)

    # ---------- 存储 ----------

    def _ledger_path(self):
        return (self._dir / LEDGER_FILE) if self._dir else LEDGER_FILE

    def _entries_path(self):
        return (self._dir / ENTRIES_FILE) if self._dir else ENTRIES_FILE

    def _load_accounts(self):
        rows = store.read_json(self._ledger_path(), default=[])
        return rows if isinstance(rows, list) else []

    def _save_accounts(self, rows):
        store.write_json(self._ledger_path(), rows)

    def _load_entries(self):
        rows = store.read_jsonl(self._entries_path())
        return [r for r in rows if isinstance(r, dict)]

    # ---------- 科目 ----------

    def add_account(self, name, kind="expense", parent=None, code=None, tax_rate=None, note=None):
        name = (name or "").strip()
        if not name:
            return {"ok": False, "reason": "科目名称不能为空",
                    "manual_steps": ["给科目起个名字，如“管理费用-办公费”"]}
        if kind not in KINDS:
            return {"ok": False, "reason": "科目类别须为 %s 之一" % "/".join(KINDS),
                    "manual_steps": ["kind 取 asset/liability/equity/income/expense"]}
        accounts = self._load_accounts()
        for a in accounts:
            if a.get("name") == name or (code and a.get("code") == code):
                return {"ok": False, "reason": "科目已存在: %s" % (a.get("name") or a.get("code")),
                        "manual_steps": ["换名称/编码，或用 ledger_find_account 查既有科目直接复用"]}
        if parent:
            p = self._resolve_account(parent, accounts)
            if not p:
                return {"ok": False, "reason": "父科目不存在: %s" % parent,
                        "manual_steps": ["先 ledger_add_account 建父科目，或不传 parent"]}
        if not code:
            code = self._next_code(kind, accounts)
        tr = None
        if tax_rate is not None:
            try:
                tr = str(Decimal(str(tax_rate)).quantize(Decimal("0.0000")))
            except Exception:
                return {"ok": False, "reason": "tax_rate 无法解析: %s" % tax_rate,
                        "manual_steps": ["税率用小数，如 0.13 / 0.06 / 0.03"]}
        rec = {"name": name, "kind": kind, "code": code,
               "parent": parent, "tax_rate": tr, "note": note,
               "created_at": store.now_iso()}
        accounts.append(rec)
        self._save_accounts(accounts)
        return {"ok": True, "account": dict(rec)}

    @staticmethod
    def _next_code(kind, accounts):
        prefix = _KIND_CODE_PREFIX.get(kind, "9")
        used = [a.get("code") for a in accounts if str(a.get("code") or "").startswith(prefix)]
        seq = len(used) + 1
        return "%s%03d" % (prefix, seq)

    def list_accounts(self, kind=None):
        rows = self._load_accounts()
        if kind:
            rows = [a for a in rows if a.get("kind") == kind]
        return {"ok": True, "count": len(rows), "accounts": rows}

    def find_account(self, name_or_code):
        """模糊命中多个时返回候选，不猜。"""
        key = (name_or_code or "").strip()
        if not key:
            return {"ok": False, "reason": "请提供科目名或编码",
                    "manual_steps": ["ledger_find_account(name_or_code='办公费')，编码同样可查"]}
        accounts = self._load_accounts()
        exact = [a for a in accounts if a.get("name") == key or a.get("code") == key]
        if len(exact) == 1:
            return {"ok": True, "account": exact[0], "candidates": exact}
        if len(exact) > 1:
            return {"ok": False, "reason": "命中多个科目，请明确",
                    "candidates": exact,
                    "manual_steps": ["用完整名称或编码再查一次"]}
        fuzzy = [a for a in accounts
                 if key in str(a.get("name") or "") or key in str(a.get("code") or "")]
        if len(fuzzy) == 1:
            return {"ok": True, "account": fuzzy[0], "candidates": fuzzy}
        if fuzzy:
            return {"ok": False, "reason": "模糊命中 %d 个候选，不替你猜" % len(fuzzy),
                    "candidates": fuzzy,
                    "manual_steps": ["从 candidates 里挑一个，用 name 或 code 精确指定"]}
        return {"ok": False, "reason": "科目不存在: %s" % key, "candidates": [],
                "manual_steps": ["先 ledger_add_account 建科目；建之前用 ledger_find_account 查有无近似科目"]}

    def _resolve_account(self, name_or_code, accounts=None):
        key = (name_or_code or "").strip()
        for a in (accounts if accounts is not None else self._load_accounts()):
            if a.get("name") == key or a.get("code") == key:
                return a
        return None

    # ---------- 分录 ----------

    def record_entry(self, date, account, amount, direction=None, counterparty=None,
                     category=None, voucher_no=None, invoice_no=None, invoice_date=None,
                     description=None,
                     payment_method=None, department=None, operator=None,
                     attachments=None, tags=None):
        amt = _d(amount)
        if amt is None or amt <= 0:
            return {"ok": False, "reason": "金额必须为正数: %s" % amount,
                    "manual_steps": ["金额取绝对值，方向用 direction=income/expense 表达"]}
        d = _parse_date(date)
        if d is None:
            return {"ok": False, "reason": "日期无法解析: %s" % date,
                    "manual_steps": ["用 2026-01-05 或 2026年1月5日 这类格式"]}
        if d > _today():
            return {"ok": False, "reason": "日期不能晚于今天: %s" % d.isoformat(),
                    "manual_steps": ["核对日期；未来收支用 ledger_cash_forecast 做预测，不提前入账"]}
        inv_date = None
        if invoice_date not in (None, ""):
            inv_date = _parse_date(invoice_date)
            if inv_date is None:
                return {"ok": False, "reason": "开票日期无法解析: %s" % invoice_date,
                        "manual_steps": ["invoice_date 用 2026-01-05 这类格式；不确知就不要填"]}
        given = None if direction in (None, "") else str(direction).strip().lower()
        if given is not None and given not in DIRECTIONS:
            return {"ok": False, "reason": "direction 须为 income/expense",
                    "manual_steps": ["收入记 income，支出记 expense"]}
        acc = self._resolve_account(account)
        if acc is None:
            if self.auto_create:
                kind = "income" if given == "income" else "expense"
                r = self.add_account(str(account), kind=kind)
                if not r.get("ok"):
                    return r
                acc = r["account"]
            else:
                return {"ok": False, "reason": "科目不存在: %s" % account,
                        "manual_steps": ["先 ledger_add_account('%s') 建科目" % account,
                                         "或用 ledger_find_account 查有无近似科目，避免同义科目重复建档"]}
        direction = given
        if direction is None:
            # 不传方向时按科目性质判：记进收入类科目却是 expense，损益表会把这笔收入算成支出
            direction = "income" if (acc.get("kind") or "").lower() == "income" else "expense"
        if voucher_no:
            for e in self._load_entries():
                if e.get("voucher_no") == voucher_no:
                    return {"ok": True, "duplicated": True, "entry": e,
                            "note": "同 voucher_no 已入账，幂等跳过"}
        entry = {
            "entry_id": store.new_id("entry"),
            "date": d.isoformat(),
            "account": acc.get("name"),
            "account_code": acc.get("code"),
            "account_kind": acc.get("kind"),
            "amount": _s(amt),
            "direction": direction,
            "counterparty": counterparty,
            "category": category,
            "voucher_no": voucher_no,
            "invoice_no": invoice_no,
            "invoice_date": inv_date.isoformat() if inv_date else None,
            "description": description,
            "payment_method": payment_method,
            "department": department,
            "operator": operator,
            # list("发票") 会得到 ['发','票']：字符串入参必须走 as_list，不能直接 list()
            "attachments": store.as_list(attachments),
            "tags": store.as_list(tags),
        }
        store.append_jsonl(self._entries_path(), entry)
        out = {"ok": True, "entry": entry}
        if given is None:
            out["note"] = "未指定 direction，按科目「%s」（%s 类）判定为 %s" % (
                acc.get("name"), acc.get("kind"), direction)
        return out

    _ENTRY_PARAMS = ("date", "account", "amount", "direction", "counterparty", "category",
                     "voucher_no", "invoice_no", "invoice_date", "description",
                     "payment_method", "department", "operator", "attachments", "tags")

    def record_many(self, rows):
        ok_rows, failed = [], []
        for i, row in enumerate(rows or []):
            if not isinstance(row, dict):
                failed.append({"row": i, "reason": "行不是对象",
                               "manual_steps": ['每行形如 {"date":"2026-01-05","account":"办公费","amount":"100"}']})
                continue
            unknown = [k for k in row if k not in self._ENTRY_PARAMS]
            if unknown:
                # 直接 **row 会把未知键变成一句看不懂的 TypeError；也更糟——静默丢掉用户数据
                failed.append({"row": i, "reason": "行含未知字段：%s" % "、".join(map(str, unknown)),
                               "valid_fields": list(self._ENTRY_PARAMS),
                               "manual_steps": ["删掉未知字段，或用 ledger_import_csv 配 column_map 做列映射"]})
                continue
            r = self.record_entry(**row)
            if r.get("ok"):
                ok_rows.append(r.get("entry"))
            else:
                failed.append({"row": i, "reason": r.get("reason"),
                               "manual_steps": r.get("manual_steps")})
        return {"ok": not failed, "imported": len(ok_rows), "failed": failed,
                "entries": ok_rows}

    # ---------- CSV 导入 ----------

    _COL_GUESS = {
        "date": ["日期", "交易日期", "记账日期", "date", "时间"],
        "description": ["摘要", "说明", "备注", "用途", "description", "memo"],
        "income": ["收入", "贷方", "收入金额", "进账", "income", "credit"],
        "expense": ["支出", "借方", "支出金额", "出账", "expense", "debit"],
        "amount": ["金额", "amount", "价税合计"],
        "counterparty": ["对方", "对方户名", "交易对方", "对手", "counterparty", "收/付款人"],
        "voucher_no": ["流水号", "凭证号", "交易流水号", "voucher", "凭证编号", "订单号"],
        "invoice_no": ["发票号", "发票号码", "invoice"],
        "category": ["类别", "分类", "category"],
        "department": ["部门", "department"],
        "payment_method": ["支付方式", "付款方式", "payment"],
    }

    @classmethod
    def _guess_columns(cls, headers):
        mapping = {}
        lower = {h: str(h or "").strip().lower() for h in headers}
        for field, cands in cls._COL_GUESS.items():
            for h in headers:
                text = lower[h]
                if not text:
                    continue
                for c in cands:
                    if text == c.lower() or c.lower() in text:
                        mapping[field] = h
                        break
                if field in mapping:
                    break
        return mapping

    def import_csv(self, text_or_path, column_map=None):
        p = Path(str(text_or_path))
        if p.is_file():
            text = p.read_text(encoding="utf-8-sig", errors="ignore")
        else:
            text = str(text_or_path)
        if not text.strip():
            return {"ok": False, "reason": "CSV 内容为空",
                    "manual_steps": ["确认文件非空，或直接粘贴 CSV 文本"]}
        reader = csv.reader(io.StringIO(text))
        rows = [r for r in reader if any((c or "").strip() for c in r)]
        if not rows:
            return {"ok": False, "reason": "CSV 无有效行",
                    "manual_steps": ["首行应为表头，如：日期,摘要,收入,支出,对方,流水号"]}
        headers = [h.strip() for h in rows[0]]
        guessed = self._guess_columns(headers)
        if column_map:
            guessed.update(column_map)
        if "date" not in guessed:
            return {"ok": False, "reason": "认不出日期列",
                    "manual_steps": ["ledger_import_csv 传 column_map={'date': '你的日期列名'} 显式指定"]}
        if not any(k in guessed for k in ("income", "expense", "amount")):
            return {"ok": False, "reason": "认不出金额列（收入/支出/金额 至少一列）",
                    "manual_steps": ["ledger_import_csv 传 column_map={'income': '收入列', 'expense': '支出列'}"]}

        imported, duplicates, unmatched = 0, 0, []
        idx = {f: headers.index(h) for f, h in guessed.items()}

        def cell(r, field):
            i = idx.get(field)
            if i is None or i >= len(r):
                return None
            v = r[i]
            return v.strip() if v else None

        for n, r in enumerate(rows[1:], start=2):
            d = _parse_date(cell(r, "date"))
            if d is None:
                unmatched.append({"row": n, "reason": "日期无法解析: %s" % cell(r, "date")})
                continue
            inc = _d(cell(r, "income")) if "income" in idx else None
            exp = _d(cell(r, "expense")) if "expense" in idx else None
            amt_raw = _d(cell(r, "amount")) if "amount" in idx else None
            if inc and inc > 0:
                direction, amt = "income", inc
            elif exp and exp != 0:
                direction, amt = "expense", abs(exp)
            elif amt_raw is not None and amt_raw != 0:
                direction = "income" if amt_raw > 0 else "expense"
                amt = abs(amt_raw)
            else:
                unmatched.append({"row": n, "reason": "金额为空或为 0"})
                continue
            desc = cell(r, "description")
            account_name = cell(r, "category") or desc or "未分类"
            res = self.record_entry(
                date=d.isoformat(), account=account_name, amount=str(amt),
                direction=direction, counterparty=cell(r, "counterparty"),
                category=cell(r, "category"), voucher_no=cell(r, "voucher_no"),
                invoice_no=cell(r, "invoice_no"), description=desc,
                payment_method=cell(r, "payment_method"),
                department=cell(r, "department"))
            if res.get("ok") and res.get("duplicated"):
                duplicates += 1
            elif res.get("ok"):
                imported += 1
            else:
                unmatched.append({"row": n, "reason": res.get("reason")})
        return {"ok": True, "imported": imported, "duplicates": duplicates,
                "unmatched_rows": unmatched,
                "column_map_used": guessed}

    # ---------- 查询 ----------

    def query(self, start=None, end=None, account=None, department=None,
              min_amount=None, max_amount=None, keyword=None, category=None,
              direction=None, limit=500):
        ds = _parse_date(start) if start else None
        de = _parse_date(end) if end else None
        mn = _d(min_amount) if min_amount is not None else None
        mx = _d(max_amount) if max_amount is not None else None
        rows = []
        total_in, total_out = Decimal("0"), Decimal("0")
        for e in self._load_entries():
            d = _parse_date(e.get("date"))
            if ds and (d is None or d < ds):
                continue
            if de and (d is None or d > de):
                continue
            if account and account not in (e.get("account"), e.get("account_code")):
                continue
            if department and e.get("department") != department:
                continue
            if category and e.get("category") != category:
                continue
            if direction and e.get("direction") != direction:
                continue
            amt = _d(e.get("amount")) or Decimal("0")
            if mn is not None and amt < mn:
                continue
            if mx is not None and amt > mx:
                continue
            if keyword:
                blob = " ".join(str(e.get(k) or "") for k in
                                ("description", "counterparty", "category", "account",
                                 "voucher_no", "invoice_no"))
                if keyword not in blob:
                    continue
            rows.append(e)
            if e.get("direction") == "income":
                total_in += amt
            else:
                total_out += amt
        rows.sort(key=lambda e: (e.get("date") or "", e.get("entry_id") or ""))
        limited = rows[-int(limit):] if limit else rows
        return {"ok": True, "count": len(limited),
                "total_income": _s(total_in), "total_expense": _s(total_out),
                "net": _s(total_in - total_out), "rows": limited}

    # ---------- 导出 ----------

    def export(self, format="csv", start=None, end=None, scope="entries"):
        if scope == "entries":
            q = self.query(start=start, end=end, limit=0)
            rows = q["rows"]
            cols = ["entry_id", "date", "account", "direction", "amount", "counterparty",
                    "category", "voucher_no", "invoice_no", "description",
                    "payment_method", "department", "operator"]
            if format == "markdown":
                lines = ["| " + " | ".join(cols) + " |",
                         "|" + "---|" * len(cols)]
                for e in rows:
                    lines.append("| " + " | ".join(str(e.get(c) or "") for c in cols) + " |")
                return {"ok": True, "format": "markdown", "scope": scope,
                        "text": "\n".join(lines), "count": len(rows)}
            return {"ok": True, "format": "csv", "scope": scope,
                    "text": store.to_csv(rows, columns=cols), "count": len(rows)}
        if scope == "accounts":
            rows = self._load_accounts()
            cols = ["code", "name", "kind", "parent", "tax_rate", "note"]
            if format == "markdown":
                lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
                for a in rows:
                    lines.append("| " + " | ".join(str(a.get(c) or "") for c in cols) + " |")
                return {"ok": True, "format": "markdown", "scope": scope,
                        "text": "\n".join(lines), "count": len(rows)}
            return {"ok": True, "format": "csv", "scope": scope,
                    "text": store.to_csv(rows, columns=cols), "count": len(rows)}
        if scope == "statement":
            st = self.statement(period="month")
            if not st.get("ok"):
                return st
            rows = st["rows"]
            cols = ["account", "debit", "credit", "balance"]
            if format == "markdown":
                lines = ["# 科目余额表（%s）" % st["period"], "",
                         "| 科目 | 借方 | 贷方 | 余额 |", "|---|---|---|---|"]
                for r in rows:
                    lines.append("| %s | %s | %s | %s |" %
                                 (r["account"], r["debit"], r["credit"], r["balance"]))
                lines.append("")
                lines.append("利润（收入-支出）：%s" % st["profit"])
                return {"ok": True, "format": "markdown", "scope": scope,
                        "text": "\n".join(lines), "count": len(rows)}
            return {"ok": True, "format": "csv", "scope": scope,
                    "text": store.to_csv(rows, columns=cols), "count": len(rows)}
        return {"ok": False, "reason": "scope 须为 entries/accounts/statement",
                "manual_steps": ["ledger_export(scope='entries') 取文本，或 ledger_export_path 直接落盘"]}

    def export_path(self, path, format="csv", start=None, end=None, scope="entries"):
        if not path:
            return {"ok": False, "reason": "请指定输出路径",
                    "manual_steps": ["ledger_export_path(path='D:/导出/流水.csv')"]}
        target = Path(str(path)).expanduser()
        _, bad = config.writable_dir(target.parent, param="path")
        if bad:
            return {"ok": False, "reason": bad,
                    "manual_steps": ["换到包外路径，如 D:/导出/ 或桌面"]}
        r = self.export(format=format, start=start, end=end, scope=scope)
        if not r.get("ok"):
            return r
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(r["text"], encoding="utf-8")
        return {"ok": True, "path": str(target), "count": r.get("count"),
                "format": format, "scope": scope}

    # ---------- 报表 ----------

    def _period_range(self, period="month", month=None):
        return self._resolve_range(period, month)[:2]

    def _resolve_range(self, period, month):
        """`period` 既可以是粒度词（month/quarter/year/week）也可以是具体期间
        （2026-06 / 2026Q2 / 本月）；`month` 是粒度词的锚点。

        认不出来时返回 err——过去 period 传了具体月份会被静默忽略，
        用户要六月报表，拿到的是当期一张空表。
        """
        anchor = month
        start, end, err = store.resolve_period(period, anchor=anchor)
        if start:
            return start, end, None
        if month not in (None, ""):
            start, end, err2 = store.resolve_period(month, anchor=month)
            if start:
                return start, end, None
        if period in (None, ""):
            return store.resolve_period("month")[:2] + (None,)
        return None, None, err

    def statement(self, period="month", month=None):
        start, end, err = self._resolve_range(period, month)
        if err:
            return {"ok": False, "reason": err, "need": ["period"],
                    "examples": ["2026-06", "2026Q2", "本月", "2026-06-01~2026-06-30"]}
        accounts = self._load_accounts()
        agg = {}
        income_total = Decimal("0")
        expense_total = Decimal("0")
        for e in self._load_entries():
            d = _parse_date(e.get("date"))
            if d is None or d < start or d > end:
                continue
            name = e.get("account") or "未分类"
            amt = _d(e.get("amount")) or Decimal("0")
            slot = agg.setdefault(name, {"debit": Decimal("0"), "credit": Decimal("0"),
                                         "kind": e.get("account_kind")})
            if e.get("direction") == "income":
                slot["credit"] += amt
                income_total += amt
            else:
                slot["debit"] += amt
                expense_total += amt
        rows = []
        for name, slot in sorted(agg.items()):
            kind = slot.get("kind")
            if kind in ("income", "liability", "equity"):
                bal = slot["credit"] - slot["debit"]
            else:
                bal = slot["debit"] - slot["credit"]
            rows.append({"account": name,
                         "debit": _s(slot["debit"]), "credit": _s(slot["credit"]),
                         "balance": _s(bal), "kind": kind})
        profit = income_total - expense_total
        bar = [{"label": r["account"], "value": r["debit"]} for r in rows]
        pie = [{"label": r["account"], "value": r["debit"]}
               for r in rows if r.get("kind") == "expense"]
        return {"ok": True, "period": "%s ~ %s" % (start.isoformat(), end.isoformat()),
                "opening": None, "closing": None,
                "rows": rows, "profit": _s(profit),
                "total_income": _s(income_total), "total_expense": _s(expense_total),
                "charts_ready": {"bar": bar, "pie": pie},
                "note": "期初/期末需资产类科目完整记账才有意义，当前为期间发生额口径"}

    # ---------- 对账 ----------

    def reconcile(self, bank_rows=None, ledger_rows=None, start=None, end=None,
                  tolerance=0.01, bank_statement_text=None):
        tol = _d(tolerance) or Decimal("0.01")
        if bank_statement_text:
            imp = self._parse_bank_text(bank_statement_text)
            bank_rows = imp
        bank, bank_err = store.object_rows(
            bank_rows, "bank_rows",
            example='{"date":"2026-09-01","amount":"1200.00","description":"付某某服务费"}')
        if bank_err:
            return {"ok": False, "reason": bank_err, "need": ["bank_rows"],
                    "manual_steps": ["流水每行写成对象（日期、金额、摘要）",
                                     "或把银行流水原文交给 bank_statement_text"]}
        if ledger_rows is None:
            ledger_src = self.query(start=start, end=end, limit=0)["rows"]
        else:
            ledger_src = ledger_rows
        ledger, ledger_err = store.object_rows(
            ledger_src, "ledger_rows",
            example='{"date":"2026-09-01","amount":"1200.00","description":"…","direction":"expense"}')
        if ledger_err:
            return {"ok": False, "reason": ledger_err, "need": ["ledger_rows"]}

        def norm(rows, is_bank):
            out = []
            for r in rows:
                if is_bank:
                    d = _parse_date(r.get("date") or r.get("日期"))
                    amt = r.get("amount")
                    if amt is None:
                        inc = _d(r.get("income") or r.get("收入")) if (r.get("income") or r.get("收入")) else None
                        exp = _d(r.get("expense") or r.get("支出")) if (r.get("expense") or r.get("支出")) else None
                        if inc and inc > 0:
                            amt, direction = inc, "income"
                        elif exp and exp > 0:
                            amt, direction = exp, "expense"
                        else:
                            continue
                    else:
                        amt = _d(amt)
                        direction = r.get("direction") or ("income" if amt and amt > 0 else "expense")
                        amt = abs(amt)
                    out.append({"date": d, "amount": amt, "direction": direction, "raw": r})
                else:
                    out.append({"date": _parse_date(r.get("date")),
                                "amount": _d(r.get("amount")) or Decimal("0"),
                                "direction": r.get("direction") or "expense", "raw": r})
            return out

        bn = norm(bank, True)
        ln = norm(ledger, False)
        matched, amount_diffs = [], []
        used_b, used_l = set(), set()
        for i, b in enumerate(bn):
            best = None
            for j, l in enumerate(ln):
                if j in used_l:
                    continue
                if b["direction"] != l["direction"]:
                    continue
                if b["date"] and l["date"] and b["date"] != l["date"]:
                    continue
                diff = abs(b["amount"] - l["amount"])
                if diff == 0:
                    best = (j, diff)
                    break
                if diff <= tol and best is None:
                    best = (j, diff)
            if best is not None:
                j, diff = best
                used_b.add(i)
                used_l.add(j)
                pair = {"bank": bn[i]["raw"], "ledger": ln[j]["raw"]}
                if diff > 0:
                    pair["diff"] = _s(diff)
                    amount_diffs.append(pair)
                else:
                    matched.append(pair)
        bank_only = [bn[i]["raw"] for i in range(len(bn)) if i not in used_b]
        ledger_only = [ln[j]["raw"] for j in range(len(ln)) if j not in used_l]
        bank_bal = sum((b["amount"] if b["direction"] == "income" else -b["amount"]) for b in bn)
        ledger_bal = sum((l["amount"] if l["direction"] == "income" else -l["amount"]) for l in ln)
        gap = bank_bal - ledger_bal
        suggestions = []
        if bank_only:
            suggestions.append("银行有 %d 笔账上未记：逐笔补录 record_entry" % len(bank_only))
        if ledger_only:
            suggestions.append("账上有 %d 笔银行未达：检查在途/未达账项" % len(ledger_only))
        if amount_diffs:
            suggestions.append("有 %d 对金额差异（容差内）：核对是否手续费/四舍五入" % len(amount_diffs))
        if not suggestions:
            suggestions.append("账实相符，继续保持")
        return {"ok": True, "matched": matched, "bank_only": bank_only,
                "ledger_only": ledger_only, "amount_diffs": amount_diffs,
                "reconciled": len(bank_only) == 0 and len(ledger_only) == 0 and not amount_diffs,
                "balance_check": {"bank_balance": _s(bank_bal),
                                  "ledger_balance": _s(ledger_bal),
                                  "gap": _s(gap)},
                "suggestions": suggestions}

    def _parse_bank_text(self, text):
        """把银行流水文本当 CSV 解析（复用列名猜测），返回规范化行。"""
        reader = csv.reader(io.StringIO(str(text)))
        rows = [r for r in reader if any((c or "").strip() for c in r)]
        if not rows:
            return []
        headers = [h.strip() for h in rows[0]]
        guessed = self._guess_columns(headers)
        out = []
        idx = {f: headers.index(h) for f, h in guessed.items()}

        def cell(r, f):
            i = idx.get(f)
            return (r[i].strip() if i is not None and i < len(r) and r[i] else None)

        for r in rows[1:]:
            d = _parse_date(cell(r, "date"))
            inc = _d(cell(r, "income")) if "income" in idx else None
            exp = _d(cell(r, "expense")) if "expense" in idx else None
            amt = _d(cell(r, "amount")) if "amount" in idx else None
            if inc and inc > 0:
                out.append({"date": d.isoformat() if d else None, "amount": _s(inc), "direction": "income"})
            elif exp and exp > 0:
                out.append({"date": d.isoformat() if d else None, "amount": _s(exp), "direction": "expense"})
            elif amt is not None and amt != 0:
                out.append({"date": d.isoformat() if d else None, "amount": _s(abs(amt)),
                            "direction": "income" if amt > 0 else "expense"})
        return out

    # ---------- 税务测算 ----------

    def _period_dates(self, period, start, end):
        if start or end:
            ds = _parse_date(start) if start else date(2000, 1, 1)
            de = _parse_date(end) if end else _today()
            return ds, de
        today = _today()
        s, e, err = store.resolve_period(period, anchor=period)
        if err or s is None:
            # 只认粒度词时保持原口径：季度/年度算到今天，月份算到本月
            if period == "quarter":
                q = (today.month - 1) // 3
                s, e = date(today.year, q * 3 + 1, 1), today
            elif period == "year":
                s, e = date(today.year, 1, 1), today
            else:
                s, e = today.replace(day=1), today
        else:
            e = min(e, today) if period in ("month", "quarter", "year") else e
        return s, e

    def tax_summary(self, period="quarter", start=None, end=None):
        ds, de = self._period_dates(period, start, end)
        q = self.query(start=ds.isoformat(), end=de.isoformat(), limit=0)
        accounts = {a.get("name"): a for a in self._load_accounts()}
        taxpayer = (config.env("TAXPAYER_TYPE", "general") or "general").lower()

        # 增值税：按科目 tax_rate 分组销项/进项
        output_by_rate, input_by_rate = {}, {}
        for e in q["rows"]:
            acc = accounts.get(e.get("account") or "")
            rate = None
            if acc and acc.get("tax_rate"):
                try:
                    rate = Decimal(str(acc["tax_rate"]))
                except Exception:
                    rate = None
            if rate is None:
                continue
            amt = _d(e.get("amount")) or Decimal("0")
            # 价税合计口径：税额 = 金额 * rate / (1+rate)
            tax = (amt * rate / (1 + rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            key = str(rate)
            if e.get("direction") == "income":
                output_by_rate[key] = output_by_rate.get(key, Decimal("0")) + tax
            else:
                input_by_rate[key] = input_by_rate.get(key, Decimal("0")) + tax
        total_out = sum(output_by_rate.values(), Decimal("0"))
        total_in = sum(input_by_rate.values(), Decimal("0"))
        if taxpayer == "small":
            vat_payable = total_out  # 小规模：简易计税，无进项抵扣
            vat_note = "小规模纳税人按征收率简易计税，进项不得抵扣"
        else:
            vat_payable = total_out - total_in
            vat_note = "一般纳税人：应纳=销项-进项；留抵可结转"
        vat = {"tax": "增值税", "base": _s(total_out + total_in),
               "payable": _s(max(vat_payable, Decimal("0"))),
               "breakdown": {
                   "taxpayer_type": taxpayer,
                   "output_by_rate": {k: _s(v) for k, v in output_by_rate.items()},
                   "input_by_rate": {k: _s(v) for k, v in input_by_rate.items()},
                   "output_total": _s(total_out), "input_total": _s(total_in),
               },
               "filing_notes": [vat_note, "科目需配置 tax_rate 才纳入测算"],
               "deadline": "次月15日内（遇节假日顺延，以税务机关通知为准）",
               "confidence": "indicative"}

        # 企业所得税：利润粗算
        income_total = _d(q["total_income"]) or Decimal("0")
        expense_total = _d(q["total_expense"]) or Decimal("0")
        profit = income_total - expense_total
        cit_rate = Decimal("0.25")
        cit_payable = (profit * cit_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if profit > 0 else Decimal("0")
        cit = {"tax": "企业所得税", "base": _s(profit),
               "payable": _s(cit_payable),
               "breakdown": {"income": _s(income_total), "expense": _s(expense_total),
                             "rate": "0.25",
                             "note": "小微企业优惠、纳税调整（业务招待费/广宣费限额等）需人工复核"},
               "filing_notes": ["利润≠应纳税所得：纳税调整事项需人工逐项确认",
                                "小型微利企业有分段优惠税率，未自动适用"],
               "deadline": "季度终了后15日内预缴；年度终了后5个月内汇算清缴",
               "confidence": "indicative"}

        # 个税：category=工资 汇总（累计预扣参考）
        wage_rows = [e for e in q["rows"]
                     if (e.get("category") or "") == "工资" and e.get("direction") == "expense"]
        wage_total = sum((_d(e.get("amount")) or Decimal("0") for e in wage_rows), Decimal("0"))
        months = max(1, (de.year - ds.year) * 12 + de.month - ds.month + 1)
        threshold = Decimal("5000") * months
        taxable = max(wage_total - threshold, Decimal("0"))
        iit_payable = (taxable * Decimal("0.03")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        iit = {"tax": "个人所得税（工资薪金代扣代缴）", "base": _s(wage_total),
               "payable": _s(iit_payable),
               "breakdown": {"wage_entries": len(wage_rows), "months": months,
                             "threshold": _s(threshold), "taxable": _s(taxable),
                             "note": "按最低档 3% 估算累计预扣，未考虑专项附加扣除与跳档"},
               "filing_notes": ["累计预扣参考值，非最终申报依据",
                                "专项附加扣除、年终奖计税方式需人工确认"],
               "deadline": "次月15日内代扣代缴申报",
               "confidence": "indicative"}

        # 印花税：合同类标签估算
        contract_rows = [e for e in q["rows"]
                         if any("合同" in str(t) for t in (e.get("tags") or []))]
        contract_total = sum((_d(e.get("amount")) or Decimal("0") for e in contract_rows), Decimal("0"))
        stamp_payable = (contract_total * Decimal("0.0003")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        stamp = {"tax": "印花税", "base": _s(contract_total),
                 "payable": _s(stamp_payable),
                 "breakdown": {"contract_entries": len(contract_rows), "rate": "0.0003",
                               "note": "按买卖合同万分之三估算；不同合同类型税率不同"},
                 "filing_notes": ["仅统计 tags 含“合同”的分录，口径偏窄",
                                  "产权转移书据/借款合同等税率各异，需人工归类"],
                 "deadline": "按季或按次申报，次月15日内",
                 "confidence": "indicative"}

        return {"ok": True, "period": "%s ~ %s" % (ds.isoformat(), de.isoformat()),
                "taxes": [vat, cit, iit, stamp],
                "disclaimer": DISCLAIMER,
                "confidence": "indicative"}

    def tax_calendar(self, year=None, month=None):
        today = _today()
        y = int(year) if year else today.year
        m = int(month) if month else today.month
        items = [
            {"item": "增值税及附加税费申报", "deadline": date(y, m, 15).isoformat(),
             "note": "月/季报次月15日"},
            {"item": "个人所得税代扣代缴申报", "deadline": date(y, m, 15).isoformat(),
             "note": "次月15日"},
            {"item": "企业所得税季度预缴", "deadline": date(y, m, 15).isoformat(),
             "note": "季度终了次月15日（1/4/7/10月）"},
            {"item": "印花税申报", "deadline": date(y, m, 15).isoformat(),
             "note": "按季/按次，次月15日"},
            {"item": "企业所得税年度汇算清缴", "deadline": date(y, 5, 31).isoformat(),
             "note": "年度终了后5个月内"},
        ]
        for it in items:
            d = _parse_date(it["deadline"])
            it["days_left"] = (d - today).days if d else None
        items.sort(key=lambda x: x["deadline"])
        return {"ok": True, "year": y, "month": m, "items": items,
                "note": "以主管税务机关通知为准（节假日顺延）",
                "disclaimer": DISCLAIMER}

    # ---------- 分析 ----------

    def aging(self, rows=None, days=(30, 60, 90, 180)):
        """应收/应付账龄：按分录日期距今天数分桶。"""
        entries = rows if rows is not None else self._load_entries()
        today = _today()
        buckets = [("0-%d" % days[0], 0, days[0])]
        for i in range(1, len(days)):
            buckets.append(("%d-%d" % (days[i - 1] + 1, days[i]), days[i - 1] + 1, days[i]))
        buckets.append(("%d+" % (days[-1] + 1), days[-1] + 1, None))
        out = {label: {"count": 0, "amount": Decimal("0")} for label, _, _ in buckets}
        for e in entries:
            d = _parse_date(e.get("date"))
            if d is None:
                continue
            age = (today - d).days
            amt = _d(e.get("amount")) or Decimal("0")
            for label, lo, hi in buckets:
                if age >= lo and (hi is None or age <= hi):
                    out[label]["count"] += 1
                    out[label]["amount"] += amt
                    break
        return {"ok": True, "as_of": today.isoformat(),
                "buckets": [{"range": label, "count": v["count"], "amount": _s(v["amount"])}
                            for label, v in out.items()],
                "note": "按分录日期账龄，非严格应收应付口径"}

    def cost_analysis(self, start=None, end=None, group_by="department"):
        ds, de = self._period_dates("month", start, end)
        span = (de - ds).days + 1
        prev_end = ds - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span - 1)
        year_start = date(ds.year - 1, ds.month, ds.day) if not (ds.month == 2 and ds.day == 29) else date(ds.year - 1, 3, 1)
        year_end = date(de.year - 1, de.month, de.day) if not (de.month == 2 and de.day == 29) else date(de.year - 1, 3, 1)

        def agg(a, b):
            q = self.query(start=a.isoformat(), end=b.isoformat(), direction="expense", limit=0)
            by = {}
            for e in q["rows"]:
                key = e.get(group_by) or "未分组"
                by[key] = by.get(key, Decimal("0")) + (_d(e.get("amount")) or Decimal("0"))
            return by, _d(q["total_expense"]) or Decimal("0")

        cur, cur_total = agg(ds, de)
        prev, prev_total = agg(prev_start, prev_end)
        yoy, yoy_total = agg(year_start, year_end)

        def pct(a, b):
            if b == 0:
                return None
            return str(((a - b) / b * 100).quantize(Decimal("0.1")))

        keys = sorted(set(cur) | set(prev) | set(yoy))
        rows = [{"group": k, "current": _s(cur.get(k, Decimal("0"))),
                 "prev_period": _s(prev.get(k, Decimal("0"))),
                 "same_period_last_year": _s(yoy.get(k, Decimal("0"))),
                 "mom_pct": pct(cur.get(k, Decimal("0")), prev.get(k, Decimal("0"))),
                 "yoy_pct": pct(cur.get(k, Decimal("0")), yoy.get(k, Decimal("0")))}
                for k in keys]
        return {"ok": True, "period": "%s ~ %s" % (ds.isoformat(), de.isoformat()),
                "group_by": group_by, "rows": rows,
                "total": {"current": _s(cur_total), "prev_period": _s(prev_total),
                          "same_period_last_year": _s(yoy_total),
                          "mom_pct": pct(cur_total, prev_total),
                          "yoy_pct": pct(cur_total, yoy_total)},
                "note": "基期为 0 时同比/环比记 null，不脑补"}

    def budget_vs_actual(self, budget=None, start=None, end=None):
        if not budget:
            return {"ok": False, "reason": "未提供预算",
                    "manual_steps": ["budget={'市场部': 50000, '研发部': 80000} 按部门给预算额"]}
        ds, de = self._period_dates("month", start, end)
        q = self.query(start=ds.isoformat(), end=de.isoformat(), direction="expense", limit=0)
        actual = {}
        for e in q["rows"]:
            key = e.get("department") or "未分组"
            actual[key] = actual.get(key, Decimal("0")) + (_d(e.get("amount")) or Decimal("0"))
        rows, alerts = [], []
        for dept, b in budget.items():
            b_dec = _d(b) or Decimal("0")
            a = actual.get(dept, Decimal("0"))
            rate = None if b_dec == 0 else str((a / b_dec * 100).quantize(Decimal("0.1")))
            over = a > b_dec
            rows.append({"department": dept, "budget": _s(b_dec), "actual": _s(a),
                         "execution_rate_pct": rate, "over_budget": over,
                         "gap": _s(b_dec - a)})
            if over:
                alerts.append("%s 超支 %s（执行率 %s%%）" % (dept, _s(a - b_dec), rate))
        return {"ok": True, "period": "%s ~ %s" % (ds.isoformat(), de.isoformat()),
                "rows": rows, "alerts": alerts,
                "note": "预算外部门实际支出未列入；执行率>100% 即超支预警"}

    def cash_forecast(self, days=90):
        try:
            days = int(float(str(days)))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "days '%s' 不是天数" % (days,),
                    "manual_steps": ["days 填整数，如 30/90/180"]}
        if not 1 <= days <= 3650:
            return {"ok": False, "reason": "days 须在 1~3650 之间（当前 %d）" % days,
                    "manual_steps": ["超过十年的外推没有参考意义，请缩小区间"]}
        today = _today()
        horizon = today + timedelta(days=days)
        # 用近 90 天日均收支外推——方法朴素，明说局限
        hist_start = today - timedelta(days=90)
        q = self.query(start=hist_start.isoformat(), end=today.isoformat(), limit=0)
        inc = _d(q["total_income"]) or Decimal("0")
        exp = _d(q["total_expense"]) or Decimal("0")
        daily_net = ((inc - exp) / Decimal("90")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        projected = (daily_net * days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return {"ok": True, "as_of": today.isoformat(), "horizon": horizon.isoformat(),
                "days": int(days),
                "daily_net_avg": _s(daily_net),
                "projected_net_cashflow": _s(projected),
                "method": "近90天日均净收支线性外推",
                "limitations": ["不考虑季节性/账期/一次性大额收支",
                                "未纳入已签约未收付的合同现金流",
                                "仅作流动性预警参考"],
                "confidence": "indicative",
                "disclaimer": DISCLAIMER}
