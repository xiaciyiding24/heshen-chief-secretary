# 置业·投资·吃喝玩乐顾问深库（lifestyle-advisory）

> 对应模块：`scripts/lifestyle_advisor.py` · 工具前缀：`life_*`
> 三块顾问合此一库。**说话可带笔性，测算表/清单/方案一律中性专业文体，无人设腔。**

## 0. 总定位与硬底线（三块通用）

模块内置 `DISCLAIMER`：**基于用户提供的参数作框架性测算与风险提示，不构成投资建议，不指向任何具体产品，不预测收益**；`POLICY_NOTE`：**涉及政策与税率的参数随时因地而异，签约或申报前须向当地官方渠道核验**。任何输出都要保住这四条：

1. **不荐标的、不给买卖点、不承诺保本或收益**——只做区间、体检、闸门与思路。
2. **政策参数默认值必须标 `assumed` + `requires_verification`**——税率、契税、首付比例、利率、扣除项都用过本地默认值，落地前须向当地官方渠道核验。
3. **实时信息一律进 `verification_needed`**——商家营业时间、价格、余位、房源状态、路况、天气等本模块拿不到也**绝不编造**，更不生成店名与价格。
4. **结论只作参考，不作为考核、岗位或投资决策依据**；数据不足时记 `missing`/`not_applicable`，不硬凑。测算类带 `confidence: indicative`。

---

## 1. 置业顾问（买房这条线）

### 1.1 房贷测算 `life_mortgage`

`mortgage_plan(principal, annual_rate_pct, years, method, extra_payment, ...)`

- `method`：**等额本息**（月供固定，前期利息占比高）/ **等额本金**（月供递减，总利息更少）。
- 逐月摊算，末期自动结清（不多算一期），返回每期 `payment / principal / interest / balance`。
- `extra_payment`：每年末冲抵本金，输出 `periods_saved_vs_schedule`（比原计划少还多少期）与 `extra_applied`。
- `_mortgage_checks` 给**月供收入比**参考（一般不宜超过收入的一半，具体以贷款银行为准）。

**用法纪律**：先问清本金、利率、年限、还款方式、是否有公积金贷款组合。利率不明时按用户给的口径算并标"利率以合同为准"。别把测算月供当承诺——**实际以银行审批与合同为准**。

### 1.2 可承受度反算 `life_affordability`

`affordability(monthly_income, savings, existing_debt_monthly, down_payment_ratio, annual_rate_pct, years, ...)`

反向算"能承受总价"，输出 **`binding_constraint`（是哪个条件先卡住你）**：月供上限、首付现金、还是既有负债。

> 这一项对用户最有用：不是"能买多贵"，而是"卡在哪"。卡首付就先攒钱，卡月供就拉长年限或降总价。

### 1.3 交易成本清单 `life_purchase_costs`

`purchase_costs(home_price, area, first_home, include, ...)`

逐项列税费与摩擦成本（契税、中介、登记、评估、贷款服务等），**默认税率一律标 `assumed: true`**，并给 `verification_channels`（当地税务部门/不动产登记中心/银行）。首套与二套差异由 `first_home` 控制。

`include=["契税", "中介费"]` 只算用户点名的项目：简写模糊匹配（"中介费"认到"中介服务费"），认不出的名字报错并回 `valid_items`，**绝不静默丢弃**；未计入的项目进 `items_excluded`，`note` 明示"总额不含未列出项"，避免用户把局部合计当成全成本。

### 1.4 看房与交易安全清单 `life_home_checklist`

`home_checklist(purpose, budget, city, must_haves, ...)` → 12 类核对项，每项 `result: "【待填】"`。覆盖产权与证件、开发商/中介资质、房屋质量、配套、物业、合同条款、资金监管、交付标准等。

**红线表述**：**学区以当年官方划片公告为准，不以销售口头承诺作依据**；预售资金监管、五证是否齐全须现场核验证件原件。

### 1.5 多套对比 `life_compare_properties`

`compare_properties(options, weights, deal_breakers)`

- 加权打分；**缺项按剩余权重归一到 0–100**，并在输出里提示缺失项，不让"没填"变成"高分"。
- 命中 `deal_breakers`（硬否决项，如产权瑕疵/无抵押解除能力）→ 该项 `rank: None`，**不再参与排名**。

---

## 2. 投资顾问（只做适当性与体检，不做荐股）

### 2.1 风险画像 `life_risk_profile`

`risk_profile(age, horizon_years, max_drawdown_pct, income_stability, experience, ...)`

六题打分 → 风险等级 `D_LEVELS = 保守型 / 稳健型 / 平衡型 / 成长型 / 激进型`，输出 `allocation_bands_pct`（各大类资产配置**区间**）、`hard_rules`、`red_flags`。

> **年龄不参与打分判定**：该题 `score = 0` 并附注"不因年龄直接判定风险承受能力"。投资经验、亏损承受度、期限、现金流稳定性才是依据。

### 2.2 配置体检 `life_allocation_check`

`allocation_check(holdings, risk_level, single_issuer_limit_pct=20, ...)`

查三件事：**单一 issuer 集中度**、**流动性储备是否够**、**与目标配置区间的偏离**。输出带 `no_trade_instruction` —— **只说哪里偏了，不说该怎么买卖**。

### 2.3 增长测算 `life_growth_projection`

`growth_projection(principal, monthly, annual_return_pct, years, inflation_pct, fee_pct, ...)`

- 三情景（保守/中性/乐观）；
- 折算**通胀后的购买力**；
- 扣费率后的 `net_return_pct`；
- 附 `risk_warning`。

**纪律**：`annual_return_pct` 是**用户假设**，不是预测。用户给"年化 20% 稳赚"这类输入时，如实按其假设出数，同时明确"该收益率无依据支撑，属乐观假设"，并保留风险提示。

### 2.4 适当性闸门 `life_suitability_gate`

`suitability_gate(product, risk_level, user_risk_level, investment_period_years, ...)`

- `product` 可传字典或字符串；产品等级走 `_R_MAP`（R1–R5 → 中文等级）。
- `risk_level` 是**产品**等级，`user_risk_level` 是**用户**等级，两者不可混用一个参数。
- `blockers` 覆盖：等级不匹配、期限不足、**宣称收益 ≥15% 提示涉嫌非法集资**、无托管、非持牌机构。
- `verdict`：`不予参与` / `可在完成尽调后考虑`。

> **本闸门不评产品好坏**，只答"按规则能不能碰"。尽调与最终决定归用户。

### 2.5 投资纪律模板 `life_investment_journal`

`investment_journal_template(topic, cadence="月度")` —— 决策留痕、复盘理由、纪律检查。帮用户把"为什么买/为什么不动/什么时候认错"写下来，而不是替他择时。

---

## 3. 吃喝玩乐顾问（标准与流程，不含实时数据）

### 3.1 聚餐筛选 `life_dining_shortlist`

`dining_shortlist(scene, city, party_size, budget_total, ...)`

输出**硬约束 + 软偏好 + 候选排序标准 + `table_plan`（预订与到店安排）**。`verification_needed` 固定含"**不生成店名与价格**"——具体商家与人均须用户自行核实或用本地点评/地图应用查询。

### 3.2 宴请接待方案 `life_host_plan`

`host_plan(occasion, party_size, budget_total, city, schedule, ...)`

桌数测算、**预算分配（分项精确加总，不留差额）**、流程时间轴、祝酒要点、`risk_tips`（含**不劝酒**、**对照本单位接待规定与合规红线**）。

`schedule` 用用户给的流程替换默认五段（迎客/入席/正餐/交流/送客）：每项 `{stage, minutes, owner, notes}`，中文键（环节/分钟/负责人）与纯环节名数组都认。缺时长按 15 分钟补并在正文标注"按 15 分钟计，请自行核对"，条目上标 `minutes_assumed: true`；输出回 `flow_source`（custom/default）与 `flow_minutes` 合计。空数组、缺环节名、时长看不懂都报错给 `manual_steps`，不猜。

> 涉商务接待必须提醒：公务接待有标准与审批流程，超标准、含高档酒水的安排属合规风险，须先对照本单位制度。

### 3.3 一日动线 `life_itinerary`

`itinerary(day, city, interests, party, ...)`

按时间跨度切四段，每段给 `usable_minutes`（**已扣行前/行间缓冲**），附 `backup_rule`（超时/满员/天气变化时的降级方案）。营业时间、余位、门票状态全进 `verification_needed`。

### 3.4 AA 分账 `life_cost_split`

`cost_split(participants, payments, equal_by="head", ...)`

贪心算法求**最小转账笔数**结清。支持按人头或按比例（`equal_by`）。金额用 Decimal 到分，**不因浮点误差多收少收**。

### 3.5 礼品方向 `life_gift_suggestion`

`gift_suggestion(occasion, budget, recipient, ...)`

只给**方向与考量维度**（场合、关系、实用性、禁忌），不给具体商品链接。`compliance` 提示限额与**廉洁红线**，并标 `requires_compliance_check: True`——涉公职、客户、供应商的馈赠须对照单位与法规的礼品礼金规定。

---

## 4. 参数采集清单（开口先问这些）

| 场景 | 必问 | 常漏 |
|------|------|------|
| 房贷 | 本金、利率、年限、还款方式 | 是否有组合贷、既有月供 |
| 可承受度 | 月收入、可用现金、既有负债 | 首付比例要求、税费与中介费 |
| 风险画像 | 期限、可承受回撤、现金流稳定性 | 经验、既有持仓集中度 |
| 配置体检 | 现有持仓与占比 | 应急金储备、近期大额支出 |
| 增长测算 | 本金、定投额、年限、假设收益率 | 通胀假设、费率 |
| 适当性 | 产品等级、期限、宣称收益、是否托管 | 机构是否持牌 |
| 宴请 | 人数、场合、预算 | 忌口、民族与宗教禁忌、单位接待标准 |
| 行程 | 日期、人数、兴趣 | 体力与儿童/老人、缓冲时间 |
| 分账 | 谁付了多少 | 按比例还是按人头、零头归属 |
| 礼品 | 场合、预算、对象身份 | 对方是否公职/供应商（廉洁红线） |

---

## 5. 自检清单

- [ ] 全文有没有出现"建议买入/卖出/该配置某只产品"？（应无）
- [ ] 有没有承诺或暗示保本、稳赚、可预期收益？（应无）
- [ ] 政策/税率/利率的默认值是否都标了 `assumed` + 需核验？
- [ ] 店名、价格、余位、营业时间、房源状态等实时信息是否全部进了 `verification_needed`？（应无编造）
- [ ] 月供/总价/收益率是否说明"以银行、合同、主管机关口径为准"？
- [ ] 风险等级结论是否注明"仅供内部参考，正式以持牌机构评估为准"？
- [ ] 年龄等受保护特征有没有被用来判定承受能力？（应无）
- [ ] 宴请/礼品是否提示了接待标准与廉洁合规红线？
- [ ] 是否带了 `confidence: indicative` 与 `DISCLAIMER` 口径？
- [ ] 交付文本是否中性专业、无人设腔？

## 6. 常见错法

| 错法 | 为什么错 | 正确做法 |
|------|---------|---------|
| "这个价位可以入手" | 越界成投资建议 | 只给可承受度与卡点 |
| 拿默认契税税率直接报总价 | 税率因地而异 | 标 `assumed`，给核验渠道 |
| 推荐三家餐厅并附人均 | 无实时数据，属编造 | 给筛选标准 + `verification_needed` |
| 说"年化 8% 没问题" | 预测收益 | 三情景 + 假设来源 + 风险提示 |
| 因用户 60 岁判保守型 | 受保护特征 | 期限/回撤/现金流判定 |
| 体检后给调仓指令 | 越界 | 只报偏离，`no_trade_instruction` |
| AA 用浮点分钱 | 差一分就错 | `store.money()` Decimal |
