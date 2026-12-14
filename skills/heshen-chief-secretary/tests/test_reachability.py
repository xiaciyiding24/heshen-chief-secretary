# -*- coding: utf-8 -*-
"""可达性守卫（一）：已实现的公开方法必须能调到。

挡的事故：模块里方法写好了、单测也过了，但 MCP 层忘了挂——用户永远调不到。
"""
import json
import os
import re
import types

import pytest

from mcp_server import SERVER_VERSION, TOOLS, _DISPATCH, handle_request
from scripts.audit_toolkit import AuditToolkit
from scripts.doc_reader import DocReader
from scripts.document_composer import DocumentComposer
from scripts.finance_ledger import FinanceLedger
from scripts.invoice_collector import InvoiceCollector
from scripts.kb_sync import KnowledgeBaseSync
from scripts.lifestyle_advisor import LifestyleAdvisor
from scripts.mail_bridge import MailBridge
from scripts.meeting_manager import MeetingManager
from scripts.task_scheduler import TaskScheduler
from scripts.team_manager import TeamManager
from scripts.tender_toolkit import TenderToolkit
from scripts.work_analyzer import WorkAnalyzer
from scripts.work_journal import WorkJournal

# 刻意只做内部积木的方法：不对外暴露，理由写在这儿，免得后来人当漏网之鱼又补一遍。
INTENTIONALLY_INTERNAL = {
    "record_from_task": "调度器触发时的日志回调，对外由 journal_log 承担",
    "detect_sequential": "连号判据，invoice_scan / reimbursable_check 已内置输出",
    "keyword_density": "词频算法，compare_many 与 deck_word_cloud 复用",
}

_MODULES = [MailBridge, InvoiceCollector, TaskScheduler, WorkJournal, DocReader,
            FinanceLedger, AuditToolkit, TenderToolkit, TeamManager, KnowledgeBaseSync,
            DocumentComposer, MeetingManager, WorkAnalyzer, LifestyleAdvisor]

_EXPOSED = set()
for _name, _fn in _DISPATCH.items():
    _f = getattr(_fn, "__func__", None)
    if _f is None and isinstance(_fn, (types.FunctionType, types.BuiltinFunctionType)):
        _f = _fn          # staticmethod 取出来就是普通函数，没有 __func__
    if _f is not None:
        _EXPOSED.add(_f.__name__)


@pytest.mark.parametrize("cls", _MODULES, ids=lambda c: c.__name__)
def test_no_orphan_public_methods(cls):
    """公开方法要么挂成 MCP 工具，要么在 allowlist 里写明为什么不对外。"""
    obj = cls()
    pub = [n for n in dir(obj) if not n.startswith("_") and callable(getattr(obj, n, None))]
    orphans = [n for n in pub if n not in _EXPOSED and n not in INTENTIONALLY_INTERNAL]
    assert not orphans, "%s 有已实现却无法调用的方法: %s" % (cls.__name__, orphans)


def test_allowlist_is_not_a_dumping_ground():
    leaked = [n for n in INTENTIONALLY_INTERNAL if n in _EXPOSED]
    assert not leaked, "已暴露却仍留在 allowlist: %s" % leaked


def test_dispatch_and_tools_are_two_way_paired():
    assert set(_DISPATCH) == {t["name"] for t in TOOLS}, "工具表与 dispatch 不一致"
    assert all(callable(fn) for fn in _DISPATCH.values())


# --- 守卫（二）：版本链里的数字必须是真的 ---------------------------------------

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 技能本体在 <插件根>/skills/heshen-chief-secretary/，清单/agents/README 在外壳根
EXPERT_ROOT = os.path.dirname(os.path.dirname(ROOT))
# 技能包独立上传时没有专家外壳，专家专属字段只能在四层布局里守
HAS_EXPERT_SHELL = os.path.isfile(
    os.path.join(EXPERT_ROOT, ".codebuddy-plugin", "plugin.json"))
requires_expert_shell = pytest.mark.skipif(
    not HAS_EXPERT_SHELL, reason="独立技能包不含专家外壳")


def _read(rel, base=None):
    with open(os.path.join(base or ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _agent_path():
    return os.path.join(EXPERT_ROOT, "agents", "heshen-chief-secretary.md")


def test_declared_tool_counts_are_real():
    """技能 README / _meta 的工具数必须等于真实数量；有专家外壳时再查外壳三处。"""
    real = str(len(TOOLS))
    assert "mcp_tools: %s" % real in _read("SKILL.md"), "SKILL.md 的 mcp_tools 漂了"
    targets = [
        ("skills/README.md", os.path.join(ROOT, "README.md")),
        ("_meta.json", os.path.join(ROOT, "_meta.json")),
    ]
    if HAS_EXPERT_SHELL:
        targets += [
            ("expert README.md", os.path.join(EXPERT_ROOT, "README.md")),
            ("plugin.json", os.path.join(EXPERT_ROOT, ".codebuddy-plugin", "plugin.json")),
            ("agent", _agent_path()),
        ]
    for label, full in targets:
        text = _read(full)
        nums = set(re.findall(r"(\d{2,3})\s*(?:个)?\s*(?:MCP\s*)?工具", text))
        assert nums == {real}, "%s 声明 %s，真实 %s 个工具" % (label, sorted(nums), real)


def test_skill_frontmatter_meets_upload_rules():
    """open.workbuddy.cn/docs/skill：SKILL.md 必填字段与技能标识。

    平台按 YAML frontmatter 解析；description / description_zh / description_en /
    version / author 缺一不可，name/display_name/category 用于市场展示。
    """
    text = _read("SKILL.md")
    assert text.startswith("---\n"), "SKILL.md 缺 frontmatter"
    end = text.find("\n---", 4)
    assert end > 0, "SKILL.md frontmatter 未闭合"
    fm = text[4:end]
    for key in ("description", "description_zh", "description_en", "version", "author"):
        assert re.search(r"^%s:\s*\S" % key, fm, re.M), "SKILL.md 缺必填字段 %s" % key
    assert re.search(r"^name:\s*heshen-chief-secretary\s*$", fm, re.M)
    assert re.search(r"^display_name:\s*\S", fm, re.M)
    assert re.search(r"^display_name_en:\s*\S", fm, re.M)
    assert re.search(r"^category:\s*\S", fm, re.M), "SKILL.md 缺 category"
    version = re.search(r"^version:\s*([\d.]+)", fm, re.M).group(1)
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), "version 不是 x.y.z：%s" % version


def test_version_chain_is_single_version():
    skill = _read("SKILL.md")
    version = re.search(r"^version:\s*([\d.]+)", skill, re.M).group(1)
    meta = json.loads(_read("_meta.json"))
    assert meta["version"] == version
    assert "v%s" % version in skill, "SKILL.md 正文的 v 版本没跟着走"
    assert "v%s" % version in meta["description"], "_meta.json 描述的版本没跟着走"
    if not HAS_EXPERT_SHELL:
        return
    agents = _read(_agent_path())
    assert re.search(r"^version:\s*([\d.]+)", agents, re.M).group(1) == version
    plugin = json.loads(_read(os.path.join(".codebuddy-plugin", "plugin.json"), EXPERT_ROOT))
    assert plugin["version"] == version
    assert "**专家市场版本**：%s" % version in _read(
        "README.md", EXPERT_ROOT), "专家 README 的版本没跟着走"
    latest = re.search(r"## \[(\d+\.\d+\.\d+)\]",
                       _read("CHANGELOG.md", EXPERT_ROOT)).group(1)
    assert latest == version, "CHANGELOG 最新条目 %s 与包版本 %s 不一致" % (latest, version)


def test_handshake_version_matches_the_package():
    """`initialize` 报的版本是客户端看到的权威值，漂了就等于对下游说谎。"""
    r = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    info = r["result"]["serverInfo"]
    assert info["name"] == "heshen-chief-secretary"
    assert info["version"] == _package_version(), "握手版本与包版本不一致"
    assert info["version"] == SERVER_VERSION


def _package_version():
    return re.search(r"^version:\s*([\d.]+)", _read("SKILL.md"), re.M).group(1)


def test_main_entry_version_matches_the_package(tmp_path):
    """`python __main__.py version` 曾写死 1.0.0，包升到 1.1.0 后照报旧版。

    真起子进程问它，而不是读常量——写死的、导错的、缓存的都跑不掉。
    """
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "__main__.py", "version"], cwd=ROOT,
        env=dict(os.environ, HESHEN_DATA_DIR=str(tmp_path)),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    assert proc.stdout.strip() == _package_version(), \
        "入口报的版本 %r 与包版本 %s 不一致" % (proc.stdout.strip(), _package_version())


def test_declared_reference_counts_are_real():
    # persona-kernel.md 是人设副本，不计入"深度参考库"口径
    n = len([f for f in os.listdir(os.path.join(ROOT, "references"))
             if f.endswith(".md") and f != "persona-kernel.md"])
    want = "%d 份深度参考库" % n
    targets = [("skills/README.md", os.path.join(ROOT, "README.md"))]
    if HAS_EXPERT_SHELL:
        plugin = json.loads(_read(os.path.join(".codebuddy-plugin", "plugin.json"), EXPERT_ROOT))
        assert want in plugin["description"], "plugin.json 的参考库份数漂了"
        targets += [
            ("expert README.md", os.path.join(EXPERT_ROOT, "README.md")),
            ("CHANGELOG.md", os.path.join(EXPERT_ROOT, "CHANGELOG.md")),
        ]
    for label, full in targets:
        assert want in _read(full), "%s 的参考库份数漂了" % label


def test_skill_and_agent_frontmatter_are_valid_yaml():
    """平台上传入口拿严格 YAML 解析 SKILL.md / agents/*.md 的 frontmatter。

    实测 SKILL.md 第 5 行 `display_name_en: Heshen: Chief Secretary & Mastermind`——
    值里带裸冒号，PyYAML 报 `mapping values are not allowed here`，整包上传被拒。
    凡是值里含 `:` 或 `&` 等 YAML 保留意义的字符，一律加引号。规则要交给机器自己
    守——正则只验版本号/字段名时看不出这点。

    PyYAML 是开发期校验用、不是包依赖；解包副本里跑不到这条。
    """
    yaml = pytest.importorskip(
        "yaml",
        reason="PyYAML 仅作为开发期校验用、不入包；解包副本里这条按理由跳过")

    targets = [os.path.join(ROOT, "SKILL.md")]
    if HAS_EXPERT_SHELL:
        targets += [os.path.join(EXPERT_ROOT, "agents", fn)
                    for fn in sorted(os.listdir(os.path.join(EXPERT_ROOT, "agents")))
                    if fn.endswith(".md")]

    bad = []
    for rel in targets:
        text = _read(rel)
        if not text.startswith("---\n"):
            continue
        end = text.find("\n---", 4)
        if end < 0:
            bad.append("%s 缺收尾的 --- 分隔线" % rel)
            continue
        block = text[4:end]
        try:
            yaml.safe_load(block)
        except yaml.YAMLError as e:
            first = str(e).splitlines()[0] if str(e) else repr(e)
            bad.append("%s: %s" % (rel, first[:160]))
    assert not bad, "frontmatter 不是合法 YAML：\n  " + "\n  ".join(bad)


@requires_expert_shell
def test_plugin_json_meets_marketplace_rules():
    """平台 open.workbuddy.cn/docs/expert 的硬约束——逐条守住：

    - 上传入口禁止二进制：avatar 必须为空/缺省，包内不得有头像图片
    - tags 恰好 3 项
    - quickPrompts 恰好 3 项
    - defaultInitPrompt.{zh,en} 与 quickPrompts[0] 逐字相等
    - displayDescription.zh 40–50 字（平台硬区间，不是只限上限）
    - categoryId 必须在开发规范第八节合法分类集合中
    - plugin 与 name 相同，agentName 与 name 相同
    - skills 指向真实存在的技能目录

    任意一条被破坏就会让上传直接被拒。PyYAML/构建脚本的同类守门是**双层防护**：
    这里守住 plugin.json 的字段形状，build 守住包内的真实文件存在。
    """
    # 开发规范第八节：合法 categoryId 集合——硬规则，乱填直接拒收
    LEGAL_CATEGORY_IDS = {
        "01-ProductDesign", "02-Engineering", "03-GameSpatial", "04-DataAI",
        "05-MarketingGrowth", "06-ContentCreative", "07-SalesCommerce",
        "08-FinanceInvestment", "09-OperationsHR", "10-ProjectQuality",
        "11-SecurityCompliance", "12-IndustryConsultant", "13-TencentZone",
        "14-WorldWise", "15-Education",
    }
    plugin_path = os.path.join(EXPERT_ROOT, ".codebuddy-plugin", "plugin.json")
    with open(plugin_path, encoding="utf-8") as f:
        p = json.load(f)

    # 上传入口实测报"不支持的文件类型: expert.png（禁止上传二进制文件）"：
    # 头像改由平台界面单独上传，清单里不能再指向包内图片。
    avatar = p.get("avatar", "")
    assert not avatar, "avatar 不得指向包内文件，当前：%r" % avatar
    image_exts = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp"}
    images = []
    for dirpath, _dirs, files in os.walk(EXPERT_ROOT):
        for fn in files:
            rel = os.path.relpath(os.path.join(dirpath, fn), EXPERT_ROOT).replace("\\", "/")
            if rel == "assets/cover.png":
                continue  # README 功能配图：唯一豁免的文档资产
            if os.path.splitext(fn)[1].lower() in image_exts:
                images.append(rel)
    assert not images, "专家包内不得有图片等二进制：%s" % images[:8]

    # skills 必须指向真实存在的技能目录
    skills = p.get("skills") or []
    assert skills, "plugin.json 必须用 skills 预加载技能本体"
    for rel in skills:
        full = os.path.join(EXPERT_ROOT, rel.replace("\\", "/"))
        assert os.path.isdir(full), "skills 路径不存在：%s" % full
        assert os.path.isfile(os.path.join(full, "SKILL.md")), "%s 缺 SKILL.md" % rel

    # tags 恰好 3
    assert len(p["tags"]) == 3, "tags 必须恰好 3 项，当前 %d 项" % len(p["tags"])

    # quickPrompts 恰好 3
    assert len(p["quickPrompts"]) == 3, "quickPrompts 必须恰好 3 项，当前 %d 项" % len(p["quickPrompts"])

    # defaultInitPrompt 与 quickPrompts[0] 逐字相等
    init = p.get("defaultInitPrompt", {})
    q0 = p["quickPrompts"][0]
    assert init.get("zh") == q0.get("zh"), \
        "defaultInitPrompt.zh=%r 与 quickPrompts[0].zh=%r 不一致" % (init.get("zh"), q0.get("zh"))
    assert init.get("en") == q0.get("en"), \
        "defaultInitPrompt.en=%r 与 quickPrompts[0].en=%r 不一致" % (init.get("en"), q0.get("en"))

    # displayDescription.zh 必须在平台要求的 40–50 字区间
    dd_zh = p.get("displayDescription", {}).get("zh", "")
    assert 40 <= len(dd_zh) <= 50, \
        "displayDescription.zh 必须 40–50 字，当前 %d 字：%s" % (len(dd_zh), dd_zh)

    # categoryId 在开发规范第八节合法分类集合中
    cid = p.get("categoryId", "")
    assert cid in LEGAL_CATEGORY_IDS, \
        "categoryId %r 不在开发规范第八节合法分类集合中（合法 15 项）" % cid

    # 一致性
    assert p["plugin"] == p["name"], "plugin 与 name 不一致"
    assert p["agentName"] == p["name"], "agentName 与 name 不一致"


@requires_expert_shell
def test_agent_frontmatter_meets_expert_rules():
    """平台 agents/*.md 的 frontmatter 字段：description + 双语 displayName/profession。

    旧版只有 `display_name: 和珅…` 一个字符串，平台读不到 en/zh 与职业头衔；
    `skills` 则决定技能本体是否被预加载。
    """
    yaml = pytest.importorskip(
        "yaml",
        reason="PyYAML 仅作为开发期校验用、不入包；解包副本里这条按理由跳过")
    text = _read(_agent_path())
    assert text.startswith("---\n"), "agent 缺 frontmatter"
    end = text.find("\n---", 4)
    meta = yaml.safe_load(text[4:end])

    assert meta.get("name") == "heshen-chief-secretary"
    assert isinstance(meta.get("description"), str) and meta["description"].strip()
    for key in ("displayName", "profession"):
        val = meta.get(key)
        assert isinstance(val, dict) and val.get("en") and val.get("zh"), \
            "%s 必须是 {en, zh} 双语对象" % key
    assert isinstance(meta.get("maxTurns"), int) and meta["maxTurns"] > 0
    assert meta.get("skills") == ["heshen-chief-secretary"], \
        "agent 的 skills 必须预加载 heshen-chief-secretary"
    assert "display_name" not in meta, "旧版 display_name 字符串字段已废弃"
