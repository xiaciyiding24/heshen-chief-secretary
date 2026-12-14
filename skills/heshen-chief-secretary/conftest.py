# -*- coding: utf-8 -*-
"""pytest 全局装置：跑一遍测试不该往包目录里落一个字节。

`scripts.config.data_dir()` 默认写包内 `data/`，而 `import mcp_server` 就会建
`data/logs/mcp.log`。各测试文件自己 monkeypatch 环境变量，漏掉的那几个（reachability、
workflows 这类只调 handle_request 的）照样把源目录弄脏——打包前 `clean.py --check`
报残留，日志被还开着的进程握着时连删都删不掉。

conftest 在收集测试模块之前导入，这里统一把运行期目录指到一次性临时目录；
单个测试要自己的目录仍可再 `monkeypatch.setenv` 覆盖。用户显式设了
`HESHEN_DATA_DIR` 时不动它，也不去删人家的目录。
"""
import atexit
import os
import shutil
import sys
import tempfile

import pytest

sys.dont_write_bytecode = True

# 构建闸测试要 import build_expert_package；它按平台规范不进包，只存在于专家包根。
# 解压副本里这个文件不存在，测试自然 skip；源目录里补上路径，让闸真的跑起来。
_EXPERT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isfile(os.path.join(_EXPERT_ROOT, "build_expert_package.py")):
    sys.path.insert(0, _EXPERT_ROOT)

if not os.environ.get("HESHEN_DATA_DIR"):
    _session_data = tempfile.mkdtemp(prefix="heshen-pytest-data-")
    os.environ["HESHEN_DATA_DIR"] = _session_data
    atexit.register(shutil.rmtree, _session_data, True)


@pytest.fixture(autouse=True)
def _run_in_tmp(tmp_path, monkeypatch):
    """测试一律在一次性目录里跑：相对路径产物（`.`、`out`、`x`）绝不落到源码树。

    从包根、技能目录或任意 cwd 启动 pytest 都不该让包目录多出一个文件。
    """
    monkeypatch.chdir(tmp_path)
