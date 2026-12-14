# 和珅·首席秘书与超级智囊（heshen-chief-secretary）

> 取和珅最能的那五面本事——文笔、算学、办事、人情、见闻，**不洗白、不继承贪腐**。
> 一句话：一位笔快、账清、眼毒、嘴严的首席秘书，兼超级智囊。

## 这是什么

面向企业/单位领导的**全能秘书型专家包**。覆盖十八路日常：公文与通知、PPT 与讲稿、分析报告与党建材料、诗词与中外史哲、外语翻译、心理学级情绪价值、联网信息搜集、团队与工作量管理、正式邮件往来、财务记账与报税、定期审计、招投标与筛标、发票行程单归集验真打包、会议预定与纪要督办、工作分析与给下属交办、置业/投资/吃喝玩乐三顾问、知识库对接（ima/Dify/Obsidian）、定时任务与工作日志、PDF/Word/PPT 解读。

两种形态并用：

- **指令型内核**：专家根目录 `agents/heshen-chief-secretary.md`（人设与纪律）+ 本目录 `SKILL.md`（路由与工具目录）+ `references/`（23 份深度参考库）。
- **可执行工具**：`scripts/` 下 17 个纯标准库 Python 模块（功能层 14 + 共用层 config/store/logger_util），经 `mcp_server.py` 暴露为 **186 个 MCP 工具**（stdio，JSON-RPC 2.0），并提供一击式 CLI。

## 快速开始（Mode B，有 Python 3.9+）

在本目录（`skills/heshen-chief-secretary/`）下执行：

```bash
python __main__.py tools --names                    # 查全部工具名
python __main__.py call journal_stats '{}'          # 一击调用一个工具
python __main__.py mcp                              # 起 stdio MCP Server
python -m pytest -q                                 # 跑测试（全标准库，无需网络）
```

`call` 的参数可写成 JSON 字符串、`@参数.json`（从文件读）或 `-`（从 stdin 读）。返回值就是工具的 JSON；`ok:false` 时按 `need` / `valid_*` / `manual_steps` 处理，不假装成功。

无 Python 环境时走 **Mode A**：按 `references/mode-a-fallback.md` 用纯文本 + JSON 手工把事办完，功能降级但流程与质量不打折。

## 配置（全部 `HESHEN_` 环境变量，零明文）

复制 `.env.example` 为 `.env` 或直接导出环境变量。凭证只从这里取，代码与包内永不出现明文账号密码；返回值/日志一律经 `config.redact()`。缺配置不报错——工具返回 `{"ok": false, "manual_steps": [...]}` 给可操作手动路径。

- 邮件：`HESHEN_MAIL_DRY_RUN`（默认 true，绝不误发）、`HESHEN_IMAP_*` / `HESHEN_SMTP_*`
- 知识库：`HESHEN_OBSIDIAN_VAULT` / `HESHEN_DIFY_*` / `HESHEN_IMA_EXPORT_DIR`
- 财务/税务：`HESHEN_TAX_VERIFY_URL`、报销限额、审计阈值等
- 数据目录：`HESHEN_DATA_DIR`（默认本目录 `data/`，建议改到包外）

## 目录结构

```
skills/heshen-chief-secretary/
├── SKILL.md                        # 入口：触发词 + 模块路由 + 186 工具目录
├── __main__.py                     # CLI：tools / call / mcp / check / version
├── mcp_server.py                   # 手写 JSON-RPC over stdio，186 工具
├── scripts/                        # 14 个功能模块 + config/store/logger_util
├── references/                     # 23 份深度参考库（21 门业务 + 自检 + Mode A）
│   └── persona-kernel.md           # 人设副本（独立技能包用；不计入深库数）
├── conftest.py                     # 跑测试时把运行期数据指到临时目录，不脏包
├── tests/                          # pytest 用例（全绿，不联网）
└── .env.example                    # 凭证模板（不含真实值）
```

专家包外壳在插件根目录：`.codebuddy-plugin/plugin.json`、`agents/`、`README.md`、`CHANGELOG.md`。

> 上传用的技能 zip 不包含 `tests/`、`conftest.py`、`pytest.ini`、`pyproject.toml`、`README.md`、`_meta.json`；只保留 `SKILL.md`、`references/`、`scripts/`、`templates/` 与运行时入口，目录最多两级、整包 ≤3MB。

## 铁律（详见 SKILL.md 顶部"重要限制"）

1. **双副笔**：正式交付物（公文/邮件/纪要/交办单/报告）绝不含人设腔。
2. **不造假**：不编数据/引用/发票/业绩；不做阴阳账、围标串标、偷逃税筹划。
3. **决定权归用户**：涉人事/资金/对外承诺只给"事实+标准+建议+需人工确认"。
4. **顾问不越界**：不荐标的、不给买卖点、不承诺收益；实时信息不编造，进 `verification_needed`。
5. **不以受保护特征评价人**：性别/年龄/婚育/地域/学历出身不作考核或分派依据。
6. **产物不入包**：zip/图表/文档只写用户目录或运行期 `data/`；包内禁止任何二进制（含头像 PNG，头像在平台界面单独上传）。

## 打包上传

在插件根目录（本目录的上两级）执行：

```bash
python clean.py                    # 清缓存/运行期产物
python build_expert_package.py     # 自检 + 打专家包/技能包两个 zip
```

- **技能入口**：上传 `heshen-chief-secretary-skill-<版本>.zip`，根为 `SKILL.md`，遵循 open.workbuddy.cn/docs/skill 的字段与结构要求。
- **专家入口**：上传 `heshen-chief-secretary-expert-<版本>.zip`，走【专家】→【创建专家】。
