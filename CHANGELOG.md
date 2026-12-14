# 更新日志（CHANGELOG）

本项目遵循语义化版本。日期格式 YYYY-MM-DD。

## [1.2.2] - 2026-10-21

### 技能上传规范对齐（open.workbuddy.cn/docs/skill）
- **frontmatter 补齐**：新增必填 `author: Skill of Me` 与 `category: writing`；`description` 收敛为「用途 + 触发词」单句，保留 `name` / `display_name` / `display_name_en` / `description_zh` / `description_en` / `version`。
- **技能 zip 结构收紧**：只收 `{name}/SKILL.md`、`references/`、`scripts/`、`templates/` 与运行时入口 `__main__.py` / `mcp_server.py` / `.env.example`；`tests/`、`conftest.py`、`pytest.ini`、`pyproject.toml`、`README.md`、`_meta.json` 不再进上传包。
- **人设副本**：独立技能包没有 `agents/`，补 `references/persona-kernel.md`（正文与专家内核同步，仅改写相对路径），SKILL.md 改为指向它；新增同步测试防两套入口人格漂移。
- **构建闸**：新增 SKILL.md 必填字段与 `category` 检查、技能包目录两级上限、3MB 体积上限、根目录未归类项直接报错。
- **测试**：新增 `test_skill_frontmatter_meets_upload_rules` 冻结平台字段；版本链统一到 1.2.2。

## [1.2.1] - 2026-10-21

### 上传入口禁二进制：头像移出专家包
- **事故**：专家上传实测两次返回 `不支持的文件类型: expert.png（禁止上传二进制文件）`。1.2.0 按旧规范把 `avatars/expert.png` 当必传素材打进包，上传入口却对所有二进制一票否决。
- **头像外置**：`avatars/expert.png` 移到包外 `_avatar_assets/heshen-chief-secretary-expert.png`，`plugin.json` 删除 `avatar` 字段；头像改在平台界面单独上传。
- **构建闸**：`avatars/` 列入 `BANNED_DIRS`，删除头像白名单与 PNG 尺寸校验；新增"avatar 不指向包内文件"检查；zip 关键文件不再要求头像，零二进制扫描覆盖图片。
- **clean.py**：`avatars/` 纳入清理目录，`.png/.jpg` 不再豁免；`--check` 对头像同样判残留。
- **测试**：`test_reachability` 断言 avatar 为空且整包无图片；`test_clean_tool` 断言头像 PNG 会被清掉；版本链统一到 1.2.1。
- **双包产物**：构建同时输出专家包与技能包（`SKILL.md` 在根），技能入口可直接上传技能包，不必再套专家外壳。专家外壳专属的 8 条测试按布局条件跳过，独立技能包测试同样全绿。
- **顺带校正**：`pyproject.toml` 从 1.0.0 / 118 工具更新为 1.2.1 / 186 工具。

## [1.2.0] - 2026-10-21

### 专家市场规范对齐（结构层）
- **技能本体下沉到 `skills/heshen-chief-secretary/`**。平台专家包不支持包根 `SKILL.md`；1.1.0 的扁平结构会让技能预加载失效。现在包根只保留 `.codebuddy-plugin/`、`agents/`、`avatars/`、`skills/`、`README.md`、`CHANGELOG.md`，`plugin.json` 通过 `"skills": ["./skills/heshen-chief-secretary"]` 预加载。
- **Agent frontmatter 改成平台识别的新格式**：补齐 `description`、双语 `displayName` / `profession`、`maxTurns: 100` 与 `skills: [heshen-chief-secretary]`，删掉旧版单字符串 `display_name`。此前平台读不到英文名、职业头衔与预加载技能。
- **`displayDescription.zh` 从 73 字收到 49 字**。平台最新规范是 **40–50 字**（此前按 ≤100 字执行），超区间会被上传入口拒绝。
- **构建闸同步升级**：新增包根无 `SKILL.md`、`skills` 目录与声明一致、Agent frontmatter 必填字段、头像 **512×512 PNG**、`displayDescription.zh` 40–50 字、双 README 工具数一致等检查；zip 校验改按 `skills/<name>/` 路径取关键文件。

### 加固（本轮复核补修）
- **产物落盘守卫扩到专家包根**：`config.PKG_ROOT` 只覆盖 `skills/<name>/`，四层布局下把 zip/CSV 写进包根 `out/`、`agents/`、`avatars/` 仍会被放行。新增 `config.EXPERT_ROOT`（识别 `.codebuddy-plugin/` 外壳）与 `GUARD_ROOT`，`writable_dir()` 对整个专家包拒写，`data/` 仍例外；回归测试 `test_writable_dir_rejects_expert_package_root`。
- **`clean.py --check` 与构建闸对齐**：此前只把 `.db/.log` 当残留，落在包里的报销 zip、导出 pdf/docx、截图 png 会被判"干净"，直到打包自检或上传才炸。现共用同一份二进制后缀清单，`avatars/expert.png` 仍是唯一白名单；新增 `tests/test_clean_tool.py` 三项（zip/pdf/docx 命中、头像不误删、运行期 `data/` 命中）。
- **口径修正**：`SKILL.md` 的"包内禁止任何二进制"补上平台必传头像这一唯一例外，避免执行时把 `avatars/expert.png` 当违规清掉。

### 新增能力
- **一击式 CLI `__main__.py tools / call`**：WorkBuddy 智能体通过 Bash 就能调用 186 个工具，不再依赖客户端挂载 stdio MCP。
  - `python __main__.py tools --names` 列出工具；`tools` 输出带描述的 JSON。
  - `python __main__.py call <工具> '{"参数":值}'` 一次性调用；参数支持 `@参数.json` 与 `-`（stdin）。
  - 返回体就是工具 JSON；参数错误/未知工具返回退出码 2 与 `ok:false`，不把失败包装成成功。
- **CLI 回归测试** `tests/test_cli.py`：把整段 stdout 交给 `json.loads`，守住“命令跑成功、输出却混了日志”的老毛病；另测未知工具、坏 JSON、非对象参数、`@文件` 参数与 `HESHEN_DATA_DIR` 隔离。

### 文档与测试修复
- **README 全面校正**：删掉“avatar 置空、平台禁二进制”的过期说法；把参考库口径统一为 **23 份深度参考库**（21 门业务 + 通用自检 + Mode A 兜底）；补 CLI、`skills/` 结构、测试与数据目录说明。
- **`tests/test_meeting_manager.py::test_extract_from_transcript` 去掉时间漂移**：原用例把“10月15日”绑在 `store.now().year`，10 月 15 日之后运行会把日期滚到下一年而失败。现固定 `base_date=2026-10-01`，测的是解析口径而不是运行日历。
- 版本链同步到 1.2.0：plugin / SKILL / _meta / agent / README / `initialize` / `python __main__.py version`。

## [1.1.0] - 2026-10-04

### 专家市场（marketplace）合规改造
- **avatar 由空字符串改为必传素材** `avatars/expert.png`（512×512 RGB PNG，2536 bytes，深蓝底 + 朱红印章横笔）。平台专家上传入口把 `avatar` 列为必填并要求相对路径指向 ≤500KB PNG/JPG；旧规则"平台禁一切二进制 → 头像置空"只适用于**技能上传**，专家市场反过来要头像。`clean.py` 与 `build_expert_package.py` 同时更新：前者把 `avatars/` 从 `BANNED_DIRS` 挪出（避免把必传素材清掉）、后者在 `is_banned()` 里给 `avatars/*.{png,jpg,jpeg}` 开白名单，并在 `validate()` 强制头像存在 + 文件存在 + ≤500KB。
- **`displayDescription.zh` 从 169 字裁到 73 字**（硬上限 100），重点保留"取和珅最能的一面"+"对内/对外/对上/对下"+"管账/招投标/发票归集"三条主轴。
- **`tags` 由 5 减到 3**：`Official Writing / Executive Assistant / Finance & Tax`——公文/秘书/财务是上稿率最高的三条业务线；情感支持/招投标并入 quickPrompts。
- **`quickPrompts` 由 4 减到 3**，并让 `defaultInitPrompt.{zh,en} == quickPrompts[0].{zh,en}` 字面相等（"帮我起草一份给上级单位的工作汇报，先给提纲和口径"），平台上传要求这两个字段必须逐字相同否则拒收。
- **回归测试** `tests/test_reachability.py::test_plugin_json_meets_marketplace_rules`：把 avatar / tags / quickPrompts / defaultInitPrompt / displayDescription.zh 长度 / plugin==name / agentName==name 七条 marketplace 字段规则全部冻结成测试，源目录与解压副本各跑一遍；任一条腐烂即失败。
- **zip 内 76 项、`avatars/expert.png` 已打入**（524,048 bytes）；源目录与副本逐字节一致。
- **`categoryId` 由 `07-OfficeAutomation` 改为 `09-OperationsHR`（运营人力）**。平台开发规范第八节给出 15 个合法分类编码（`01-ProductDesign` / `02-Engineering` / ... / `15-Education`），`07-OfficeAutomation` 不在其中。和珅主轴是"首席秘书 + 公文写作 + 团队管理 + 财务/审计/招投标"，跨三个 bucket，单选最贴"运营人力"——执行助理（Executive Assistant）这类岗位本就归运营。`build_expert_package.py` 与 `tests/test_reachability.py::test_plugin_json_meets_marketplace_rules` 同步把 15 项合法集合写死，下次再被误填为"OfficeAutomation"这类自定义值会直接被双层守门挡下。

### 能力可达性版本

### 新增
- **工具扩到 186 个**（team 24 / meeting 21 / schedule 18 / ledger 17 / journal 16 / life 15 / work 14 / mail 10 / doc 10 / tender 10 / deck 10 / audit 7 / kb 7 / invoice 6 / config 1），参考库扩到 **23 份深度参考库**。其中 49 个是"模块里早就实现、也有单元测试，但 MCP 层没挂出来"的失联能力——见下节。
- **失联能力批量接回**：邮箱维护（`mail_thread` / `mail_folders` / `mail_mark_seen` / `mail_move`）、调度运维（`schedule_get` / `pause` / `resume` / `due` / `overdue` / `stats` / `cron_line` / `suggest`）、日志加工（`journal_search` / `monthly_report` / `summary` / `todolist` / `stats` / `export` / `reopen_item` / `reopened`）、文档摸底（`doc_numbers` / `doc_contacts` / `doc_tables` / `estimate_pages` / `summarize_many` / `compare_many`）、财务分析（`ledger_aging` / `budget_vs_actual` / `cost_analysis`）、审计闭环（`audit_cross_check` / `evidence_chain` / `recheck`）、招投标（`tender_collect_materials` / `evaluate_qualification` / `bid_review` / `win_loss_review`）、团队（`team_communication_log` / `get_member` / `one_on_one` / `pending_followups` / `health` / `headcount_plan` / `schedule_interview` / `onboarding_checklist` / `offer_decision`）、知识库（`kb_export_notes` / `sync_dir`）、文稿（`deck_speaking_time` / `word_cloud`）。
- **Schema 自动派生层** `_aug_schema()` / `_augment_schemas()`：从被调方法的真实签名反推缺失的 `properties`（不动 `required`），按 `_NAME_LIST` / `_NAME_ROWS` / `_NAME_OBJ` 名字表判定类型，`_AUG_DESC` 补中文描述，`_coerce_args()` 在 `handle_request` 里按声明类型收敛入参。**共暴露 101 个此前"实现了但 schema 里看不见"的参数**——用户此前无法传的 `now`、`include`、`schedule`、`sections`、`evaluators`、`mode` 等现在是可调用、可校验的正式入参。
- **`store.coerce()`** 共用咽喉点：字符串形式的 JSON 数组/对象、单值伪装数组等入口噪声统一收敛，配合 `store.object_rows()` 的整包信封（rows/entries/items/results）展开。
- **幽灵参数登记台** `_AUG_DEAD` / `_AUG_INTERNAL`：接了却没读的参数、以及内部回调参数，从对外 schema 屏蔽并登记；本版把登记的 7 项全部清零（6 项实现、1 项删除签名），保留该集合作为前向哨兵。
- **参数描述全覆盖**：186 个工具的每一个 `properties` 现在都有中文描述（此前 **518 个参数只有类型，客户端得靠猜**），并改成硬断言守卫 `test_every_param_is_described`——新参数没描述直接失败。
- **一词多义按工具给描述**：`_AUG_DESC_BY_TOOL` + `_POLYSEMOUS`。修掉一处真实描述错误——`mode` 曾以 kb_push 的"推送方式：auto／append／…"留在全局表里，`doc_decode.mode`（看哪副镜片）和 `work_prioritize.mode`（排序口径）拿到了同一句假文案。`mode` / `group_by` / `month` / `days` / `account` / `items` / `headcount` 七个名字改为逐工具定写（例如 `account` 在邮箱类是"已配置邮箱账号名"、在账务类是"科目名"）。
- **描述守卫** `test_tool_names_cited_in_descriptions_are_real`：描述里点名的工具（"看 mail_list_accounts"这一类指引）必须是真实存在的工具名——写着一堵墙，比不写更坏。这一条当场逮到 `mail_accounts` 这个不存在的名字。

### 变更（真缺陷修复，每项配回归测试）
- `meeting_suggest_slots` / `meeting_host_script`：修复入参与空数据路径下的崩溃，无议程、无参会人时给可用骨架而不是报错。
- `ledger_reconcile`：银行流水行参数此前只认单表结构，粘贴工具返回的信封会被判成空——现走 `object_rows`，非空数据不再被静默读成零行。
- `work_load_board`：`department` 过滤触发 `NameError`——修复后按部门切片并**重算** `total_open` / `total_overdue`，空切片给 `manual_steps` 而不是空表。
- `audit_run` / 审计调度：`rules` 与 `scope` 此前口径含糊。现为固定规则组（发票/支出/审批/账务/时间/税务 + 中文别名），两参数取交集，交集为空如实报错；输出带 `rules_reported` / `rules_excluded`，**过滤先于打分**，不会出现"零发现却 40 分"。
- `tender_export_forms`：表单骨架按 `form_set`（bid / qual）分档，预填只填用户给过的字段，资质与业绩一律留空并进 `unfilled`——工具不替用户编业绩。
- **参数错误被报成成功**（一类，3 处）：`store.object_rows()` 的错误文案是**裸字符串**，`team_offer_decision` / `tender_bid_review` / `tender_win_loss_review` 直接 `return err`，经 `mcp_server._normalize()` 会被包成 `{"ok": true, "result": "…必须是数组…"}`——客户端看到调用成功。三处改为返回 `ok:false` + `need` + `manual_steps`，并加通用守卫 `test_prose_in_object_array_param_is_not_reported_as_success`（扫 schema 里全部 27 个对象数组参数，含 `type` 写成 `["array","object"]` 的联合类型，逐个喂白话，谁报成功就点名）。
- `tender_bid_review`：把 `tender_score_bids` 那一条整包贴回来时，逐项分数在 `breakdown` 里没被展开，工具会宣布"各项均未失分"这个**假结论**；现在自动展开 breakdown、多家同贴时只取 `bidder` 匹配那条（对手的分不会被算到我方），并把"没打分"与"打了 0 分"分开——缺分进 `missing_scores`，不再按满分丢失去编弱点。
- `tender_win_loss_review`：`total` 缺失的行过去按 0 分参与排名（名次偏乐观、甚至给出"我方垫底"的假结论）。现在我方缺总分直接拒绝排名，对手缺总分进 `missing_totals` 并提示名次口径偏乐观。
- `tender_evaluate_qualification`：`requirements` 为空时 `all([])` 为真，会输出 `qualified: true`——零条款判合格；现在空要求拒绝下结论。判定同时改成**按材料分句**做正反判断（旧逻辑拿整段材料找"未提供"，别条的否定会算到本条头上），三态之外回 `matched_evidence`，并固定声明"关键词命中不等于资格具备、材料未体现不等于不具备"。
- `tender_collect_materials`：`available` 传"营业执照、审计报告"这类顿号串时，`set()` 会把它按**字**拆开，材料永远对不上；现在走 `store.as_list` 切词并按包含关系互匹配，空清单如实报"归集不出缺件"而不是给 `ok:true` 空表。
- `team_offer_decision`：字符串分数（表格粘贴常见的 `"86.5"`）过去一律进 `unscored`，等于把打过分的候选人踢出排序；现用 `store.number()` 收敛并回 `score_from_text`，`true/false` 仍不算分数。
- `initialize` 握手里的 `serverInfo.version` 硬写成 `1.0.0`：文档链路已升到 1.1.0，客户端读到的却是旧版。改为常量 `SERVER_VERSION`，并由 `test_handshake_version_matches_the_package` 与包版本实时比对。
- **`import mcp_server` 会在导入期劫持 `sys.stdout`**：`silent_stdout()` 写在模块顶层，任何导入方之后的 `print` 全被改道到 stderr。实测 `python __main__.py version` 的版本号、`python __main__.py check` 的整篇体检报告都只出现在 stderr，用户 `v=$(python __main__.py version)` 拿到空串、`... > report.txt` 存下空文件——命令看着跑成功了，输出却不在该在的通道里。现把改道挪进 `main()`：只有真正常驻服务、协议帧要独占 stdout 时才改道，导入不再有副作用；`_PROTO_OUT` 仍在导入期取真句柄。
- `__main__.py` 的 `VERSION = "1.0.0"` 同样是写死的旧版号（与 `initialize` 报旧版一个毛病）：现改为运行时取 `mcp_server.SERVER_VERSION`，导入不了就如实报 `unknown`，不猜号；并由 `test_main_entry_version_matches_the_package` **真起子进程**执行 `python __main__.py version`、拿 stdout 与包版本逐字比对（正是这条测试把上面的 stdout 劫持暴露出来的）。
- 清掉三处会随版本腐烂的旧数字：`tests/test_mcp_server.py` 的 `assert len(TOOLS) >= 118`（升到 186 后等于没断言）改为 `TOOLS` 与 `_DISPATCH` **名字集合双向相等**；stdio 端到端测试的 `>= 118` 改为与真实 `len(TOOLS)` 相等；`references/mode-a-fallback.md` 与 `__main__.py` 文档串里的"118 工具"改为指向 `SKILL.md` 工具目录（唯一被机器校验的地方），不再各写一份。
- `build_expert_package.py` 的三处打包缺陷：① 自检里写死 `check("SKILL.md 工具数=118", "118" in sk)`——文档升到 186 后它反而**放行旧数字**，现改为从 `mcp_server.TOOLS` 反查真实条数；② `clean_source()` 只清包根一层的缓存（`os.path.basename(dirpath) == NAME` 把 scripts/、tests/ 下的 `__pycache__` 全放过了），现递归清理；③ 递归清理用 `rmtree(ignore_errors=True)`，**删不掉的运行期文件被静默咽下**——实测还开着的 `mcp_server` 子进程握着 `data/logs/mcp.log`，脚本照样报"80 项自检全部通过"，源目录却留着残留，`clean.py --check` 当场打脸。现 `clean_source()` 返回 `(已清, 清不掉)`，占用的文件按文件粒度列进 `stuck` 并在打包开头明确警告（zip 内容不受影响：copytree 整目录跳过 `data`），由 `test_clean_source_reports_files_it_could_not_remove` 用"Windows 式占用"注入冻结；④ 自检里 `from mcp_server import TOOLS` 反查工具数时，导入本身就会建 `data/logs/mcp.log`——**刚清干净的源目录被打包脚本自己弄脏**，紧接着 `clean.py --check` 就报残留。现在脚本开头把 `HESHEN_DATA_DIR` 指到临时盘（用户显式设了则不覆盖），`clean.py → build → clean.py --check` 全程报"干净"。
- `audit_run` **零数据返回 `score:100 / risk_level:low`**：一条分录都没有时 18 条规则全部 `not_applicable`，输出却是"满分低风险"，会被直接抄成一份没有依据的合规结论。现改为 `ok:false` + `score:null` + `risk_level:"unknown"` + `data_sufficiency:"none"`，并在 `manual_steps` 里点明"本期未发生业务"不等于"未发现风险"。部分数据可跑时补 `data_sufficiency:"partial"`、`rules_executed` 与 `score_caveat`（"N 条未执行，X 分只覆盖实际执行的 Y 条"）。
- `audit_run` 的 `period.start/end` 过去把"没给期间"写成字符串 `"None"`，下游报告当真日期用；现返回真正的 `null`。
- `work_prioritize(mode=…)`：认不出的口径过去静默按默认打分、却把用户写的错名字原样回显，"口径生效了"是假的。现中文别名归一（`先啃硬骨头`→`eat_the_frog`、`性价比`→`cost_first`），返回规范名，认不出的一律 `ok:false` + `valid_modes` + `valid_aliases`。
- `kb_push` / `kb_pull` / `kb_sync_dir` 的目标名：`local`、`本地`、`markdown`、`LOCAL-MD`、`思源`、`元宝` 等写法过去一律判"未知目标"；现统一归一到 `TARGET_DEFS` 规范名。拒绝时不再只在 `results` 里塞一条 failed，而是顶层 `ok:false` + `need` + `valid_targets`；`kb_pull` 明确不接受 `all`（读回只能一个库），`kb_sync_dir` 在 dry_run 阶段就先验目标，不再对不存在的库给出"计划已生成"。
- **SKILL.md frontmatter 让上传被拒**：`display_name_en: Heshen: Chief Secretary & Mastermind`——值里带裸冒号又没加引号，平台用严格 YAML 解析时报 `mapping values are not allowed here`，整包上传入口直接卡住。值里含 `:` / `&` 等 YAML 保留意义字符一律加引号；由 `test_skill_and_agent_frontmatter_are_valid_yaml` 用 PyYAML 真解析 SKILL.md 与 `agents/*.md` 的 frontmatter，PyYAML 是开发期校验工具、非包依赖，解包副本里这条按理由跳过。

### 新增能力（此前为幽灵参数，现已实现）
- `life_purchase_costs(include=…)`：只统计选中的费用项，模糊匹配，不认识的项目报 `valid_items`，输出 `items_excluded` 并在 note 里说明口径缩水。
- `life_host_plan(schedule=…)`：自定义流程。认 `{stage,minutes,owner,notes}`（中文键同认），也认 `["迎宾","入席"]` 纯环节名数组；缺时长按 15 分钟补并标 `minutes_assumed`，返回 `flow_source` / `flow_minutes`；时长支持 "20 分钟" 这类写法。
- `tender_analyze(sections=…)`：按呈报口径裁剪输出节（项目/时间/资格/技术/商务/评分/废标/递交/风险/含糊 + 中文别名），`ok`/`project`/`gaps`/`reason` 任何裁剪都不动，并回 `sections_reported`。
- `tender_score_bids(evaluators=…)`：核对评委人数与实际打分条数，不一致进 `score_count_mismatch`；五位及以上评委按惯例去掉一个最高分、一个最低分后取平均，`breakdown.trim` 说明算法。评委名单由用户申报，**本模块不核验资格与回避关系**。
- `kb_push(mode=…)`：`auto`（幂等）/ `append`（追加到同名笔记末尾，剥掉正文的 YAML frontmatter）/ `overwrite`（整篇替换）/ `create`（已存在则不动）。Dify 不支持追加，明确报 `failed` 而不是假装成功。
- `work_select_assignee(now=…)`：可指定判定时钟，逾期未办结的工时加倍计入负荷（不加倍会让最该减负的人排名最高）；输出 `overdue_load_hours` 与 caveat，日期看不懂时报 `need: ["now"]`，不接受"下礼拜"。
- `work_ticket(style=…)`：正式公文 / 简洁即时通讯两种文风，未知风格回落正式并给 `valid_styles`。
- `work_load_board(department=…)`、`doc_decode(mode=…)`（六片镜片裁剪字段，`ok`/`kind`/`title`/`coverage`/`warnings`/`manual_steps` 不裁）。
- `doc_summarize_many(group_by=…)`：类型 / 后缀 / 目录 / 不分组四种分组（中文别名同认），`max_files` 超限回 `truncated {scanned, given}` 说明只读了前 N 个，读不到的文件逐条给 `reason`；未知分组值报错并回 `valid_group_by`。
- `doc_compare_many(dimensions=…)`：`title`/`chars`/`numbers`/`keywords` 任选（"篇幅""关键词"等中文别名同认），裁剪时 `path` 与 `ok` 永远保留并回 `dimensions_compared`。
- `team_communication_log(since=…, until=…)`：真按日期窗口筛（此前参数接了不读）。日期认 `2026-10-01` 与"10月2日"，认不出（"下礼拜"）时如实报错并建议留空；**缺时间戳的旧记录不静默丢弃**，带窗口时被排除并计入 `skipped_undated` + `manual_steps`。
- `team_schedule_interview`：面试登记真正落 `interviews.jsonl`（状态"待确认"），并明确"不自动占用日历与会议室"；缺 `when` / 面试官不足两人时给可执行的 `manual_steps`。
- `team_onboarding_checklist`：入职八项带责任人与时限（含保密与廉洁宣讲），档案里没这个人时提示先 `team_upsert_member`，重名命中多人时要求填全名；完成状态需人工登记。

### 测试
- 契约测试扩到四个方向：`required ⊆ 签名`、`properties ⊆ 签名`、`签名 ⊆ properties`（反向守卫，防新增参数漏暴露）、`properties` 不得是实现里没读的幽灵参数（AST 扫描真实方法体）。
- 回归用例规模（按文件实数）：tender 59、work_analyzer 43、audit 42、team 42、doc_reader 34、kb_sync 24、mcp_server 24、reachability 23、output_guards 12、tool_contracts 12，其余模块另有成组用例；本轮共新增 15 项，全套 724 项通过。每个本版修复的缺陷至少一条冻结测试。
- **零数据审计的旧断言被推翻**：`test_empty_entries_not_applicable` 原本冻结的正是"`ok:true` + `score:100`"这个假结论——测试全绿但行为有害时，改行为、不改口径。现改写为 `test_empty_entries_is_not_reported_as_compliant`，并补 `partial` 带 caveat、`full` 不带 caveat 两条边界。
- **失联能力守卫** `tests/test_reachability.py`（23 项）：遍历 14 个模块类的公开方法，凡实现且未挂 MCP 的直接失败——三个确属内部积木的方法（`record_from_task` / `detect_sequential` / `keyword_density`）进白名单并写明理由，白名单本身不得膨胀成垃圾场；同时机器校验 `TOOLS` 与 `_DISPATCH` 双向一一对应、SKILL/README/plugin/_meta/agents **以及 MCP `initialize` 握手**声明的工具数与版本都等于代码里的真实值；新增一条**真起子进程**执行 `python __main__.py version` 并比对 stdout 的守卫，把"入口自报版本"也纳入版本链；新增 `test_plugin_json_meets_marketplace_rules` 冻结 avatar / tags / quickPrompts / defaultInitPrompt / displayDescription.zh 等专家市场字段规则。
- **文档可达性守卫** `test_every_tool_is_explained_in_its_module_lib`：186 个工具按前缀映射到所属深库，任何一个在自己的模块库里查不到就失败；新前缀未登记映射同样失败。
- 186 工具与 186 条 dispatch 一一对应，无孤儿；全部返回值过 `json.dumps(ensure_ascii=False)` 校验；全套 724 项通过。
- **测试跑完不再脏源目录**：新增根 `conftest.py`（并入包），在收集测试模块之前把 `HESHEN_DATA_DIR` 指到一次性临时目录、退出时删净。此前 `import mcp_server` 就会建 `data/logs/mcp.log`，只有部分测试文件自己 monkeypatch，漏掉的（reachability / workflows 这类只调 `handle_request` 的）照样往包里写——`clean.py --check` 报残留，日志被还开着的进程握着时连删都删不掉。用户显式设了 `HESHEN_DATA_DIR` 时不覆盖、也不去删人家的目录。
- **交付验收按解压副本重跑一遍**：zip 解到临时目录后，① 真起 `python mcp_server.py` 子进程走管道做 `initialize` → `notifications/initialized` → `tools/list` → 9 次 `tools/call` 往返（断言 186 工具、版本 1.1.0、**186 个工具的每个参数都有非空描述**、`tender_bid_review`/`team_offer_decision`/`work_prioritize` 对散文与错口径一律 `ok:false`、`kb_push target="local"` 不再报"未知目标"、`audit_run` 零数据 `score:null`/`risk_level:"unknown"`、`kb_targets` 7 个目标、关闭 stdin 后 stdout 无残留帧、stderr 只有日志），外加 `python __main__.py version` 的 stdout 与握手版本逐字相等；② 从解压目录跑全量 pytest（722 项通过 + 2 项按理由跳过——`build_expert_package.py` 与 PyYAML 都是开发期工具、不入包，那两条清源守门与 frontmatter YAML 守门只在源目录跑，跳过原因写在 `importorskip` 里，不是静默略过）。源目录跑绿不等于包跑绿——`pythonpath`、相对路径、被 ignore 掉的文件都只在副本里现形。

### 文档
- `references/` 全部 23 份与实际行为对齐（规则组、返回键名、表单集均按源码核对，不凭记忆）；补 `include` / `schedule` / `sections` / `evaluators` / `mode` / `now` / `style` / `department` 的语义、边界与"不假装成功"的行为。
- 九个模块库补写**工具清单**一节（team 24 / schedule 18 / journal 16 / ledger 17 / doc 10 / mail 10 / tender 10 / deck 10 / audit 7 / kb 7），把 49 个新接回的能力逐个写清参数语义、失败形态与边界承诺（例：`team_offer_decision` 同分不给建议人选、`kb_sync_dir` 默认 dry_run、`ledger_cash_forecast` 仅作流动性预警）。
- 修正与代码相反的旧说明：`schedule-journal.md` 原写"改调度要删旧建新"，实际 `schedule_update` 早就存在且要求调度三选一；`tender-bid.md` 的 `bid_review` / `win_loss_review` 补上 `tender_` 前缀并改写为真实判定口径。
- 版本链统一：`SKILL.md` / `_meta.json` / `.codebuddy-plugin/plugin.json` / `README.md` / `agents/*.md` 的 1.1.0 与 186 工具、23 份参考库一致（`SKILL.md` 的 `mcp_tools` 字段由测试反查真实数量）。
- 本轮新补三处文档：`audit-toolkit.md` 写清"零数据不出分"、`data_sufficiency` / `rules_executed` / `score_caveat` 与 `period` 返回 `null`；`knowledge-base-sync.md` 写清目标名的中文与大小写归一、认不出就 `ok:false` + `valid_targets`、`kb_pull` 不接受 `all`；`work-analysis-delegation.md` 补 `work_prioritize(mode=…)` 的三种口径、中文别名与"认不出口径必须报错"。

## [1.0.0] - 2026-10-03

首个完整版本：和珅·首席秘书与超级智囊。

### 新增
- **人设内核** `agents/heshen-chief-secretary.md`：首席秘书+超级智囊基调，"双副笔"纪律、接活五步闭环、分寸与底线、情绪支持判级、调度规则。
- **入口** `SKILL.md`：触发词、18 路模块路由表、118 工具目录、重要限制。
- **14 个纯标准库工具模块**（`scripts/`）+ 共用层 `config/store/logger_util`：
  - `mail_bridge`（正式邮件收发，未配 SMTP→dry_run 草稿）
  - `invoice_collector`（邮箱归集发票/行程单、分类、结构化、验真、按日期打 zip、报销合规）
  - `task_scheduler`（when/cron/interval，外部"敲门"tick 幂等触发）
  - `work_journal`（工作日志/日报/周报、时间承诺抽取）
  - `doc_reader`（PDF/Word/PPT/txt/md/csv/eml 解读与要点）
  - `finance_ledger`（科目/分录/余额表/对账/报税测算/导出）
  - `audit_toolkit`（审计规则引擎/报告/检查表/定期调度）
  - `tender_toolkit`（招标解析/清单/投标响应/一致性合对/评分筛标/格式导出）
  - `team_manager`（成员/工作量/沟通记录/干系人图谱/催办函）
  - `kb_sync`（ima/Dify/Obsidian/本地 知识库读写与本地兜底）
  - `document_composer`（公文/PPT/图表/文稿体检）
  - `meeting_manager`（会议预定/议程/主持/纪要/决议闭环/导出/周期例会）
  - `work_analyzer`（工作分类/拆解/优先级/授权/交办/选人/督办/复盘/当日计划）
  - `lifestyle_advisor`（置业：房贷/可承受/税费/看房/对比；投资：风险画像/配置/复利/适当性；玩乐：聚餐/宴请/行程/AA/礼品）
- **MCP Server** `mcp_server.py`：手写 JSON-RPC 2.0 over stdio，暴露 **118 个工具**（meeting 21 / life 15 / work 14 / schedule 9 / ledger 8 / team 8 / mail 6 / invoice 6 / journal 6 / tender 6 / kb 5 / deck 5 / doc 4 / audit 4 / config 1）。协议帧走真实 stdout（`_PROTO_OUT`），日志与第三方误打印一律改道 stderr。
- **21 份深度参考库** `references/` + 通用自检清单 `checklist-universal.md` + 零依赖兜底 `mode-a-fallback.md`。
- **测试**：`tests/` 全标准库、不联网，覆盖正常/缺失降级/非法输入/中文变体/JSON 可序列化；MCP 层含 schema↔方法签名完整性断言。

### 合规护栏（贯穿全模块）
- 不做虚假发票/阴阳账/围标串标/拆分规避招标/偷逃税筹划。
- 不因性别、年龄、婚育、地域、学历出身评价或分派他人。
- 涉人事/资金/对外承诺/税务筹划只给"事实+标准+建议+需人工确认"，决定权与签字权归用户。
- 测算类带 `confidence: indicative` 与免责声明；政策参数默认值标 `assumed`+需核验。
- 顾问类不荐标的、不给买卖点、不承诺收益；实时数据不编造，进 `verification_needed`。
- 凭证只走 `HESHEN_` 环境变量、零明文、返回经 `config.redact()`；未配 SMTP 绝不真发。
- 生成产物只写用户指定目录或运行期 `data/`，包内禁止任何二进制（`avatar` 置空）。

### 已知边界
- 联网类能力（发票验真、信息搜集、外部知识库同步）未配置对应接口时返回可操作手动路径，不假装成功。
- 定时任务无常驻线程，依赖外部调度器周期调用 `schedule_tick`。
