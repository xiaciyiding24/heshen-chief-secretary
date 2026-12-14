# -*- coding: utf-8 -*-
"""珅府知识库同步：Obsidian / Dify / ima 导出 / 本地 markdown 目录多目标写入与检索。

Obsidian 与文件型目标走本地 .md 写入（幂等：同内容 skipped，重名加 " (2)"）；
Dify 走标准库 urllib.request HTTP API；ima 无公开 API，落导出目录 + 生成导入指引（诚实降级）。
凭证只从 HESHEN_* 环境变量取，返回值一律过 config.redact()。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import hashlib
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import config
from . import store
from .logger_util import get_logger

_log = None


def _get_log():
    global _log
    if _log is None:
        _log = get_logger("kb_sync")
    return _log


# 目标登记表：name -> (类型, 配置 env 探测, 说明)
# type: file=本地文件写入 / http=远端 API / manual=无 API 只能人工导入
TARGET_DEFS = [
    ("obsidian", "file", "Obsidian 本地 vault（HESHEN_OBSIDIAN_VAULT）"),
    ("dify", "http", "Dify 知识库 HTTP API（HESHEN_DIFY_BASE_URL/HESHEN_DIFY_API_KEY）"),
    ("ima", "manual", "ima/腾讯元宝无公开 API，写本地导出目录（HESHEN_IMA_EXPORT_DIR）后人工导入"),
    ("siyuan", "file", "思源笔记本地数据目录（HESHEN_SIYUAN_DIR）"),
    ("yuque", "file", "语雀本地导出目录（HESHEN_YUQUE_DIR）"),
    ("flomo", "file", "flomo 本地导出目录（HESHEN_FLOMO_DIR）"),
    ("local_md", "file", "本地 markdown 目录（HESHEN_LOCAL_MD_DIR）"),
]

INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\r\n]+')

# 用户写目标名的习惯：中文、大小写、连字符混着来。"local"、"本地"、"Obsidian"
# 都是同一件事，逐个拒掉只会让人以为知识库没配。
_TARGET_ALIAS = {
    "local": "local_md", "本地": "local_md", "本地markdown": "local_md",
    "markdown": "local_md", "md": "local_md",
    "obsidianvault": "obsidian", "vault": "obsidian", "思源笔记": "siyuan",
    "siyuannote": "siyuan", "语雀": "yuque", "腾讯元宝": "ima", "元宝": "ima",
    "全部": "all", "所有": "all", "都": "all", "所有目标": "all",
}


def _norm_target(value):
    return re.sub(r"[\s\-_/]+", "", str(value if value is not None else "")).lower()


def resolve_target(value):
    """把用户写法收成规范目标名（含 all）；认不出返回 None。"""
    key = _norm_target(value)
    if not key:
        return None
    if key == "all":
        return "all"
    if key in _TARGET_ALIAS:
        return _TARGET_ALIAS[key]
    for name, _t, _d in TARGET_DEFS:
        if key == _norm_target(name):
            return name
    return None


VALID_TARGET_NAMES = [n for n, _t, _d in TARGET_DEFS] + ["all"]


def _unknown_target(value):
    return {"ok": False, "reason": "没有这个知识库目标：%s" % value,
            "need": ["target"], "valid_targets": list(VALID_TARGET_NAMES),
            "manual_steps": ["先跑 kb_targets 看每个目标的配置状态",
                             "target 可以填 obsidian/dify/ima/siyuan/yuque/flomo/local_md，"
                             "或 all（全部已配置目标）"]}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_filename(title):
    """去掉 Windows/Unix 文件名禁用字符，避免路径注入。"""
    name = INVALID_FILENAME_CHARS.sub("_", str(title or "").strip()).strip(". ")
    return (name or "untitled")[:80]


_FM_BLOCK = re.compile(r"^---\n.*?\n---\n+", re.S)

# 推送方式：追加与"只新建"是秘书日常真需求（会议记录累加、不覆盖已定稿）
PUSH_MODES = ("auto", "append", "overwrite", "create")


def _strip_frontmatter(text):
    """去掉开头的 YAML 块：追加时再塞一份 frontmatter 会把笔记结构弄坏。"""
    return _FM_BLOCK.sub("", str(text or ""), count=1)


def _yaml_escape(value):
    text = str(value)
    if re.search(r'[:#\[\]{}"\'\n]', text) or text != text.strip():
        return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')
    return text


def render_frontmatter(meta):
    """自生成 YAML frontmatter 文本（不依赖 yaml 库），meta 为空返回空串。"""
    if not meta:
        return ""
    lines = ["---"]
    for key, value in meta.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            lines.append("%s:" % key)
            for item in value:
                lines.append("  - %s" % _yaml_escape(item))
        elif isinstance(value, bool):
            lines.append("%s: %s" % (key, "true" if value else "false"))
        else:
            lines.append("%s: %s" % (key, _yaml_escape(value)))
    lines.append("---")
    return "\n".join(lines) + "\n\n"


class KnowledgeBaseSync(object):
    """知识库多目标同步器。所有公开方法返回 dict，不抛业务异常。"""

    def __init__(self):
        pass

    # ---------- 目标与配置 ----------

    def _target_dir(self, name):
        env_map = {
            "obsidian": "OBSIDIAN_VAULT",
            "ima": "IMA_EXPORT_DIR",
            "siyuan": "SIYUAN_DIR",
            "yuque": "YUQUE_DIR",
            "flomo": "FLOMO_DIR",
            "local_md": "LOCAL_MD_DIR",
        }
        raw = config.env(env_map.get(name, ""))
        return Path(raw) if raw else None

    def _target_state(self, name):
        ttype = dict((n, t) for n, t, _ in TARGET_DEFS).get(name)
        if ttype is None:
            return None
        if name == "dify":
            configured = bool(config.env("DIFY_BASE_URL") and config.env("DIFY_API_KEY"))
            detail = config.env("DIFY_BASE_URL") or "未配置 DIFY_BASE_URL/DIFY_API_KEY"
        else:
            d = self._target_dir(name)
            configured = bool(d)
            detail = str(d) if d else "未配置目录环境变量"
        return {"name": name, "type": ttype, "configured": configured, "detail": detail}

    def targets(self):
        """列出全部知识库目标及配置状态；永不抛错。"""
        out = []
        for name, ttype, desc in TARGET_DEFS:
            st = self._target_state(name)
            st["desc"] = desc
            # manual 目标只能推导出文件，pull 不支持；http 双向；file 双向
            st["push"] = True
            st["pull"] = ttype in ("file", "http")
            out.append(st)
        return {"ok": True, "targets": out}

    # ---------- 写入 ----------

    def _write_file_target(self, name, title, body, subdir=None, overwrite=False, mode="auto"):
        """文件型目标写入：同内容 skipped；重名非覆盖加 ' (2)'。返回结果 dict。"""
        base = self._target_dir(name)
        if not base:
            return {"target": name, "status": "failed", "path_or_id": None,
                    "reason": "目标 %s 未配置目录环境变量" % name, "manual_steps": []}
        folder = base / subdir if subdir else base
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"target": name, "status": "failed", "path_or_id": None,
                    "reason": "目录不可写：%s" % exc, "manual_steps": []}
        fname = _safe_filename(title) + ".md"
        candidate = folder / fname
        if candidate.exists():
            try:
                old = candidate.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                old = None
            if old is not None and _sha(old) == _sha(body):
                return {"target": name, "status": "skipped", "path_or_id": str(candidate),
                        "reason": "内容未变化（hash 一致）", "manual_steps": []}
            if old is not None and mode == "append":
                merged = (old.rstrip() + "\n\n<!-- 追加于 %s -->\n\n" % store.now_iso()
                          + _strip_frontmatter(body))
                try:
                    candidate.write_text(merged, encoding="utf-8")
                except OSError as exc:
                    return {"target": name, "status": "failed", "path_or_id": None,
                            "reason": "追加失败：%s" % exc, "manual_steps": []}
                return {"target": name, "status": "written", "path_or_id": str(candidate),
                        "reason": "已追加到同名笔记末尾", "manual_steps": []}
            if old is not None and mode == "create":
                return {"target": name, "status": "skipped", "path_or_id": str(candidate),
                        "reason": "同名笔记已存在，mode=create 不做改动",
                        "manual_steps": ["累加内容用 mode=append", "整篇替换用 overwrite=true"]}
            if not overwrite and mode != "overwrite":
                # 重名且非覆盖：序号递增，不静默覆盖
                stem, n = candidate.stem, 2
                while candidate.exists():
                    candidate = folder / ("%s (%d).md" % (stem, n))
                    n += 1
        try:
            candidate.write_text(body, encoding="utf-8")
        except OSError as exc:
            return {"target": name, "status": "failed", "path_or_id": None,
                    "reason": "写入失败：%s" % exc, "manual_steps": []}
        return {"target": name, "status": "written", "path_or_id": str(candidate),
                "reason": "", "manual_steps": []}

    def _write_ima(self, title, body, overwrite=False, mode="auto"):
        """ima 无公开 API：落导出目录 + 返回人工导入指引。"""
        res = self._write_file_target("ima", title, body, overwrite=overwrite, mode=mode)
        steps = [
            "打开 ima/腾讯元宝客户端 → 知识库 → 导入 → 选择本地文件",
            "选择刚导出的 markdown 文件：%s" % (res.get("path_or_id") or "（写入失败，请先配置 HESHEN_IMA_EXPORT_DIR）"),
            "导入完成后在 ima 内核对标题与标签",
        ]
        res["manual_steps"] = steps
        if res["status"] in ("written", "skipped"):
            res["status"] = "manual"
            res["reason"] = res["reason"] or "ima 无公开 API，已落导出文件，需人工导入"
        return res

    def _dify_request(self, method, path, payload=None):
        """Dify HTTP 调用（标准库 urllib），异常转为 (None, 错误文本)。"""
        base = (config.env("DIFY_BASE_URL") or "").rstrip("/")
        key = config.env("DIFY_API_KEY") or ""
        if not base or not key:
            return None, "Dify 未配置（HESHEN_DIFY_BASE_URL/HESHEN_DIFY_API_KEY）"
        url = base + path
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + key)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return json.loads(raw) if raw.strip() else {}, None
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            return None, "Dify HTTP %s：%s" % (exc.code, body or exc.reason)
        except Exception as exc:  # URLError/超时/JSON 解析失败等
            return None, "Dify 请求失败：%s" % exc

    def _write_dify(self, title, body, collection=None):
        """Dify 按文本建文档；collection 即 dataset_id，缺省读 HESHEN_DIFY_DATASET_ID。"""
        dataset = collection or config.env("DIFY_DATASET_ID")
        if not dataset:
            return {"target": "dify", "status": "failed", "path_or_id": None,
                    "reason": "缺少 dataset_id（参数 collection 或 HESHEN_DIFY_DATASET_ID）",
                    "manual_steps": ["在 Dify 控制台创建知识库，把 dataset id 配进 HESHEN_DIFY_DATASET_ID"]}
        payload = {"name": title, "text": body,
                   "indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}}
        resp, err = self._dify_request("POST", "/v1/datasets/%s/document/create-by-text" % dataset, payload)
        if err:
            return {"target": "dify", "status": "failed", "path_or_id": None,
                    "reason": config.redact(err),
                    "manual_steps": ["把内容另存为 .md 后在 Dify 控制台手动上传"]}
        doc = (resp or {}).get("document") or {}
        return {"target": "dify", "status": "written",
                "path_or_id": str(doc.get("id") or ""), "reason": "", "manual_steps": []}

    def push(self, content=None, path=None, target="obsidian", collection=None,
             title=None, tags=None, frontmatter=None, mode="auto", overwrite=False):
        """幂等推送到一个或全部（target="all"）目标；多目标失败隔离。"""
        resolved = resolve_target(target)
        if resolved is None:
            err = _unknown_target(target)
            err["results"] = []
            err["hash"] = ""
            return err
        target = resolved
        if content is None and path:
            try:
                content = Path(path).read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                return {"ok": False, "results": [], "hash": "",
                        "reason": "读取源文件失败：%s" % exc}
        if content is None:
            return {"ok": False, "results": [], "hash": "",
                    "reason": "content 与 path 至少给一个"}
        title = title or (Path(path).stem if path else "未命名笔记")
        mode = str(mode or "auto").strip().lower()
        if mode not in PUSH_MODES:
            return {"ok": False, "results": [], "hash": "",
                    "reason": "没有这种推送方式： %s" % mode,
                    "need": ["mode"], "valid_modes": list(PUSH_MODES),
                    "manual_steps": ["auto 幂等覆盖／append 追加到同名笔记／overwrite 整篇替换／create 已存在则不动"]}
        meta = dict(frontmatter or {})
        meta.setdefault("title", title)
        if tags:
            meta.setdefault("tags", list(tags))
        meta.setdefault("created", store.now_iso())
        meta.setdefault("source", "heshen-chief-secretary")
        body = render_frontmatter(meta) + str(content)
        digest = _sha(body)

        names = [n for n, _, _ in TARGET_DEFS] if target == "all" else [target]
        results = []
        for name in names:
            try:
                st = self._target_state(name)
                if st is None:
                    results.append({"target": name, "status": "failed", "path_or_id": None,
                                    "reason": "未知目标：%s" % name,
                                    "valid_targets": list(VALID_TARGET_NAMES),
                                    "manual_steps": ["跑 kb_targets 看可用目标"]})
                    continue
                if not st["configured"]:
                    results.append({"target": name, "status": "failed", "path_or_id": None,
                                    "reason": "目标未配置：%s" % st["detail"],
                                    "manual_steps": ["配置对应 HESHEN_* 环境变量后重试"]})
                    continue
                if name == "dify":
                    if mode in ("append", "create"):
                        results.append({"target": name, "status": "failed", "path_or_id": None,
                                        "reason": "Dify 知识库不支持 %s，只能整篇新建" % mode,
                                        "manual_steps": ["追加或保护同名文档请改用 obsidian、local_md、ima 目标",
                                                        "mode=auto 或 overwrite 可以推 Dify"]})
                        continue
                    results.append(self._write_dify(title, body, collection=collection))
                elif name == "ima":
                    results.append(self._write_ima(title, body, overwrite=overwrite, mode=mode))
                else:
                    results.append(self._write_file_target(name, title, body,
                                                           subdir=collection, overwrite=overwrite, mode=mode))
            except Exception as exc:  # 失败隔离：单目标异常不影响其他目标
                _get_log().exception("push %s failed", name)
                results.append({"target": name, "status": "failed", "path_or_id": None,
                                "reason": config.redact("异常：%s" % exc), "manual_steps": []})
        ok = any(r["status"] in ("written", "skipped", "manual") for r in results)
        return json.loads(config.redact(json.dumps(
            {"ok": ok, "results": results, "hash": digest}, ensure_ascii=False)))

    # ---------- 读取 ----------

    def search_local(self, query, root=None, limit=20):
        """纯标准库全文检索：中文子串匹配 + 简单打分（标题命中权重高）。"""
        q = str(query or "").strip()
        if not q:
            return {"ok": False, "hits": [], "reason": "query 不能为空"}
        base = Path(root) if root else self._target_dir("obsidian") or self._target_dir("local_md")
        if not base or not Path(base).exists():
            return {"ok": False, "hits": [], "unsupported": True,
                    "reason": "未配置可检索的本地目录（HESHEN_OBSIDIAN_VAULT 或 HESHEN_LOCAL_MD_DIR）",
                    "manual_steps": ["配置 HESHEN_OBSIDIAN_VAULT 指向本地 vault 后重试"]}
        terms = [t for t in re.split(r"\s+", q) if t]
        hits = []
        for p in Path(base).rglob("*.md"):
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            score = 0.0
            for t in terms:
                body_hits = text.count(t)
                title_hits = p.stem.count(t)
                score += body_hits * 1.0 + title_hits * 5.0
            if score <= 0:
                continue
            idx = min([text.find(t) for t in terms if text.find(t) >= 0] or [0])
            snippet = text[max(0, idx - 40): idx + 120].replace("\n", " ").strip()
            hits.append({"title": p.stem, "path_or_id": str(p),
                         "snippet": snippet, "score": round(score, 2)})
        hits.sort(key=lambda h: -h["score"])
        return {"ok": True, "hits": hits[: int(limit)], "unsupported": False}

    def _pull_dify(self, query, collection=None, limit=20):
        dataset = collection or config.env("DIFY_DATASET_ID")
        if not dataset:
            return {"ok": False, "hits": [], "unsupported": True,
                    "reason": "缺少 dataset_id（参数 collection 或 HESHEN_DIFY_DATASET_ID）"}
        payload = {"query": query, "retrieval_model": {"top_k": int(limit),
                   "score_threshold_enabled": False}}
        resp, err = self._dify_request("POST", "/v1/datasets/%s/retrieve" % dataset, payload)
        if err:
            return {"ok": False, "hits": [], "reason": config.redact(err)}
        hits = []
        for rec in (resp or {}).get("records", []) or []:
            seg = rec.get("segment") or {}
            doc = seg.get("document") or {}
            hits.append({"title": doc.get("name") or seg.get("id") or "",
                         "path_or_id": str(seg.get("document_id") or doc.get("id") or ""),
                         "snippet": (seg.get("content") or "")[:200],
                         "score": rec.get("score") or 0.0})
        return {"ok": True, "hits": hits[: int(limit)], "unsupported": False}

    def pull(self, query=None, target="obsidian", collection=None, limit=20):
        """从知识库读回：文件型走本地检索，Dify 走检索 API，manual 目标如实报不支持。"""
        resolved = resolve_target(target)
        if resolved is None:
            err = _unknown_target(target)
            err["hits"] = []
            return err
        target = resolved
        if target == "all":
            return {"ok": False, "hits": [], "reason": "读回只能指定一个知识库目标，all 是给推送用的",
                    "need": ["target"],
                    "valid_targets": [n for n, _t, _d in TARGET_DEFS],
                    "manual_steps": ["改成 obsidian/dify/ima/siyuan/yuque/flomo/local_md 之一",
                                     "想看每个目标是否已配置：跑 kb_targets"]}
        st = self._target_state(target)
        if st is None:
            err = _unknown_target(target)
            err["hits"] = []
            return err
        if st["type"] == "manual":
            return {"ok": False, "hits": [], "unsupported": True,
                    "reason": "%s 无公开检索 API" % target,
                    "manual_steps": ["在 %s 客户端内手动检索" % target]}
        if not st["configured"]:
            return {"ok": False, "hits": [], "unsupported": True,
                    "reason": "目标未配置：%s" % st["detail"]}
        if target == "dify":
            return self._pull_dify(query or "", collection=collection, limit=limit)
        return self.search_local(query, root=self._target_dir(target), limit=limit)

    # ---------- 批量与汇总 ----------

    def sync_dir(self, src_dir, target, pattern="*.md", recursive=True, dry_run=True):
        """批量把目录内 markdown 推给目标；dry_run=True 只出计划不写入。"""
        resolved = resolve_target(target)
        if resolved is None:
            err = _unknown_target(target)
            err["plan"] = []
            err["results"] = []
            return err
        target = resolved
        src = Path(src_dir)
        if not src.exists() or not src.is_dir():
            return {"ok": False, "reason": "源目录不存在：%s" % src_dir, "plan": [], "results": []}
        files = sorted(src.rglob(pattern) if recursive else src.glob(pattern))
        plan = [{"path": str(f), "title": f.stem, "size": f.stat().st_size} for f in files]
        if dry_run:
            return {"ok": True, "dry_run": True, "plan": plan, "results": [],
                    "reason": "dry_run 模式：共 %d 个文件待同步" % len(plan)}
        results = []
        for f in files:
            r = self.push(path=str(f), target=target)
            results.extend(r.get("results", []))
        ok = any(r["status"] in ("written", "skipped", "manual") for r in results) or not results
        return {"ok": ok, "dry_run": False, "plan": plan, "results": results}

    def export_skill_notes(self, topic, body, refs=None):
        """把一次工作产出整理成知识库条目（含出处/时间/口径），推给所有已配置目标。"""
        meta = {"title": topic, "tags": ["珅府工作笔记"], "created": store.now_iso(),
                "source": "heshen-chief-secretary",
                "refs": list(refs or []), "confidence": "indicative"}
        content = ("## 口径说明\n仅供内部参考，正式口径以原始凭证与主管机关为准。\n\n"
                   "## 正文\n%s\n\n## 出处\n%s" % (
                       body, "\n".join("- %s" % r for r in (refs or ["（未提供）"]))))
        push_res = self.push(content=content, target="all", title=topic, frontmatter=meta)
        summary = {"ok": push_res["ok"], "topic": topic, "hash": push_res.get("hash"),
                   "delivered": [r["target"] for r in push_res["results"]
                                 if r["status"] in ("written", "skipped", "manual")],
                   "failed": [r["target"] for r in push_res["results"] if r["status"] == "failed"],
                   "results": push_res["results"]}
        return summary

    def kb_report(self):
        """各目标条目数、最近更新时间、失败项汇总。"""
        report = {"ok": True, "generated_at": store.now_iso(), "targets": []}
        for name, ttype, _ in TARGET_DEFS:
            st = self._target_state(name)
            entry = {"name": name, "type": ttype, "configured": st["configured"],
                     "count": 0, "latest": None, "error": None}
            if st["configured"] and ttype in ("file", "manual"):
                base = self._target_dir(name)
                try:
                    mds = list(Path(base).rglob("*.md"))
                    entry["count"] = len(mds)
                    if mds:
                        newest = max(mds, key=lambda p: p.stat().st_mtime)
                        entry["latest"] = store.now().fromtimestamp(
                            newest.stat().st_mtime, tz=store.CN_TZ).isoformat(timespec="seconds")
                except OSError as exc:
                    entry["error"] = str(exc)
            elif st["configured"] and ttype == "http":
                entry["count"] = None  # Dify 列表 API 需 dataset_id，报告不强查
            report["targets"].append(entry)
        report["failures"] = [t["name"] for t in report["targets"] if t.get("error")]
        return json.loads(config.redact(json.dumps(report, ensure_ascii=False, default=str)))
