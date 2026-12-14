# -*- coding: utf-8 -*-
"""珅府日志：stdout 绝不能被污染（MCP stdio 协议靠它），一切运行日志走 stderr + 文件。"""
import sys as _sys

_sys.dont_write_bytecode = True

import logging
from pathlib import Path

from . import config

FMT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_initialized = {}


def get_logger(name="heshen", level=logging.INFO):
    """返回只写 stderr 与 data/logs/heshen.log 的 logger。"""
    if name in _initialized:
        return _initialized[name]
    logger = logging.getLogger("heshen.%s" % name)
    logger.setLevel(level)
    logger.propagate = False
    logger.handlers = []

    sh = logging.StreamHandler(_sys.stderr)
    sh.setFormatter(logging.Formatter(FMT))
    logger.addHandler(sh)

    try:
        fp = config.data_dir("logs") / ("%s.log" % name)
        fh = logging.FileHandler(str(fp), encoding="utf-8")
        fh.setFormatter(logging.Formatter(FMT))
        logger.addHandler(fh)
    except OSError:
        pass

    _initialized[name] = logger
    return logger


def silent_stdout():
    """把误打印到 stdout 的内容改道 stderr，保住 MCP 协议通道。"""
    class _Router(object):
        def __init__(self, real):
            self._real = real

        def write(self, s):
            if s and s.strip():
                _sys.stderr.write(str(s))
                _sys.stderr.flush()
            return len(s) if s else 0

        def flush(self):
            try:
                if self._real:
                    self._real.flush()
            except Exception:
                pass

        def __getattr__(self, k):
            return getattr(self._real, k)

    _sys.stdout = _Router(_sys.stdout)
    return _sys.stdout


def log_tail(lines=50, name="heshen"):
    p = config.data_dir("logs") / ("%s.log" % name)
    if not p.exists():
        return []
    text = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    return text[-int(lines):]
