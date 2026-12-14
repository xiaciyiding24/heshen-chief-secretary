# -*- coding: utf-8 -*-
"""build_expert_package.py — WorkBuddy 专家包构建脚本（heshen-chief-secretary）

平台规范（https://open.workbuddy.cn/docs/expert）：
  - 包根只放 .codebuddy-plugin/、agents/、README.md 与 skills/；
    SKILL.md 必须在 skills/<name>/ 下，放包根平台不识别。
  - 上传入口禁止任何二进制：头像 PNG 也会被拒（实测报错见 CHANGELOG 1.2.1），
    头像改由平台界面单独上传，不进包、不写 avatar 字段。
  - tags / quickPrompts 各 3 项；defaultInitPrompt 与第一条 quickPrompt 逐字一致。
  - displayDescription.zh 40–50 字。
  - Agent frontmatter 需 description + 双语 displayName/profession + skills。

流程：
  1. 清理 __pycache__/.pyc/.pytest_cache/运行期 data/
  2. 组装暂存：单一顶层目录 <name>/，技能本体落 skills/<name>/
  3. 规范自检：字段、版本链、结构、工具/参考库数量、零二进制
  4. 打 zip 并重开校验
  5. 产出专家包 zip，并另出一份技能包 zip（SKILL.md 在根，供技能入口）
     - 专家包：<上级>/专家包/heshen-chief-secretary-expert-<版本>.zip
     - 技能包：<包根同级>/heshen-chief-secretary-skill-<版本>.zip

用法：python build_expert_package.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# 自检要 `from mcp_server import TOOLS` 反查真实工具数，而导入 mcp_server 会建
# data/logs/mcp.log——刚清干净的源目录又让打包脚本自己弄脏。运行期数据指到临时盘。
os.environ.setdefault(
    "HESHEN_DATA_DIR", os.path.join(tempfile.gettempdir(), "heshen-build-data"))

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "heshen-chief-secretary"
SKILL_PREFIX = "skills/%s" % NAME
SKILL_ROOT = os.path.join(ROOT, "skills", NAME)
# ROOT = D:\claude 开发\skill of me\heshen-chief-secretary → 上两级是 "D:\claude 开发"
# 产物落同级的 "专家包" 目录：D:\claude 开发\专家包
OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(ROOT)), "专家包")

# 顶层要进包的相对项：技能本体整体在 skills/ 下，不拆散平铺
COPY_ITEMS = [
    ".codebuddy-plugin", "agents", "skills",
    "README.md", "CHANGELOG.md",
]
# 绝不入包：运行期产物、缓存、二进制、构建期文件。
# 上传入口连头像 PNG 都按二进制拒收，avatars/ 一并列入禁项。
BANNED_DIRS = {"__pycache__", ".pytest_cache", "data", ".git", "__MACOSX",
               "avatars"}
BANNED_SUFFIX = (".pyc", ".pyo", ".log", ".tmp", ".db", ".sqlite", ".sqlite3",
                 ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp",
                 ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
                 ".zip", ".gz", ".exe", ".dll", ".so", ".dylib")
BANNED_NAMES = {".DS_Store", "Thumbs.db", "nul", "desktop.ini", "_BUILD_SPEC.md", ".env"}

# 允许的文本扩展名；.env.example 单独放行
ALLOWED_EXT = {".py", ".md", ".json", ".ini", ".toml", ".txt", ".example", ".cfg"}
EXTRA_TEXT_FILES = {".env.example"}

# 技能上传规范（https://open.workbuddy.cn/docs/skill）：
#   {skill-name}/SKILL.md + references/ + scripts/ + templates/；≤3MB；
#   SKILL.md 必填 description / description_zh / description_en / version / author。
# 运行时入口保留在根；tests/conftest/pyproject 等开发文件不进上传包。
SKILL_ROOT_FILES = {"SKILL.md", "__main__.py", "mcp_server.py", ".env.example"}
SKILL_ALLOWED_DIRS = {"references", "scripts", "templates"}
SKILL_DEV_ONLY = {"tests", "conftest.py", "pytest.ini", "pyproject.toml",
                  "README.md", "_meta.json"}
SKILL_REQUIRED_FM = ("description", "description_zh", "description_en",
                     "version", "author")
SKILL_MAX_BYTES = 3 * 1024 * 1024

PLUGIN_FIELDS = ["name", "expertType", "version", "description", "author",
                 "agents", "agentName", "displayName", "profession",
                 "displayDescription", "categoryId",
                 "defaultInitPrompt", "plugin", "tags", "quickPrompts", "skills"]

EXPECTED_SCRIPTS = [
    "config.py", "store.py", "logger_util.py", "mail_bridge.py",
    "invoice_collector.py", "task_scheduler.py", "work_journal.py", "doc_reader.py",
    "finance_ledger.py", "audit_toolkit.py", "tender_toolkit.py", "team_manager.py",
    "kb_sync.py", "document_composer.py", "meeting_manager.py", "work_analyzer.py",
    "lifestyle_advisor.py",
]
EXPECTED_REFS = [
    "official-writing.md", "ppt-craft.md", "analysis-reports.md", "party-building.md",
    "literary-craft.md", "history-philosophy.md", "translation.md",
    "emotional-support.md", "intel-research.md", "team-management.md",
    "email-etiquette.md", "finance-tax.md", "audit-toolkit.md", "tender-bid.md",
    "meeting-minutes.md", "work-analysis-delegation.md", "lifestyle-advisory.md",
    "expense-reimbursement.md", "schedule-journal.md", "knowledge-base-sync.md",
    "document-decoding.md", "checklist-universal.md", "mode-a-fallback.md",
]

# 平台专家市场开发规范第八节：合法 categoryId 集合
LEGAL_CATEGORY_IDS = {
    "01-ProductDesign", "02-Engineering", "03-GameSpatial", "04-DataAI",
    "05-MarketingGrowth", "06-ContentCreative", "07-SalesCommerce",
    "08-FinanceInvestment", "09-OperationsHR", "10-ProjectQuality",
    "11-SecurityCompliance", "12-IndustryConsultant", "13-TencentZone",
    "14-WorldWise", "15-Education",
}


def clean_source():
    """递归清源目录的缓存与运行期产物，返回 (已清, 清不掉)。"""
    removed, stuck = [], []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        for d in list(dirnames):
            if d in BANNED_DIRS or d.endswith(".egg-info"):
                target = os.path.join(dirpath, d)
                shutil.rmtree(target, ignore_errors=True)
                rel = os.path.relpath(target, ROOT)
                if os.path.exists(target):
                    for sub, _dirs, files in os.walk(target):
                        for fn in files:
                            stuck.append(os.path.relpath(os.path.join(sub, fn), ROOT))
                else:
                    removed.append(rel)
                dirnames.remove(d)
        for fn in filenames:
            if fn.endswith((".pyc", ".pyo", ".log", ".tmp")) or fn in BANNED_NAMES:
                target = os.path.join(dirpath, fn)
                rel = os.path.relpath(target, ROOT)
                try:
                    os.remove(target)
                except OSError as e:
                    stuck.append("%s（%s）" % (rel, e.strerror or e))
                else:
                    removed.append(rel)
    return removed, stuck


def is_banned(rel_path):
    parts = rel_path.replace("\\", "/").split("/")
    if any(p in BANNED_DIRS or p.endswith(".egg-info") for p in parts):
        return True
    base = parts[-1]
    if base in BANNED_NAMES:
        return True
    ext = os.path.splitext(base)[1].lower()
    if ext in BANNED_SUFFIX:
        return True
    if base in EXTRA_TEXT_FILES:
        return False
    return ext not in ALLOWED_EXT


def _frontmatter(text):
    if not text.startswith("---\n"):
        return ""
    end = text.find("\n---", 4)
    return text[4:end] if end > 0 else ""


def assemble(staging):
    with open(os.path.join(ROOT, ".codebuddy-plugin", "plugin.json"), encoding="utf-8") as f:
        plugin = json.load(f)
    for item in COPY_ITEMS:
        src = os.path.join(ROOT, item)
        dst = os.path.join(staging, item)
        if not os.path.exists(src):
            continue
        if os.path.isdir(src):
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*BANNED_DIRS))
        else:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    for dirpath, dirnames, filenames in os.walk(staging, topdown=False):
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, staging)
            if is_banned(rel):
                os.remove(full)
        for d in list(dirnames):
            if d in BANNED_DIRS:
                shutil.rmtree(os.path.join(dirpath, d), ignore_errors=True)
    return plugin


def validate(staging, plugin):
    checks = []

    def check(name, cond, detail=""):
        assert cond, "自检失败：%s %s" % (name, detail)
        checks.append((name, detail or "OK"))

    check("name 合法", re.fullmatch(r"[a-z0-9-]+", plugin["name"]) is not None, plugin["name"])
    check("expertType=agent", plugin["expertType"] == "agent")
    check("plugin=name", plugin["plugin"] == plugin["name"])
    check("agentName=name", plugin["agentName"] == plugin["name"])
    for k in PLUGIN_FIELDS:
        check("字段齐全 %s" % k, k in plugin and plugin[k] not in (None, [], {}, ""))

    # 上传入口实测禁传一切二进制（含头像 PNG）：头像由平台界面单独上传，
    # 清单里不能再指向包内图片文件。
    avatar = plugin.get("avatar", "")
    check("avatar 不指向包内文件", not avatar, repr(avatar))

    # 结构：SKILL.md 必须在 skills/<name>/ 下，包根不允许出现 SKILL.md
    check("包根无 SKILL.md", not os.path.exists(os.path.join(staging, "SKILL.md")))
    check("skills 声明", plugin.get("skills") == ["./" + SKILL_PREFIX], str(plugin.get("skills")))
    check("技能目录存在", os.path.isdir(os.path.join(staging, SKILL_PREFIX)), SKILL_PREFIX)

    check("agents 指向存在文件",
          os.path.isfile(os.path.join(staging, "agents", plugin["agentName"] + ".md")))
    check("categoryId 格式",
          re.fullmatch(r"\d{2}-[A-Za-z]+", plugin["categoryId"]) is not None, plugin["categoryId"])
    check("categoryId 在开发规范第八节合法列表中",
          plugin["categoryId"] in LEGAL_CATEGORY_IDS,
          "%s（不在 %d 项合法集合中）" % (plugin["categoryId"], len(LEGAL_CATEGORY_IDS)))
    check("tags 恰好 3 项", len(plugin["tags"]) == 3, str(len(plugin["tags"])))
    check("quickPrompts 恰好 3 项", len(plugin["quickPrompts"]) == 3)
    init_z = plugin.get("defaultInitPrompt", {}).get("zh")
    init_e = plugin.get("defaultInitPrompt", {}).get("en")
    q0 = plugin["quickPrompts"][0]
    check("defaultInitPrompt.zh == quickPrompts[0].zh", init_z == q0.get("zh"),
          "init=%r quick[0]=%r" % (init_z, q0.get("zh")))
    check("defaultInitPrompt.en == quickPrompts[0].en", init_e == q0.get("en"),
          "init=%r quick[0]=%r" % (init_e, q0.get("en")))
    dd_zh = plugin.get("displayDescription", {}).get("zh", "")
    check("displayDescription.zh 40–50 字", 40 <= len(dd_zh) <= 50, "%d 字" % len(dd_zh))
    check("displayName/profession/displayDescription 含 en+zh",
          all(isinstance(plugin[k], dict) and plugin[k].get("en") and plugin[k].get("zh")
              for k in ("displayName", "profession", "displayDescription")))

    # 版本链：plugin / SKILL.md
    with open(os.path.join(staging, SKILL_PREFIX, "SKILL.md"), encoding="utf-8") as f:
        sk = f.read()
    m = re.search(r"^version:\s*['\"]?([\w.]+)", sk, re.M)
    check("SKILL.md 有 version", m is not None)
    if m:
        check("版本一致 plugin/SKILL.md", plugin["version"] == m.group(1),
              "plugin=%s skill=%s" % (plugin["version"], m.group(1)))
    check("SKILL.md 行数≤450", len(sk.splitlines()) <= 450, "%d 行" % len(sk.splitlines()))
    fm_sk = _frontmatter(sk)
    missing_fm = [k for k in SKILL_REQUIRED_FM
                  if not re.search(r"^%s:\s*\S" % re.escape(k), fm_sk, re.M)]
    check("SKILL.md 上传必填字段", not missing_fm, str(missing_fm))
    check("SKILL.md category", re.search(r"^category:\s*\S", fm_sk, re.M) is not None)

    # 工具数不写死：从真实 TOOLS 反查，文档必须与之一致
    sys.path.insert(0, SKILL_ROOT)
    from mcp_server import TOOLS as _TOOLS
    real = str(len(_TOOLS))
    check("SKILL.md 工具数=%s（真实 TOOLS）" % real, real in sk)
    for label, rel in (("技能 README", SKILL_PREFIX + "/README.md"),
                       ("专家 README", "README.md"),
                       ("plugin.description", None)):
        text = plugin["description"] if rel is None else _read(staging, rel)
        nums = set(re.findall(r"(\d{2,3})\s*(?:个)?\s*(?:MCP\s*)?工具", text))
        check("%s 工具数一致" % label, nums == {real}, str(sorted(nums)))

    # 技能目录关键文件与数量
    check("__main__.py 存在", os.path.isfile(os.path.join(staging, SKILL_PREFIX, "__main__.py")))
    check("mcp_server.py 存在", os.path.isfile(os.path.join(staging, SKILL_PREFIX, "mcp_server.py")))
    for s in EXPECTED_SCRIPTS:
        check("scripts/%s" % s,
              os.path.isfile(os.path.join(staging, SKILL_PREFIX, "scripts", s)))
    for r in EXPECTED_REFS:
        check("references/%s" % r,
              os.path.isfile(os.path.join(staging, SKILL_PREFIX, "references", r)))

    # Agent frontmatter 与技能预加载
    ag = _read(staging, "agents/%s.md" % plugin["agentName"])
    fm = _frontmatter(ag)
    check("agent frontmatter 存在", bool(fm))
    check("agent description", re.search(r"^description:\s*\S", fm, re.M) is not None)
    check("agent displayName/profession", "displayName:" in fm and "profession:" in fm)
    check("agent maxTurns", re.search(r"^maxTurns:\s*\d+", fm, re.M) is not None)
    check("agent 预加载技能", re.search(r"^skills:\s*\n(\s*-\s*%s\s*)$" % NAME, fm, re.M) is not None)
    check("agent 双副笔纪律", "双副笔" in ag)
    check("agent 合规底线", "底线" in ag or "合规" in ag)

    # 全包无二进制/禁项扫描
    banned_hits = []
    for dirpath, dirnames, filenames in os.walk(staging):
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), staging)
            if is_banned(rel):
                banned_hits.append(rel)
    check("零二进制/缓存/禁项", not banned_hits, str(banned_hits[:8]))
    return checks


def _read(base, rel):
    with open(os.path.join(base, rel.replace("/", os.sep)), encoding="utf-8") as f:
        return f.read()


def build_skill_zip(version):
    """另出一份技能上传包：{name}/SKILL.md + references/scripts/templates。

    严格按 open.workbuddy.cn/docs/skill 的结构：开发文件（tests、conftest、
    pyproject、README、_meta）不进包；根目录只留 SKILL.md 与运行时入口；
    目录最深两级；整包 ≤3MB 且零二进制。
    """
    out = os.path.join(os.path.dirname(ROOT), "%s-skill-%s.zip" % (NAME, version))
    names = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        def add(full, rel):
            arc = "%s/%s" % (NAME, rel)
            zf.write(full, arc)
            names.append(arc)

        for fn in sorted(os.listdir(SKILL_ROOT)):
            full = os.path.join(SKILL_ROOT, fn)
            if os.path.isfile(full):
                if fn in SKILL_ROOT_FILES:
                    if not is_banned(fn):
                        add(full, fn)
                elif fn in SKILL_DEV_ONLY:
                    continue
                else:
                    raise SystemExit("技能包根出现未归类文件：%s（明确用途后再入包）" % fn)
            elif os.path.isdir(full):
                if fn in SKILL_ALLOWED_DIRS:
                    for dirpath, dirnames, filenames in os.walk(full):
                        dirnames[:] = sorted(d for d in dirnames if d not in BANNED_DIRS)
                        for f in sorted(filenames):
                            fpath = os.path.join(dirpath, f)
                            rel = os.path.relpath(fpath, SKILL_ROOT).replace(os.sep, "/")
                            if is_banned(rel):
                                continue
                            assert rel.count("/") <= 1, \
                                "技能包目录只允许根/一级/文件，过深：%s" % rel
                            add(fpath, rel)
                elif fn in BANNED_DIRS:
                    continue
                elif fn in SKILL_DEV_ONLY:
                    continue
                else:
                    raise SystemExit("技能包根出现未归类目录：%s（明确用途后再入包）" % fn)

    assert names, "技能包为空"
    assert "%s/SKILL.md" % NAME in names, "技能包根缺 SKILL.md"
    assert all(n.startswith(NAME + "/") for n in names), "技能包须单一顶层目录"
    depth = max(n.count("/") for n in names)
    assert depth <= 2, "技能包目录层级过深：%d" % depth
    size = os.path.getsize(out)
    assert size <= SKILL_MAX_BYTES, \
        "技能包 %.1fMB 超过 3MB 上限" % (size / 1024 / 1024)
    fm = _frontmatter(open(os.path.join(SKILL_ROOT, "SKILL.md"), encoding="utf-8").read())
    missing = [k for k in SKILL_REQUIRED_FM
               if not re.search(r"^%s:\s*\S" % re.escape(k), fm, re.M)]
    assert not missing, "SKILL.md 缺上传必填字段：%s" % missing
    assert re.search(r"^category:\s*\S", fm, re.M), "SKILL.md 缺 category"

    checks = [("技能包 SKILL.md 在根", "%s/SKILL.md" % NAME),
              ("技能包顶层结构", "references/scripts + 运行时入口"),
              ("技能包零二进制 %d 项" % len(names), out),
              ("技能包体积≤3MB", "%.0fKB" % (size / 1024)),
              ("技能包必填字段", "description* / version / author / category")]
    print("✅ 技能包构建完成：%s（%d 项，%.0fKB，零二进制）"
          % (out, len(names), size / 1024))
    return checks


def verify_zip(zip_path, top):
    checks = []
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        manifest = "%s/.codebuddy-plugin/plugin.json" % top
        assert manifest in names, \
            "zip 缺清单 %s；根项：%s" % (manifest, sorted({n.split('/')[0] for n in names}))
        checks.append(("zip 清单", manifest))
        roots = {n.split("/")[0] for n in names}
        assert roots == {top}, "zip 应仅含单一顶层目录 %s/，实际：%s" % (top, roots)
        checks.append(("单一顶层目录", top))
        assert "%s/SKILL.md" % top not in names, "SKILL.md 不能放包根"
        for rel in ["agents/%s.md" % NAME, "README.md", "CHANGELOG.md",
                    "%s/SKILL.md" % SKILL_PREFIX, "%s/__main__.py" % SKILL_PREFIX,
                    "%s/mcp_server.py" % SKILL_PREFIX, "%s/scripts/config.py" % SKILL_PREFIX,
                    "%s/scripts/lifestyle_advisor.py" % SKILL_PREFIX,
                    "%s/references/official-writing.md" % SKILL_PREFIX,
                    "%s/references/mode-a-fallback.md" % SKILL_PREFIX]:
            assert "%s/%s" % (top, rel) in names, "zip 缺 %s/%s" % (top, rel)
        checks.append(("关键文件齐备", "agents/skills/scripts/references"))
        bad = [n for n in names if is_banned(n[len(top) + 1:])]
        assert not bad, "zip 含二进制/禁项文件：%s" % bad[:8]
        checks.append(("零二进制断言", "OK"))
        pj = [n for n in names if n.endswith(".codebuddy-plugin/plugin.json")]
        assert len(pj) == 1, "plugin.json 命中数应为 1，实际：%s" % pj
        checks.append(("plugin.json 唯一", pj[0]))
        depth = max(n.count("/") for n in names) + 1
        assert depth <= 7, "目录层级过深：%d" % depth
        checks.append(("深度安全", "最深 %d 段" % depth))
    return checks


def main():
    version = "1.0.0"
    pj_src = os.path.join(ROOT, ".codebuddy-plugin", "plugin.json")
    with open(pj_src, encoding="utf-8") as f:
        version = json.load(f).get("version", version)

    _removed, stuck = clean_source()
    if stuck:
        print("⚠ 源目录有 %d 项清不掉（多为被运行中的进程占用），不影响 zip 内容：" % len(stuck))
        for item in stuck:
            print("    - %s" % item)
        print("  关掉还开着的 mcp_server 子进程后重跑 clean.py 即可。")
    staging = os.path.join(tempfile.gettempdir(), "%s-expert-%s" % (NAME, version))
    if os.path.exists(staging):
        shutil.rmtree(staging)
    os.makedirs(staging)

    plugin = assemble(staging)
    checks = validate(staging, plugin)

    os.makedirs(OUT_DIR, exist_ok=True)
    zip_path = os.path.join(OUT_DIR, "%s-expert-%s.zip" % (NAME, version))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(staging):
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, staging).replace(os.sep, "/")
                if is_banned(rel):
                    continue
                zf.write(full, "%s/%s" % (NAME, rel))

    checks += verify_zip(zip_path, NAME)
    checks += build_skill_zip(version)
    size_kb = os.path.getsize(zip_path) // 1024
    print("✅ 专家包构建完成：%s（%dKB）" % (zip_path, size_kb))
    print("   顶层目录：%s/（清单 %s/.codebuddy-plugin/plugin.json）" % (NAME, NAME))
    print("   技能本体：%s/%s/" % (NAME, SKILL_PREFIX))
    print("   共 %d 项自检全部通过：" % len(checks))
    for name, detail in checks:
        print("   - %s：%s" % (name, detail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
