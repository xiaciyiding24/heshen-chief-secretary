# -*- coding: utf-8 -*-
"""珅府共用配置层：环境变量读取、路径解析、零明文凭证。

设计原则
- 所有凭证只从环境变量取，代码与包内永不出现明文账号密码。
- 未配置时不抛异常打断流程，返回 `configured=False` 由上层静默降级并给出手动路径。
- 数据目录默认在包内 `data/`，可用 `HESHEN_DATA_DIR` 改到别处（避免污染上传包）。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import os
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
# 四层专家包布局下，技能本体在 <专家包>/skills/<name>/；产物写进专家包根同样算污染。
_EXPERT_CANDIDATE = PKG_ROOT.parent.parent
EXPERT_ROOT = (_EXPERT_CANDIDATE
               if (_EXPERT_CANDIDATE / ".codebuddy-plugin").is_dir() else None)
GUARD_ROOT = EXPERT_ROOT or PKG_ROOT
DEFAULT_DATA_DIR = PKG_ROOT / "data"

PREFIX = "HESHEN_"


class ConfigError(Exception):
    """必需配置缺失。"""


def env(name, default=None):
    """按 `HESHEN_` 前缀读取环境变量，空串视为未配置。"""
    key = name if name.startswith(PREFIX) else PREFIX + name
    val = os.environ.get(key, "")
    if val == "":
        return default
    return val


def env_int(name, default=None):
    raw = env(name)
    if raw is None:
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return default


def env_bool(name, default=False):
    raw = env(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "y", "on")


def env_list(name, default=None):
    """逗号/分号分隔的列表。"""
    raw = env(name)
    if raw is None:
        return list(default or [])
    parts = [p.strip() for p in str(raw).replace(";", ",").split(",")]
    return [p for p in parts if p]


def data_dir(sub=None, create=True):
    base = Path(env("DATA_DIR", str(DEFAULT_DATA_DIR)))
    path = base / sub if sub else base
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def require(name):
    key = name if name.startswith(PREFIX) else PREFIX + name
    val = os.environ.get(key, "")
    if not val:
        raise ConfigError("缺少必需配置 %s（参考 .env.example 设置环境变量）" % key)
    return val


def load_dotenv(path=None):
    """极简 .env 读取（KEY=VALUE，支持 # 注释），已存在的环境变量优先。"""
    p = Path(path) if path else PKG_ROOT / ".env"
    if not p.exists():
        return {}
    loaded = {}
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
            loaded[k] = v
    return loaded


def account(name="default"):
    """邮箱账户配置；支持 `HESHEN_<NAME>_IMAP_HOST` 形式的多账户。

    单账户走裸名（`HESHEN_IMAP_HOST`），多账户走带名字段（`HESHEN_FINANCE_IMAP_HOST`），
    带名字的缺失时回落到裸名。
    """
    def pick(field):
        if name and name != "default":
            val = env("%s_%s" % (str(name).upper(), field))
            if val is not None:
                return val
        return env(field)

    return {
        "name": name,
        "configured": bool(pick("IMAP_HOST") or pick("SMTP_HOST")),
        "imap_host": pick("IMAP_HOST"),
        "imap_port": env_int("IMAP_PORT", 993) if name == "default" else (pick("IMAP_PORT") or 993),
        "smtp_host": pick("SMTP_HOST"),
        "smtp_port": pick("SMTP_PORT") or 465,
        "username": pick("USERNAME") or env("USERNAME"),
        "password": pick("PASSWORD") or env("PASSWORD"),
        "use_ssl": (pick("SSL") or "true").lower() in ("1", "true", "yes", "on"),
        "from_addr": pick("FROM_ADDR") or env("FROM_ADDR"),
    }


def status():
    """返回一份可展示给用户的配置体检结果（绝不含密码明文）。"""
    acc = account()
    return {
        "data_dir": str(data_dir(create=False)),
        "mail": {
            "configured": acc["configured"],
            "imap_host": acc["imap_host"],
            "smtp_host": acc["smtp_host"],
            "username": acc["username"],
        },
        "obsidian": {
            "configured": bool(env("OBSIDIAN_VAULT")),
            "vault": env("OBSIDIAN_VAULT"),
        },
        "dify": {
            "configured": bool(env("DIFY_BASE_URL") and env("DIFY_API_KEY")),
            "base_url": env("DIFY_BASE_URL"),
        },
        "ima": {
            "configured": bool(env("IMA_EXPORT_DIR")),
            "export_dir": env("IMA_EXPORT_DIR"),
        },
        "tax_verify_endpoint": env("TAX_VERIFY_URL"),
        "llm": {
            "configured": bool(env("LLM_API_KEY")),
            "base_url": env("LLM_BASE_URL", "https://api.deepseek.com"),
            "model": env("LLM_MODEL", "deepseek-chat"),
        },
    }


def redact(text, secrets=None):
    """把已知密钥值从任意字符串里抹掉，用于安全回显。"""
    out = str(text)
    candidates = list(secrets or [])
    candidates += [os.environ.get(k, "") for k in os.environ if "PASSWORD" in k or "KEY" in k or "TOKEN" in k]
    for s in candidates:
        if s and len(s) >= 4:
            out = out.replace(s, "****")
    return out


def is_within(path, base):
    """path 是否在 base 之内（含自身）。比字符串 startswith 可靠：
    `D:/pkg` 不该被当成 `D:/pkg-backup` 的子路径。"""
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except (ValueError, OSError):
        return False


def writable_dir(path, create=False, param="output_dir"):
    """校验产物输出目录，返回 `(resolved, err)`。

    规则：产物只落用户指定目录或 `data/`，拒绝专家包内的其他路径——包里一旦
    混进 zip/pptx/csv 就是二进制文件，平台上传校验直接判失败。
    """
    if path is None or not str(path).strip():
        return None, "请指定 %s" % param
    target = Path(str(path).strip()).expanduser()
    try:
        resolved = target.resolve()
    except OSError:
        resolved = Path(target.absolute())
    if is_within(resolved, GUARD_ROOT) and not is_within(resolved, data_dir(create=False)):
        return None, ("不许写专家包目录: %s（data/ 除外）——请把 %s 换到包外，如 D:/导出/"
                      % (resolved, param))
    if create:
        try:
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return None, "输出目录不可写: %s" % redact(str(exc))
    return resolved, None


def as_json(obj, indent=2):
    return json.dumps(obj, ensure_ascii=False, indent=indent, default=str)
