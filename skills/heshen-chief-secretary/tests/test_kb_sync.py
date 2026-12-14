# -*- coding: utf-8 -*-
"""KnowledgeBaseSync 测试：不联网，HTTP 目标用 monkeypatch 打桩。"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import os

import pytest

from scripts import kb_sync
from scripts.kb_sync import KnowledgeBaseSync, render_frontmatter


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HESHEN_DATA_DIR", str(tmp_path / "data"))
    for k in list(os.environ):
        if k.upper().startswith("HESHEN_") and k.upper() != "HESHEN_DATA_DIR":
            monkeypatch.delenv(k, raising=False)
    return tmp_path


@pytest.fixture
def vault(clean_env, monkeypatch):
    v = clean_env / "vault"
    v.mkdir()
    monkeypatch.setenv("HESHEN_OBSIDIAN_VAULT", str(v))
    return v


def test_targets_unconfigured(clean_env):
    kb = KnowledgeBaseSync()
    res = kb.targets()
    assert res["ok"] is True
    names = [t["name"] for t in res["targets"]]
    assert "obsidian" in names and "dify" in names and "ima" in names
    for t in res["targets"]:
        assert t["configured"] is False
        assert t["type"] in ("file", "http", "manual")
        assert "push" in t and "pull" in t
    ima = next(t for t in res["targets"] if t["name"] == "ima")
    assert ima["type"] == "manual"
    assert ima["pull"] is False
    json.dumps(res, ensure_ascii=False)


def test_push_obsidian_idempotent_and_rename(vault):
    kb = KnowledgeBaseSync()
    r1 = kb.push(content="正文内容：本月费用汇总", title="费用汇总", target="obsidian")
    assert r1["ok"] is True
    assert r1["results"][0]["status"] == "written"
    p1 = r1["results"][0]["path_or_id"]
    assert p1.endswith("费用汇总.md")
    assert r1["hash"]

    r2 = kb.push(content="正文内容：本月费用汇总", title="费用汇总", target="obsidian")
    assert r2["results"][0]["status"] == "skipped"
    assert r2["results"][0]["path_or_id"] == p1

    r3 = kb.push(content="另一版不同内容", title="费用汇总", target="obsidian")
    assert r3["results"][0]["status"] == "written"
    p3 = r3["results"][0]["path_or_id"]
    assert "费用汇总 (2).md" in p3
    # 原文件未被覆盖
    with open(p1, encoding="utf-8") as fh:
        assert "本月费用汇总" in fh.read()
    json.dumps(r3, ensure_ascii=False)


def test_push_overwrite(vault):
    kb = KnowledgeBaseSync()
    kb.push(content="旧内容", title="报告", target="obsidian")
    r = kb.push(content="新内容", title="报告", target="obsidian", overwrite=True)
    assert r["results"][0]["status"] == "written"
    assert r["results"][0]["path_or_id"].endswith("报告.md")
    with open(r["results"][0]["path_or_id"], encoding="utf-8") as fh:
        assert "新内容" in fh.read()


def test_frontmatter_yaml_text():
    text = render_frontmatter({"title": "月度报告", "tags": ["财务", "月度"], "draft": False})
    assert text.startswith("---\n")
    assert text.endswith("---\n\n")
    assert "title: 月度报告" in text
    assert "tags:\n  - 财务\n  - 月度" in text
    assert "draft: false" in text
    assert render_frontmatter(None) == ""


def test_push_multi_target_failure_isolation(vault, monkeypatch):
    monkeypatch.setenv("HESHEN_DIFY_BASE_URL", "https://dify.example.com")
    monkeypatch.setenv("HESHEN_DIFY_API_KEY", "secret-key-12345")
    monkeypatch.setenv("HESHEN_DIFY_DATASET_ID", "ds-1")

    def boom(*a, **kw):
        raise RuntimeError("network down with key secret-key-12345")

    monkeypatch.setattr(kb_sync.KnowledgeBaseSync, "_write_dify", boom)
    kb = KnowledgeBaseSync()
    res = kb.push(content="内容", title="隔离测试", target="all")
    statuses = {r["target"]: r["status"] for r in res["results"]}
    assert statuses["obsidian"] == "written"
    assert statuses["dify"] == "failed"
    assert res["ok"] is True  # 至少一个成功
    json.dumps(res, ensure_ascii=False)


def test_redact_hides_key(vault, monkeypatch):
    secret = "sk-dify-abcdef123456"
    monkeypatch.setenv("HESHEN_DIFY_BASE_URL", "https://dify.example.com")
    monkeypatch.setenv("HESHEN_DIFY_API_KEY", secret)
    monkeypatch.setenv("HESHEN_DIFY_DATASET_ID", "ds-1")

    def leak(*a, **kw):
        raise RuntimeError("auth failed for " + secret)

    monkeypatch.setattr(kb_sync.KnowledgeBaseSync, "_write_dify", leak)
    kb = KnowledgeBaseSync()
    res = kb.push(content="内容", title="保密测试", target="all")
    blob = json.dumps(res, ensure_ascii=False)
    assert secret not in blob
    assert "****" in blob


def test_search_local_chinese(vault):
    (vault / "党建学习.md").write_text("本月党建学习要点：党风廉政建设与作风建设。", encoding="utf-8")
    (vault / "无关.md").write_text("今天天气不错。", encoding="utf-8")
    kb = KnowledgeBaseSync()
    res = kb.search_local("党建")
    assert res["ok"] is True
    assert len(res["hits"]) == 1
    assert res["hits"][0]["title"] == "党建学习"
    assert "党建" in res["hits"][0]["snippet"]
    assert res["hits"][0]["score"] > 0
    json.dumps(res, ensure_ascii=False)


def test_search_local_unconfigured(clean_env):
    kb = KnowledgeBaseSync()
    res = kb.search_local("任意")
    assert res["ok"] is False
    assert res.get("unsupported") is True
    assert res["manual_steps"]


def test_pull_manual_target(clean_env):
    kb = KnowledgeBaseSync()
    res = kb.pull(query="测试", target="ima")
    assert res["ok"] is False
    assert res["unsupported"] is True
    assert res["manual_steps"]


def test_pull_obsidian(vault):
    (vault / "招投标纪要.md").write_text("本次招投标评审会议纪要正文。", encoding="utf-8")
    kb = KnowledgeBaseSync()
    res = kb.pull(query="招投标", target="obsidian")
    assert res["ok"] is True
    assert any("招投标" in h["title"] for h in res["hits"])


def test_sync_dir_dry_run_then_execute(clean_env, monkeypatch):
    src = clean_env / "src"
    src.mkdir()
    (src / "a.md").write_text("甲文档", encoding="utf-8")
    (src / "b.md").write_text("乙文档", encoding="utf-8")
    vault = clean_env / "vault"
    vault.mkdir()
    monkeypatch.setenv("HESHEN_OBSIDIAN_VAULT", str(vault))
    kb = KnowledgeBaseSync()

    plan = kb.sync_dir(str(src), "obsidian", dry_run=True)
    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert len(plan["plan"]) == 2
    assert not (vault / "a.md").exists()

    done = kb.sync_dir(str(src), "obsidian", dry_run=False)
    assert done["ok"] is True
    assert len(done["results"]) == 2
    assert (vault / "a.md").exists() and (vault / "b.md").exists()


def test_export_skill_notes(vault):
    kb = KnowledgeBaseSync()
    res = kb.export_skill_notes("发票归集口径", "本月共归集发票 42 张。", refs=["财务制度第 3 章"])
    assert res["ok"] is True
    assert "obsidian" in res["delivered"]
    assert res["hash"]
    json.dumps(res, ensure_ascii=False)


def test_kb_report(vault):
    (vault / "笔记.md").write_text("内容", encoding="utf-8")
    kb = KnowledgeBaseSync()
    rep = kb.kb_report()
    assert rep["ok"] is True
    obs = next(t for t in rep["targets"] if t["name"] == "obsidian")
    assert obs["configured"] is True
    assert obs["count"] == 1
    assert obs["latest"]
    json.dumps(rep, ensure_ascii=False)


def test_push_invalid_input(clean_env):
    kb = KnowledgeBaseSync()
    res = kb.push()
    assert res["ok"] is False
    assert "content" in res["reason"]
    bad = kb.push(content="x", target="不存在的目标")
    assert bad["ok"] is False
    assert bad["results"] == []          # 认不出的目标不写任何东西
    assert "不存在的目标" in bad["reason"]
    assert bad["need"] == ["target"]
    assert "local_md" in bad["valid_targets"] and "all" in bad["valid_targets"]


def test_target_aliases_are_normalised(clean_env, monkeypatch, tmp_path):
    """"local"、"本地"、"Obsidian" 指的是同一件事，不该逐个拒。"""
    monkeypatch.setenv("HESHEN_LOCAL_MD_DIR", str(tmp_path / "md"))
    monkeypatch.setenv("HESHEN_OBSIDIAN_VAULT", str(tmp_path / "vault"))
    kb = KnowledgeBaseSync()
    for alias in ("local", "本地", " local_md ", "LOCAL-MD", "markdown"):
        r = kb.push(content="正文", title="T", target=alias)
        assert r["ok"] is True, (alias, r)
        assert r["results"][0]["target"] == "local_md"
    r = kb.push(content="正文", title="T", target="Obsidian")
    assert r["ok"] is True and r["results"][0]["target"] == "obsidian"


def test_pull_rejects_unknown_and_all(clean_env):
    kb = KnowledgeBaseSync()
    bad = kb.pull(query="x", target="notion")
    assert bad["ok"] is False and bad["need"] == ["target"]
    assert "notion" not in bad["valid_targets"]
    allr = kb.pull(query="x", target="all")
    assert allr["ok"] is False and "一个" in allr["reason"]
    assert "all" not in allr["valid_targets"], "读回的候选里不该再列 all"


def test_sync_dir_validates_target_before_planning(clean_env, tmp_path):
    """dry_run 也不能对一个不存在的目标给出"计划已生成"。"""
    kb = KnowledgeBaseSync()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.md").write_text("# A", encoding="utf-8")
    r = kb.sync_dir(src_dir=str(src), target="印象笔记")
    assert r["ok"] is False and r["plan"] == []
    assert "印象笔记" in r["reason"] and "valid_targets" in r


# ---------- push 的 mode：幂等 / 追加 / 整篇替换 / 已存在不动 ----------
def _only(res):
    return res["results"][0]


def test_push_append_keeps_single_frontmatter(vault):
    kb = KnowledgeBaseSync()
    assert kb.push(content="第一段正文", title="纪要", target="obsidian")["ok"] is True
    r = kb.push(content="第二段正文", title="纪要", target="obsidian", mode="append")
    assert _only(r)["status"] == "written"
    assert "追加" in _only(r)["reason"]
    text = (vault / "纪要.md").read_text(encoding="utf-8")
    assert "第一段正文" in text and "第二段正文" in text
    # 追加进去的正文不能再带一份 frontmatter，否则笔记结构就散了
    assert text.count("---") == 2
    assert len(list(vault.glob("*.md"))) == 1


def test_push_append_on_new_note_creates_file(vault):
    kb = KnowledgeBaseSync()
    r = kb.push(content="首段", title="新笔记", target="obsidian", mode="append")
    assert _only(r)["status"] == "written"
    assert (vault / "新笔记.md").exists()


def test_push_create_does_not_touch_existing(vault):
    kb = KnowledgeBaseSync()
    kb.push(content="定稿内容", title="公告", target="obsidian")
    r = kb.push(content="另一版内容", title="公告", target="obsidian", mode="create")
    assert _only(r)["status"] == "skipped"
    assert len(list(vault.glob("*.md"))) == 1
    assert "定稿内容" in (vault / "公告.md").read_text(encoding="utf-8")
    steps = " ".join(_only(r)["manual_steps"])
    assert "mode=append" in steps and "overwrite=true" in steps


def test_push_overwrite_replaces_without_flag(vault):
    kb = KnowledgeBaseSync()
    kb.push(content="旧稿", title="通报", target="obsidian")
    r = kb.push(content="新稿", title="通报", target="obsidian", mode="overwrite")
    assert _only(r)["status"] == "written"
    text = (vault / "通报.md").read_text(encoding="utf-8")
    assert "新稿" in text and "旧稿" not in text
    assert len(list(vault.glob("*.md"))) == 1


def test_push_auto_still_makes_numbered_copy(vault):
    kb = KnowledgeBaseSync()
    kb.push(content="旧稿", title="通报", target="obsidian")
    r = kb.push(content="新稿", title="通报", target="obsidian")
    assert _only(r)["status"] == "written"
    assert sorted(p.name for p in vault.glob("*.md")) == ["通报 (2).md", "通报.md"]


def test_push_unknown_mode_lists_valid_and_writes_nothing(vault):
    kb = KnowledgeBaseSync()
    r = kb.push(content="x", title="笔记", target="obsidian", mode="合并")
    assert r["ok"] is False and r["need"] == ["mode"]
    assert r["valid_modes"] == ["auto", "append", "overwrite", "create"]
    assert r["results"] == [] and list(vault.glob("*.md")) == []


def test_push_append_rejected_for_dify(vault, monkeypatch):
    """Dify 只能整篇新建：追加在这里必须明说，不能假装写进去了。"""
    monkeypatch.setenv("HESHEN_DIFY_BASE_URL", "http://dify.invalid/v1")
    monkeypatch.setenv("HESHEN_DIFY_API_KEY", "sk-test")
    kb = KnowledgeBaseSync()
    r = kb.push(content="追加一段", title="笔记", target="dify", mode="append")
    assert r["ok"] is False
    assert "Dify" in _only(r)["reason"] and "append" in _only(r)["reason"]
    assert _only(r)["manual_steps"]
