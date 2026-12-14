# 会议全链深库：会前筹备 · 会中控场 · 纪要与决议闭环

> 工具面（21 个 `meeting_*`）：
> 预定 `meeting_plan` `meeting_suggest_slots` `meeting_room_book` `meeting_room_pick` `meeting_invite_draft` `meeting_confirm` `meeting_update` `meeting_cancel` `meeting_list` `meeting_get` `meeting_recurring`
> 会中 `meeting_agenda` `meeting_host_script`
> 会后 `meeting_extract` `meeting_minutes_template` `meeting_draft_minutes` `meeting_attach_actions` `meeting_update_action` `meeting_actions` `meeting_followup_report` `meeting_export`
> 联动：`schedule_add`（会前提醒）· `mail_send`（通知外发）· `deck_*`（汇报材料）· `work_*`（决议转交办）

---

## 〇、三条纪律

1. **双副笔**：主持词可以口语（工具明确标注"仅供口头使用，不得混入纪要正文"）；《会议通知》《会议纪要》《落实情况报告》一律正式书面语，无人设腔、无第一人称表演。
2. **转写抽取只出草稿**：`meeting_extract` 返回固定带 `warning: 不得直接作为正式纪要发出` 和 `confidence_note`（基于关键词与规则，非语义理解）。人工逐条确认后才能 `meeting_attach_actions` 落库、`meeting_draft_minutes` 出正文。
3. **不接真实日历/会议系统**：本模块负责"把会安排明白"（冲突检测、时段建议、通知文案、提醒建议），实际发出由 `mail_*` 或人工完成；`meeting_plan` 不传 `confirm=True` 不落库。

---

## 一、会前：要素校验 → 冲突 → 时段 → 通知

### 1. 要素清单（缺一即回问）

| 要素 | 字段 | 校验规则 | 缺失处置 |
|---|---|---|---|
| 会议主题 | `topic` | 必填，动宾结构，避免"研究一下" | 工具直接返回 `questions_to_ask` |
| 开始时间 | `start` | 宽容解析（`2026-10-08 09:30`、`10月8号 9点半`、`930` 均可）；识别失败自动附 `suggested_slots` | 先定时长再选时段 |
| 时长 | `duration_min` | 15–480 分钟夹紧 | 默认 60 |
| 参会人 | `attendees` | 必填，空则 `need: ["attendees"]` | 先定"应到范围"，区分出席/列席/请假 |
| 组织者/主持人 | `organizer` | 必填 | 未定会阻塞登记 |
| 会议室 | `room` | 按人数（含主持人，`headcount=len(attendees)+1`）与设备匹配 | `require_room=True` 时列入冲突项 |
| 会议目的 | `purpose` | 选填，影响通知首段与议程设计 | 用通用引言 |
| 议程 | `agenda` | 选填，可 `meeting_agenda` 生成后 `save_to` 回填 | 会前生成并随通知发出 |
| 材料 | `materials` | 选填，进通知"会议材料"项 | 标"详见会议材料"并要求提前报送 |

### 2. 冲突检测（`meeting_plan` 的 `conflicts`）

- `type: person` — 参会人或组织者在该时段已有其他会议，附 `meeting_id`、`topic`、`start_at`、`people`
- `type: room` — 会议室被占用，或未指定会议室且自动匹配失败（附 `candidates`）
- 已 `cancelled` / `done` 的会议不参与检测；改期时（`meeting_update` 传 `start`）自动复检并写入 `conflict_check`

有冲突时 `suggested_slots` 会给出避开当日该时段的备选；`suggest_slots` 返回 `{ok, slots[]}`，每项含 `start_at`/`end_at`/`weekday`/`available_room`；参数：`work_start`/`work_end`（默认 09:00–18:00）、`days`、`count`、自动跳过午休 12:00–13:30 与既有会议。

### 3. 会议室台账与匹配

- `meeting_room_book`（无参查询；建/改用 `room`+`headcount`+`equipment`，改需 `update=True`），默认三间：第一会议室 20 人（投影/白板/视频会议终端）、第二会议室 10 人（电视/白板）、洽谈室 6 人（电视）
- `meeting_room_pick`：指定 `room` 时校验容量（`fits` + 容量不足 `warning`）；未指定时按容量升序取最小够用者，返回 `candidates`；无匹配给 `manual_steps`（分组召开 / 联系行政加开场地）

### 4. 通知与提醒

`meeting_invite_draft` 输出**正式公文式通知**（`subject` = "关于召开××的通知"，`body` 编号到"其他事项"，落款组织者与日期），`channel_suggestion: mail_send 或内部 OA`。
`meeting_plan` 同时返回 `reminder_suggestion`：提前一天 / 提前一小时 / 会前十五分钟三条，每条含 `fire_at` 与可直接交给 `schedule_add` 的 `task_spec`（已过期时点自动剔除）。

确认与取消：`meeting_confirm`（`attendees_confirmed` 登记回执人员）；`meeting_cancel` 生成取消通知草稿，并对待处理行动项给 `pending_actions_warning`，`manual_steps` 提醒同步撤回已下发通知。

### 5. 周期例会

`meeting_recurring` 按"每周几 + 时点 + 周数"生成 `occurrences`（每场含可直接复用的 `plan_args`）与 `cron_suggestion`（用于会前提醒）。**每场仍需逐次 `meeting_plan` 登记**，节假日顺延人工调整。

---

## 二、会中：时间盒议程 + 主持词 + 记录

### 1. 议程（`meeting_agenda`）

给了 `items` 走"开场（约 6%）+ 议题均分（约 72%）+ 决议与分工 + 其他事项"；未给则用通用五段式配比：

| 段落 | 占比 | 默认主讲 |
|---|---|---|
| 开场与议程确认 | 6% | 主持人 |
| 上次会议决议落实情况 | 12% | 各责任人 |
| 议题逐项讨论 | 55% | 议题汇报人 |
| 决议与分工 | 17% | 主持人 |
| 其他事项与散会 | 10% | 主持人 |

议程条目字段：`seq` `title` `minutes` `owner` `expected_output` `type`（可另带 `purpose`）。
`warnings` 会自动提示两类问题：议程合计与总时长不一致；不足 20 分钟却排了 3 项以上议题（"难以形成决议"）。`tips` 固定两条：**每项议题须有明确汇报人与预期结论**、**决议要落到责任人和时限**。`save_to` 传会议编号即回写议程。

**议程表模板**

| 序号 | 议题 | 汇报人 | 时长 | 预期结论 | 需决议 |
|---|---|---|---|---|---|
| 1 | 上批决议落实 | 各责任人 | 7′ | 未完成项说明与新时限 | 是 |
| 2 | ××方案 | 张× | 20′ | 选定方案 A/B | 是 |

### 2. 主持词（`meeting_host_script`）

四段结构：**开场**（宣布时间与"重点讲问题、讲需要决策的事项"）→ **逐项主持**（每项一句"请××汇报"+过渡语留白）→ **收口**（逐项复述决定事项、确认责任人与时限、明确"会后由××整理纪要，当天发出"）→ **控场提示**。
返回带 `attention: 主持词仅供口头使用，不得混入纪要正文`。

**控场三条硬规则**（工具内置）：发言超时先记要点、请其会后书面补充；议题跑题拉回本项预期结论；僵持不下转个别沟通或下次专题研究，**不当场硬定**。

补充控场要点：数字与口径当场核对（报价、人数、时限）；涉及金额、人事、对外承诺的表述不当场拍板，标记"待审定"；散会前 3 分钟只做一件事——把行动项逐条念一遍并得到责任人点头。

### 3. 记录要求

现场记录按三栏并行：**讨论要点（谁说了什么判断）** / **决定事项（明确"决定"而非"讨论了"）** / **行动项（事项｜责任人｜时限｜验收）**。含糊时限（"尽快""适时""下一步"）当场追问成具体日期。

---

## 三、会后：纪要

### 1. 转写抽取（草稿，必须人工确认）

`meeting_extract` 输入 `transcript`（可选 `meeting_id`、`attendees`、`base_date`、`speaker_hints`），返回：

| 字段 | 内容 | 人工动作 |
|---|---|---|
| `decisions` | `{text, evidence, confidence}`，命中"会议决定/经研究决定/一致通过/原则同意/批准"等 | 核对是否真是决定，剔除"讨论了""倾向于" |
| `action_items` | `{text, owner, due, due_confidence, evidence, confidence}` | 补责任人与时限 |
| `speakers_detected` | 发言人及出现次数 | 校对口误识别 |
| `unresolved_points` | "再研究/待定/意见不一/尚未明确" | 决定是列入下次议题还是当场补结论 |
| `needs_confirmation` | 缺责任人/缺时限/未识别到决议的逐条告警 | **逐条清零后才能落库** |
| `roster_used` | 用于收敛责任人人名的名单 | 花名册外的名字需人工确认 |

时限识别置信度：绝对日期 0.95 > "X 月 X 日前" 0.85 > "本周几" 0.75 > "N 天(内)" 0.7 > "N 个月/周" 0.6 > "月底/下月初" 0.5 > 兜底 +14 天 0.35。**0.6 以下一律回原文确认**，不要沿用机器推定的日期。责任人识别会把"牵头/负责/同志/立即"等噪声剥掉并对齐花名册，仍需人工核验同音同名。

### 2. 正式纪要四段结构（`meeting_draft_minutes`）

正文含标题与要素行（时间/地点/主持人/出席人/列席人/缺席人/记录人）、`doc_no`（如"××工作〔2026〕3 号"）、`char_count`，`sections` 固定四段：

1. **一、会议讨论情况** — 按议题或发言人归纳（`discussion[{speaker, stance, point}]`），只写事实与判断，不写情绪
2. **二、会议决定事项** — 编号列出，每条是可执行的决定；无决定时工具直接写"（本次未形成决定事项）"并提示补充
3. **三、任务分工与时限** — "序号｜事项｜责任人｜完成时限｜状态"逐条落地
4. **四、其他** — 生效方式、督办责任人（默认组织者）、下次会议报告安排、附件清单

`review_checklist`（工具自带，须逐条过）：
- 核对出席人是否与实际签到一致
- 核对每条决定是否有对应责任人与时限
- 核对时限表述是否可验收（避免"尽快""适时"）
- 涉及金额、人事、对外承诺的表述须经领导审定

`save=True` + `meeting_id` 才写库，并把会议状态推进到 `done`；无 `meeting_id` 返回 `save_warning`。
空白骨架用 `meeting_minutes_template`（多一节"四、需要上级明确的事项"，末尾留主持人审签位）。

### 3. 纪要写作口径

- 决定句式统一："会议决定，××。"／"会议明确，××由××负责，×月×日前完成。"
- 有分歧的按实记载并写明"交由××进一步研究，下次会议审议"，不粉饰成一致通过
- 引用上级精神只写文件名与文号全称，不臆造；数字与报表口径一致
- 纪要正文不出现主持词、不出现口语、不出现人设腔

---

## 四、行动项闭环与督办

### 1. 台账字段

| 字段 | 来源 | 说明 |
|---|---|---|
| `id` | 自动生成 `act_*` | 引用锚 |
| `text` | 会议决定/抽取+人工 | 动词开头、可交付 |
| `owner` | 责任人 | 单人，不设"共同负责" |
| `due` | 完成时限 | 具体日期 |
| `status` | `pending`/`in_progress`/`done`/`blocked`/`cancelled` | 非法值直接拒绝 |
| `acceptance` | 验收标准 | 建议补齐后再下发 |
| `source` | 默认"会议" | 便于追溯 |

`meeting_attach_actions` 落库后返回 `incomplete`（缺责任人或时限的 id 列表）与提示"缺少责任人或时限的行动项建议补齐后再下发"。状态与责任人变更走 `meeting_update_action`（`note` 会形成历史记录）。

### 2. 查询与呈报

- `meeting_actions`：跨会议台账，返回 `items[{action_id, meeting_topic, meeting_date, text, owner, due, status, overdue, days_overdue}]`、`overdue_count`、`no_owner_count`；逾期项永远排在最前
- `meeting_followup_report`：输出可呈报的正式《会议决议落实情况报告》与统计 `total/done/pending/overdue/blocked/completion_rate`，分四节（已完成／正在办理／逾期及原因／需协调事项），结尾固定"逾期与受阻事项由责任人于 3 个工作日内书面说明"；`risk_flags` 提示完成率低于 50% 或存在无责任人事项
- 决议如需独立跟踪，转 `work_assign` 成交办事项（负荷、催办、验收走 `work_*`）

**行动项台账模板（CSV 列，与 `meeting_export` 输出一致）**：`序号｜事项｜责任人｜完成时限｜状态｜验收标准｜来源会议`

### 3. 督办节奏

到期前一天提示、到期日核对、逾期后先问阻塞再定新时限；催办严肃口径（"请于今日 17 时前书面说明"）由 `work_chase_text` 生成并标 `requires_human_review: true`，**发出前需人工确认**。督办结果在下次会议"决议落实情况"段口述并写进纪要。

---

## 五、导出（只写用户目录）

`meeting_export(meeting_id, output_dir, format, include_actions)`：
- `md`/`txt`：纪要正文，`include_actions=True` 时追加"附：任务分工表"表格
- `csv`：仅导出任务分工表（无行动项时拒绝生成空 CSV）
- 文件名按会议日期+主题清洗生成；返回 `path` 与 `bytes`
- **安全约束**：`output_dir` 经 `config.writable_dir` 校验——包目录**及其任意子目录**一律拒绝（错误信息 `不许写专家包目录: …（data/ 除外）——请把 output_dir 换到包外`），`data/` 与用户目录放行；校验在建目录之前，被拒时不会留下空目录。无纪要正文时提示先 `meeting_draft_minutes` 且 `save=True`；要 docx/pptx 请走 `deck_*`/文档生成工具
- 需要打包归档时，同样只落用户目录或 `data/`

---

## 六、一条龙顺序与常见失误

```
meeting_room_book（首次维护台账）
→ meeting_plan（要素校验+冲突+时段建议+通知草稿）→ 有冲突则 meeting_suggest_slots
→ meeting_confirm(attendees_confirmed) / meeting_update（改期自动复检冲突）
→ meeting_agenda(save_to) → meeting_invite_draft（附议程发出）
→ schedule_add（按 reminder_suggestion 登记提醒）
→ 会中：meeting_host_script + 现场记录（讨论/决定/行动项三栏）
→ 会后：meeting_extract（草稿）→ 人工逐条确认 needs_confirmation → meeting_attach_actions
→ meeting_draft_minutes(save=True) → review_checklist 四条 → 领导审定 → 发出
→ meeting_actions / meeting_followup_report（督办）→ meeting_export（落用户目录）
```

高频失误：① 只"研究了"没"决定了"，纪要第二节空白；② 时限写"尽快"，无法验收；③ 责任人写部门不写人；④ 把转写草稿直接当纪要发出；⑤ 主持词口吻混进纪要正文；⑥ 通知里"其他事项"缺请假与代理人规则；⑦ 导出路径写进包目录。
