# 知识库管理深库（ima / Dify / Obsidian / 本地 四目标入库与检索）

> 适用：把散在对话、报告、调研里的可复用知识**规整成条目、推到正确的库、日后能检索回来**。工具走 `kb_*`（targets/push/pull/search_local/report）。
> 双副笔：入库条目是**标准知识体**（标题/标签/正文分节/出处/时间戳），无人设腔、无第一人称表演。写入只落用户配置的知识库目录或运行期 `data/`，**绝不写进包目录**。

## 〇、三条硬约束（先于一切流程）

1. **凭证零明文。** 所有密钥、token、API Key 只经 `HESHEN_` 前缀环境变量读取；本模块**不索要、不回显、不落盘**任何明文凭证。所有返回值（含错误信息）一律经 `config.redact()` 抹掉疑似密钥串后才外显。用户若在对话里贴出明文密钥，提示"已阅不改存，请改到环境变量"，并停止复述。
2. **敏感信息不进公共区。** 账目明细、薪酬、人事评价、健康记录、家庭私事、未公开客户信息**一律排除在 kb_push 之外**。入库前先做脱敏判断：拿不准就不入库，改存受限文件并告知用户手动处置。库不是垃圾桶——宁可少存，不可错存。
3. **如实降级。** 目标未配置、平台无公开 API（如 ima）、检索不支持——按 `status: failed / skipped / manual` 原样返回并附 `manual_steps`，**绝不假装写入成功、绝不虚构检索结果**。

---

## 一、四类目标：定位与能力差异

| 目标 | 类型 | 配置来源（环境变量） | 定位与能力 | 写入 | 检索 |
|---|---|---|---|---|---|
| `dify` | HTTP 托管 | `HESHEN_DIFY_BASE_URL` + `HESHEN_DIFY_API_KEY`（+ `HESHEN_DIFY_DATASET_ID`） | **带向量检索的托管知识库**，适合团队共享、语义召回、问答增强 | 调 `/document/create-by-text` API | 调 `/retrieve` 检索 API，返回带 `score` 的片段 |
| `obsidian` | 本地文件 | `HESHEN_OBSIDIAN_VAULT` | **本地 Markdown vault**，走目录读写，双链/标签由 Obsidian 自身管理 | 写 `.md` 到 vault 目录（可带子目录 `collection`） | 本地全文子串匹配（标题命中加权） |
| `ima` | 人工导入 | `HESHEN_IMA_EXPORT_DIR` | ima/腾讯元宝**无公开写入 API**，落导出目录后需人工在客户端导入 | 写导出 `.md` + 返回人工导入指引（`status: manual`） | 不支持程序检索，提示在 ima 客户端内手动查 |
| `local_md` | 本地文件 | `HESHEN_LOCAL_MD_DIR` | **兜底本地 Markdown 目录**，无第三方依赖，任何环境可用 | 写 `.md` 到该目录 | 本地全文检索 |

选型口径：**要语义检索/团队问答 → Dify**；**用户已有 Obsidian 笔记体系 → Obsidian**；**要喂给 ima 但只能人工导入 → ima**；**什么都没配 / 只想要一份能带走的文本 → local_md（兜底）**。`kb_push` 可用 `target="all"` 一次推所有已配置目标。

---

## 二、看配置状态：kb_targets / kb_report

动手前先 `kb_targets()`——它逐目标返回 `{name, type, configured, detail}`，一眼看出哪个能写、哪个缺配置：

```
kb_targets() →
{ "ok": true, "targets": [
  { "name": "dify",      "type": "http",   "configured": false, "detail": "Dify 知识库 HTTP API（HESHEN_DIFY_BASE_URL/HESHEN_DIFY_API_KEY）" },
  { "name": "obsidian",  "type": "file",   "configured": true,  "detail": "Obsidian 本地 vault（HESHEN_OBSIDIAN_VAULT）" },
  { "name": "ima",       "type": "manual", "configured": false, "detail": "…需人工导入（HESHEN_IMA_EXPORT_DIR）" },
  { "name": "local_md",  "type": "file",   "configured": false, "detail": "本地 markdown 目录（HESHEN_LOCAL_MD_DIR）" }
]}
```

`configured=false` 就照 `detail` 里的环境变量名去提示用户配，或**改用已配置的目标 / 走本地兜底**，不硬推。`kb_report()` 给各目标条目数、最近更新、失败项汇总，用于定期自检。

---

## 三、把内容规整成适合入库的条目

原始素材（一段调研、一次会商结论）不能整段塞进库。先规整成**结构化条目**：

- **标题（`title`）**：一眼见主题，如"2026 Q3 会员续费竞品定价调研"。标题会经 `_safe_filename` 清洗成文件名（非法字符转 `_`，≤80 字）。
- **标签（`tags`）**：维度标签，便于过滤（如 `["调研","竞品","续费"]`）。约定见第五节。
- **正文分节**：口径说明 / 正文 / 出处 三段式（见模板），一段一个意思。
- **出处（frontmatter `refs` + 正文"出处"节）**：来源名称/链接/文件与数据时点；无出处内容标"待核"或删。
- **时间戳（frontmatter `created`）**：入库时间，`kb_push` 自动补；正文保留"数据时点"与"入库时点"两个口径。
- **置信度（`confidence`）**：沿用 `高/中/低/indicative`，与检索深库（`intel-research.md`）同源。

**条目格式模板**（`kb_push` 会自动加 YAML frontmatter，正文按此写）：
```
--- 由 kb_push 生成的 frontmatter ---
title: 2026 Q3 会员续费竞品定价调研
tags: [调研, 竞品, 续费]
created: 2026-10-03T15:20:00+08:00
source: heshen-chief-secretary
refs: ["竞品A官网价格页 2026-09", "行业报告《订阅经济2026》(B级)"]
confidence: 中
---
## 口径说明
仅供内部参考，正式口径以原始凭证与官方公告为准。实时价格以最新页面为准。

## 正文
- 竞品A：连续包月 25 元（数据时点：2026-09｜来源：官网价格页，A 级）
- 竞品B：年卡 198 元、折算月 16.5 元（数据时点：2026-09）
- 未获取：竞品B 续费率（无一手来源，待核）

## 出处
- 竞品A 官网价格页（A 级，采集 2026-10-03）
- 《订阅经济 2026》行业报告（B 级，区间口径见原文）
```

---

## 四、写入与读回流程

### 4.1 kb_push 写入

`kb_push(content=…, target="obsidian", title=…, tags=[…], collection=…, frontmatter={…}, mode="auto", overwrite=False)`：

- `content` 与 `path` 二选一（`path` 直接读现成 `.md` 文件入库）。
- 对每个目标：先看 `configured`——未配置返回 `failed` + "配置对应 HESHEN_* 环境变量后重试"；`dify` 走 HTTP，`ima` 落导出目录并返回 `manual_steps`，`obsidian/local_md` 落文件。
- **目标名怎么填都认**：`local`、`本地`、`markdown`、` LOCAL-MD ` 都归一到 `local_md`，`思源`→`siyuan`、`元宝`→`ima`、`全部/所有`→`all`。认不出的目标**直接报错**并回 `valid_targets`（不再往 `results` 里塞一条 failed），`kb_sync_dir` 连 dry_run 也先验目标——计划本身没有意义时不该给 `ok:true`。
- `kb_pull` 不接受 `target="all"`：读回只能指定一个库，报错里给的候选已剔除 `all`。
- **多目标失败隔离**：`target="all"` 时单个目标异常不影响其它目标，各返回一条结果；`ok` 只要有一个 `written/skipped/manual` 就为真。
- 返回整体经 `config.redact()` 抹密。

**幂等**：正文算 `hash`（SHA）；同名同内容重复推，文件型返回 `status: skipped`（不重复写），不制造副本。内容变了才生成新版本或按 `overwrite=True` 覆盖。批量入库先在测试目录试推一份看落点与命名，确认无误再整批 `push`。

**`mode` 四档**（写同名笔记时的口径）：

| `mode` | 同名笔记已存在且内容不同 | 用途 |
|---|---|---|
| `auto`（默认） | 序号递增新建副本 | 一般入库，历史版本留着 |
| `append` | 追加到原笔记末尾，保留原 frontmatter（只追加一份正文，不重复 YAML 头），并写明"追加于 <时间>" | 会议记录、日志往同一篇累加 |
| `overwrite` | 整篇替换 | 定稿覆盖草稿 |
| `create` | 返回 `skipped`，一个字都不改 | 已定稿的公告/制度，怕被后续推送冲掉 |

`mode` 取值不在表内时立即返回 `ok: false` + `valid_modes`，不做任何写入；`append/create` 推 `dify` 会返回 `failed` 并说明"Dify 只能整篇新建"——**不假装追加成功**。

### 4.2 kb_pull 检索读回

`kb_pull(query=…, target=…, collection=…, limit=20)`：

- `obsidian` / `local_md`：走本地全文检索（`search_local` 同款打分：标题命中 ×5、正文命中 ×1）。
- `dify`：调检索 API，返回带 `score` 的片段；缺 `dataset_id` 如实报不支持。
- `ima`（manual 型）：返回 `unsupported`，`manual_steps` 提示"在 ima 客户端内手动检索"——**不假装检索到内容**。

### 4.3 未配置时：kb_search_local 本地兜底

`kb_search_local(query=…, root=…, limit=20)` 纯标准库全文子串匹配，`root` 缺省时取已配的 vault/本地目录。**啥都没配也能用**：只要把内容落成 `data/` 下的 Markdown，就能用 `kb_search_local` 兜底找回。这是 Mode A（无依赖环境）的检索退路——`pull` 报不支持时，引导用户把资料放本地目录，用 `search_local` 读回。

---

## 五、命名与标签约定

- **文件名**：取 `title` 清洗（`_safe_filename`：非法字符转 `_`，去首尾点空格，截 80 字）。标题即"主题 + 时间/范围"，避免"笔记 1""新建文档"。
- **子目录（`collection`）**：按条线归置（如 `调研/`、`公文模板/`、`流程SOP/`）；Dify 的 `collection` 映射 dataset，文件型映射子目录。
- **标签（`tags`）**：三层——① 条线（`财务`/`调研`/`会议`…）② 用途（`模板`/`事实`/`决策参考`）③ 时效（`实时`/`年度`）。全库用同一套受控词表，勿随手造新词。
- **口径**：涉政策/税务/法律的条目正文必带"以最新法规与主管机关口径为准"，并标数据时点，与 `intel-research.md` 一致。

---

## 六、常见错情

- 整段原始素材不规整直接入库，检索时命中的是噪声。
- 把敏感信息（薪酬/健康/家庭/客户隐私）推进了公共库（**最严重，违反底线 2**）。
- 目标没配就硬推，然后向用户报"已入库"（**违反底线 3**）。
- 重复推同一份产生副本堆——没利用 `hash` 幂等/`skipped`。
- 无出处的结论入库，日后被当权威引用。
- 标签随手造词，库越用越乱、过滤失效。
- 把 `manual`（ima）目标当可检索库，承诺"能搜回来"。

---

## 七、接入前配置检查清单

- [ ] 已 `kb_targets()` 确认目标 `configured`；未配置的按 `detail` 提示用户配 `HESHEN_*` 环境变量，或改走已配/本地兜底
- [ ] 需要的环境变量（示例）：`HESHEN_OBSIDIAN_VAULT` / `HESHEN_LOCAL_MD_DIR` / `HESHEN_IMA_EXPORT_DIR`；Dify 需 `HESHEN_DIFY_BASE_URL` + `HESHEN_DIFY_API_KEY`（+ `HESHEN_DIFY_DATASET_ID`）
- [ ] 凭证只在环境变量里，全程零明文、不回显；返回值已过 `config.redact()`
- [ ] 入库前逐条做脱敏判断：敏感信息（账目/人事/健康/家庭/客户隐私）**排除在公共区外**
- [ ] 内容已规整成结构化条目：标题 / 标签 / 正文分节（口径·正文·出处） / 出处带数据时点 / created 时间戳 / confidence
- [ ] 文件名与标签走受控词表；`collection` 归置正确
- [ ] 批量入库先试推一份核对落点与命名，再整批 `push`；重复推靠 `hash` 幂等，不制造副本
- [ ] 读回用 `kb_pull`；未配/`manual`/不支持时退回 `kb_search_local` 兜底，并如实说明能力边界
- [ ] ima 已生成导出文件 + 人工导入指引，未假装自动入库
- [ ] 产物写用户知识库目录或 `data/`，**包目录干净**

## 八、Mode A（无 Python/工具不可用）退路

`kb_*` 工具不可用时，不假装已入库：产出**规整好的结构化条目文本**（上面的 frontmatter + 三段式正文）交用户，附目标库的手动导入路径说明（Obsidian 直接把 `.md` 拖入 vault；Dify 在控制台按数据集上传文本；ima 客户端"知识库→导入→本地文件"）。检索退化为请用户把资料放本地目录后由工具读回。凭证仍零明文——需要密钥时说明"请在本地环境变量配置，我不经手明文"。敏感信息同条底线：不进公共区。

## 九、本模块工具清单（7 个，均可直接调用）

`kb_targets` 目标与配置状态（Obsidian/Dify/ima/本地，只显示凭证是否就绪） · `kb_push` 写入（`mode`：`auto` 幂等 / `append` 追加到同名笔记末尾并剥掉正文的 YAML frontmatter / `overwrite` 整篇替换 / `create` 已存在则不动；**Dify 不支持追加，明确报 `failed` 而不是假装成功**） · `kb_pull` 检索读回 · `kb_search_local` 本地全文检索兜底 · `kb_report` 知识库自检报告（哪些目标通、哪些缺凭证） · `kb_export_notes` 把本次工作产出整理成带出处/时间/口径的知识条目，一次推给所有已配置目标 · `kb_sync_dir` 整目录批量入库（**默认 `dry_run` 只出计划不落盘**，核对无误后再传 `dry_run=false`；跳过规则与冲突处理在计划里逐条列明）。

