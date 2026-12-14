# 日程与日志深库（定时触发 / 外部敲门 / 工作留痕）

> 适用：把"每周提醒我""月底出个日报""记一下今天干了啥"这类诉求，落成**可触发、可回溯、可汇总**的定时任务与工作日志。工具走 `schedule_*`（add/parse_cron/next_runs/list/tick/reminders/daily_briefing/complete/remove）与 `journal_*`（log/list/daily_report/weekly_report/extract_hints/open_items）。
> 双副笔：提醒话术可带性格，但 `daily_briefing` / 日报 / 周报是**标准呈报体**，无人设腔、无第一人称表演。台账与日志只写运行期 `data/`（`tasks.json`、`journal.jsonl`、`open_items.jsonl`），绝不写进包目录。

## 〇、三条硬约束

1. **无常驻线程。** 本模块不起后台线程、不做常驻循环。到期判定靠**外部调度器周期调用 `schedule_tick`**，模块自己扫 `next_due_at`、执行、生成提醒。没有外部敲门，就没有任何任务会自己触发——这条要先跟用户讲明白。
2. **幂等触发。** `tick` 每次只处理已到期（`next_due_at <= now`）的任务，跑完立即把 `next_due_at` 推到下一次；同一到期点不会被重复执行。外部调度频率（如每 5 分钟一次）**可以低于**任务频率，不会漏也不会重。
3. **敏感信息不进日志。** 账目明细、人事评价、健康状况、家庭私事不写进 `journal_*` 与 `schedule_*` 的文本字段；只记工作事实与待办。时区统一 Asia/Shanghai。

---

## 一、三种触发：把口语翻成表达式

### 1.1 选哪种触发（`schedule_add` 里 when / cron / interval_minutes **恰好选一个**）

| 触发型 | 用在 | 入参 | 口径 |
|---|---|---|---|
| `when` 绝对时间 | 一次性："3 号下午三点提醒我开会" | `when="2026-11-03 15:00"` | 支持 `YYYY-MM-DD HH:MM` / `YYYY年M月D日`；无时间部分默认 09:00 |
| `cron` 周期表达式 | 重复："每个工作日 9 点""每月 1 号""每周一 9 点" | `cron="0 9 * * 1-5"` | 5 段 `分 时 日 月 周`；星期段可用 `MON`–`SUN` 缩写 |
| `interval_minutes` 固定间隔 | "每隔 90 分钟催一次" | `interval_minutes=90` | 至少 1 分钟；从上次触发起算 |

口语转写要先判定：一次性 → `when`；有明确钟点/日历周期 → `cron`；只说"每隔多久"、不锚日历 → `interval_minutes`。给例子时先复述成人话再确认。

### 1.2 cron 速记表（分 时 日 月 周）

字段范围：分 `0-59`｜时 `0-23`｜日 `1-31`｜月 `1-12`｜周 `0-7`（0 与 7 都是周日，1=周一）。`*`=每个位置都命中，`*/n`=每隔 n，`a-b`=区间，`a,b`=枚举。

| 用户说 | cron 表达式 | `parse_cron` 人话化 |
|---|---|---|
| 每天 08:30 | `30 8 * * *` | 每天 08:30 |
| 每个工作日 09:00 | `0 9 * * 1-5` | 每个工作日 09:00 |
| 每个周末 10:00 | `0 10 * * 0,6` | 每个周末 10:00 |
| 每周一 09:00 | `0 9 * * 1` | 每周一 09:00 |
| 每月 1 号 09:00 | `0 9 1 * *` | 每月 1 日 09:00 |
| 周五 17:00（交周报） | `0 17 * * 5` | 每周五 17:00 |
| 每小时整点 | `0 * * * *` | 每小时 |
| 每 15 分钟 | `*/15 * * * *` | 每 15 分钟 |
| 每天 9 点和 14 点 | `0 9,14 * * *` | 每天 9 时的 00 分、14 时的 00 分 |
| 每年 3 月 15 日 09:00 | `0 9 15 3 *` | 每年 3 月 15 日 09:00 |

**转写动作**：拿到口语先 `schedule_parse_cron(expr)` 看 `human` 字段是不是和用户说的一致；不一致就是拆错了，重拆。落库后用 `schedule_next_runs(task_id, count=5)` 打前 5 次触发时刻，念回给用户核对——这是防"表达式对、含义错"的唯一硬手段。

### 1.3 建任务：字段与留痕

`schedule_add(name=…, cron/when/interval_minutes=…, action=…, priority=…, tags=[…])`。

- `name`：必填，动词开头，一眼看出做什么（"提交周报""催回款"）。
- `action` / `payload`：到点要跑的动作（如生成日报文本、发提醒）。写清就写清，写不清就留空，tick 到时按"到期触发（未回传结果）"记一条日志，不编造执行结果。
- `priority` / `tags`：便于 `schedule_list(status)` 过滤。
- 改调度/改内容：走 `schedule_update(task_id, …)`，改调度时 `cron`/`when`/`interval_minutes` **恰好给一个**，其余字段（name/action/priority/tags）按需覆盖；暂停用 `schedule_pause`（保留配置，`tick` 时不再触发）、恢复用 `schedule_resume`；结案用 `schedule_complete(task_id)`、删除用 `schedule_remove(task_id)`，二者都把 `next_due_at` 置空、不再触发。要看单个任务的详情与历史用 `schedule_get`。

---

## 二、外部敲门：tick 模型（怎么让它真的响）

### 2.1 闭环

```
外部调度器（系统 cron / 任务计划程序 / 宿主定时能力）
        │  每 N 分钟（如 5 分钟）跑一次
        ▼
   schedule_tick()
        │  扫 tasks.json，找 status=active 且 next_due_at<=now
        ▼
   命中→ 执行 action → 生成提醒话术 → next_due_at 推进到下一次
   未到期→ 不动
        │
        ▼
   返回 fired / skipped / reminders（并各记一条 journal 日志）
```

没有外部调度器时，`tick` 不会自己发生——此时如实告诉用户"定时不会自动触发"，给两条手动路径：①请用户的宿主/系统定时能力按下面这行去敲；②每次对话时手动调 `schedule_tick()` 补触发到期项。**绝不假装后台在跑。**

### 2.2 落地一行敲门

`schedule_tick` 幂等，外部频率高于任一任务频率即可。用系统 cron 每 5 分钟敲一次：

```
*/5 * * * *  <起 MCP 客户端的脚本> --call schedule_tick
```

（外部调度器每 5 分钟敲一次即可；`tick` 幂等，调度频率可低于任务频率，不会重复触发。若需要成体系的 cron 参考行，可按各任务 `cron` / `interval_minutes` 字段人工列出贴进系统 crontab。）

### 2.3 提醒与巡检

- `schedule_reminders(window_minutes=60)`：未来 60 分钟将到点 + 已逾期项，用于"接下来要盯什么"。
- `schedule_daily_briefing(date)`：**当日安排汇总，呈报体**。含今日到期、逾期清单（带"逾期 N 分钟/未处理"），无人设腔。
- 逾期项 `overdue_minutes` 只在话术里客观描述，不写成催责措辞；处置建议留给用户。

### 2.4 提醒话术：可带性格，但不越界

> 珅爷提醒口径：到点提醒一句话讲清**做什么 + 何时 + 逾期多久**，不施压、不代拍板。例：「'提交周报'已到期（逾期 40 分钟），素材在 `data/`，您现在处理还是我另择时再敲？」
> 正式 `daily_briefing` 段落仍走公文腔：`## 今日到期` 列表 + 时间戳，无称呼无语气词。

---

## 三、工作日志：记什么、怎么记

### 3.1 该记的五要素

一条日志回答：**做了什么 / 结果如何 / 花了多久 / 遗留待办 / 需要谁跟进**。

| 字段（`journal_log`） | 必填 | 写法 |
|---|---|---|
| `category` | 是 | 十一选一：`公文 邮件 财务 招标 会议 人员 报销 提醒 调研 其他`；决定日报/周报分组 |
| `summary` | 是 | 一句话动作，动词开头，"完成××／推进××／受阻于××" |
| `detail` | 否 | 过程要点、依据、口径；敏感明细不落此处 |
| `outcome` | 否 | 结果与状态（成功/受阻/待跟进）；空则不编 |
| `related_person` | 否 | 经手/对接人姓名（只记工作关系，不记私人评价） |
| `tags` | 否 | 便于 `journal_list(keyword)` 召回 |

耗时字段由系统在触发了带时长的动作时自动带出（`duration_minutes`），手记条目可不填。

### 3.2 逐条记录

对话中每完成一件事就 `journal_log(category, summary, outcome=…, related_person=…, tags=…)` 记一条。定时任务被 `tick` 触发时，模块自动补记一条"定时任务「××」到期触发…"的日志，成败以回传结果为准，未回传就写"到期触发（未回传结果）"，**不谎记成功**。

### 3.3 从对话抽"时间承诺与待办"

`journal_extract_hints(text)`：喂一段聊天记录/会议纪要，返回 `hints: [{raw, due, action, confidence, pattern}]`（MCP 侧统一包成 `{ok, hints[]}`）——把"下周三之前给我""月底前催财务出表"这类**时间承诺**自动识别成带截止日的动作。低置信项（`confidence` 小）不直接建任务，先跟用户确认。抽取结果确认后：能定时的走 `schedule_add(when/cron)`，只需跟人跟事的走待办（见 3.5）。

### 3.4 由日志生成日报 / 周报

- `journal_daily_report(date)`：**按 category 分组**罗列当日事件，每条带时间、耗时、结果、经手；开头给总体情况（共 N 件、投入约 X 分钟、正面收尾/受阻各几件）。产出是 Markdown 呈报体。
- `journal_weekly_report(week_of)`：周一到周日为一周，**同类合并**计数（同一 category+summary 累计次数、合计耗时、最近结果），给总体判断（进展顺利/基本平稳/受阻偏多），末尾自动挂"下周待办"（从 `open_items` 推导）。
- 数据不足就不硬凑：无事件写"本日无事件记录"，无待办写"（无未了事项）"，不把缺失粉饰成进展。

### 3.5 待跟进事项（open_items）

`journal_open_items(status="open")` 列未了事项（按 `due` 排序）。事项带 `text / due / owner / status / closed_at`。结案由用户确认后 close，重开留 `reopened_at`，供复盘"承诺反复"。日报/周报与 `schedule_*` 联动：待办里有明确时点的，转成一次 `when` 提醒；无时点的挂在 open_items 里人工盯。

### 3.6 骨架模板（交付/自检用）

**日报骨架**
```
# 工作日报 · YYYY-MM-DD
## 一、总体情况
本日共 N 件，投入约 X 分钟；正面收尾 a 件，受阻 b 件。
## 二、分类进展（按 category）
- 【会议】HH:MM 完成××（约 n 分钟｜结果：…｜经手：…）
- 【调研】HH:MM 推进××（结果：待核｜…）
## 三、待跟进
- ××（限 …／责任人 …）
```

**周报骨架**
```
# 工作周报 · 周一 至 周日
## 一、总体结论
本周 N 件，合并后 M 项；总体判断：…（进展顺利/基本平稳/受阻偏多）。
## 二、分类汇总（合并同类）
- 【公文】××（累计 n 次｜合计约 x 分钟｜最近结果：…）
## 三、下周待办（按未了事项推导）
- ××（限 …／责任人 …）
```

---

## 四、常见错情

- 只建任务不接外部敲门，以为会自己响（**最典型**）；不解释 tick 模型。
- cron 拆对了表达式、含义却错——没跑 `parse_cron`/`next_runs` 回读核对。
- 一次性诉求错用 cron，或周期诉求错用 `when`。
- 把提醒话术的人设腔带进 `daily_briefing` / 日报 / 周报。
- 日志记了敏感明细（薪酬、病情、家庭），或 `outcome` 空着却编成"已办完"。
- `extract_hints` 的低置信承诺未经确认就建成任务。
- 逾期项写成催责、追责措辞。

## 五、检查清单（交付前逐条打勾）

- [ ] 触发型选对（when/cron/interval **只一个**），口语→表达式后人话一致
- [ ] 新任务已 `schedule_next_runs` 回读前 5 次触发时刻并与用户口头核对
- [ ] cron 任务已确认外部调度器（或宿主定时）按 `*/5` 敲 `schedule_tick`；无外部能力时已如实告知并给手动路径
- [ ] 未起常驻线程；说明依赖 tick 幂等（外部频率可低于任务频率）
- [ ] 提醒话术带性格但不施压；`daily_briefing`/日报/周报是呈报体、无人设腔
- [ ] 日志五要素齐全（做了什么/结果/耗时/待办/需跟进），敏感信息未入日志
- [ ] `extract_hints` 结果中低置信承诺先确认再落地
- [ ] 数据缺口如实记（无事件/无待办/未回传结果），不编进展
- [ ] 产物写 `data/`，包目录干净

## 六、本模块工具清单（18 + 16 个，均可直接调用）

**调度 `schedule_*`**：`schedule_add` 建任务（when/cron/interval_minutes 恰好一个） · `schedule_parse_cron` 表达式→人话回读 · `schedule_next_runs` 未来 N 次触发时刻（新建/改调度后必回读） · `schedule_list` 任务列表（可按 status 过滤） · `schedule_get` 单任务详情含下次触发与历史 · `schedule_update` 改任务（改调度时三选一） · `schedule_pause` / `schedule_resume` 暂停与恢复（保留配置） · `schedule_tick` 处理到期（无常驻线程，靠外部敲门） · `schedule_due` 当前到期未办 · `schedule_overdue` 逾期未办呈报体报告（含挂了多久，措辞不追责） · `schedule_reminders` 窗口内提醒 · `schedule_daily_briefing` 当日汇总 · `schedule_stats` 触发统计（默认近 30 天，看提醒是否真在跑） · `schedule_complete` / `schedule_remove` 结案与删除 · `schedule_cron_line` 导出可直接粘进 crontab 的行（含本包绝对路径） · `schedule_suggest` 从人话抽提醒方案（"每周五下午提醒我交周报"→建议的 cron 与文案，**需你确认后才建任务**）

**日志 `journal_*`**：`journal_log` 记一条（五要素） · `journal_list` 查询 · `journal_search` 中文关键词检索（按标点切词，全命中才算，返回带省略号的上下文） · `journal_daily_report` / `journal_weekly_report` / `journal_monthly_report` 日报·周报·月报 · `journal_summary` 任意区间的汇总文本 · `journal_todolist` 从日志生成当日待办（未了事项 + 时间承诺，带逾期标记） · `journal_extract_hints` 抽时间承诺（低置信先确认） · `journal_open_items` 待跟进清单 · `journal_add_open_item` 手工登记（不等日志抽取时用） · `journal_close_item` 销办（写明缘由） · `journal_reopen_item` 重开已销办事项（缘由入档，便于复盘"承诺反复"） · `journal_reopened` 翻案清单 · `journal_stats` 记录统计（记了多少、哪些类别在漏） · `journal_export` 导出 CSV/Markdown 文本（区间可选）
