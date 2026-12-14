# -*- coding: utf-8 -*-
"""珅府数据存储：JSON / JSONL 双形态，原子写，损坏可隔离。

不依赖 sqlite3 二进制产物（避免包内出现数据库文件）。
所有状态文件落在 `data/` 下，运行期生成。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import json
import os
import re
import tempfile
from datetime import datetime, date, timezone, timedelta
from pathlib import Path

from . import config

CN_TZ = timezone(timedelta(hours=8))


def now():
    return datetime.now(CN_TZ)


def now_iso():
    return now().isoformat(timespec="seconds")


def _path(name):
    if Path(name).is_absolute():
        return Path(name)
    return config.data_dir() / name


def read_json(name, default=None):
    p = _path(name)
    if not p.exists():
        return default if default is not None else {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        quarantine = p.with_suffix(p.suffix + ".corrupt")
        try:
            os.replace(p, quarantine)
        except OSError:
            pass
        return default if default is not None else {}


def write_json(name, data):
    """原子写：先写临时文件再 replace，避免中途断电留下半截 JSON。"""
    p = _path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return str(p)


def append_jsonl(name, record):
    p = _path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = dict(record or {})
    rec.setdefault("ts", now_iso())
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return rec


def read_jsonl(name, limit=None):
    p = _path(name)
    if not p.exists():
        return []
    rows = []
    with p.open(encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    if limit:
        rows = rows[-int(limit):]
    return rows


def upsert(name, key_field, record):
    """向 JSON 列表文件按 key_field 幂等插入/更新，返回 (列表, 动作)。"""
    rows = read_json(name, default=[])
    if not isinstance(rows, list):
        rows = []
    action = "created"
    for i, row in enumerate(rows):
        if row.get(key_field) == record.get(key_field):
            merged = dict(row)
            merged.update(record)
            rows[i] = merged
            action = "updated"
            break
    else:
        rows.append(record)
    write_json(name, rows)
    return rows, action


def new_id(prefix="id"):
    return "%s-%s" % (prefix, now().strftime("%Y%m%d%H%M%S%f")[:-3])


def to_csv(rows, columns=None):
    """把 list[dict] 转 CSV 文本（用于导出，Excel 直接可开）。"""
    import csv
    import io

    rows = list(rows or [])
    if not rows:
        return ""
    cols = list(columns or rows[0].keys())
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return "\ufeff" + buf.getvalue()


def parse_date(value, default=None):
    """宽容解析日期：date / datetime / 'YYYY-MM-DD' / 'YYYY/M/D' / 'YYYYMMDD' / 时间戳。"""
    if value is None or value == "":
        return default
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, (int, float)) and abs(value) > 10 ** 8:
        return datetime.fromtimestamp(value, CN_TZ).date()
    text = str(value).strip().replace("年", "-").replace("月", "-").replace("日", "")
    text = text.replace("/", "-").replace(".", "-")
    # 带时区偏移的 ISO 串（如 2026-10-03T14:30:00+08:00 / Z）先转北京时间再取日期
    if "T" in text and ("+" in text[10:] or text.endswith("Z") or "-" in text[11:]):
        try:
            iso = text[:-1] + "+00:00" if text.endswith("Z") else text
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=CN_TZ)
            return dt.astimezone(CN_TZ).date()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m", "%Y%m%d"):
        try:
            return datetime.strptime(text[: len(fmt) + 4], fmt).date()
        except ValueError:
            continue
    try:
        parts = [p for p in text.split("-") if p]
        if len(parts) >= 3:
            return datetime(int(parts[0]), int(parts[1]), int(parts[2])).date()
        if len(parts) == 2:
            return datetime(int(parts[0]), int(parts[1]), 1).date()
    except (ValueError, IndexError):
        pass
    return default


def money(value):
    """金额归一：去千分位与货币符号，保留两位小数（四舍五入用 Decimal）。"""
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

    if value is None:
        return Decimal("0.00")
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    text = str(value).strip().replace(",", "").replace("￥", "").replace("¥", "")
    text = text.replace("$", "").replace("元", "").replace("CNY", "").strip()
    neg = text.startswith("(") and text.endswith(")")
    if neg:
        text = text[1:-1]
    try:
        d = Decimal(text)
    except InvalidOperation:
        return Decimal("0.00")
    if neg:
        d = -d
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def object_rows(value, field, example=None, accept_str=None):
    """规范化"对象数组"入参，返回 `(rows, err)`。

    MCP 客户端偶尔会把对象数组发成字符串数组；直接 `.get()` 会抛
    `'str' object has no attribute 'get'`，把一个参数问题变成一条看不懂的裸异常。
    这里统一拦在前面，给"哪一项、什么类型、该长什么样"的可执行提示。

    - 空值 → `([], None)`，由调用方决定是否算错。
    - 客户端把上一个工具的返回整包贴过来（`{"ok":true,"rows":[…]}`）很常见，
      这里剥出列表再用，而不是把整个信封当成一条记录。
    - `accept_str` 给出键名时，字符串元素按 `{accept_str: 字符串}` 收起（如 items→"任务名"）。
    - 其余非 dict 元素 → 返回错误文案。
    """
    if value is None or value == "":
        return [], None
    if isinstance(value, dict):
        for key in ("rows", "entries", "results", "items"):
            inner = value.get(key)
            if isinstance(inner, (list, tuple)) and inner \
                    and all(isinstance(x, dict) for x in inner):
                return [dict(x) for x in inner], None
        return [dict(value)], None
    if not isinstance(value, (list, tuple)):
        return [], "%s 必须是数组，收到 %s" % (field, type(value).__name__)
    rows = []
    for i, item in enumerate(value):
        if isinstance(item, dict):
            rows.append(item)
            continue
        if accept_str and isinstance(item, str) and item.strip():
            rows.append({accept_str: item.strip()})
            continue
        return [], "%s 必须是对象数组：第 %d 项是 %s（%r）。%s" % (
            field, i + 1, type(item).__name__, str(item)[:40],
            "每项形如 %s" % example if example else "请补齐该项的字段")
    return rows, None


_LIST_SPLIT = re.compile(r"[,，、;；\n|/]+")


def as_list(value):
    """把"一串东西"收成真列表：客户端发逗号串、单条字符串、null 都是常态。

    和 object_rows 的分工：object_rows 管对象数组（元素要 .get()），
    as_list 管字符串数组。元素是 dict 时序列化成 JSON 文本，不静默丢。
    """
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [x.strip() for x in _LIST_SPLIT.split(value) if x and x.strip()]
    if isinstance(value, dict):
        return [str(k).strip() for k in value.keys() if str(k).strip()]
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value) if isinstance(value, (set, frozenset)) else list(value)
        out = []
        for x in items:
            if isinstance(x, dict):
                out.append(json.dumps(x, ensure_ascii=False, sort_keys=True))
            elif x is not None and str(x).strip():
                out.append(str(x).strip())
        return out
    text = str(value).strip()
    return [text] if text else []


_CN_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")


def number(value):
    """"12800"、"12,800.50" 转 float；转不动返回 None（不返回 0，避免空值伪装成分数）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("，", "")
    if not _CN_NUMBER.match(text):
        return None
    try:
        return float(text)
    except ValueError:
        return None


_TRUE_WORDS = {"1", "true", "yes", "y", "on", "是", "需要", "要", "开"}
_FALSE_WORDS = {"0", "false", "no", "n", "off", "否", "不要", "无需", "关"}


def coerce(value, typ=None, item_typ=None):
    """按 inputSchema 声明的类型宽容收敛，转不动就原样返回。

    客户端把数字发成字符串、把数组发成 "张三,李四"、把 JSON 串当对象发都是常态。
    这里只做不会丢信息的形变：真正的取值错误留给各方法的校验分支，
    它们能给出 `need`/`manual_steps`，比一个裸 TypeError 有用。
    """
    if value is None or value == "" or not typ:
        return value
    if typ == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            text = value.strip().lower()
            if text in _TRUE_WORDS:
                return True
            if text in _FALSE_WORDS:
                return False
        return value
    if typ in ("number", "integer"):
        num = number(value)
        if num is None:
            return value
        return int(round(num)) if typ == "integer" else num
    if typ == "string":
        if isinstance(value, str):
            return value
        if isinstance(value, bool) or isinstance(value, (int, float)):
            return str(value)
        return value
    if typ == "array":
        if isinstance(value, (list, tuple)):
            return list(value)
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("[") and text.endswith("]"):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    parsed = None
                if isinstance(parsed, list):
                    return parsed
            if item_typ == "object":
                # 对象数组发成纯文本时没法还原字段，原样交给调用方报错
                return value
            return as_list(value)
        if isinstance(value, dict):
            inner = None
            for key in ("rows", "entries", "items", "results"):
                if isinstance(value.get(key), (list, tuple)):
                    inner = list(value[key])
                    break
            if inner is not None:
                return inner
            return [value] if item_typ == "object" else as_list(value)
        return value
    if typ == "object":
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("{") and text.endswith("}"):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    return value
                return parsed if isinstance(parsed, dict) else value
            return value
        if isinstance(value, (list, tuple)) and len(value) == 1 and isinstance(value[0], dict):
            return dict(value[0])
        return value
    return value


PERIOD_GRANULARITY = {    "week": "week", "本周": "week", "这周": "week", "this_week": "week",
    "上周": "last_week", "last_week": "last_week",
    "month": "month", "本月": "month", "当月": "month", "这个月": "month", "this_month": "month",
    "quarter": "quarter", "本季": "quarter", "本季度": "quarter", "这季度": "quarter", "this_quarter": "quarter",
    "year": "year", "本年": "year", "今年": "year", "全年": "year", "this_year": "year",
    "上月": "last_month", "上个月": "last_month", "last_month": "last_month",
    "上季度": "last_quarter", "last_quarter": "last_quarter",
    "去年": "last_year", "上一年": "last_year", "last_year": "last_year",
}

_CN_QUARTER = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _month_span(year, month):
    start = date(year, month, 1)
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return start, nxt - timedelta(days=1)


def _quarter_span(year, q):
    s, _ = _month_span(year, q * 3 - 2)
    _, e = _month_span(year, q * 3)
    return s, e


def resolve_period(spec, anchor=None, today=None):
    """把期间说法解析成 `(start, end, err)` 闭区间。

    支持 `2026-06` / `2026年6月` / `2026Q2` / `2026-06-01~2026-06-30` /
    `本月` `上月` `本季` `本年` `近30天`，也支持 month/quarter/year/week 粒度词
    （相对 anchor，缺 anchor 则相对今天）。解析不了时 err 非空——调用方要如实
    告诉用户"期间没认出来"，不能默默返回一个当期空白报表。
    """
    if spec is None or str(spec).strip() == "":
        return None, None, "未提供期间"
    today = today or now().date()
    base = parse_date(anchor) or today
    text = str(spec).strip().lower().replace(" ", "")
    # 只替换数字旁的中文日期单位，否则"本月"会被削成"本"、查不到词表
    text = re.sub(r"(?<=\d)年", "-", text)
    text = re.sub(r"(?<=\d)月(?!\d)", "", text)
    text = re.sub(r"(?<=\d)日", "", text)
    text = text.replace("~", "～").replace("—", "～").replace("－", "-").replace("。", ".")

    m = re.match(r"^(\d{4}-\d{1,2}-\d{1,2})[～~\-至到](\d{4}-\d{1,2}-\d{1,2})$", text)
    if m:
        d1, d2 = parse_date(m.group(1)), parse_date(m.group(2))
        if d1 and d2:
            return (d1, d2, None) if d1 <= d2 else (d2, d1, None)

    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", text)
    if m:
        d = parse_date(m.group(0))
        if d:
            return d, d, None

    m = re.match(r"^(\d{4})-(\d{1,2})$", text)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return _month_span(y, mo) + (None,)

    m = re.match(r"^(\d{4})-?q([1-4])$", text)
    if m:
        return _quarter_span(int(m.group(1)), int(m.group(2))) + (None,)

    m = re.match(r"^(\d{4})-?第?([一二三四1234])季度$", text)
    if m:
        return _quarter_span(int(m.group(1)), _CN_QUARTER[m.group(2)]) + (None,)

    m = re.match(r"^第?([一二三四1234])季度$", text)
    if m:
        return _quarter_span(base.year, _CN_QUARTER[m.group(1)]) + (None,)

    m = re.match(r"^(\d{4})$", text)
    if m:
        y = int(m.group(1))
        if 1900 <= y <= 2200:
            return date(y, 1, 1), date(y, 12, 31), None

    m = re.match(r"^近(\d+)[天日]$", text)
    if m:
        days = max(1, int(m.group(1)))
        return base - timedelta(days=days - 1), base, None

    kind = PERIOD_GRANULARITY.get(text)
    if kind is None:
        return None, None, "无法识别的期间：%s（可用 2026-06 / 2026Q2 / 2026-06-01~2026-06-30 / 本月 / 近30天）" % str(spec)[:40]
    # last_* 只是把锚点拨回上一期，粒度词决定区间长度，两步分开算
    granularity = kind.replace("last_", "")
    anchor_day = base
    if kind == "last_month":
        anchor_day = base.replace(day=1) - timedelta(days=1)
    elif kind == "last_quarter":
        q = (base.month - 1) // 3
        return (_quarter_span(base.year, q) if q else _quarter_span(base.year - 1, 4)) + (None,)
    elif kind == "last_year":
        anchor_day = date(base.year - 1, 6, 1)
    elif kind == "last_week":
        anchor_day = base - timedelta(days=7)
    if granularity == "week":
        monday = anchor_day - timedelta(days=anchor_day.weekday())
        return monday, monday + timedelta(days=6), None
    if granularity == "quarter":
        return _quarter_span(anchor_day.year, (anchor_day.month - 1) // 3 + 1) + (None,)
    if granularity == "year":
        return date(anchor_day.year, 1, 1), date(anchor_day.year, 12, 31), None
    return _month_span(anchor_day.year, anchor_day.month) + (None,)
