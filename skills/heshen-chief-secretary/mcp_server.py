#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""珅府 MCP Server：把 14 个工具模块暴露为 MCP 工具。

stdio JSON-RPC 协议；stdout 只走协议帧，一切日志走 stderr。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import sys
from pathlib import Path

SERVER_NAME = "heshen-chief-secretary"
# tests/test_reachability.py 拿它和 _meta.json / plugin.json 比对，防止握手版本说假话
SERVER_VERSION = "1.2.2"

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from scripts.logger_util import get_logger, silent_stdout
from scripts import config, store

# 协议帧必须写真实 stdout，所以先把真句柄存下来。
# 改道放在 main() 里而不是导入期：`import mcp_server` 就劫持 sys.stdout，会让
# `python __main__.py check` 的体检报告整篇跑到 stderr，用户
# `v=$(python __main__.py version)` 拿到的是空串——导入不该有这么重的手。
_PROTO_OUT = sys.stdout
log = get_logger("mcp")

from scripts.mail_bridge import MailBridge
from scripts.invoice_collector import InvoiceCollector
from scripts.task_scheduler import TaskScheduler
from scripts.work_journal import WorkJournal
from scripts.doc_reader import DocReader
from scripts.finance_ledger import FinanceLedger
from scripts.audit_toolkit import AuditToolkit
from scripts.tender_toolkit import TenderToolkit
from scripts.team_manager import TeamManager
from scripts.kb_sync import KnowledgeBaseSync
from scripts.document_composer import DocumentComposer
from scripts.meeting_manager import MeetingManager
from scripts.work_analyzer import WorkAnalyzer
from scripts.lifestyle_advisor import LifestyleAdvisor

_mail = MailBridge()
_invoice = InvoiceCollector()
_sched = TaskScheduler()
_journal = WorkJournal()
_doc = DocReader()
_ledger = FinanceLedger()
_audit = AuditToolkit(ledger=_ledger)
_tender = TenderToolkit()
_team = TeamManager()
_kb = KnowledgeBaseSync()
_deck = DocumentComposer()
_meeting = MeetingManager()
_work = WorkAnalyzer(team=_team)
_life = LifestyleAdvisor()


def _obj(props=None, required=None):
    return {"type": "object", "properties": props or {}, "required": required or []}


def _rows(item_props, item_required=None, desc=None):
    """对象数组。不写 items 时客户端只会看到 `array`，多半发一串字符串过来。"""
    items = {"type": "object", "properties": item_props or {}, "required": item_required or []}
    out = {"type": "array", "items": items}
    if desc:
        out["description"] = desc
    return out


TOOLS = [
    {"name": "mail_list_accounts", "description": "列出已配置邮箱账户", "inputSchema": _obj()},
    {"name": "mail_fetch", "description": "收取邮件（按时间/主题/发件人/关键词/未读过滤）", "inputSchema": _obj({"mailbox": {"type": "string"}, "since": {"type": "string"}, "until": {"type": "string"}, "subject_contains": {"type": "string"}, "from_contains": {"type": "string"}, "keyword": {"type": "string"}, "unread_only": {"type": "boolean"}, "limit": {"type": "integer"}, "account": {"type": "string"}})},
    {"name": "mail_search", "description": "跨邮箱检索邮件", "inputSchema": _obj({"keyword": {"type": "string"}, "since": {"type": "string"}, "until": {"type": "string"}, "limit": {"type": "integer"}, "account": {"type": "string"}}, ["keyword"])},
    {"name": "mail_send", "description": "发送正式邮件（未配置 SMTP 时 dry_run 返回草稿）", "inputSchema": _obj({"to": {}, "subject": {"type": "string"}, "body": {"type": "string"}, "cc": {}, "attachments": {"type": "array"}, "html": {"type": "boolean"}, "account": {"type": "string"}}, ["to", "subject", "body"])},
    {"name": "mail_unread_summary", "description": "未读邮件概览与紧急度排序", "inputSchema": _obj({"since_days": {"type": "integer"}, "account": {"type": "string"}})},
    {"name": "mail_download_attachments", "description": "下载指定邮件附件到目录", "inputSchema": _obj({"uid": {"type": "string"}, "dest_dir": {"type": "string"}, "mailbox": {"type": "string"}, "account": {"type": "string"}}, ["uid", "dest_dir"])},
    {"name": "mail_thread", "description": "取整条往来线程（同一主题上下全貌，便于回信前先看清历史）", "inputSchema": _obj({"uid": {"type": "string"}, "mailbox": {"type": "string"}, "account": {"type": "string"}}, ["uid"])},
    {"name": "mail_folders", "description": "列出邮箱文件夹（看归档结构，移动前先确认目标夹存在）", "inputSchema": _obj({"account": {"type": "string"}})},
    {"name": "mail_mark_seen", "description": "把邮件标记为已读（读完销号；未连上邮箱如实失败，不假装已处理）", "inputSchema": _obj({"uid": {"type": "string"}, "mailbox": {"type": "string"}, "account": {"type": "string"}}, ["uid"])},
    {"name": "mail_move", "description": "把邮件移到指定文件夹（归档；目标夹不存在时返回可选夹名）", "inputSchema": _obj({"uid": {"type": "string"}, "dest_mailbox": {"type": "string"}, "account": {"type": "string"}}, ["uid", "dest_mailbox"])},

    {"name": "invoice_scan", "description": "扫描邮箱归集发票/行程单/票据候选", "inputSchema": _obj({"since": {"type": "string"}, "until": {"type": "string"}, "account": {"type": "string"}, "kinds": {"type": "array"}})},
    {"name": "invoice_classify", "description": "判定单个文件/文本的票据类型", "inputSchema": _obj({"filename": {"type": "string"}, "body_text": {"type": "string"}}, ["filename"])},
    {"name": "invoice_extract_fields", "description": "从文本抽取发票结构化字段", "inputSchema": _obj({"text": {"type": "string"}}, ["text"])},
    {"name": "invoice_verify", "description": "发票验真（离线结构校验+可选联网查验）", "inputSchema": _obj({"invoice_code": {"type": "string"}, "invoice_number": {"type": "string"}, "issue_date": {"type": "string"}, "amount": {"type": "string"}, "check_code": {"type": "string"}})},
    {"name": "invoice_build_package", "description": "发票/行程单按日期归档并打 zip 到指定目录", "inputSchema": _obj({"candidates": _rows({"uid": {"type": "string"}, "kind": {"type": "string"}, "label_cn": {"type": "string"}, "date": {"type": "string"}, "saved": {"type": "array"}}, ["kind"], "invoice_scan 返回的候选对象数组"), "output_dir": {"type": "string"}, "period_label": {"type": "string"}, "group_by": {"type": "string"}}, ["candidates", "output_dir"])},
    {"name": "invoice_reimbursable_check", "description": "报销合规检查（缺票/超期/超限/连号/抬头）", "inputSchema": _obj({"candidates": _rows({"kind": {"type": "string"}, "date": {"type": "string"}, "amount": {"type": "number"}, "fields": {"type": "object"}}, ["kind"], "invoice_scan 返回的候选对象数组")}, ["candidates"])},

    {"name": "schedule_add", "description": "新增定时任务（when/cron/interval 三选一）", "inputSchema": _obj({"name": {"type": "string"}, "when": {"type": "string"}, "cron": {"type": "string"}, "interval_minutes": {"type": "integer"}, "action": {"type": "string"}, "payload": {"type": "object"}, "priority": {"type": "string"}, "tags": {"type": "array"}}, ["name"])},
    {"name": "schedule_parse_cron", "description": "解析并人话化 cron 表达式", "inputSchema": _obj({"expr": {"type": "string"}}, ["expr"])},
    {"name": "schedule_next_runs", "description": "未来 N 次触发时刻", "inputSchema": _obj({"task_id": {"type": "string"}, "count": {"type": "integer"}}, ["task_id"])},
    {"name": "schedule_list", "description": "列出定时任务", "inputSchema": _obj({"status": {"type": "string"}})},
    {"name": "schedule_tick", "description": "处理到期任务并生成提醒", "inputSchema": _obj({"now": {"type": "string"}})},
    {"name": "schedule_reminders", "description": "未来窗口内将到点的提醒", "inputSchema": _obj({"window_minutes": {"type": "integer"}})},
    {"name": "schedule_daily_briefing", "description": "当日安排汇总（呈报体）", "inputSchema": _obj({"date": {"type": "string"}})},
    {"name": "schedule_complete", "description": "标记任务完成", "inputSchema": _obj({"task_id": {"type": "string"}}, ["task_id"])},
    {"name": "schedule_remove", "description": "删除任务", "inputSchema": _obj({"task_id": {"type": "string"}}, ["task_id"])},
    {"name": "schedule_update", "description": "修改定时任务（改调度时 cron/when/interval_minutes 恰好选一个）", "inputSchema": _obj({"task_id": {"type": "string"}, "name": {"type": "string"}, "action": {"type": "string"}, "payload": {"type": "object"}, "notify": {"type": "boolean"}, "priority": {"type": "string"}, "due_date": {"type": "string"}, "tags": {"type": "array"}, "repeat": {"type": "boolean"}, "cron": {"type": "string"}, "when": {"type": "string"}, "interval_minutes": {"type": "integer"}}, ["task_id"])},
    {"name": "schedule_get", "description": "查单个任务详情（含下次触发与历史）", "inputSchema": _obj({"task_id": {"type": "string"}}, ["task_id"])},
    {"name": "schedule_pause", "description": "暂停任务（保留配置，tick 时不再触发）", "inputSchema": _obj({"task_id": {"type": "string"}}, ["task_id"])},
    {"name": "schedule_resume", "description": "恢复已暂停的任务", "inputSchema": _obj({"task_id": {"type": "string"}}, ["task_id"])},
    {"name": "schedule_due", "description": "当前到期/逾期任务（不触发执行，只看盘）", "inputSchema": _obj({"now": {"type": "string", "description": "判定时钟，缺省为现在"}, "include_overdue": {"type": "boolean"}})},
    {"name": "schedule_overdue", "description": "逾期未办报告（呈报体，含挂了多久）", "inputSchema": _obj({"now": {"type": "string"}})},
    {"name": "schedule_stats", "description": "任务触发统计（默认近 30 天，看提醒有没有真在跑）", "inputSchema": _obj({"days": {"type": "integer"}})},
    {"name": "schedule_cron_line", "description": "导出可粘贴进 crontab / 外部调度器的行（含本包绝对路径）", "inputSchema": _obj()},
    {"name": "schedule_suggest", "description": "从人话里抽出提醒方案（'每周五下午提醒我交周报'→建议的 cron 与文案，需你确认再建任务）", "inputSchema": _obj({"text": {"type": "string"}}, ["text"])},

    {"name": "journal_log", "description": "记一条工作日志", "inputSchema": _obj({"category": {"type": "string"}, "summary": {"type": "string"}, "detail": {"type": "string"}, "outcome": {"type": "string"}, "related_person": {"type": "string"}, "tags": {"type": "array"}}, ["category", "summary"])},
    {"name": "journal_list", "description": "查询日志", "inputSchema": _obj({"date": {"type": "string"}, "since": {"type": "string"}, "until": {"type": "string"}, "category": {"type": "string"}, "keyword": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "journal_daily_report", "description": "生成日报", "inputSchema": _obj({"date": {"type": "string"}})},
    {"name": "journal_weekly_report", "description": "生成周报", "inputSchema": _obj({"week_of": {"type": "string"}})},
    {"name": "journal_extract_hints", "description": "从文本抽时间承诺与待办", "inputSchema": _obj({"text": {"type": "string"}}, ["text"])},
    {"name": "journal_open_items", "description": "待跟进事项清单", "inputSchema": _obj({"status": {"type": "string"}})},
    {"name": "journal_add_open_item", "description": "手工登记一条待跟进事项（不等日志抽取时用）", "inputSchema": _obj({"text": {"type": "string"}, "due": {"type": "string", "description": "办结时限，如 2026-10-31"}, "owner": {"type": "string"}, "source_event": {"type": "string"}}, ["text"])},
    {"name": "journal_close_item", "description": "销办一条待跟进事项", "inputSchema": _obj({"item_id": {"type": "string"}, "note": {"type": "string"}}, ["item_id"])},
    {"name": "journal_reopen_item", "description": "重新打开已销办事项（写明缘由，便于复盘'承诺反复'）", "inputSchema": _obj({"item_id": {"type": "string"}, "reason": {"type": "string"}}, ["item_id"])},
    {"name": "journal_reopened", "description": "结案后又翻出来的事项清单", "inputSchema": _obj()},
    {"name": "journal_search", "description": "中文关键词检索日志（按标点切词全命中才算，返回带省略号的上下文片段）", "inputSchema": _obj({"keyword": {"type": "string"}, "since": {"type": "string"}, "until": {"type": "string"}, "limit": {"type": "integer"}}, ["keyword"])},
    {"name": "journal_monthly_report", "description": "生成月报", "inputSchema": _obj({"month": {"type": "string", "description": "锚点月 YYYY-MM，缺省为当月"}})},
    {"name": "journal_summary", "description": "呈报体总结：干了什么/结果/遗留/需拍板（区间可指定，默认近 7 天）", "inputSchema": _obj({"since": {"type": "string"}, "until": {"type": "string"}, "audience": {"type": "string", "description": "读者口径，默认'领导'"}})},
    {"name": "journal_todolist", "description": "从日志生成当日待办（未了事项+时间承诺，逾期标记）", "inputSchema": _obj({"date": {"type": "string"}})},
    {"name": "journal_stats", "description": "日志记录统计（默认近 30 天，看记了多少、哪些类别在漏）", "inputSchema": _obj({"days": {"type": "integer"}})},
    {"name": "journal_export", "description": "导出日志为 CSV/Markdown 文本（区间可选）", "inputSchema": _obj({"format": {"type": "string"}, "since": {"type": "string"}, "until": {"type": "string"}})},

    {"name": "doc_read", "description": "读取 PDF/Word/PPT/txt/md/csv/eml 文本与结构", "inputSchema": _obj({"path": {"type": "string"}, "max_pages": {"type": "integer"}}, ["path"])},
    {"name": "doc_decode", "description": "解读文档：要点汇总/提纲/事实/风险", "inputSchema": _obj({"path": {"type": "string"}, "mode": {"type": "string"}, "max_points": {"type": "integer"}, "focus": {"type": "string"}}, ["path"])},
    {"name": "doc_to_memo", "description": "把文档转成一页呈报体备忘", "inputSchema": _obj({"path": {"type": "string"}, "audience": {"type": "string"}, "focus": {"type": "string"}}, ["path"])},
    {"name": "doc_diff", "description": "两份文档段落级差异", "inputSchema": _obj({"path_a": {"type": "string"}, "path_b": {"type": "string"}, "text_a": {"type": "string"}, "text_b": {"type": "string"}})},
    {"name": "doc_numbers", "description": "从正文抽数字并带前后文（核对口径用；文本先用 doc_read 取）", "inputSchema": _obj({"text": {"type": "string"}, "with_context": {"type": "boolean"}}, ["text"])},
    {"name": "doc_contacts", "description": "从正文抽电话/邮箱/联系人线索（汇总通讯录或回访名单用）", "inputSchema": _obj({"text": {"type": "string"}}, ["text"])},
    {"name": "doc_tables", "description": "抽取文档中的表格（docx/pptx 表格与 Markdown 管道表）", "inputSchema": _obj({"path": {"type": "string"}}, ["path"])},
    {"name": "doc_estimate_pages", "description": "按字数与行距估算打印页数（排版前摸底，实际以导出为准）", "inputSchema": _obj({"path": {"type": "string"}}, ["path"])},
    {"name": "doc_summarize_many", "description": "一摞文件的批量概览（按类型分组、总字数、逐文件要点）", "inputSchema": _obj({"paths": {"type": "array", "items": {"type": "string"}}, "group_by": {"type": "string"}, "max_files": {"type": "integer"}}, ["paths"])},
    {"name": "doc_compare_many", "description": "多份文档并排对比（逐文件出要点与关键词，便于横向看差异）", "inputSchema": _obj({"paths": {"type": "array", "items": {"type": "string"}}, "dimensions": {"type": "array", "items": {"type": "string"}, "description": "对比维度：title/chars/numbers/keywords，留空全比"}}, ["paths"])},

    {"name": "ledger_add_account", "description": "新增会计科目", "inputSchema": _obj({"name": {"type": "string"}, "kind": {"type": "string"}, "code": {"type": "string"}, "tax_rate": {"type": "number"}}, ["name"])},
    {"name": "ledger_record", "description": "录入一笔账", "inputSchema": _obj({"date": {"type": "string"}, "account": {"type": "string"}, "amount": {"type": "string"}, "direction": {"type": "string", "description": "income 或 expense；不填则按科目性质自动判定（收入类科目记 income）"}, "counterparty": {"type": "string"}, "category": {"type": "string"}, "voucher_no": {"type": "string"}, "invoice_no": {"type": "string"}, "invoice_date": {"type": "string", "description": "开票日期（跨期入账审计要它，与 date 记账日期可以不同）"}, "description": {"type": "string"}, "department": {"type": "string"}}, ["date", "account", "amount"])},
    {"name": "ledger_query", "description": "查询分录", "inputSchema": _obj({"start": {"type": "string"}, "end": {"type": "string"}, "account": {"type": "string"}, "department": {"type": "string"}, "keyword": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "ledger_statement", "description": "科目余额表与损益汇总", "inputSchema": _obj({"period": {"type": "string", "description": "期间：2026-06 / 2026Q2 / 本月 / 近30天 / 2026-06-01~2026-06-30，或粒度词 month|quarter|year|week"}, "month": {"type": "string", "description": "粒度词的锚点月份 YYYY-MM，如 period=quarter & month=2026-05 取二季度"}})},
    {"name": "ledger_reconcile", "description": "账银对账", "inputSchema": _obj({"bank_statement_text": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}})},
    {"name": "ledger_tax_summary", "description": "报税测算草稿（增值税/企税/个税/印花税）", "inputSchema": _obj({"period": {"type": "string", "description": "期间：2026-06 / 2026Q2 / 本月，或粒度词 month|quarter|year"}, "start": {"type": "string"}, "end": {"type": "string"}})},
    {"name": "ledger_tax_calendar", "description": "申报期限表", "inputSchema": _obj({"year": {"type": "integer"}, "month": {"type": "integer"}})},
    {"name": "ledger_export", "description": "导出账目 CSV/Markdown（返回文本）", "inputSchema": _obj({"format": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}, "scope": {"type": "string"}})},
    {"name": "ledger_export_path", "description": "把导出内容直接落盘到用户指定文件（拒写专家包目录）", "inputSchema": _obj({"path": {"type": "string", "description": "包外绝对路径，如 D:/导出/流水.csv"}, "format": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}, "scope": {"type": "string", "description": "entries|accounts|statement"}}, ["path"])},
    {"name": "ledger_accounts", "description": "列出会计科目", "inputSchema": _obj({"kind": {"type": "string", "description": "asset|liability|equity|income|expense，不填返回全部"}})},
    {"name": "ledger_find_account", "description": "按名称或编码查科目；模糊命中多个时返回 candidates，不替你猜", "inputSchema": _obj({"name_or_code": {"type": "string", "description": "科目名或编码，如 办公费 / 5001"}}, ["name_or_code"])},
    {"name": "ledger_record_many", "description": "批量录入分录（逐行给失败原因，不静默丢行）", "inputSchema": _obj({"rows": _rows({"date": {"type": "string"}, "account": {"type": "string"}, "amount": {"type": "string"}, "direction": {"type": "string"}, "counterparty": {"type": "string"}, "voucher_no": {"type": "string"}, "invoice_no": {"type": "string"}, "invoice_date": {"type": "string"}, "description": {"type": "string"}, "department": {"type": "string"}}, ["date", "account", "amount"], "分录对象数组，字段同 ledger_record")}, ["rows"])},
    {"name": "ledger_import_csv", "description": "导入 CSV/银行流水（自动猜列名，猜不准用 column_map 显式映射）", "inputSchema": _obj({"text_or_path": {"type": "string", "description": "CSV 正文或本地文件路径"}, "column_map": {"type": "object", "description": "逻辑列→实际列名，如 {'date':'交易日期','income':'贷方发生额','expense':'借方发生额'}"}}, ["text_or_path"])},
    {"name": "ledger_cash_forecast", "description": "未来 N 天净现金流外推（近 90 天日均，仅作流动性预警参考）", "inputSchema": _obj({"days": {"type": "integer", "description": "外推天数 1~3650，默认 90"}})},
    {"name": "ledger_aging", "description": "应收/应付账龄分桶（按分录日期距今天数，默认 30/60/90/180）", "inputSchema": _obj({"rows": _rows({"date": {"type": "string"}, "account": {"type": "string"}, "amount": {"type": "string"}, "direction": {"type": "string"}, "counterparty": {"type": "string"}, "description": {"type": "string"}}, None, "分录对象数组；不传则自动从账面取"), "days": {"type": "array", "items": {"type": "integer"}, "description": "分桶天数，如 [30, 60, 90, 180]"}})},
    {"name": "ledger_budget_vs_actual", "description": "预算与实际支出对比（预算由你给，缺预算如实报，不替你编定额）", "inputSchema": _obj({"budget": {"type": "object", "description": "科目或部门→预算金额，如 {'办公费': 5000, '差旅费': 20000}"}, "start": {"type": "string"}, "end": {"type": "string"}})},
    {"name": "ledger_cost_analysis", "description": "成本结构分析（默认按部门分组，占比与集中度）", "inputSchema": _obj({"start": {"type": "string"}, "end": {"type": "string"}, "group_by": {"type": "string", "description": "分组维度：department|category|account"}})},

    {"name": "audit_run", "description": "运行审计规则引擎", "inputSchema": _obj({"start": {"type": "string"}, "end": {"type": "string"}, "entries": _rows({"date": {"type": "string"}, "summary": {"type": "string"}, "amount": {"type": "number"}, "counterparty": {"type": "string"}, "account": {"type": "string"}}, None, "账务分录对象数组；不传则自动从 ledger 取"), "invoices": _rows({"date": {"type": "string"}, "amount": {"type": "number"}, "invoice_no": {"type": "string"}, "seller": {"type": "string"}}, None, "发票对象数组"), "standards": {"type": "object"}})},
    {"name": "audit_report", "description": "生成审计报告", "inputSchema": _obj({"start": {"type": "string"}, "end": {"type": "string"}, "findings": _rows({"rule_id": {"type": "string"}, "rule": {"type": "string"}, "severity": {"type": "string"}, "amount_at_risk": {"type": "string"}, "why": {"type": "string"}, "action": {"type": "string"}}, None, "audit_run 返回的 findings 原样传入"), "audience": {"type": "string"}})},
    {"name": "audit_checklist", "description": "审计检查表", "inputSchema": _obj({"scenario": {"type": "string"}})},
    {"name": "audit_schedule", "description": "生成定期审计的调度配置", "inputSchema": _obj({"period": {"type": "string"}, "day": {"type": "integer"}})},
    {"name": "audit_cross_check", "description": "两份数据按关键字段互查（发票↔流水、台账↔报表；只给差异，不下结论）", "inputSchema": _obj({"a_source": _rows({"invoice_no": {"type": "string"}, "amount": {"type": "string"}, "date": {"type": "string"}}, None, "A 侧数据对象数组"), "b_source": _rows({"invoice_no": {"type": "string"}, "amount": {"type": "string"}, "date": {"type": "string"}}, None, "B 侧数据对象数组"), "key_fields": {"type": "array", "items": {"type": "string"}, "description": "匹配键，如 ['invoice_no'] 或 ['date','amount']"}}, ["a_source", "b_source", "key_fields"])},
    {"name": "audit_evidence_chain", "description": "某条审计发现要哪些证据、当前缺什么（留痕清单，不替证据存在背书）", "inputSchema": _obj({"finding_id": {"type": "string"}})},
    {"name": "audit_recheck", "description": "上期发现 vs 本期数据复核整改闭环（已整改/仍存在/数据不足三态，缺数据不判通过）", "inputSchema": _obj({"previous_findings": _rows({"rule_id": {"type": "string"}, "rule": {"type": "string"}, "amount_at_risk": {"type": "string"}}, None, "上期 audit_run 的 findings"), "new_entries": _rows({"date": {"type": "string"}, "amount": {"type": "string"}, "summary": {"type": "string"}}, None, "本期分录对象数组")}, ["previous_findings", "new_entries"])},

    {"name": "tender_analyze", "description": "解析招标文件（项目/资格/技术/商务/评分/废标）", "inputSchema": _obj({"text_or_path": {"type": "string"}}, ["text_or_path"])},
    {"name": "tender_checklist", "description": "招标要求拆成可勾选清单", "inputSchema": _obj({"tender_text": {"type": "string"}})},
    {"name": "tender_draft_response", "description": "生成投标响应框架", "inputSchema": _obj({"tender": {"type": "object", "description": "tender_analyze 的返回值"}, "ours": {"type": "object", "description": "我方要素：名称/资质/业绩/报价/工期"}}, ["tender", "ours"])},
    {"name": "tender_consistency_check", "description": "投标响应与招标要求一致性合对", "inputSchema": _obj({"tender": {"type": "object", "description": "tender_analyze 的返回值"}, "response_text": {"type": "string", "description": "投标响应正文"}}, ["tender", "response_text"])},
    {"name": "tender_score_bids", "description": "自动评分筛标（综合评分/最低价/性价比）", "inputSchema": _obj({"bids": _rows({"bidder": {"type": "string"}, "price": {"type": "number"}, "scores": {"type": "object"}, "qualification": {"type": "object"}}, ["bidder"]), "criteria": _rows({"item": {"type": "string"}, "max_score": {"type": "number"}, "weight": {"type": "number"}, "note": {"type": "string"}}, ["item"], "max_score 即该项分值；得分超上限按上限截断并标记需复核"), "scoring_method": {"type": "string"}, "price_formula": {"type": "string"}}, ["bids", "criteria"])},
    {"name": "tender_export_forms", "description": "导出投标常用格式文件", "inputSchema": _obj({"form_set": {"type": "string"}})},
    {"name": "tender_collect_materials", "description": "材料归集：清单 vs 已有 → 缺件、承办口与提前量（接 tender_checklist 的产物）", "inputSchema": _obj({"checklist": {"type": "object", "description": "tender_checklist 的返回值或 items 数组"}, "available": {"type": "array", "items": {"type": "string"}, "description": "已备齐的材料名，逐条写 evidence_needed 的原文"}}, ["checklist"])},
    {"name": "tender_evaluate_qualification", "description": "资格性逐条判定：符合/不符合/材料未体现（只看你给的材料，不推断）", "inputSchema": _obj({"bidder": _rows({"name": {"type": "string"}, "evidence": {"type": "string", "description": "资质与业绩材料原文摘录"}}, ["name"], "投标人对象"), "requirements": {"type": "array", "description": "资格要求条目（字符串数组或 tender_analyze 的 qualification）"}}, ["bidder", "requirements"])},
    {"name": "tender_bid_review", "description": "讲标自查：从评分数据里指出失分项与可能被追问处（无评分数据时只给待补清单，不编弱点）", "inputSchema": _obj({"bidder": {"type": "string"}, "scoring": {"type": ["array", "object"], "items": {"type": "object", "properties": {"criterion": {"type": "string"}, "score": {"type": "number"}, "max_score": {"type": "number"}}, "required": ["criterion"]}, "description": "tender_score_bids 排名里我方那一条（含 breakdown[]）整包传入，或直接传 breakdown 数组"}}, ["bidder"])},
    {"name": "tender_win_loss_review", "description": "开标复盘：按各项得分算清差在哪一项、差多少（缺评分明细就如实说算不出）", "inputSchema": _obj({"bids": _rows({"bidder": {"type": "string"}, "total": {"type": "number"}, "scores": {"type": "object"}}, ["bidder"], "各投标人评分对象数组"), "our_bidder": {"type": "string", "description": "我方投标人名；不填则按排名第一当作对照并在输出里说明"}}, ["bids"])},

    {"name": "team_upsert_member", "description": "建档/更新团队成员", "inputSchema": _obj({"name": {"type": "string"}, "role": {"type": "string"}, "department": {"type": "string"}, "manager": {"type": "string"}, "skills": {"type": "array"}}, ["name"])},
    {"name": "team_list", "description": "列出成员", "inputSchema": _obj({"department": {"type": "string"}, "status": {"type": "string"}})},
    {"name": "team_org_tree", "description": "汇报关系树", "inputSchema": _obj()},
    {"name": "team_log_workload", "description": "记录工作量", "inputSchema": _obj({"member": {"type": "string"}, "task": {"type": "string"}, "hours": {"type": "number"}, "status": {"type": "string"}, "complexity": {"type": "number"}}, ["member", "task"])},
    {"name": "team_workload_analysis", "description": "工作量分析与均衡建议", "inputSchema": _obj({"start": {"type": "string"}, "end": {"type": "string"}, "department": {"type": "string"}})},
    {"name": "team_record_interaction", "description": "记录对上/平级/对下沟通", "inputSchema": _obj({"direction": {"type": "string"}, "counterpart": {"type": "string"}, "topic": {"type": "string"}, "summary": {"type": "string"}, "channel": {"type": "string"}}, ["direction", "counterpart"])},
    {"name": "team_relationship_map", "description": "关键干系人图谱", "inputSchema": _obj()},
    {"name": "team_escalation_draft", "description": "生成催办/协调正式函件骨架", "inputSchema": _obj({"counterpart": {"type": "string"}, "issue": {"type": "string"}, "ask": {"type": "string"}}, ["counterpart", "issue", "ask"])},
    {"name": "team_performance_cycle", "description": "建考核周期（criteria + 权重，只搭框架不定结论）", "inputSchema": _obj({"name": {"type": "string"}, "period": {"type": "string", "description": "期间，如 2026H1 / 2026Q3 / 2026 年度"}, "members": {"type": "array", "items": {"type": "string"}}, "criteria": {"type": "array", "items": {"type": "string"}, "description": "考核项，如 ['业绩','协作','学习']"}, "weights": {"type": "object", "description": "考核项→权重数字，如 {'业绩':0.7,'协作':0.3}"}}, ["name", "period"])},
    {"name": "team_rate_member", "description": "给单个成员录入分项评分（缺项不计入总分，不猜分）", "inputSchema": _obj({"cycle": {"type": "string", "description": "cycle_id 或周期名称"}, "member": {"type": "string"}, "scores": {"type": "object", "description": "考核项→分值（分制自定，报告按最高分推断折算）"}, "evidence": {"type": "string"}, "comments": {"type": "string"}}, ["cycle", "member"])},
    {"name": "team_assessment_report", "description": "考核结果汇总：排名/分布/面谈要点（建议件，需校准会确认）", "inputSchema": _obj({"cycle": {"type": "string"}}, ["cycle"])},
    {"name": "team_new_requisition", "description": "建招聘需求单（含受保护特征条款会被标记提醒）", "inputSchema": _obj({"title": {"type": "string"}, "department": {"type": "string"}, "headcount": {"type": "integer"}, "must_have": {"type": "array", "items": {"type": "string"}}, "nice_to_have": {"type": "array", "items": {"type": "string"}}, "budget_range": {"type": "string"}, "reason": {"type": "string"}}, ["title", "department"])},
    {"name": "team_generate_jd", "description": "由需求单生成岗位 JD（自动剔除歧视性条款并说明）", "inputSchema": _obj({"requisition_id": {"type": "string", "description": "需求单 id 或岗位名称"}}, ["requisition_id"])},
    {"name": "team_screen_resumes", "description": "简历初筛：按硬性要求逐条判 符合/不符合/未体现（关键词命中≠胜任）", "inputSchema": _obj({"candidates": _rows({"name": {"type": "string"}, "evidence": {"type": "string", "description": "简历要点或原文摘录"}}, ["name"], "候选人对象数组"), "requisition_id": {"type": "string"}}, ["candidates", "requisition_id"])},
    {"name": "team_interview_questions", "description": "面试问题模块（可按初筛缺口聚焦）", "inputSchema": _obj({"requisition_id": {"type": "string", "description": "需求单 id 或岗位名称"}, "focus": {"type": "array", "items": {"type": "string"}}}, ["requisition_id"])},
    {"name": "team_communication_log", "description": "沟通台账查询：按方向/对象/时间窗筛（对上、平级、对下分开看）", "inputSchema": _obj({"direction": {"type": "string"}, "counterpart": {"type": "string"}, "since": {"type": "string", "description": "起始日期，如 2026-10-01"}, "until": {"type": "string", "description": "截止日期（含当天）"}})},
    {"name": "team_get_member", "description": "查单个成员档案详情（姓名模糊命中多个时返回候选，不替你猜）", "inputSchema": _obj({"name": {"type": "string"}}, ["name"])},
    {"name": "team_one_on_one", "description": "记一次 1v1（话题/纪要/双方约定），约定项随后可用 team_pending_followups 督办", "inputSchema": _obj({"member": {"type": "string"}, "topics": {"type": "array", "items": {"type": "string"}}, "notes": {"type": "string"}, "agreements": {"type": "array", "description": "双方约定事项，字符串或 {text,done}"}}, ["member"])},
    {"name": "team_pending_followups", "description": "1v1 承诺未兑清单（谁欠什么、从何时起，谈话时有据可依）", "inputSchema": _obj({"member": {"type": "string"}})},
    {"name": "team_health", "description": "团队体检信号：负荷集中、承诺未兑、沟通情绪信号（只提示不评判，处置需人工确认）", "inputSchema": _obj({"department": {"type": "string"}})},
    {"name": "team_headcount_plan", "description": "编制与人力成本粗算（人均成本取环境变量或默认值并声明假设，正式预算以财务口径为准）", "inputSchema": _obj({"department": {"type": "string"}, "horizon_months": {"type": "integer"}})},
    {"name": "team_schedule_interview", "description": "面试安排登记（写入面试台账，并提示同步日历与会议室；不自动占用日程）", "inputSchema": _obj({"candidate": {"type": "string"}, "requisition_id": {"type": "string"}, "when": {"type": "string", "description": "面试时间，如 2026-10-08 14:00"}, "interviewers": {"type": "array", "items": {"type": "string"}}}, ["candidate", "requisition_id"])},
    {"name": "team_onboarding_checklist", "description": "入职准备清单（材料/账号/设备/导师/首月节点；逐项确认，完成状态需人工登记）", "inputSchema": _obj({"member_id": {"type": "string"}}, ["member_id"])},
    {"name": "team_offer_decision", "description": "录用建议：按评估分排序给建议，附复核提醒（决定权与签字权归用人部门与 HR）", "inputSchema": _obj({"requisition_id": {"type": "string"}, "evaluations": _rows({"candidate": {"type": "string"}, "score": {"type": "number"}, "note": {"type": "string"}}, ["candidate"], "候选人评估对象数组")}, ["requisition_id", "evaluations"])},

    {"name": "kb_targets", "description": "列出知识库目标及配置状态", "inputSchema": _obj()},
    {"name": "kb_push", "description": "把内容写入知识库（Obsidian/Dify/ima/本地）", "inputSchema": _obj({"content": {"type": "string"}, "path": {"type": "string"}, "target": {"type": "string"}, "title": {"type": "string"}, "tags": {"type": "array"}})},
    {"name": "kb_pull", "description": "从知识库检索读回", "inputSchema": _obj({"query": {"type": "string"}, "target": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "kb_search_local", "description": "本地全文检索兜底", "inputSchema": _obj({"query": {"type": "string"}, "root": {"type": "string"}, "limit": {"type": "integer"}}, ["query"])},
    {"name": "kb_report", "description": "知识库自检报告", "inputSchema": _obj()},
    {"name": "kb_export_notes", "description": "把本次工作产出整理成带出处/时间/口径的知识条目，推给所有已配置目标", "inputSchema": _obj({"topic": {"type": "string"}, "body": {"type": "string"}, "refs": {"type": "array", "items": {"type": "string"}}}, ["topic", "body"])},
    {"name": "kb_sync_dir", "description": "整目录批量入库（默认 dry_run 只出计划不落盘，确认无误再 dry_run=false）", "inputSchema": _obj({"src_dir": {"type": "string"}, "target": {"type": "string"}, "pattern": {"type": "string"}, "recursive": {"type": "boolean"}, "dry_run": {"type": "boolean"}}, ["src_dir", "target"])},

    {"name": "deck_outline", "description": "生成汇报 PPT 提纲", "inputSchema": _obj({"topic": {"type": "string"}, "brief": {"type": "string"}, "audience": {"type": "string"}, "purpose": {"type": "string"}, "pages": {"type": "integer"}}, ["topic"])},
    {"name": "deck_html", "description": "生成自包含 HTML 幻灯片", "inputSchema": _obj({"outline": {"type": "object", "description": "deck_outline 的返回值，含 slides[]"}, "theme": {"type": "string"}}, ["outline"])},
    {"name": "deck_chart", "description": "生成 SVG 图表（柱状/折线/饼/雷达/瀑布/进度条/堆叠柱）", "inputSchema": _obj({"chart_spec": {"type": "object"}}, ["chart_spec"])},
    {"name": "deck_compose", "description": "生成公文/通知/公告/请示/报告/纪要/讲话稿/函/党建材料正文骨架", "inputSchema": _obj({"kind": {"type": "string"}, "brief": {"type": "object"}}, ["kind", "brief"])},
    {"name": "deck_proofread", "description": "文稿体检（错别字/长句/虚词/绝对化用词/数字用法）", "inputSchema": _obj({"text": {"type": "string"}, "style": {"type": "string"}}, ["text"])},
    {"name": "deck_markdown", "description": "提纲转 Markdown 幻灯片文本（可粘进 Marp/Typora 导出）", "inputSchema": _obj({"outline": {"type": "object", "description": "deck_outline 的返回值，含 slides[]"}}, ["outline"])},
    {"name": "deck_docx", "description": "Markdown → 公文 Word（标准库直写 OOXML，无需第三方库；只写用户目录）", "inputSchema": _obj({"md_text": {"type": "string"}, "output_path": {"type": "string", "description": "包外绝对路径，如 D:/文稿/通知.docx"}, "title": {"type": "string"}}, ["md_text", "output_path"])},
    {"name": "deck_pptx", "description": "提纲 → 真 .pptx（装有 python-pptx 时）；缺库自动降级为 HTML 兜底文件", "inputSchema": _obj({"outline": {"type": "object", "description": "deck_outline 的返回值"}, "output_path": {"type": "string", "description": "包外绝对路径，如 D:/演示/汇报.pptx"}, "theme": {"type": "string"}, "fonts": {"type": "object"}}, ["outline", "output_path"])},
    {"name": "deck_speaking_time", "description": "讲稿时长核算（中文按字、英文按词，默认 200 字/分；用于卡议程时间）", "inputSchema": _obj({"text": {"type": "string"}, "wpm": {"type": "integer"}}, ["text"])},
    {"name": "deck_word_cloud", "description": "词频统计（中文 2-4 字滑窗 + 英文单词），可直接喂词云或看文稿用词集中度", "inputSchema": _obj({"text": {"type": "string"}, "top": {"type": "integer"}}, ["text"])},

    {"name": "meeting_plan", "description": "会议预定：校验要素、查冲突、给时段建议、出通知草稿（confirm=True 才登记）", "inputSchema": _obj({"topic": {"type": "string"}, "start": {"type": "string"}, "duration_min": {"type": "integer"}, "attendees": {"type": "array"}, "room": {"type": "string"}, "organizer": {"type": "string"}, "purpose": {"type": "string"}, "agenda": {"type": "array"}, "materials": {"type": "array"}, "confirm": {"type": "boolean"}}, ["topic"])},
    {"name": "meeting_suggest_slots", "description": "按参会人/会议室空闲给出可选时段", "inputSchema": _obj({"attendees": {"type": "array"}, "room": {"type": "string"}, "duration_min": {"type": "integer"}, "work_start": {"type": "string"}, "work_end": {"type": "string"}, "days": {"type": "integer"}, "count": {"type": "integer"}})},
    {"name": "meeting_invite_draft", "description": "生成正式会议通知正文", "inputSchema": _obj({"meeting_id": {"type": "string"}, "extra_note": {"type": "string"}, "tone": {"type": "string"}})},
    {"name": "meeting_list", "description": "会议列表（upcoming/today/week/past/open_minutes）", "inputSchema": _obj({"scope": {"type": "string"}, "person": {"type": "string"}, "keyword": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "meeting_get", "description": "查看单场会议详情", "inputSchema": _obj({"meeting_id": {"type": "string"}}, ["meeting_id"])},
    {"name": "meeting_update", "description": "修改会议要素或改期（改期自动复检冲突）", "inputSchema": _obj({"meeting_id": {"type": "string"}, "topic": {"type": "string"}, "start": {"type": "string"}, "duration_min": {"type": "integer"}, "room": {"type": "string"}, "attendees": {"type": "array"}, "agenda": {"type": "array"}, "status": {"type": "string"}}, ["meeting_id"])},
    {"name": "meeting_confirm", "description": "确认会议并登记回执人员", "inputSchema": _obj({"meeting_id": {"type": "string"}, "attendees_confirmed": {"type": "array"}}, ["meeting_id"])},
    {"name": "meeting_cancel", "description": "取消会议并生成取消通知", "inputSchema": _obj({"meeting_id": {"type": "string"}, "reason": {"type": "string"}, "notify": {"type": "string"}}, ["meeting_id"])},
    {"name": "meeting_agenda", "description": "生成时间盒议程", "inputSchema": _obj({"topic": {"type": "string"}, "duration_min": {"type": "integer"}, "items": {"type": "array"}, "purposes": {"type": "array"}, "attendees": {"type": "array"}, "save_to": {"type": "string"}}, ["topic"])},
    {"name": "meeting_host_script", "description": "生成主持词与控场提示（仅口头使用）", "inputSchema": _obj({"meeting_id": {"type": "string"}, "topic": {"type": "string"}, "organizer": {"type": "string"}, "opening_note": {"type": "string"}})},
    {"name": "meeting_extract", "description": "从会议转写文本抽决议/行动项/发言人（需人工确认）", "inputSchema": _obj({"transcript": {"type": "string"}, "meeting_id": {"type": "string"}, "attendees": {"type": "array"}, "base_date": {"type": "string"}, "speaker_hints": {"type": "array"}}, ["transcript"])},
    {"name": "meeting_draft_minutes", "description": "生成正式《会议纪要》全文", "inputSchema": _obj({"meeting_id": {"type": "string"}, "topic": {"type": "string"}, "start": {"type": "string"}, "room": {"type": "string"}, "organizer": {"type": "string"}, "attendees": {"type": "array"}, "absent": {"type": "array"}, "recorder": {"type": "string"}, "decisions": {"type": "array"}, "discussion": {"type": "array"}, "action_items": {"type": "array"}, "summary": {"type": "string"}, "save": {"type": "boolean"}})},
    {"name": "meeting_minutes_template", "description": "空白纪要模板", "inputSchema": _obj({"topic": {"type": "string"}, "style": {"type": "string"}})},
    {"name": "meeting_attach_actions", "description": "把确认后的决议与行动项落到会议记录", "inputSchema": _obj({"meeting_id": {"type": "string"}, "actions": {"type": "array"}, "decisions": {"type": "array"}, "replace": {"type": "boolean"}}, ["meeting_id"])},
    {"name": "meeting_update_action", "description": "更新单条行动项状态/责任人/时限", "inputSchema": _obj({"meeting_id": {"type": "string"}, "action_id": {"type": "string"}, "status": {"type": "string"}, "owner": {"type": "string"}, "due": {"type": "string"}, "note": {"type": "string"}}, ["meeting_id", "action_id"])},
    {"name": "meeting_actions", "description": "跨会议行动项台账（含逾期识别）", "inputSchema": _obj({"meeting_id": {"type": "string"}, "owner": {"type": "string"}, "status": {"type": "string"}, "overdue_only": {"type": "boolean"}, "limit": {"type": "integer"}})},
    {"name": "meeting_followup_report", "description": "决议落实情况汇总（可呈报正文）", "inputSchema": _obj({"meeting_id": {"type": "string"}, "as_of": {"type": "string"}, "audience": {"type": "string"}})},
    {"name": "meeting_export", "description": "导出纪要/任务分工表到指定目录（md/txt/csv）", "inputSchema": _obj({"meeting_id": {"type": "string"}, "output_dir": {"type": "string"}, "format": {"type": "string"}, "include_actions": {"type": "boolean"}}, ["meeting_id", "output_dir"])},
    {"name": "meeting_room_book", "description": "维护会议室台账", "inputSchema": _obj({"room": {"type": "string"}, "headcount": {"type": "integer"}, "equipment": {"type": "array"}, "update": {"type": "boolean"}})},
    {"name": "meeting_room_pick", "description": "按人数与设备需求匹配会议室", "inputSchema": _obj({"headcount": {"type": "integer"}, "room": {"type": "string"}, "equipment": {"type": "array"}})},
    {"name": "meeting_recurring", "description": "生成周期例会安排建议与 cron", "inputSchema": _obj({"topic": {"type": "string"}, "weekday": {"type": "string"}, "hour": {"type": "integer"}, "minute": {"type": "integer"}, "duration_min": {"type": "integer"}, "attendees": {"type": "array"}, "room": {"type": "string"}, "organizer": {"type": "string"}, "weeks": {"type": "integer"}}, ["topic"])},

    {"name": "work_classify", "description": "识别事项类型与重要紧急四象限", "inputSchema": _obj({"text": {"type": "string"}}, ["text"])},
    {"name": "work_decompose", "description": "把交办事项拆成工作包（步骤/依赖/风险/验收/里程碑）", "inputSchema": _obj({"task": {"type": "string"}, "objectives": {"type": "array"}, "deadline": {"type": "string"}, "constraints": {"type": "array"}, "stakeholders": {"type": "array"}, "granularity": {"type": "string"}}, ["task"])},
    {"name": "work_prioritize", "description": "多事项排序与容量分配（weighted/eat_the_frog/cost_first）", "inputSchema": _obj({"items": {"type": "array"}, "capacity_hours": {"type": "number"}, "mode": {"type": "string"}}, ["items"])},
    {"name": "work_delegate_advice", "description": "授权判断：自办/授权/延后，含控制点", "inputSchema": _obj({"task": {"type": "string"}, "my_hours_left": {"type": "number"}, "team_available": {"type": "integer"}}, ["task"])},
    {"name": "work_assign", "description": "给下属布置工作：生成任务交办单并登记跟踪", "inputSchema": _obj({"task": {"type": "string"}, "assignee": {"type": "string"}, "due": {"type": "string"}, "brief": {"type": "string"}, "acceptance": {"type": "array"}, "checkpoints": {"type": "array"}, "priority": {"type": "string"}, "owner": {"type": "string"}, "estimated_hours": {"type": "number"}, "notify": {"type": "boolean"}, "record": {"type": "boolean"}}, ["task", "assignee"])},
    {"name": "work_ticket", "description": "单独生成/重生成任务交办单文本", "inputSchema": _obj({"task_id": {"type": "string"}, "style": {"type": "string"}})},
    {"name": "work_select_assignee", "description": "按匹配度/在办负荷/完成质量推荐承办人（仅建议）", "inputSchema": _obj({"task": {"type": "string"}, "candidates": {"type": "array"}, "department": {"type": "string"}, "weights": {"type": "object"}, "exclude": {"type": "array"}}, ["task"])},
    {"name": "work_track", "description": "在办任务台账与逾期识别", "inputSchema": _obj({"assignee": {"type": "string"}, "status": {"type": "string"}, "keyword": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "work_load_board", "description": "承办人负荷看板（布置工作前先看盘子）", "inputSchema": _obj({"department": {"type": "string"}})},
    {"name": "work_update", "description": "更新任务状态/进度/时限/验收标准", "inputSchema": _obj({"task_id": {"type": "string"}, "status": {"type": "string"}, "progress": {"type": "integer"}, "due": {"type": "string"}, "assignee": {"type": "string"}, "acceptance": {"type": "array"}, "note": {"type": "string"}}, ["task_id"])},
    {"name": "work_chase_text", "description": "催办话术（提醒/严肃），严肃口径需人工确认", "inputSchema": _obj({"task_id": {"type": "string"}, "tone": {"type": "string"}, "channel": {"type": "string"}}, ["task_id"])},
    {"name": "work_review", "description": "按验收标准逐条验收，不做主观评价", "inputSchema": _obj({"task_id": {"type": "string"}, "outcome": {"type": "string"}, "criteria_results": {"type": "object"}, "quality_score": {"type": "number"}}, ["task_id"])},
    {"name": "work_retrospective", "description": "工作复盘：目标—结果—偏差—改进", "inputSchema": _obj({"task_id": {"type": "string"}, "period_days": {"type": "integer"}, "audience": {"type": "string"}})},
    {"name": "work_daily_plan", "description": "当日工作安排（会议+任务+容量）", "inputSchema": _obj({"date": {"type": "string"}, "capacity_hours": {"type": "number"}, "include_meetings": {"type": "boolean"}})},

    {"name": "life_mortgage", "description": "房贷月供与利息测算（等额本息/等额本金/提前还款）", "inputSchema": _obj({"principal": {"type": "number"}, "home_price": {"type": "number"}, "down_payment": {"type": "number"}, "annual_rate_pct": {"type": "number"}, "years": {"type": "number"}, "method": {"type": "string"}, "monthly_income": {"type": "number"}, "extra_payment": {"type": "number"}, "count": {"type": "integer"}})},
    {"name": "life_affordability", "description": "反向测算可承受房屋总价与约束项", "inputSchema": _obj({"monthly_income": {"type": "number"}, "savings": {"type": "number"}, "existing_debt_monthly": {"type": "number"}, "down_payment_ratio": {"type": "number"}, "annual_rate_pct": {"type": "number"}, "years": {"type": "number"}, "comfortable_ratio": {"type": "number"}, "city": {"type": "string"}}, ["monthly_income", "savings"])},
    {"name": "life_purchase_costs", "description": "购房税费与摩擦成本清单（税率缺省标 assumed）", "inputSchema": _obj({"home_price": {"type": "number"}, "area": {"type": "number"}, "first_home": {"type": "boolean"}, "deed_tax_rate": {"type": "number"}, "vat_rate": {"type": "number"}, "agency_rate": {"type": "number"}, "fund_rate": {"type": "number"}, "loan_principal": {"type": "number"}}, ["home_price"])},
    {"name": "life_home_checklist", "description": "看房与交易安全核对清单", "inputSchema": _obj({"purpose": {"type": "string"}, "budget": {"type": "number"}, "city": {"type": "string"}, "must_haves": {"type": "array"}, "deal_breakers": {"type": "array"}, "weights": {"type": "object"}, "family": {"type": "boolean"}})},
    {"name": "life_compare_properties", "description": "多套房源加权对比（缺项归一并提示）", "inputSchema": _obj({"options": _rows({"name": {"type": "string"}, "scores": {"type": "object"}}, ["name"], "每套房源一个对象：{name, scores:{维度: 分值}}"), "weights": {"type": "object"}, "deal_breakers": {"type": "array"}}, ["options"])},
    {"name": "life_risk_profile", "description": "投资者适当性自评（输出风险等级与配置区间，不荐产品）", "inputSchema": _obj({"age": {"type": "integer"}, "horizon_years": {"type": "number"}, "max_drawdown_pct": {"type": "number"}, "experience": {"type": "string"}, "income_stable": {"type": "boolean"}, "liquidity_need": {"type": "boolean"}, "purpose": {"type": "string"}, "answers": {"type": "object"}})},
    {"name": "life_allocation_check", "description": "持仓体检：集中度/流动性/与风险等级偏离", "inputSchema": _obj({"holdings": _rows({"name": {"type": "string"}, "class": {"type": "string"}, "issuer": {"type": "string"}, "value": {"type": "number"}}, ["value"], "持仓对象数组：{name, class, issuer, value}"), "risk_level": {"type": "string"}, "single_issuer_limit_pct": {"type": "number"}, "liquidity_reserve_months": {"type": "integer"}, "monthly_expense": {"type": "number"}}, ["holdings"])},
    {"name": "life_growth_projection", "description": "复利与定投三情景测算（含购买力折算）", "inputSchema": _obj({"principal": {"type": "number"}, "monthly": {"type": "number"}, "annual_return_pct": {"type": "number"}, "scenarios": {"type": "object"}, "years": {"type": "number"}, "inflation_pct": {"type": "number"}, "annual_fee_pct": {"type": "number"}})},
    {"name": "life_suitability_gate", "description": "适当性闸门：能不能买（合规筛查，不评产品好坏）", "inputSchema": _obj({"product": {"type": "string"}, "risk_level": {"type": "string"}, "user_risk_level": {"type": "string"}, "horizon_years": {"type": "number"}, "min_invest": {"type": "number"}, "available_cash": {"type": "number"}, "claimed_return_pct": {"type": "number"}, "issuer_type": {"type": "string"}, "custody": {"type": "string"}}, ["product", "risk_level"])},
    {"name": "life_investment_journal", "description": "投资纪律与复盘模板", "inputSchema": _obj({"topic": {"type": "string"}, "cadence": {"type": "string"}})},
    {"name": "life_dining_shortlist", "description": "聚餐/宴请筛选标准与候选排序（不编造商家与实时价）", "inputSchema": _obj({"scene": {"type": "string"}, "city": {"type": "string"}, "party_size": {"type": "integer"}, "budget_total": {"type": "number"}, "per_person_budget": {"type": "number"}, "preferences": {"type": "array"}, "avoid": {"type": "array"}, "candidates": {"type": "array"}, "need_private_room": {"type": "boolean"}})},
    {"name": "life_host_plan", "description": "宴请接待方案：桌数/预算分配/流程/祝酒要点/合规提醒", "inputSchema": _obj({"occasion": {"type": "string"}, "party_size": {"type": "integer"}, "budget_total": {"type": "number"}, "city": {"type": "string"}, "menu_style": {"type": "string"}, "toasts": {"type": "array"}, "dietary": {"type": "array"}})},
    {"name": "life_itinerary", "description": "一日动线骨架与时间预算（含缓冲与备选规则）", "inputSchema": _obj({"day": {"type": "string"}, "city": {"type": "string"}, "interests": {"type": "array"}, "party": {"type": "string"}, "pace": {"type": "string"}, "budget": {"type": "number"}, "must_include": {"type": "array"}, "constraints": {"type": "array"}, "start_hour": {"type": "integer"}, "end_hour": {"type": "integer"}})},
    {"name": "life_cost_split", "description": "AA 分账与最小笔数结清方案", "inputSchema": _obj({"participants": {"type": "array", "items": {"type": "string"}, "description": "姓名数组，也接受 \"张三,李四\" 逗号分隔串"}, "payments": _rows({"payer": {"type": "string"}, "amount": {"type": "number"}, "shared_by": {"type": "array", "items": {"type": "string"}}}, ["payer", "amount"]), "equal_by": {"type": "string"}, "payer": {"type": "string"}, "total": {"type": "number"}, "round_to": {"type": "integer"}}, ["participants", "payments"])},
    {"name": "life_gift_suggestion", "description": "礼品方向建议（含廉洁与合规红线提醒）", "inputSchema": _obj({"occasion": {"type": "string"}, "budget": {"type": "number"}, "recipient": {"type": "string"}, "city": {"type": "string"}, "relation": {"type": "string"}, "avoid": {"type": "array"}, "count": {"type": "integer"}})},

    {"name": "config_status", "description": "配置体检（邮箱/知识库/税务查验/LLM）", "inputSchema": _obj()},
]

_DISPATCH = {
    "mail_list_accounts": _mail.list_accounts,
    "mail_fetch": _mail.fetch_messages,
    "mail_search": _mail.search,
    "mail_send": _mail.send_email,
    "mail_unread_summary": _mail.unread_summary,
    "mail_download_attachments": _mail.download_attachments,
    "mail_thread": _mail.get_thread,
    "mail_folders": _mail.list_folders,
    "mail_mark_seen": _mail.mark_seen,
    "mail_move": _mail.move_message,

    "invoice_scan": _invoice.scan,
    "invoice_classify": _invoice.classify,
    "invoice_extract_fields": _invoice.extract_invoice_fields,
    "invoice_verify": _invoice.verify,
    "invoice_build_package": _invoice.build_package,
    "invoice_reimbursable_check": _invoice.reimbursable_check,

    "schedule_add": _sched.add_task,
    "schedule_parse_cron": _sched.parse_cron,
    "schedule_next_runs": _sched.next_runs,
    "schedule_list": _sched.list_tasks,
    "schedule_tick": _sched.tick,
    "schedule_reminders": _sched.reminders,
    "schedule_daily_briefing": _sched.daily_briefing,
    "schedule_complete": _sched.complete_task,
    "schedule_remove": _sched.remove_task,
    "schedule_update": _sched.update_task,
    "schedule_get": _sched.get_task,
    "schedule_pause": _sched.pause_task,
    "schedule_resume": _sched.resume_task,
    "schedule_due": _sched.due_tasks,
    "schedule_overdue": _sched.overdue_report,
    "schedule_stats": _sched.stats,
    "schedule_cron_line": _sched.export_cron_line,
    "schedule_suggest": _sched.suggest_from_text,

    "journal_log": _journal.log_event,
    "journal_list": _journal.list_events,
    "journal_daily_report": _journal.daily_report,
    "journal_weekly_report": _journal.weekly_report,
    "journal_extract_hints": _journal.extract_action_hints,
    "journal_open_items": _journal.open_items,
    "journal_add_open_item": _journal.add_open_item,
    "journal_close_item": _journal.close_item,
    "journal_reopen_item": _journal.reopen_item,
    "journal_reopened": _journal.reopened,
    "journal_search": _journal.search,
    "journal_monthly_report": _journal.monthly_report,
    "journal_summary": _journal.to_summary_markdown,
    "journal_todolist": _journal.todolist_from_journal,
    "journal_stats": _journal.stats,
    "journal_export": _journal.export,

    "doc_read": _doc.read,
    "doc_decode": _doc.decode,
    "doc_to_memo": _doc.to_memo,
    "doc_diff": _doc.diff,
    "doc_numbers": _doc.extract_numbers,
    "doc_contacts": _doc.extract_contacts,
    "doc_tables": _doc.extract_tables,
    "doc_estimate_pages": _doc.estimate_pages,
    "doc_summarize_many": _doc.summarize_many,
    "doc_compare_many": _doc.compare_many,

    "ledger_add_account": _ledger.add_account,
    "ledger_record": _ledger.record_entry,
    "ledger_query": _ledger.query,
    "ledger_statement": _ledger.statement,
    "ledger_reconcile": _ledger.reconcile,
    "ledger_tax_summary": _ledger.tax_summary,
    "ledger_tax_calendar": _ledger.tax_calendar,
    "ledger_export": _ledger.export,
    "ledger_export_path": _ledger.export_path,
    "ledger_accounts": _ledger.list_accounts,
    "ledger_find_account": _ledger.find_account,
    "ledger_record_many": _ledger.record_many,
    "ledger_import_csv": _ledger.import_csv,
    "ledger_cash_forecast": _ledger.cash_forecast,
    "ledger_aging": _ledger.aging,
    "ledger_budget_vs_actual": _ledger.budget_vs_actual,
    "ledger_cost_analysis": _ledger.cost_analysis,

    "audit_run": _audit.run_audit,
    "audit_report": _audit.generate_report,
    "audit_checklist": _audit.checklist,
    "audit_schedule": _audit.schedule,
    "audit_cross_check": _audit.cross_check,
    "audit_evidence_chain": _audit.evidence_chain,
    "audit_recheck": _audit.recheck,

    "tender_analyze": _tender.analyze_tender,
    "tender_checklist": _tender.requirement_checklist,
    "tender_draft_response": _tender.draft_response,
    "tender_consistency_check": _tender.consistency_check,
    "tender_score_bids": _tender.score_bids,
    "tender_export_forms": _tender.export_forms,
    "tender_collect_materials": _tender.collect_materials,
    "tender_evaluate_qualification": _tender.evaluate_qualification,
    "tender_bid_review": _tender.bid_review,
    "tender_win_loss_review": _tender.win_loss_review,

    "team_upsert_member": _team.upsert_member,
    "team_list": _team.list_members,
    "team_org_tree": _team.org_tree,
    "team_log_workload": _team.log_workload,
    "team_workload_analysis": _team.workload_analysis,
    "team_record_interaction": _team.record_interaction,
    "team_relationship_map": _team.relationship_map,
    "team_escalation_draft": _team.escalation_draft,
    "team_performance_cycle": _team.performance_cycle,
    "team_rate_member": _team.rate_member,
    "team_assessment_report": _team.assessment_report,
    "team_new_requisition": _team.new_requisition,
    "team_generate_jd": _team.generate_jd,
    "team_screen_resumes": _team.screen_resumes,
    "team_interview_questions": _team.interview_questions,
    "team_communication_log": _team.communication_log,
    "team_get_member": _team.get_member,
    "team_one_on_one": _team.one_on_one,
    "team_pending_followups": _team.pending_followups,
    "team_health": _team.team_health,
    "team_headcount_plan": _team.headcount_plan,
    "team_schedule_interview": _team.schedule_interview,
    "team_onboarding_checklist": _team.onboarding_checklist,
    "team_offer_decision": _team.make_offer_decision,

    "kb_targets": _kb.targets,
    "kb_push": _kb.push,
    "kb_pull": _kb.pull,
    "kb_search_local": _kb.search_local,
    "kb_report": _kb.kb_report,
    "kb_export_notes": _kb.export_skill_notes,
    "kb_sync_dir": _kb.sync_dir,

    "deck_outline": _deck.build_outline,
    "deck_html": _deck.render_html_deck,
    "deck_chart": _deck.render_chart,
    "deck_compose": _deck.compose,
    "deck_proofread": _deck.proofread,
    "deck_markdown": _deck.render_markdown_deck,
    "deck_docx": _deck.docx_from_markdown,
    "deck_pptx": _deck.render_pptx,
    "deck_speaking_time": _deck.estimate_speaking_time,
    "deck_word_cloud": _deck.word_cloud_ready,

    "meeting_plan": _meeting.plan_meeting,
    "meeting_suggest_slots": _meeting.suggest_slots,
    "meeting_invite_draft": _meeting.invitation_draft,
    "meeting_list": _meeting.list_meetings,
    "meeting_get": _meeting.get_meeting,
    "meeting_update": _meeting.update_meeting,
    "meeting_confirm": _meeting.confirm_meeting,
    "meeting_cancel": _meeting.cancel_meeting,
    "meeting_agenda": _meeting.generate_agenda,
    "meeting_host_script": _meeting.host_script,
    "meeting_extract": _meeting.extract_from_transcript,
    "meeting_draft_minutes": _meeting.draft_minutes,
    "meeting_minutes_template": _meeting.minutes_template,
    "meeting_attach_actions": _meeting.attach_actions,
    "meeting_update_action": _meeting.update_action,
    "meeting_actions": _meeting.action_items,
    "meeting_followup_report": _meeting.followup_report,
    "meeting_export": _meeting.export_minutes,
    "meeting_room_book": _meeting.book_room,
    "meeting_room_pick": _meeting.pick_room,
    "meeting_recurring": _meeting.recurring_plan,

    "work_classify": _work.classify,
    "work_decompose": _work.decompose,
    "work_prioritize": _work.prioritize,
    "work_delegate_advice": _work.delegation_advice,
    "work_assign": _work.assign,
    "work_ticket": _work.assignment_ticket,
    "work_select_assignee": _work.select_assignee,
    "work_track": _work.track,
    "work_load_board": _work.load_board,
    "work_update": _work.update,
    "work_chase_text": _work.chase_text,
    "work_review": _work.review,
    "work_retrospective": _work.retrospective,
    "work_daily_plan": _work.daily_plan,

    "life_mortgage": _life.mortgage_plan,
    "life_affordability": _life.affordability,
    "life_purchase_costs": _life.purchase_costs,
    "life_home_checklist": _life.home_checklist,
    "life_compare_properties": _life.compare_properties,
    "life_risk_profile": _life.risk_profile,
    "life_allocation_check": _life.allocation_check,
    "life_growth_projection": _life.growth_projection,
    "life_suitability_gate": _life.suitability_gate,
    "life_investment_journal": _life.investment_journal_template,
    "life_dining_shortlist": _life.dining_shortlist,
    "life_host_plan": _life.host_plan,
    "life_itinerary": _life.itinerary,
    "life_cost_split": _life.cost_split,
    "life_gift_suggestion": _life.gift_suggestion,

    "config_status": config.status,
}

# 少数模块方法直接返回裸 list / str（时段列表、抽取结果、HTML 正文）。
# MCP 侧统一要求对象返回，这里给它们一个说得出口的键名。
_RESULT_KEY = {
    "meeting_suggest_slots": "slots",
    "journal_extract_hints": "hints",
    "deck_html": "html",
    "deck_chart": "svg",
    "deck_markdown": "markdown",
}


# --------------------------------------------------------------- 参数暴露度
# 手工维护上百行工具表，最容易漏的是"实现里能做、schema 里没写"：
# 客户端看不见，能力就等于没有。下面从被调用方法的签名反推缺失属性。

_AUG_BOOL = {"type": "boolean"}
_AUG_NUM = {"type": "number"}
_AUG_INT = {"type": "integer"}
_AUG_STR = {"type": "string"}
_AUG_LIST = {"type": "array", "items": {"type": "string"}}
_AUG_ROWS = {"type": "array", "items": {"type": "object"}}
_AUG_OBJ = {"type": "object"}

_NAME_LIST = {"bcc", "only", "skip", "notify", "attachments", "tags", "dependencies",
              "materials", "participants_detail", "acceptance", "constraints",
              "sections", "folders", "include", "evaluators"}
_NAME_ROWS = {"bank_rows", "ledger_rows", "approvals", "agenda", "schedule"}
_NAME_OBJ = {"config_overrides", "frontmatter", "record", "data", "invoice",
             "meeting", "response", "tender", "ours"}

_AUG_DESC = {
    "bcc": "密送地址，数组或逗号分隔串",
    "in_reply_to": "回复的邮件主题，用于串成一条线程",
    "save_to_sent": "是否把正文存进已发送目录",
    "only": "只下载这些文件名（子串匹配）",
    "skip": "跳过这些文件名",
    "save_body_as_eml": "是否把邮件正文另存为 .eml",
    "folders": "邮箱目录名数组，默认只读收件箱",
    "min_confidence": "低于该置信度的发票不进包，取值 0-1",
    "date_span": "分包粒度：month/week/day",
    "include_manifest": "是否在包内附材料清单",
    "include_body_texts": "是否附每张发票的正文文本",
    "invoice": "直接把 invoice_scan/extract 的返回对象贴进来",
    "notify": "到点提醒的送达方式，如 im、mail",
    "due_date": "关联的交付时限（YYYY-MM-DD）",
    "repeat": "执行后是否按周期继续排，false 表示一次性",
    "from_time": "起算时间，默认按现在",
    "hard": "true 彻底删除，false 只做停用",
    "related_doc": "关联的文档名或路径",
    "duration_minutes": "实际投入分钟数",
    "channel": "沟通渠道，如 面谈、微信、邮件",
    "keep_layout": "尽量保留原文件的换行与表格结构",
    "base_date": "推算截止日的基准日，默认今天",
    "parent": "上级科目名",
    "payment_method": "付款方式，如 公务卡、对公转账、现金",
    "operator": "经办人",
    "min_amount": "金额下限（含）",
    "max_amount": "金额上限（含）",
    "category": "按分类精确筛选",
    "direction": "income 或 expense",
    "bank_rows": "银行流水对象数组，每项含 date/amount/description",
    "ledger_rows": "账内记录对象数组，缺省时取台账",
    "tolerance": "匹配允许的金额差",
    "approvals": "审批记录对象数组，用于查越权与缺批",
    "rules": "只报告这些规则（规则号或规则名，顿号分隔），默认全部",
    "scope": "审计口径：all/发票/支出/审批/账务/时间/税务",
    "config_overrides": "本次审计临时覆盖的参数",
    "format": "输出格式：markdown 或 text",
    "tender": "tender_analyze 的解析结果对象",
    "ours": "我方要素对象：{名称,资质,业绩,报价,工期}",
    "drop_abnormal": "是否标记异常低价",
    "level": "职级，如 初级/中级/高级",
    "join_date": "入职日期（YYYY-MM-DD）",
    "status": "在职状态，如 active、离职",
    "notes": "备注，避免写入评价性结论",
    "skill": "按技能名筛选成员",
    "started": "开始时间",
    "finished": "结束时间",
    "priority": "优先级：high/normal/low",
    "outcome": "沟通结论",
    "follow_up": "后续动作",
    "sentiment": "对方情绪基调，如 积极/中性/抵触",
    "tone": "口径：正式或缓和",
    "collection": "目标知识库的目录或数据集名",
    "target": "知识库目标：obsidian/dify/ima/siyuan/yuque/flomo/local_md（\"本地\"\"思源\"等中文写法同认）；"
              "kb_push 可用 all 推给全部已配置目标，kb_pull 必须指定单个目标。配置状态先看 kb_targets",
    "frontmatter": "写入时附带的元数据对象",
    "overwrite": "同名文件是否覆盖",
    "style": "文风或格式取向",
    "data": "已核实的数字对象，缺的项标待核",
    "include_notes": "是否在 HTML 中输出演讲者备注",
    "output_path": "图表文件写入路径，须是用户指定目录或 data/",
    "require_room": "无会议室时是否直接报错",
    "avoid_start": "整日避开的时间点，给日期或日期时间",
    "agenda": "议程对象数组，每项 {title,minutes,owner}",
    "schedule": "自定义流程，每项 {stage,minutes,owner,notes}；也可只给环节名数组",
    "include": "只计入列出的项目（费用项名，可模糊匹配），留空表示全部",
    "participants_detail": "参会人明细，数组或逐行文本",
    "self_notes": "承办人自述的完成情况",
    "record": "work_track/assign 返回的任务对象，可直接粘贴",
    "include_done": "是否包含已办结任务",
    "context": "给承办人的背景说明，进交办单不影响验收",
    "now": "判定时钟，默认按现在",
    "sections": "只解析这些节：项目/时间/资格/技术/商务/评分/废标/递交/风险/含糊，留空全要",
    "evaluators": "评委名单，用于核对每位评委都打了分；本模块不核验评委资格",
    # —— 跨工具同名的通用参数：以下每条在其出现的所有工具里含义一致 ——
    "start": "起始时间或日期（YYYY-MM-DD，也可带时分）",
    "end": "截止时间或日期（YYYY-MM-DD，也可带时分）",
    "since": "窗口起点（含），日期或日期时间",
    "until": "窗口终点（含），日期或日期时间",
    "date": "日期（YYYY-MM-DD，\"10月4日\"这类中文写法同认）",
    "name": "对象名称（任务名/科目名/成员姓名等，照工具含义给）",
    "title": "标题",
    "topic": "主题",
    "note": "备注",
    "text": "待处理的正文文本（不读文件时用它）",
    "path": "本地文件路径",
    "query": "检索词",
    "keyword": "检索关键词",
    "limit": "最多返回条数",
    "amount": "金额（元），接受 \"1,280\"、\"1280元\" 这类写法",
    "department": "部门名",
    "owner": "责任人",
    "assignee": "承办人",
    "attendees": "参会人名单",
    "room": "会议室",
    "city": "城市名",
    "meeting_id": "会议 ID，取自 meeting_list / meeting_plan 的返回",
    "task_id": "任务 ID，取自 work_assign / schedule_add 的返回",
    "tags": "标签数组",
    "audience": "这份材料给谁看（影响详略与口径）",
    "task": "任务描述文本，或 work_assign 等工具返回的任务对象",
    "duration_min": "时长（分钟）",
    "mailbox": "邮箱文件夹名，默认 INBOX",
    "uid": "邮件唯一编号，取自 mail_fetch / mail_search 返回",
    "count": "要输出的条目个数",
    "member": "成员姓名或成员 ID",
    "purpose": "事由或用途",
    "organizer": "组织者",
    "summary": "一句话概述",
    "reason": "原因说明",
    "focus": "重点关注的内容（关键词或方向）",
    "counterpart": "沟通对象的姓名或单位",
    "person": "按人员姓名筛",
    "role": "岗位角色",
    "evidence": "支撑评价的事实依据",
    "detail": "详情正文",
    "materials": "材料清单数组",
    "progress": "完成进度百分比 0-100",
    "weights": "权重对象，如 {\"价格\": 0.4, \"通勤\": 0.3}",
    "hours": "工时（小时）",
    "budget": "预算（元）",
    "criteria_results": "逐项达成情况对象，键为标准名、值为达成度",
    # —— 长尾参数：一个名字在它出现的所有工具里含义一致才进这张表 ——
    "absent": "缺席人名单",
    "acceptance": "验收标准，逐条写清「做到什么算完成」",
    "action_id": "行动项 ID，取自 meeting_actions 的返回",
    "action_items": "行动项数组，每项 {task,owner,due}",
    "actions": "行动项数组，可直接粘贴 meeting_extract 的返回",
    "answers": "风险测评答卷，键为题目、值为选项",
    "agency_rate": "中介费率",
    "annual_fee_pct": "年费率",
    "annual_rate_pct": "年利率",
    "annual_return_pct": "年化收益率",
    "area": "建筑面积（平方米）",
    "as_of": "统计截止日，默认到当前时间",
    "ask": "希望对方做的事，一句话说明白",
    "attachments": "附件数组（路径或凭证号，照工具含义给）",
    "attendees_confirmed": "确认到的参会人名单",
    "available_cash": "可用于首付的现金",
    "avoid": "要避开的选项，如忌口、不想要的区位",
    "bank_statement_text": "银行流水原文或表格文本，逐行一条",
    "bidder": "我方投标人名，需与评分表里的写法一致",
    "bids": "投标/评分行数组",
    "body": "正文内容",
    "body_text": "邮件或票据的正文文本",
    "brief": "要点说明（文稿给结构要点，交办给任务简述）",
    "budget_range": "薪资预算区间，如 18-25k",
    "budget_total": "预算总额（元）",
    "cadence": "记录频率，如 月度/季度",
    "candidate": "候选人姓名",
    "candidates": "候选对象数组（候选人或候选餐厅）",
    "capacity_hours": "当期可用工时（小时）",
    "cc": "抄送地址数组",
    "chart_spec": "图表规格对象，含 type/title/labels/series",
    "check_code": "发票校验码",
    "checkpoints": "过程中的检查点数组，用于交付前逐项核对",
    "claimed_return_pct": "机构宣称的收益率，仅用于适当性判断，不代表实际收益",
    "code": "科目编码",
    "comfortable_ratio": "月供占收入的舒适比例",
    "comments": "评语内容",
    "complexity": "工作复杂度系数",
    "confirm": "是否直接占用资源（true 才落定，默认只出方案）",
    "constraints": "限制条件数组",
    "content": "要写入的内容",
    "counterparty": "交易对手或供应商名称",
    "cron": "cron 表达式，如 0 9 * * 1",
    "custody": "资金托管方或存管机构",
    "cycle": "考核周期名",
    "day": "哪一天：行程类给具体日期，审计调度给每月几号",
    "deadline": "截止时间",
    "deal_breakers": "一票否决项，命中即出局",
    "decisions": "决议数组，每项 {content,owner,due}",
    "deed_tax_rate": "契税率",
    "dependencies": "前置依赖事项数组",
    "description": "事项描述",
    "dest_dir": "附件落盘目录，须是用户指定目录或 data/",
    "dest_mailbox": "目标邮箱文件夹名",
    "dietary": "忌口与饮食偏好",
    "discussion": "讨论要点数组",
    "down_payment": "首付金额",
    "down_payment_ratio": "首付比例",
    "dry_run": "true 只出计划不写盘（默认），确认无误再置 false",
    "email": "电子邮箱地址",
    "end_hour": "一天里最晚可接受的时间点",
    "equal_by": "AA 的分摊口径，如 按人头/按项目",
    "equipment": "需要的设备清单",
    "estimated_hours": "预估工时（小时）",
    "exclude": "要排除的人或条件",
    "existing_debt_monthly": "现有月还款额",
    "experience": "相关经验年限或经历说明",
    "expr": "cron 表达式文本",
    "extra_note": "额外补充说明",
    "extra_payment": "额外提前还款金额",
    "family": "是否家庭首套口径",
    "filename": "导出文件名",
    "finding_id": "审计发现 ID，取自 audit_run 的 findings",
    "first_home": "是否首套住房",
    "fonts": "字体设置对象",
    "form_set": "表单集：bid 投标用／qual 资格预审用",
    "from_contains": "按发件人关键词筛",
    "fund_rate": "基金管理费率",
    "granularity": "拆解粒度",
    "horizon_months": "规划期（月）",
    "horizon_years": "风险承受期限（年）",
    "hour": "每小时第几分钟触发",
    "income_stable": "收入是否稳定",
    "inflation_pct": "通胀率假设",
    "interests": "兴趣或主题数组",
    "interval_minutes": "间隔分钟数",
    "interviewers": "面试官名单",
    "invoice_code": "发票代码",
    "invoice_number": "发票号码",
    "issue": "要提出的问题或风险点",
    "issue_date": "开票日期",
    "issuer_type": "发行主体类型",
    "item_id": "条目 ID，取自日志工具的返回",
    "kind": "类型（科目类别或文稿类型，照工具含义给）",
    "kinds": "要归类的票据类别数组",
    "liquidity_need": "是否近期有大额用钱需求",
    "liquidity_reserve_months": "留几个月的支出作流动性储备",
    "loan_principal": "贷款本金",
    "loss_tolerance_pct": "可接受亏损比例",
    "manager": "直属上级姓名",
    "max_files": "最多读几个文件，超限会说明只读了前 N 个",
    "max_pages": "最多读几页",
    "max_points": "最多给几条要点",
    "md_text": "要转成文稿的 Markdown 文本",
    "meeting": "会议对象，可直接粘贴 meeting_get 的返回",
    "member_id": "成员 ID 或姓名",
    "members": "成员名单数组",
    "menu_style": "菜单风格偏好",
    "min_invest": "起投金额",
    "minute": "第几分钟触发",
    "monthly": "月定投金额",
    "monthly_expense": "月支出（元）",
    "monthly_income": "月收入（元）",
    "must_have": "岗位硬性要求",
    "must_haves": "看房必满足项",
    "must_include": "行程必须包含的点",
    "my_hours_left": "自己剩余可用工时（小时）",
    "need_private_room": "是否必须包间",
    "nice_to_have": "岗位加分项（不作淘汰依据）",
    "objectives": "目标数组",
    "occasion": "场合，如 商务宴请/家宴",
    "opening_note": "开场提示",
    "output_dir": "输出目录，须是用户指定目录或 data/",
    "overdue_only": "是否只列逾期项",
    "pace": "行程节奏：紧凑/适中/宽松",
    "pages": "预期页数",
    "party": "同行人员构成说明",
    "party_size": "人数",
    "path_a": "对比对象 A 的文件路径",
    "path_b": "对比对象 B 的文件路径",
    "paths": "文件路径数组",
    "pattern": "文件名匹配式，默认 *.md",
    "payer": "先垫付的人",
    "payload": "触发时要执行的任务负载对象",
    "payments": "付款明细数组，每项 {person,amount,item}",
    "per_person_budget": "人均预算（元）",
    "period_days": "复盘覆盖天数",
    "period_label": "归档期间标签，如 2026-06",
    "phone": "联系电话",
    "preferences": "偏好说明数组",
    "price_formula": "报价计算方式说明",
    "principal": "本金",
    "product": "产品名称",
    "purposes": "会议目的数组",
    "quality_score": "交付质量评分",
    "recipient": "收件人",
    "recorder": "记录人",
    "recursive": "是否连同子目录一起处理",
    "refs": "出处与参考材料数组",
    "related_person": "与该事项相关的人",
    "relation": "与收礼人的关系",
    "replace": "是否与原有行动项合并替换",
    "requisition_id": "招聘需求 ID",
    "response": "我方响应内容或响应文件解析结果",
    "risk_level": "风险等级",
    "root": "检索的根目录",
    "round_to": "AA 金额取整到多少元",
    "save": "是否写盘保存，false 时只返回文本",
    "save_to": "另存路径，须是用户指定目录或 data/",
    "savings": "可用存款",
    "scenario": "检查表场景",
    "scenarios": "情景收益率假设，如 {\"悲观\": 0, \"中性\": 3, \"乐观\": 6}",
    "scene": "聚餐场合",
    "scoring_method": "评分办法，如 综合评分法/最低价法",
    "since_days": "往前追溯几天内的未读",
    "single_class_limit_pct": "单一资产类别集中度上限",
    "single_issuer_limit_pct": "单一发行主体集中度上限",
    "skills": "技能标签数组",
    "source_event": "来源事件说明，用于日志溯源",
    "speaker_hints": "主持提示（暖场话、过渡句、需注意的敏感点）",
    "src_dir": "待同步的源目录",
    "stakeholders": "干系人数组",
    "standards": "报销标准对象，如 {\"餐饮\": \"300\"}",
    "start_hour": "一天里最早可接受的时间点",
    "subject": "邮件主题",
    "subject_contains": "按主题关键词筛",
    "tax_rate": "税率",
    "team_available": "团队可投入工时（小时）",
    "tender_text": "招标文件文本或解析结果",
    "text_a": "对比文本 A",
    "text_b": "对比文本 B",
    "text_or_path": "招标文件正文或其文件路径",
    "theme": "配色或版式主题",
    "to": "收件人地址数组",
    "toasts": "祝酒词安排，逐条给对象与由头",
    "top": "只取前 N 个词",
    "total": "待分摊总额（元）",
    "topics": "谈话话题数组",
    "transcript": "会议录音转写文本",
    "unread_only": "是否只取未读",
    "update": "是否覆盖已存在的预订",
    "user_risk_level": "客户或本人的风险等级",
    "vat_rate": "增值税率",
    "voucher_no": "凭证号",
    "week_of": "所属周的那个工作日，如 2026-09-30",
    "weekday": "星期几，如 周三",
    "weeks": "重复周数",
    "when": "触发时间或周期描述",
    "window_minutes": "提前多久提醒（分钟）",
    "with_context": "是否附带上下文",
    "work_end": "工作时段结束点",
    "work_start": "工作时段开始点",
    "wpm": "语速（字/分钟）",
    "year": "年份，如 2026",
    "years": "年限（年）",
    "html": "正文是否按 HTML 渲染",
    "action": "到点要做什么的一句话说明，与 payload 配套",
    "include_overdue": "是否把已逾期的也算进来",
    "include_actions": "是否一并导出行动项",
    "include_meetings": "是否把当天会议排进计划",
    "invoice_no": "发票号码",
    "due": "截止时间或日期",
    "home_price": "房屋总价（元）",
    "method": "还款方式：等额本息／等额本金",
    "age": "年龄",
    "max_drawdown_pct": "可承受的最大回撤比例",
}

# 同名不同义的参数：描述只能按 (工具, 参数) 给，用全局文案会把 kb_push 的
# "推送方式" 塞给 doc_decode.mode，客户端照做就全错。
_AUG_DESC_BY_TOOL = {
    ("kb_push", "mode"): "推送方式：auto 幂等／append 追加到同名笔记／overwrite 整篇替换／create 已存在则不动",
    ("doc_decode", "mode"): "只看哪一副镜片：summary/full/points/outline/facts/risk（摘要/要点/提纲/事实/风险等中文同认），认不出的按全文返回并说明",
    ("work_prioritize", "mode"): "排序口径：weighted 加权四象限（默认）／eat_the_frog 先啃硬骨头／cost_first 先做省力高收益",
    ("invoice_build_package", "group_by"): "归档分组：date 按票据日期分目录（默认）／kind 按票据类别分目录，其他值直接报错",
    ("doc_summarize_many", "group_by"): "分组方式：type（文档类型）/suffix/ folder/ none，中文别名同认",
    ("audit_schedule", "period"): "审计周期：monthly / quarterly / weekly",
    ("ledger_tax_calendar", "month"): "月份数字 1-12（要查哪个月的下期申报日历）",
    ("schedule_stats", "days"): "统计窗口天数，默认 7",
    ("journal_stats", "days"): "统计窗口天数，默认 30",
    ("meeting_suggest_slots", "days"): "在未来多少天内找空档，默认 5",
    ("meeting_agenda", "items"): "议程条目数组，每项 {title,minutes,owner}",
    ("work_prioritize", "items"): "待排序事项数组，每项 {task,due,hours,urgency,importance}，也可直接给任务名字符串",
    ("ledger_record", "account"): "记账科目名（须先用 ledger_add_account 建好）",
    ("ledger_query", "account"): "按科目筛，留空查全部",
}

# 邮箱类工具的 account 都是"已配置邮箱的账号名"，与账务科目名同名不同义。
for _mail_tool in ("mail_fetch", "mail_search", "mail_send", "mail_unread_summary",
                   "mail_download_attachments", "mail_thread", "mail_folders",
                   "mail_mark_seen", "mail_move", "invoice_scan"):
    _AUG_DESC_BY_TOOL[(_mail_tool, "account")] = "已配置的邮箱账号名，留空用默认账号（可用邮箱看 mail_list_accounts）"

# headcount 在招聘里是"要招几个人"，在会议室里是"几个人开会"——同一名字两回事。
_AUG_DESC_BY_TOOL.update({
    ("team_new_requisition", "headcount"): "新增编制人数（要招几个）",
    ("meeting_room_book", "headcount"): "参会人数，用于挑得下人的会议室",
    ("meeting_room_pick", "headcount"): "参会人数，用于挑得下人的会议室",
})

# 一词多义的名字：这些名字出现在多个工具里且含义不同，必须逐个工具给描述。
# 守卫测试据此检查——新增同名词的参数若没有描述，测试失败。
_POLYSEMOUS = {"mode", "group_by", "month", "days", "account", "items", "headcount"}


def _desc_for(tool, name):
    """取参数描述。一词多义的名字没有 (工具, 参数) 条目就不给——宁缺勿错。"""
    own = _AUG_DESC_BY_TOOL.get((tool, name))
    if own:
        return own
    return None if name in _POLYSEMOUS else _AUG_DESC.get(name)


# 实现签名里接了但方法体从未使用的参数：绝不对外声明，修好一个删一个。
_AUG_DEAD = set()  # 新加的"接了没用"参数先登记成 (tool, param)：要么实现，要么从签名里删掉
# 回调一类的入参 JSON 表达不了，只走进程内调用。
_AUG_INTERNAL = {("schedule_tick", "runner")}


def _aug_schema(tool, name, default):
    """给自动补的参数定类型；返回 None 表示这个参数不该出现在 schema 里。"""
    if (tool, name) in _AUG_DEAD or (tool, name) in _AUG_INTERNAL:
        return None
    if name in _NAME_LIST:
        return dict(_AUG_LIST)
    if name in _NAME_ROWS:
        return dict(_AUG_ROWS)
    if name in _NAME_OBJ:
        return dict(_AUG_OBJ)
    if isinstance(default, bool):
        return dict(_AUG_BOOL)
    if isinstance(default, (int, float)):
        return dict(_AUG_NUM) if isinstance(default, float) else dict(_AUG_INT)
    if isinstance(default, (list, tuple, set, frozenset)):
        return dict(_AUG_LIST)
    if name.endswith("_pct") or name in {"min_amount", "max_amount", "tolerance"}:
        return dict(_AUG_NUM)
    if name.endswith("_minutes"):
        return dict(_AUG_INT)
    return dict(_AUG_STR)


def _augment_schemas():
    """补上"签名里有、schema 里没有"的参数；一律可选，不动 required。"""
    import inspect
    added = []
    by_name = dict((t["name"], t) for t in TOOLS)
    for tool_name, fn in _DISPATCH.items():
        tool = by_name.get(tool_name)
        if tool is None:
            continue
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            continue
        props = tool["inputSchema"].setdefault("properties", {})
        for p in params.values():
            if p.kind not in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY) or p.name in props:
                continue
            if p.name == "self":
                continue
            schema = _aug_schema(tool_name, p.name, p.default)
            if schema is None:
                continue
            desc = _desc_for(tool_name, p.name)
            if desc:
                schema["description"] = desc
            props[p.name] = schema
            added.append("%s.%s" % (tool_name, p.name))
    # 手写的 properties 也统一补描述：客户端只看 schema 时不该猜参数怎么填。
    # 一词多义的名字只认 (工具, 参数) 条目，全局文案不往它们身上套。
    for tool in TOOLS:
        for key, spec in (tool["inputSchema"].get("properties") or {}).items():
            if spec.get("description"):
                continue
            desc = _desc_for(tool["name"], key)
            if desc:
                spec["description"] = desc
    return added


_TOOLS_BY_NAME = dict((t["name"], t) for t in TOOLS)


def _coerce_args(name, args):
    """按 schema 声明的类型收敛参数值：数字串、逗号串、JSON 串都能收。

    未声明的属性原样传下去——由各方法的校验分支给出 need/manual_steps，
    比在这里编一个类型出来更诚实。
    """
    props = (_TOOLS_BY_NAME.get(name) or {}).get("inputSchema", {}).get("properties") or {}
    if not isinstance(args, dict):
        return args
    out = {}
    for key, value in args.items():
        prop = props.get(key)
        if not isinstance(prop, dict) or not prop.get("type"):
            out[key] = value
            continue
        items = prop.get("items")
        out[key] = store.coerce(value, prop["type"],
                                items.get("type") if isinstance(items, dict) else None)
    return out


_ADDED_PARAMS = _augment_schemas()


def _valid_params(fn):
    import inspect
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return []
    out = []
    for p in sig.parameters.values():
        if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
            out.append(p.name)
    return out


def _normalize(name, result):
    """把工具返回值收敛成 `{ok: bool, ...}` 对象——客户端不该猜返回的是列表还是串。"""
    if isinstance(result, dict):
        return result if "ok" in result else dict(result, ok=True)
    return {"ok": True, _RESULT_KEY.get(name, "result"): result}


def handle_request(req):
    req_id = req.get("id")
    method = req.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "heshen-chief-secretary", "version": SERVER_VERSION}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = _DISPATCH.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601, "message": "未知工具: %s" % name}}
        args = _coerce_args(name, args)
        try:
            result = _normalize(name, fn(**args))
            text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": text}]}}
        except TypeError as e:
            log.exception("tool %s called with bad arguments", name)
            text = json.dumps({"ok": False, "reason": "参数不匹配: %s" % config.redact(str(e)),
                               "valid_params": _valid_params(fn)},
                              ensure_ascii=False)
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": True}}
        except Exception as e:
            log.exception("tool %s failed", name)
            text = json.dumps({"ok": False, "reason": config.redact(str(e))}, ensure_ascii=False)
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": True}}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": "未知方法: %s" % method}}


def main():
    # 只在真正常驻服务时改道：兜住第三方库的误打印，别污染协议通道
    silent_stdout()
    log.info("heshen-chief-secretary MCP server started, %d tools", len(TOOLS))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        resp = handle_request(req)
        if resp is not None:
            # 走真实 stdout：sys.stdout 已被 silent_stdout() 改道到 stderr
            _PROTO_OUT.write(json.dumps(resp, ensure_ascii=False) + "\n")
            _PROTO_OUT.flush()


if __name__ == "__main__":
    main()
