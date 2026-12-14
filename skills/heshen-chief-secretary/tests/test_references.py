# -*- coding: utf-8 -*-
"""references 深库完整性与纪律校验（不联网，纯文本检查）。"""
import glob
import os
import re

import pytest

from mcp_server import TOOLS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPERT_ROOT = os.path.dirname(os.path.dirname(ROOT))
REF_DIR = os.path.join(ROOT, "references")

# SKILL.md / agents 索引里声明的参考库，缺一个就是路由死链
MODULE_LIBS = [
    "official-writing", "ppt-craft", "analysis-reports", "party-building",
    "literary-craft", "history-philosophy", "translation", "emotional-support",
    "intel-research", "team-management", "email-etiquette", "finance-tax",
    "audit-toolkit", "tender-bid", "meeting-minutes", "work-analysis-delegation",
    "lifestyle-advisory", "expense-reimbursement", "schedule-journal",
    "knowledge-base-sync", "document-decoding",
]
# 通用作弊条与降级说明，刻意保持短小
CROSS_CUTTING = ["checklist-universal", "mode-a-fallback"]
EXPECTED = MODULE_LIBS + CROSS_CUTTING

# 扩展名出现在正文里是**格式说明**（如"支持 .pdf/.docx"），不是内嵌二进制
_IMAGE_EMBED = re.compile(r"!\[[^\]]*\]\(")

TOOL_PREFIXES = ("meeting_", "work_", "life_", "schedule_", "journal_", "kb_",
                 "mail_", "ledger_", "audit_", "invoice_", "tender_", "team_",
                 "deck_", "doc_", "config_")

# 反引号里的这些词是**返回字段名**，不是工具名
FIELD_WORDS = {
    "configured", "detail", "manual_steps", "task_spec", "reminder_suggestion",
    "verification_needed", "risk_flags", "review_checklist", "not_applicable",
}

_REAL_TOOLS = {t["name"] for t in TOOLS}

# 工具前缀 → 该模块的深库。新前缀没在这儿登记就直接失败，防止"工具挂上了、文档没人写"。
PREFIX_TO_LIB = {
    "meeting": "meeting-minutes",
    "work": "work-analysis-delegation",
    "life": "lifestyle-advisory",
    "schedule": "schedule-journal",
    "journal": "schedule-journal",
    "kb": "knowledge-base-sync",
    "mail": "email-etiquette",
    "ledger": "finance-tax",
    "audit": "audit-toolkit",
    "invoice": "expense-reimbursement",
    "tender": "tender-bid",
    "team": "team-management",
    "deck": "ppt-craft",
    "doc": "document-decoding",
}
# 跨模块的配置体检，归通用检查表而不是某个模块库
LIB_LESS_PREFIXES = {"config"}


def _read(slug):
    with open(os.path.join(REF_DIR, slug + ".md"), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("slug", MODULE_LIBS)
def test_module_lib_exists_and_substantive(slug):
    path = os.path.join(REF_DIR, slug + ".md")
    assert os.path.isfile(path), "缺少参考库 references/%s.md" % slug
    lines = _read(slug).splitlines()
    assert len(lines) >= 100, "%s.md 仅 %d 行，不像深库" % (slug, len(lines))


@pytest.mark.parametrize("slug", CROSS_CUTTING)
def test_cross_cutting_exists(slug):
    path = os.path.join(REF_DIR, slug + ".md")
    assert os.path.isfile(path), "缺少 references/%s.md" % slug
    assert len(_read(slug).splitlines()) >= 40


@pytest.mark.parametrize("slug", EXPECTED)
def test_no_embedded_image(slug):
    text = _read(slug)
    assert not _IMAGE_EMBED.search(text), "%s.md 内嵌了图片" % slug


def test_no_emoji_except_tender_star():
    """参考库默认纯文本；★ 仅允许出现在招投标库（星号=实质性条款的行业记号）。"""
    emoji = re.compile(r"[\U0001F000-\U0001FAFF☀-➿️]")
    for f in sorted(glob.glob(os.path.join(REF_DIR, "*.md"))):
        found = set(emoji.findall(open(f, encoding="utf-8").read()))
        if os.path.basename(f) == "tender-bid.md":
            found -= {"★"}
        assert not found, "%s 含 emoji: %s" % (f, found)


def test_referenced_files_all_exist():
    """SKILL.md 与 agent 内核里点名的 references 文件必须真实存在（防死链）。"""
    targets = [os.path.join(ROOT, "SKILL.md")]
    agent = os.path.join(EXPERT_ROOT, "agents", "heshen-chief-secretary.md")
    if os.path.isfile(agent):  # 独立技能包没有专家外壳与 agent
        targets.append(agent)
    for full in targets:
        with open(full, encoding="utf-8") as f:
            text = f.read()
        for slug in set(re.findall(r"references/([\w-]+)\.md", text)):
            assert os.path.isfile(os.path.join(REF_DIR, slug + ".md")), \
                "%s 指向不存在的 references/%s.md" % (full, slug)


def test_persona_reference_matches_agent_kernel():
    """独立技能包没有 agents/，人设副本必须与专家内核正文同步。

    副本只把专家包相对路径改写成技能包相对路径；其余正文必须逐字一致，
    否则两套入口的人格与纪律会慢慢漂开。
    """
    agent = os.path.join(EXPERT_ROOT, "agents", "heshen-chief-secretary.md")
    if not os.path.isfile(agent):
        return
    with open(agent, encoding="utf-8") as f:
        text = f.read()
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        text = text[end + 4:].lstrip("\n")
    text = (text
            .replace("插件根目录下 `skills/heshen-chief-secretary/references/`",
                     "技能根目录下 `references/`")
            .replace("python skills/heshen-chief-secretary/__main__.py",
                     "python __main__.py")
            .replace("python skills/heshen-chief-secretary/mcp_server.py",
                     "python mcp_server.py")
            .replace("skills/heshen-chief-secretary/.env.example", ".env.example"))
    assert text.strip() in _read("persona-kernel"), \
        "references/persona-kernel.md 与 agents 内核正文不同步"


def test_no_phantom_tool_names_in_references():
    """参考库里反引号点名的具体工具必须是 mcp_server 真实工具。

    前缀通配形（`deck_*`）与字段名（meeting_id / doc_no 等）不算工具名。
    """
    pat = re.compile(r"`((?:%s)[a-z_]+)`" % "|".join(p.rstrip("_") for p in TOOL_PREFIXES))
    field_suffix = re.compile(r"_(id|no|only|text|spec|date|start|end|amount)$")
    bad = []
    for f in sorted(glob.glob(os.path.join(REF_DIR, "*.md"))):
        for name in pat.findall(open(f, encoding="utf-8").read()):
            if name in _REAL_TOOLS or name in FIELD_WORDS or field_suffix.search(name):
                continue
            bad.append((os.path.basename(f), name))
    assert not bad, "参考库出现不存在的工具名: %s" % bad


def test_every_tool_is_routed_in_skill_md():
    """工具目录要能**反推出每一个工具名**——只查前缀会漏掉整条工具。

    SKILL.md 用"前缀 + 后缀"的省写法列目录（`meeting_*` 段下写 `plan`、`agenda`），
    所以按段解析：每个反引号 token 必须能拼出一个真实工具，拼不出的是笔误；
    全部候选拼起来必须覆盖全部工具，漏一个就说明该能力无法被发现。
    """
    with open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8") as f:
        sk = f.read()
    assert "## 工具目录" in sk and "## 复命格式" in sk
    body = sk.split("## 工具目录")[1].split("## 复命格式")[0]

    names = {t["name"] for t in TOOLS}
    prefixes = set()
    reachable = set()
    bogus = []
    for line in body.splitlines():
        if line.startswith("###"):
            prefixes = set(re.findall(r"`([a-z]+)_\*", line))
            continue
        for m in re.finditer(r"`([a-z][a-z_]*)`", line):
            tok = m.group(1)
            hits = ({tok} | {p + "_" + tok for p in prefixes}) & names
            if hits:
                reachable |= hits
            else:
                bogus.append(tok)
    assert not bogus, "目录里出现了不存在的工具片段: %s" % bogus
    assert reachable == names, "目录未能覆盖: %s" % sorted(names - reachable)
    assert len(reachable) == len(names)


def test_every_tool_is_explained_in_its_module_lib():
    """工具挂上 MCP 之后，**所属模块的深库必须写到它**——SKILL.md 只给一行索引。

    挡的事故：工具加了、目录补了，但 references 里查不到，用户读到的方法论还是旧的
    （参数语义、失败形态、边界承诺都丢了）。新前缀没登记映射时同样失败。
    """
    unregistered = set()
    undocumented = []
    for tool in TOOLS:
        prefix = tool["name"].split("_")[0]
        slug = PREFIX_TO_LIB.get(prefix)
        if slug is None:
            if prefix not in LIB_LESS_PREFIXES:
                unregistered.add(prefix)
            continue
        if tool["name"] not in _read(slug):
            undocumented.append(tool["name"])
    assert not unregistered, "新工具前缀没登记到模块深库映射: %s" % sorted(unregistered)
    assert not undocumented, "references 深库未写到的工具: %s" % undocumented
    live = {t["name"].split("_")[0] for t in TOOLS}
    stale = set(PREFIX_TO_LIB) - live
    assert not stale, "映射里留着已不存在的前缀 %s，删掉它" % sorted(stale)



def test_emotional_support_has_crisis_protocol():
    text = _read("emotional-support")
    assert "自伤" in text and "伤人" in text, "缺少危机识别"
    assert "120" in text or "急救" in text, "缺少危机求助资源"
    assert "不诊断" in text, "缺少不诊断边界"


def test_advisory_refs_forbid_trade_instructions():
    text = _read("lifestyle-advisory")
    assert "不构成投资建议" in text
    assert "不荐标的" in text or "不给买卖点" in text
    assert "verification_needed" in text, "缺少实时数据不编造的约定"


def test_work_delegation_ref_protects_sensitive_factors():
    text = _read("work-analysis-delegation")
    for word in ("性别", "年龄", "婚育", "地域"):
        assert word in text, "缺少受保护特征声明: %s" % word


def test_finance_refs_keep_compliance_lines():
    for slug, words in (("finance-tax", ("虚假发票", "偷逃税")),
                        ("audit-toolkit", ("证据",)),
                        ("tender-bid", ("围标",)),
                        ("expense-reimbursement", ("验真",))):
        text = _read(slug)
        for w in words:
            assert w in text, "%s.md 缺少合规表述: %s" % (slug, w)


def test_mode_a_fallback_covers_degradation():
    text = _read("mode-a-fallback")
    assert "manual_steps" in text, "未说明按 manual_steps 走手动路径"
    assert "零明文" in text or "不回显" in text, "缺少凭证纪律"


def test_skill_md_prefix_counts_match_reality():
    """目录标题写的 `meeting_*`（21）必须等于真实工具数，数字漂了就说明少写了工具。"""
    from collections import Counter
    counts = Counter(t["name"].split("_")[0] for t in TOOLS)
    with open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8") as f:
        sk = f.read()
    body = sk.split("## 工具目录")[1].split("## 复命格式")[0]
    declared = re.findall(r"`([a-z]+)_\*`[（(](\d+)[）)]", body)
    assert declared, "目录标题没写前缀计数"
    for prefix, num in declared:
        assert counts.get(prefix) == int(num), \
            "%s_* 声明 %s 个，实际 %s 个" % (prefix, num, counts.get(prefix))
    assert sum(int(n) for _, n in declared) == len(TOOLS)
