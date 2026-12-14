# 文档解读深库（document-decoding）

> 对应模块：`scripts/doc_reader.py` · 工具前缀：`doc_*`
> 第一原则：**忠实原文**。抽取、汇总、比对只还原文里真有的东西；**读不到就说读不到，给手动路径，绝不臆造结论、不编页码、不用乱码充数。**

## 0. 定位与硬底线

- 本库做：多格式读取与结构抽取、要点汇总与提纲、事实/数字/风险/待办的分离与出处定位、两份文档段落级差异、长文转一页呈报体备忘。
- **不臆造**：文中没有的结论不写；数字/日期/主体只从原文抽，每条尽量回指证据片段。
- **读不到要说清原因**：加密 PDF、扫描件无文字层、非支持格式、文件损坏 → 如实返回 `manual_steps`（OCR / 粘贴关键段落 / 另存格式），不硬解。
- 呈报体备忘无人设腔（双副笔）；解读里出现的"珅爷口吻"只在对话层，不进交付文本。
- 产物只写用户指定目录或运行期 `data/`，不进包目录。

---

## 1. 支持格式与读取策略

`doc_read(path, max_pages, keep_layout)`。支持集：`.pdf .docx .pptx .txt .md .csv .eml`。

| 格式 | 抽取方式 | 能拿到 | 拿不到时 |
|------|---------|--------|---------|
| .docx | 解 zip 读 `word/document.xml`，段落/`w:tbl` 表格/`Heading|标题N` 样式；`docProps/core.xml` 取标题 | text / headings / tables / title | 非 zip / 缺 document.xml → 拒解，提示 Word 另存 |
| .pptx | 遍历 `ppt/slides/slideN.xml`，`type=title/ctrTitle` 归标题，按页切分 | 每页文本 / 标题 / pages=页数 | zip 损坏 → 提示另存 |
| .pdf | 检 `/Encrypt`；解压流取 `TJ`/`Tj` 文本 | text / pages | 加密 → 拒；可读性 <0.5（扫描件/字体子集）→ 空文本 + OCR 提示 |
| .eml | `email` 解析，优先 text/plain | 主题/发件人/日期/正文 | 解析失败 → 提示邮件客户端另存 |
| .txt / .md | 多编码试探解码（utf-8-sig/gbk/…）；md 认 `#` 标题 | text /（md）headings | — |
| .csv | 解码 + `csv.reader` 成表 | text / tables | 空/格式错 → 说明 |

- **加密 PDF** 直接 `ok:false` + "解密后再给我/把关键内容粘贴给我"，**不猜内容**。
- **扫描件**（无文字层）：`readability < 0.5` → 返回 `text:''` + `warnings`（疑扫描件）+ `manual_steps`（OCR / 粘贴 / 口述）。

## 2. doc_read 输出结构

`{ ok, kind, path, bytes, pages, text, headings:[{level,text,page}], tables:[[...]], title, warnings }`。
后续解读都基于这份 `text` + 结构，**先读准，再摘要**。

---

## 3. 要点汇总与提纲（doc_decode）

`doc_decode(path, mode='summary', max_points=12, focus=None)`：

返回：
- `one_line`：一句话结论（取最高分要点首句）。
- `key_points[]`：`{text, evidence, score}`——按打分选句 + 三元组去重（重叠 >0.7 丢弃）+ 按原文顺序回排。
- `sections[]`：由标题（docx/pptx/md headings）抽出的提纲。
- `facts`：`{dates:[], orgs:[], number_count}`——日期、机构主体、数字条数。
- `numbers[]`：`{value, context, page}`——带前后文，便于定位。
- `risks_or_gaps[]`：命中风险词的原文句。
- `next_questions[]`：给用户的追问建议（如"要不要立提纲""换 outline/facts 模式再解"）。
- `coverage`：`{pages_scanned, chars, truncated}`——**扫了多少、是否截断，如实报**。

### 3.1 打分依据（哪些句子会被选为要点）

- 含数字 +2.0；命中关键词各 +1.2：应当/必须/不得/负责/责任/工期/完成/目标/同比/环比/截止/逾期/风险/要求/指标/金额/预算/合同/审批。
- 句长 12–80 字 +1.0（太长是段落、太短无信息）；前 3 句 +0.8（开头常是结论）。
- 传 `focus='关键词'` 命中该句 +3.0（**定向解读**：只看某主题相关段落时用）。

### 3.2 `mode`：按呈报口径裁剪字段

一份合同喂给不同场合要看的字段不一样，整包回传等于让领导自己找。`mode` 只裁字段、不改打分：

| `mode`（含中文别名） | 保留字段 | 典型场合 |
|---|---|---|
| `summary` / 摘要、`full` / 全文、完整 | 全部拆解字段 | 首次通读 |
| `points` / 要点 | `one_line`、`key_points` | 口头汇报前的一句话备忘 |
| `outline` / 提纲、目录 | `sections` | 判断结构、决定精读哪节 |
| `facts` / 事实、数字 | `facts`、`numbers` | 核对数据与出处 |
| `risk` / 风险、疑点 | `risks_or_gaps`、`next_questions` | 审合同、找坑 |

被裁掉的字段名进 `omitted`，实际口径进 `mode`。`mode` 不认识时**不猜**：按 `full` 返回并给 `note`（"未识别的 mode …"）与 `valid_modes`。`ok / kind / title / coverage / warnings / manual_steps` 任何镜片都不裁——抽不到文本时"为什么"必须还在。

## 4. 事实 / 数字 / 风险 / 待办的分离与出处定位

- **数字**：`extract_numbers` 抽数值 + 单位（%/元/万/亿/项/人/倍…），每条带 `context`（前后约 40 字）与 `page`（PDF/PPTX 可回指页，纯文本记 1）——**引用数字必须连 context 一起给，防止脱上下文误读**。
- **事实主体**：`facts.dates`（YYYY年/月日正则）、`facts.orgs`（`…公司/集团/委员会/办公室/局/部/中心/院/所`）。联系人另用 `extract_contacts` → phones/emails/orgs。
- **风险信号**：命中 风险/逾期/违约/争议/投诉/亏损/超支/延期/处罚/整改/隐患 的原文句，进 `risks_or_gaps`。
- **待办/责任**：命中 应当/必须/负责/截止/工期 的句子多为义务项，摘出后标注"责任人/时限是否在原文出现"——**原文没写责任方就留空，不脑补"由某部门负责"**。
- **出处定位**：每条要点/数字尽量给 `evidence` 片段或 `page`；无法定位到页时明确"仅文本级、未做页锚定"。
- 词频 `keyword_density`、篇幅 `estimate_pages`（阅读分钟 ≈ 字数/400）、批量 `summarize_many`、横向 `compare_many`（各文件的字数/前 5 数字/关键词）用于快速摸底，但**摸底不等于结论**。

---

## 5. 两份文档段落级差异（doc_diff）

`doc_diff(path_a, path_b)` 或直接喂 `text_a` / `text_b`。按非空行做序列比对：

- `added[]`：B 有 A 无的段（新增）。
- `removed[]`：A 有 B 无的段（删除）。
- `changed[]`：`{before, after}` 成对（修改）。
- `unchanged_sections`：未变动段计数。
- `summary`：一句话"新增 X 段 / 删除 Y 段 / 修改 Z 段"。

**用法**：合同/方案多版本比对、投稿前后校对。注意：
- 这是**段落级文本差异**，不识别语义等价改写（换了说法但意思相同会被判"改了"）——重要条款差异要人工确认。
- 数字变更别只看红绿：把 `changed` 里的金额/日期/期限单列一张"关键数字变动表"再判断影响。

---

## 6. 长文转一页呈报体备忘（doc_to_memo）

`doc_to_memo(path, audience='领导', focus=None)`，基于 `decode` 结果生成标准公文体（无人设腔）：

```
# 呈报备忘
**文件**：<title>
**呈报对象**：<audience>

## 一句话结论
<one_line>

## 要点
1. …（取 key_points 前 5，忠实原文措辞）
2. …

## 我瞅见的风险
- …（取 risks 前 3）

## 需要您拍板的
- （待补：请确认口径/时限/资源）
```

- 只挑前 5 要点 + 前 3 风险，压在一页内；细节回原文或 `doc_decode` 全量看。
- "需要您拍板的"是**开口项占位**，不替用户下结论；无风险时该段留空或写"未见明显风险项"，不编。
- 解读失败（加密/扫描件）时 `to_memo` 原样透传 `manual_steps`，**不出空壳备忘**。

---

## 7. 解读输出模板（copy 即用）

```
# 《文件标题》解读
- 来源：<path> · 类型 <kind> · 覆盖 <pages_scanned> 页 / <chars> 字（truncated: 是/否）
- 一句话结论：…

## 关键要点（忠实原文）
1. … —— 出处：p.X / "证据片段…"
2. … —— 出处：…

## 关键数字
| 数值 | 原文上下文 | 页码 |
|------|-----------|------|
| 1,200 万元 | "合同总金额 1,200 万元" | p.3 |

## 事实/主体
- 日期：…   机构：…   联系人：…

## 风险/缺口
- …（原文命中，不引申）

## 待办/需确认（责任与时限仅在原文出现时才填）
| 事项 | 责任方（原文） | 时限（原文） | 状态 |
|------|--------------|-------------|------|

## 未读到 / 存疑
- 第 5 页为扫描图，未抽到文字层 → 待 OCR 或人工补录
```

## 8. 交付前自检

- 每条要点/数字是否都能在原文找到对应片段（无脱上下文引用）？
- 有没有把"未抽到/未覆盖"写成"没有相关内容"？（要区分"读不到"与"文中确无"）
- 责任方、时限、页码这些原文没有的，是否留空而非脑补？
- 差异比对的重要条款改动是否提示"需人工确认语义等价"？
- 呈报备忘是否去了人设腔、开口项是否交回用户？
- 加密/扫描件是否给了可操作的 `manual_steps`，而不是硬凑一份摘要？

---

## 9. 本模块工具清单（10 个，均可直接调用）

**按路径取文与解读**：`doc_read` 取文本与结构（PDF/Word/PPT/txt/md/csv/eml，`max_pages`、`keep_layout` 可选） · `doc_decode` 解读（`mode`：summary 要点/outline 提纲/facts 事实/risk 风险，中文别名同认；未知 mode 回落全量并说明） · `doc_to_memo` 一页呈报体备忘（`audience`/`focus`） · `doc_tables` 抽取表格（docx/pptx 表与 Markdown 管道表） · `doc_estimate_pages` 估算打印页数与阅读分钟（排版前摸底，**实际以导出为准**）

**按正文取数**（这三个吃**文本**，先用 `doc_read` 拿到 `text` 再传）：`doc_numbers` 抽数字并带前后文（核对口径用） · `doc_contacts` 抽电话/邮箱/联系人线索（汇总通讯录、回访名单；命中即列，**不判断号码归属人**）

**多文件**：`doc_diff` 两份文档段落级差异（`path_a/path_b` 或 `text_a/text_b` 二选一，条款改动提示人工确认语义等价） · `doc_summarize_many` 一摞文件批量概览（`group_by`：kind/extension/folder/none，中文别名"类型/后缀/目录/不分组"同认；`max_files` 超限回 `truncated`，只读前 N 个并说明；读不到的文件逐条给 `reason` 不静默跳过） · `doc_compare_many` 多份并排对比（`dimensions`：title/chars/numbers/keywords，中文别名"标题/篇幅/数字/关键词"同认；`path` 与 `ok` 任何维度下都保留，未知维度报错并回 `valid_dimensions`）

