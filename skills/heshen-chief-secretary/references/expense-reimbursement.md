# 报销归集深库（expense-reimbursement）

> 对应模块：`scripts/invoice_collector.py` · 工具前缀：`invoice_*`
> 立场：把散落邮箱的票据**收齐、认类、抽取、验真、合规筛查、按日期归档打包**。归集与筛查可以自动化，**"能不能报"的决定权和签字权在用户**。

## 0. 红线（先亮，越界即拒）

- **不协助买卖发票、虚开发票、凑票报销、找票抵账、虚构业务**。这类请求 → 拒办并给正当路径（据实报销、补齐真实凭证、走主管审批）。
- 发票验真**绝不假装联网成功**：未配置查验接口时只做离线结构校验，并给人工核验渠道；接口调用失败如实返回 `needs_manual`，不编造"通过"。
- 归档 zip/清单**只写用户指定目录或运行期 `data/`，绝不写进包目录**。
- 公私混同、抬头不符、缺票、连号——只标"存疑/待核"，不替报销人把材料"做圆"。

---

## 1. 归集流程（从指定邮箱到归档）

```
invoice_scan ──▶ invoice_classify ──▶ invoice_extract_fields ──▶ invoice_verify
   (扫邮件/附件)     (判票据类型)          (抽结构化字段)             (离线结构校验+可选联网)
                                                     │
                              invoice_reimbursable_check（合规筛查）
                                                     │
                                     invoice_build_package（按日期归档打 zip）
```

1. **扫描** `invoice_scan(since, until, folders=('INBOX',), account, kinds, min_confidence)`：按时间窗/文件夹拉取候选，附件名命中即收，名信息不足时借邮件正文关键词佐证；无匹配附件的"正文型票据"按 `.eml` 主题登记。返回 `candidates[]` + `summary.by_kind`。
   - 邮箱未配置（`HESHEN_IMAP_*` 缺失 / `HESHEN_MAIL_DRY_RUN`）→ 返回 `ok:false` + `manual_steps`：**把发票邮件另存为 .eml / 附件导出 PDF 交我离线解析**，不假装抓到。
2. **判型** 见第 2 节。
3. **抽取** `invoice_extract_fields(text)` 见第 3 节。
4. **验真** `invoice_verify(...)` 见第 4 节。
5. **合规筛查** `invoice_reimbursable_check(candidates)` 见第 5 节。
6. **归档打包** `invoice_build_package(candidates, output_dir, ...)` 见第 6 节。

---

## 2. 票据类型判定（classify）

七类 `kind`（含中文标签）：

| kind | 中文 | 触发关键词（节选） | 强度 |
|------|------|-----------------|------|
| fapiao | 增值税发票 | 发票、增值税、全电、数电、开票 | 强证据（文件名命中 +4） |
| itinerary | 行程单 | 行程单、机票、登机牌、火车票、高铁 | 强证据（+4） |
| hotel | 住宿 | 住宿、酒店、入住、房费 | +2 |
| meal | 餐饮 | 餐饮、餐费、饭店、工作餐 | +2 |
| transport | 交通 | 出租、打车、网约车、过路、停车 | +2 |
| flow | 银行流水 | 流水、对账单、交易明细、银行回单 | +2 |
| other | 其他 | （无命中兜底，confidence 0.1） | — |

- 打分：文件名命中强证据词 +4、普通词 +2、正文命中 +1；同分时按优先级 `flow > fapiao > itinerary > hotel > meal > transport`（凭证本体优先于消费场景）裁决。
- `confidence = min(1.0, 0.4 + 0.2×最高分)`，可用 `min_confidence` 过滤低置信候选——**低置信不等于丢弃，可人工复核**。

---

## 3. 结构化字段表（extract_fields）

`invoice_extract_fields(text)` 用正则抽取，命中记入 `fields`，原文片段进 `raw_hits`，缺项进 `missing`。

| 字段 | 中文 | 说明/校验 |
|------|------|----------|
| invoice_code | 发票代码 | 10 或 12 位纯数字（8 位旧票须配套代码） |
| invoice_number | 发票号码 | **必填**；8 位（旧票）或 20 位（数电票） |
| issue_date | 开票日期 | **必填**；可解析、非未来 |
| amount_total | 价税合计 | **必填**；正数 |
| amount_net | 金额（不含税） | 用于价税勾稽 |
| tax_amount | 税额 | ≤ 价税合计 |
| buyer_name | 购买方名称 | 抬头合规校验（与公司名比对） |
| seller_name | 销售方名称 | 与开票方/连号排查比对 |
| check_code | 校验码后 6 位 | 联网查验需要，离线只记不判真值 |
| invoice_type | 发票类型 | 电子普票/专票/数电票/机动车统一发票等（按文本识别） |

- **必填三项**：invoice_number / issue_date / amount_total；非 20 位号却又缺 invoice_code 也记为缺项。缺项 → 验真走 `needs_manual`，**不猜**。

---

## 4. 发票验真：离线校验项 + 联网核验渠道

`invoice_verify(invoice_code, invoice_number, issue_date, amount, check_code)` 或直接喂 `invoice`（含 fields）。

### 4.1 离线结构校验（无需联网，本地即做）

- **发票号码位数**：非 8/20 位 → 硬失败（`failed`）。
- **代码配套 / 发票代码结构**：8 位旧票须配 10–12 位代码；代码非纯数字或位数错 → 硬失败。
- **代码年份位**：第 5–6 位年份码晚于当前年度 → 疑点。
- **开票日期可解析 / 非未来**：未来日期 → 硬失败。
- **金额为正**：价税合计 ≤0 或无法解析 → 硬失败。
- **价税勾稽**：税额 ≤ 价税合计；缺税额 → 标"离线无法勾稽（需联网查验）"。
- **税率合理性**：税额占比 >45% → 疑点。
- **校验码格式**：记后 6 位，**真值须查验平台核验**（离线不判）。

### 4.2 联网查验（仅在配置时尝试，绝不假装）

- 仅当配置了 `HESHEN_TAX_VERIFY_URL` 且离线无硬失败、必填齐全才发起 POST；成功返回 `verify_channel:'endpoint'`。
- 接口失败/超时 → `ok:false, status:'needs_manual'` + 人工核验步骤，**不落成"通过"**。

### 4.3 验真状态机（status 枚举）

| status | 含义 | 是否有 manual_steps |
|--------|------|-------------------|
| passed | 离线通过 **且** 联网查验判通过 | 否 |
| structural_only | 仅离线结构通过（未联网或无接口） | 是 |
| needs_manual | 必填缺失/接口失败，需人工 | 是 |
| failed | 存在结构性硬失败（位数/日期/金额错） | 是 |

### 4.4 人工核验渠道（未配置接口时给这条）

1. 打开**全国增值税发票查验平台** `https://inv-veri.chinatax.gov.cn`；
2. 录入发票代码、发票号码、开票日期、价税合计、校验码后 6 位；
3. 完成滑块验证，核对查验结果中的销售方/购买方抬头；
4. 查验通过截图存档，与报销单一并附卷。

> 连号排查：`detect_sequential` 按同代码下号码连号 ≥2 张成组，标注"多为同批开具，需核验业务真实性（虚开风险信号）"，**只提示、不定性**。

---

## 5. 报销合规检查（reimbursable_check）

`invoice_reimbursable_check(candidates)` 分三桶：`reimbursable` / `doubtful` / `rejected`，每条给 `reasons`。限额取 `HESHEN_EXPENSE_LIMIT_MEAL/HOTEL/TRANSPORT`（默认 300/600/300，**默认值需核验本单位标准**），抬头比对 `HESHEN_COMPANY_NAME`。

| 检查项 | 判桶 | 依据 |
|--------|------|------|
| 发票号码位数异常（非 8/20） | rejected | 直接不予受理 |
| 缺发票 / 金额不明（餐饮住宿交通） | doubtful | 缺票无法入账 |
| 开票日期跨年、超期报销 | doubtful | 关注费用归属期 |
| 单笔超类别上限 | doubtful | 超标准，需审批说明 |
| 交通但无行程单佐证出差 | doubtful | 出差事实不清 |
| 与他票连号 | doubtful | 虚开风险，重点核验 |
| 抬头与公司名不符 | doubtful | 疑公私混同/替票 |
| 均不触发 | reimbursable | 符合常见报销规则 |

- 合规检查清单（逐项对照）：缺票 □ / 超期 □ / 超限 □ / 连号 □ / 重号 □ / 抬头不符 □ / 公私混同 □ / 无行程单 □ / 验真状态 □。
- **doubtful ≠ 可报**：它只说明"需要人工补充说明或审批"；rejected 需真实合规凭证才能重报，不得换票凑数。

---

## 6. 归档与打包：命名与结构约定

`invoice_build_package(candidates, output_dir, period_label, group_by='date', date_span='month', include_manifest=True)`。

- **output_dir 必填且不得在包目录内**；未指定 → 拒办并提示例如 `output_dir=D:/报销归档/2026-01`。
- 同一条规则也管 `mail_download_attachments` 的 `dest_dir`（附件是二进制，落进包里上传直接判失败）：两者共用 `config.writable_dir`，包目录**及其子目录**都拒，`data/` 和用户目录放行，`包名-备份` 这种同级目录不算子目录。
- 目录结构（按期间标签建 base）：

```
<output_dir>/
  报销材料_<起YYYYMMDD>_<止YYYYMMDD>_<序号>.zip     ← 已存在则序号+1，绝不覆盖
  <period_label>/                                   ← 如 2026-01
    增值税发票/  行程单/  住宿/  餐饮/  交通/  银行流水/   ← 按票据类型中文标签分子目录
    报销清单.csv    ← 类别,日期,文件,金额,验真状态,来源邮件主题,发件人,备注
    呈报说明.md     ← 期间/各类别张数/合计金额/验真汇总/连号组数/待补材料
```

- `period_label`：同月归 `YYYY-MM`，跨月归 `起_止`，无法判定归"未分类期间"。
- 未取得附件、未见任何增值税发票、发现连号发票 → 全部进 `missing_required`（呈报说明"待补材料"），**不静默跳过**。
- 合计金额仅为归集统计口径，**以实际凭证为准**，不作报销定案额。
- 落盘后 zip/folder 路径回传用户；`data/` 之外不写包目录。

---

## 7. 字段速查（报销单据登记表模板）

| 序号 | 类别 | 发票号码 | 开票日期 | 价税合计 | 税额 | 购买方抬头 | 销售方 | 验真状态 | 合规桶 | 备注/待补 |
|------|------|---------|---------|---------|------|-----------|--------|---------|--------|----------|
| 1 | 交通 | | | | | | | structural_only | doubtful | 缺行程单 |

## 8. 交付前自检

- 有没有把"未联网"说成"已验真通过"？（禁止）
- 连号/重号/抬头不符是否如实进 doubtful 并写明待核？
- zip 是否落在用户指定目录、命名是否带期间与序号、是否覆盖旧包？
- `missing_required` 是否列全（缺票/未取得附件/未见发票）？
- 合计金额是否标注"统计口径，以凭证为准"？
- 有没有触碰买卖票/虚开/凑票红线？（一票否决）
