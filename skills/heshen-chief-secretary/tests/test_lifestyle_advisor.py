# -*- coding: utf-8 -*-
import pytest

from scripts.lifestyle_advisor import LifestyleAdvisor, DISCLAIMER, D_LEVELS


@pytest.fixture
def la():
    return LifestyleAdvisor()


# ---------- 房贷与购房测算 ----------
def test_mortgage_annuity_matches_closed_form(la):
    r = la.mortgage_plan(principal=1000000, annual_rate_pct=4.8, years=20)
    assert r["ok"] is True
    # 月供 = P·i·(1+i)^n / ((1+i)^n − 1)，i=0.4%，n=240 → 6489.57
    assert r["summary"]["monthly_payment"] == pytest.approx(6489.57, abs=0.05)
    assert r["summary"]["actual_periods"] == 240
    assert r["summary"]["total_payment"] > 1000000
    assert r["confidence"] == "indicative"


def test_mortgage_requires_rate_not_default(la):
    r = la.mortgage_plan(principal=1000000, years=20)
    assert r["ok"] is False
    assert r["need"] == ["annual_rate_pct"]
    assert "不采用默认值" in r["reason"]


def test_mortgage_derives_principal_from_price(la):
    r = la.mortgage_plan(home_price=3000000, down_payment=900000, annual_rate_pct=3.1, years=30)
    assert r["inputs"]["principal"] == 2100000.0


def test_mortgage_equal_principal_first_payment(la):
    r = la.mortgage_plan(principal=1200000, annual_rate_pct=3.6, years=10, method="等额本金")
    assert r["summary"]["method"] == "等额本金"
    # 首月 = 本金/120 + 1,200,000×0.3% = 10,000 + 3,600
    assert r["summary"]["first_month_payment"] == pytest.approx(13600.0, abs=1.0)
    assert r["summary"]["total_interest"] < 1200000 * 0.036 * 10 / 2 * 1.1


def test_mortgage_zero_rate_and_bad_inputs(la):
    assert la.mortgage_plan(principal=120000, annual_rate_pct=0, years=1)["summary"][
               "monthly_payment"] == pytest.approx(10000.0, abs=0.01)
    assert la.mortgage_plan(principal=0, annual_rate_pct=3)["ok"] is False
    assert la.mortgage_plan(principal=1000000, annual_rate_pct=3, years=0)["ok"] is False
    assert la.mortgage_plan(principal=1000000, annual_rate_pct=3)["ok"] is False


def test_mortgage_extra_payment_shortens_term(la):
    base = la.mortgage_plan(principal=2000000, annual_rate_pct=3.1, years=30)
    with_extra = la.mortgage_plan(principal=2000000, annual_rate_pct=3.1, years=30, extra_payment=50000)
    assert with_extra["summary"]["actual_periods"] < base["summary"]["actual_periods"]
    assert with_extra["summary"]["total_interest"] < base["summary"]["total_interest"]
    assert with_extra["summary"]["extra_principal_applied"] > 0


def test_mortgage_income_check(la):
    r = la.mortgage_plan(principal=2000000, annual_rate_pct=3.1, years=30, monthly_income=10000)
    ratio = [c for c in r["checks"] if c["item"] == "月供收入比"]
    assert ratio and ratio[0]["verdict"] == "偏紧"


def test_affordability_binding_constraint(la):
    r = la.affordability(monthly_income=25000, savings=1200000, annual_rate_pct=3.1,
                         existing_debt_monthly=2000, city="杭州")
    assert r["ok"] is True
    assert r["requires_verification"] is True
    assert r["binding_constraint"] in ("贷款额度（月供上限）", "首付款（现金上限）")
    assert r["affordable_total_price"] < 1200000 / 0.3
    assert DISCLAIMER in r["disclaimer"]
    assert "杭州" in r["city_note"]


def test_affordability_needs_rate(la):
    assert la.affordability(monthly_income=20000, savings=500000)["ok"] is False


def test_affordability_over_leveraged(la):
    r = la.affordability(monthly_income=10000, savings=500000, annual_rate_pct=3.1,
                         existing_debt_monthly=6000)
    assert r["ok"] is True and "先降杠杆" in r["conclusion"]


def test_purchase_costs_marks_assumed_rates(la):
    r = la.purchase_costs(home_price=3000000, area=100, first_home=True)
    assert r["ok"] is True
    assert r["requires_verification"] is True
    assert "契税" in r["assumed_items"]
    names = {i["item"] for i in r["items"]}
    assert {"契税", "中介服务费", "登记与工本费", "住宅专项维修资金"} <= names
    assert r["verification_channels"]
    assert r["estimated_total"] > 0
    # 用户给定税率则不再标 assumed
    r2 = la.purchase_costs(home_price=3000000, deed_tax_rate=1.5, agency_rate=2)
    assert "契税" not in r2["assumed_items"]
    assert la.purchase_costs(home_price=0)["ok"] is False


def test_home_checklist_and_scorer(la):
    r = la.home_checklist(purpose="投资", family=True, city="苏州", budget=400,
                          must_haves=["两室"], deal_breakers=["抵押未解"])
    assert r["ok"] is True and len(r["checklist"]) >= 10
    assert all(c["result"] == "【待填】" for c in r["checklist"])
    assert any("出租与变现" in c["category"] for c in r["checklist"])
    assert any("学区" in w or "口头承诺" in w for w in r["warnings"])
    assert "requires_verification" in r


def test_compare_properties_normalises_missing(la):
    r = la.compare_properties(options=[
        {"name": "A", "total_price": 300, "scores": {"总价": 4, "地段通勤": 3, "房龄品质": 3,
                                                    "配套": 4, "交易安全": 5}},
        {"name": "B", "total_price": 280, "scores": {"总价": 5, "地段通勤": 2}, "notes": "抵押未解"}],
        deal_breakers=["抵押"])
    assert r["ok"] is True
    a, b = r["ranking"][0], r["ranking"][1]
    assert a["name"] == "A" and a["rank"] == 1
    assert 0 <= b["weighted_score"] <= 100
    assert b["eliminable"] is True and b["rank"] is None
    assert "交易安全" in b["missing_dimensions"]
    assert la.compare_properties(options=[{"name": "只有一套"}])["ok"] is False


def test_compare_properties_infers_10_point_scale(la):
    """分制写死 5 分会把 8/9/10 一律截成 5：两套房源同分，排序退化成掷硬币。"""
    r = la.compare_properties(options=[
        {"name": "A 苑", "scores": {"总价": 8, "地段通勤": 9, "房龄品质": 8,
                                   "配套": 7, "交易安全": 9}},
        {"name": "B 苑", "scores": {"总价": 6, "地段通勤": 5, "房龄品质": 7,
                                   "配套": 6, "交易安全": 4}}])
    assert r["ok"] is True
    assert r["score_scale"] == 10
    assert [x["name"] for x in r["ranking"]] == ["A 苑", "B 苑"]
    assert r["ranking"][0]["weighted_score"] == 82.0
    assert r["score_spread"] > 0
    assert r["leader"] == "A 苑"


def test_compare_properties_infers_100_point_scale(la):
    r = la.compare_properties(options=[
        {"name": "A", "scores": {"总价": 85, "地段通勤": 85, "房龄品质": 85,
                                "配套": 85, "交易安全": 85}},
        {"name": "B", "scores": {"总价": 60, "地段通勤": 60, "房龄品质": 60,
                                "配套": 60, "交易安全": 60}}])
    assert r["score_scale"] == 100
    assert r["ranking"][0]["weighted_score"] == 85.0
    assert r["ranking"][1]["weighted_score"] == 60.0


def test_compare_properties_keeps_5_point_scale(la):
    r = la.compare_properties(options=[
        {"name": "A", "scores": {"总价": 5, "地段通勤": 5, "房龄品质": 5,
                                "配套": 5, "交易安全": 5}},
        {"name": "B", "scores": {"总价": 1, "地段通勤": 1, "房龄品质": 1,
                                "配套": 1, "交易安全": 1}}])
    assert r["score_scale"] == 5
    assert r["ranking"][0]["weighted_score"] == 100.0
    assert r["ranking"][1]["weighted_score"] == 20.0


def test_compare_properties_rejects_non_dict_scores(la):
    r = la.compare_properties(options=[{"name": "A", "scores": ["很好"]},
                                       {"name": "B", "scores": 5}])
    assert r["ok"] is False
    assert "scores" in r["reason"]
    assert r["need"] == ["options"]


def test_compare_properties_names_unscored_dimensions(la):
    r = la.compare_properties(options=[
        {"name": "A", "scores": {"总价": 4}},
        {"name": "B", "scores": {"总价": 3, "地段通勤": 5}}])
    assert r["unevidenced"]["A"] == ["地段通勤", "房龄品质", "配套", "交易安全"]
    assert "未体现" in r["note"]
    assert "5 分制" in r["note"]


# ---------- 投资适当性 ----------
def test_risk_profile_levels(la):
    conservative = la.risk_profile(horizon_years=0.25, max_drawdown_pct=0, experience="无",
                                   income_stable=False, purpose="短期周转")
    aggressive = la.risk_profile(horizon_years=10, max_drawdown_pct=40, experience="多年",
                                 income_stable=True, purpose="增值")
    assert conservative["risk_level"] in D_LEVELS
    assert D_LEVELS.index(aggressive["risk_level"]) > D_LEVELS.index(conservative["risk_level"])
    assert DISCLAIMER in aggressive["disclaimer"]
    assert aggressive["allocation_bands_pct"]
    assert "承诺保本高收益" in "".join(aggressive["hard_rules"])
    assert any("返佣" in x or "原始股" in x for x in aggressive["red_flags"])


def test_risk_profile_age_is_not_scored(la):
    r = la.risk_profile(age=62, horizon_years=5, max_drawdown_pct=15)
    age_row = [x for x in r["detail"] if x["question"] == "年龄"]
    assert age_row and age_row[0]["score"] == 0
    assert "不因年龄直接判定" in age_row[0]["note"]


def test_risk_profile_missing_items_flagged(la):
    r = la.risk_profile()
    assert r["ok"] is True
    assert any("未提供" in str(x["answer"]) for x in r["detail"])
    assert any("最关键" in str(x.get("note", "")) for x in r["detail"])


def test_allocation_check_concentration_and_liquidity(la):
    holdings = [{"name": "货基", "class": "现金与货币类", "value": 20000},
                {"name": "理财", "class": "固收类", "value": 30000, "issuer": "同一发行人"},
                {"name": "权益基金", "class": "权益类", "value": 400000, "issuer": "同一发行人"}]
    r = la.allocation_check(holdings=holdings, risk_level="稳健型", monthly_expense=15000,
                            single_issuer_limit_pct=20)
    assert r["ok"] is True and r["total_value"] == 450000.0
    findings = {f["finding"] for f in r["findings"]}
    assert "单一发行人集中" in findings
    assert any("流动性" in f or "偏离" in f for f in findings)
    assert r["no_trade_instruction"]
    assert DISCLAIMER in r["disclaimer"]
    assert la.allocation_check(holdings=[])["ok"] is False


def test_allocation_no_classification_warning(la):
    r = la.allocation_check(holdings=[{"name": "x", "value": 1000}])
    assert any("未标注大类" in f["finding"] for f in r["findings"])


def test_growth_projection_scenarios(la):
    r = la.growth_projection(principal=100000, monthly=2000, years=5, inflation_pct=2.5,
                             scenarios={"悲观": 0, "中性": 4, "乐观": 8})
    assert r["ok"] is True
    vals = [s["future_value"] for s in r["scenarios"]]
    assert vals == sorted(vals, reverse=True)  # 乐观 ≥ 中性 ≥ 悲观
    assert r["scenarios"][0]["contributed_total"] == pytest.approx(220000.0)
    assert r["scenarios"][0]["purchasing_power_value"] < r["scenarios"][0]["future_value"]
    assert r["risk_warning"] and DISCLAIMER in r["disclaimer"]
    assert la.growth_projection(principal=1000, years=5)["ok"] is False
    assert la.growth_projection(principal=1000, monthly=100)["ok"] is False


def test_growth_fee_reduces_return(la):
    a = la.growth_projection(principal=100000, years=3, annual_return_pct=5)
    b = la.growth_projection(principal=100000, years=3, annual_return_pct=5, annual_fee_pct=1.5)
    mid_b = [s for s in b["scenarios"] if s["scenario"] == "中性"][0]
    mid_a = [s for s in a["scenarios"] if s["scenario"] == "中性"][0]
    assert mid_b["future_value"] < mid_a["future_value"]
    assert mid_b["net_return_pct"] == pytest.approx(3.5)


def test_suitability_gate_blocks_high_risk(la):
    r = la.suitability_gate(product={"name": "某私募"}, risk_level="R5", user_risk_level="稳健型",
                            horizon_years=1, claimed_return_pct=18, custody="无")
    assert r["verdict"] == "不予参与"
    assert len(r["blockers"]) >= 3
    assert any("高于本人" in b for b in r["blockers"])
    assert r["due_diligence_before_buy"]


def test_suitability_gate_allows_matched(la):
    r = la.suitability_gate(product="某现金管理类", risk_level="R1", user_risk_level="平衡型",
                            horizon_years=1, min_invest=1000, available_cash=50000)
    assert r["verdict"] == "可在完成尽调后考虑"
    assert all(c["verdict"] != "不符合" for c in r["checks"])


def test_suitability_gate_rejects_bad_level(la):
    assert la.suitability_gate(product="x")["ok"] is False
    assert la.suitability_gate(product="x", risk_level="AAA")["ok"] is False
    assert la.suitability_gate(risk_level="R2")["ok"] is False
    assert la.suitability_gate(product="x", risk_level="R3", user_risk_level="乱填")["ok"] is False


def test_suitability_gate_extreme_claimed_return(la):
    r = la.suitability_gate(product="某信托", risk_level="R3", user_risk_level="平衡型",
                            horizon_years=5, claimed_return_pct=30)
    assert any("非吸" in b or "重大风险信号" in b for b in r["blockers"])


def test_investment_journal_template(la):
    r = la.investment_journal_template(topic="教育金")
    assert "纪律" in r["template"] and "假设验证" in r["template"]
    assert "教育金" in r["title"]


# ---------- 吃喝玩乐 ----------
def test_dining_shortlist_derives_budget_and_hard_rules(la):
    r = la.dining_shortlist(scene="商务宴请", party_size=12, budget_total=4800,
                            candidates=[{"name": "甲", "per_person": 380, "scores": {"环境": 4, "口味": 5}},
                                        {"name": "乙", "per_person": 300, "scores": {"环境": 3, "口味": 4}}],
                            avoid=["香菜"])
    assert r["ok"] is True
    assert r["per_person_budget"] == pytest.approx(400.0)
    assert any("座位容量 ≥ 12" in h for h in r["hard_constraints"])
    assert any("香菜" in h for h in r["hard_constraints"])
    assert any("包间" in h for h in r["hard_constraints"])
    ranked = r["candidates_ranked"]
    assert ranked[0]["name"] == "甲"
    assert r["table_plan"]["tables"] == 2
    assert any("实时核验" in v for v in r["verification_needed"])
    assert "不生成店名与价格" in "".join(r["verification_needed"])


def test_dining_default_budget_and_bad_size(la):
    r = la.dining_shortlist(scene="工作简餐", party_size=3)
    assert r["per_person_budget"] == pytest.approx(60.0)
    assert la.dining_shortlist(party_size=0)["ok"] is False


def test_dining_over_budget_candidate_sorted_last(la):
    r = la.dining_shortlist(party_size=4, per_person_budget=100,
                            candidates=[{"name": "贵", "per_person": 500},
                                        {"name": "宜", "per_person": 90}])
    assert [c["name"] for c in r["candidates_ranked"]] == ["宜", "贵"]


def test_host_plan_budget_allocation_adds_up(la):
    r = la.host_plan(occasion="商务宴请", party_size=22, budget_total=12000, city="南京",
                     dietary=["忌辛辣"])
    assert r["ok"] is True and r["tables"] == 3
    alloc = r["budget_allocation"]
    assert round(sum(a["amount"] for a in alloc), 2) == pytest.approx(12000.0)
    assert "忌口" in r["body"] and "祝酒要点" in r["body"]
    assert any("合规" in t or "接待规定" in t for t in r["risk_tips"])
    assert r["requires_compliance_check"] is True
    assert "不劝酒" in "".join(r["risk_tips"])


def test_itinerary_time_budget_and_backups(la):
    r = la.itinerary(city="苏州", interests=["园林", "博物馆", "本地小吃", "昆曲"], pace="宽松",
                     must_include=["平江路"], budget=800)
    assert r["ok"] is True
    assert len(r["blocks"]) == 4
    for b in r["blocks"]:
        assert b["usable_minutes"] < b["slot_minutes"]
        assert b["to_hour"] > b["from_hour"]
    assert "平江路" in r["printable"]
    assert r["buffer_ratio"] == pytest.approx(0.35)
    assert r["verification_needed"]
    assert la.itinerary(start_hour=9, end_hour=10)["ok"] is False


def test_itinerary_without_interests_placeholder(la):
    r = la.itinerary()
    assert any("待补充" in i for b in r["blocks"] for i in b["items"])


def test_cost_split_settlement_minimises_transfers(la):
    r = la.cost_split(participants=["张三", "李四", "王五"],
                      payments=[{"payer": "张三", "amount": 1000}, {"payer": "李四", "amount": 500}])
    assert r["ok"] is True
    assert r["total_spend"] == pytest.approx(1500.0)
    assert r["per_head"] == pytest.approx(500.0)
    assert len(r["settlement"]) == 1
    assert r["settlement"][0]["from"] == "王五" and r["settlement"][0]["to"] == "张三"
    assert r["settlement"][0]["amount"] == pytest.approx(500.0, abs=1)
    bal = r["balances"]
    assert abs(sum(bal.values())) < 3  # 取整误差不外流


def test_cost_split_weighted_and_unknown_payer(la):
    r = la.cost_split(participants=["甲", "乙"],
                      payments=[{"payer": "甲", "amount": 300, "basis": "weight",
                                 "weights": {"甲": 1, "乙": 2}}])
    assert r["balances"]["甲"] > 0 and r["balances"]["乙"] < 0
    bad = la.cost_split(participants=["甲", "乙"], payments=[{"payer": "丙", "amount": 100}])
    assert bad["ok"] is False and bad["participants"]
    assert la.cost_split(participants=[])["ok"] is False


def test_cost_split_total_mismatch_warning(la):
    r = la.cost_split(participants=["甲", "乙"], payments=[{"payer": "甲", "amount": 100}], total=999)
    assert any("warning" in d for d in r["detail"])


def test_gift_suggestion_compliance_first(la):
    r = la.gift_suggestion(occasion="商务往来", budget=300, count=6)
    assert r["ok"] is True
    assert r["requires_compliance_check"] is True
    assert any("限额" in c or "廉洁" in c for c in r["compliance"])
    assert all("brand" not in str(d).lower() for d in r["directions"])
    assert any("不强调价格" in e or "统一规格" in e for e in r["etiquette"])


def test_no_fabricated_realtime_data_anywhere(la):
    """所有对外推荐类输出都必须显式声明需要实时核验。"""
    d = la.dining_shortlist(party_size=4)
    assert d["verification_needed"]
    it = la.itinerary(city="杭州")
    assert it["verification_needed"]
    g = la.gift_suggestion(budget=200)
    assert "实时" in "".join([g["note"]])


# ---------- 自定义流程 schedule / 费用项 include ----------
def test_host_plan_custom_schedule_replaces_default_flow(la):
    r = la.host_plan(schedule=[{"stage": "迎宾", "minutes": 20},
                               {"stage": "座谈", "minutes": 45, "owner": "业务对口人"},
                               "自由交流"])
    assert r["ok"] is True
    assert [f["stage"] for f in r["flow"]] == ["迎宾", "座谈", "自由交流"]
    assert [f["seq"] for f in r["flow"]] == [1, 2, 3]
    assert r["flow_source"] == "custom"
    assert r["flow_minutes"] == 20 + 45 + 15
    assert "迎宾(20 分钟)→座谈(45 分钟)" in r["body"]
    # 没给时长的环节要看得见是我们补的
    assert r["flow"][2]["minutes_assumed"] is True
    assert "按 15 分钟计" in r["body"]


def test_host_plan_schedule_accepts_json_string_and_chinese_keys(la):
    r = la.host_plan(schedule='[{"环节":"签到","分钟":"20 分钟","负责人":"办公室"}]')
    assert r["ok"] is True, r
    assert r["flow"][0]["stage"] == "签到"
    assert r["flow"][0]["minutes"] == 20
    assert r["flow"][0]["owner"] == "办公室"


def test_host_plan_schedule_separates_plain_text(la):
    r = la.host_plan(schedule="迎宾、座谈、送客")
    assert r["ok"] is True and len(r["flow"]) == 3
    assert la.host_plan(schedule={"stage": "送客"})["ok"] is True


def test_host_plan_schedule_errors_are_actionable(la):
    empty = la.host_plan(schedule=[])
    assert empty["ok"] is False and empty["need"] == ["schedule"]
    assert any("默认" in s for s in empty["manual_steps"])
    no_name = la.host_plan(schedule=[{"minutes": 10}])
    assert no_name["ok"] is False and "环节名" in no_name["reason"]
    bad_minutes = la.host_plan(schedule=[{"stage": "迎宾", "minutes": "半"}])
    assert bad_minutes["ok"] is False and "迎宾" in bad_minutes["reason"]
    assert all("Error" not in str(v) and "Traceback" not in str(v)
               for v in (empty, no_name, bad_minutes))


def test_host_plan_default_flow_untouched_when_no_schedule(la):
    r = la.host_plan()
    assert r["flow_source"] == "default"
    assert len(r["flow"]) == 5
    assert "schedule" not in r.get("reason", "")


def test_purchase_costs_include_filters_and_reports_excluded(la):
    r = la.purchase_costs(home_price=3000000, area=90, include=["契税", "中介费"])
    assert r["ok"] is True
    assert [i["item"] for i in r["items"]] == ["契税", "中介服务费"]
    assert "中介" in r["items"][1]["item"]
    assert set(r["items_excluded"]) == {"增值税及附加", "登记与工本费",
                                        "评估费（如需贷款）", "住宅专项维修资金", "贷款相关费用"}
    assert r["estimated_total"] == pytest.approx(sum(i["amount"] for i in r["items"]))
    assert "只统计了" in r["note"]
    assert all(a in ("契税", "中介服务费") for a in r["assumed_items"])


def test_purchase_costs_include_unknown_item_lists_valid(la):
    r = la.purchase_costs(home_price=3000000, include=["印花税"])
    assert r["ok"] is False and "印花税" in r["reason"]
    assert "契税" in r["valid_items"]
    assert any("valid_items" in s for s in r["manual_steps"])


def test_purchase_costs_include_empty_means_everything(la):
    full = la.purchase_costs(home_price=3000000, area=90)
    part = la.purchase_costs(home_price=3000000, area=90, include=[])
    assert part["ok"] is True and "items_excluded" not in part
    assert part["estimated_total"] == pytest.approx(full["estimated_total"])


# ---------- 赠礼建议：不知道的要说不知道 ----------
def test_gift_suggestion_surfaces_unverifiable_facts(la):
    r = la.gift_suggestion(occasion="节日走访", budget=200, recipient="老客户", city="南京", count=5)
    assert any("忌口" in c for c in r["considerations"])
    assert any("库存" in c for c in r["considerations"])
    assert any("价格" in v for v in r["verification_needed"])
    assert r["requires_compliance_check"] is True


def test_gift_suggestion_without_input_invents_nothing(la):
    r = la.gift_suggestion(budget=150)
    assert r["considerations"] == [] and r["recipient"] is None and r["city"] is None
    assert "不指定品牌与商家" in r["note"]
    assert all("http" not in str(d) for d in r["directions"])


def test_gift_suggestion_high_value_to_official_hits_limit_warning(la):
    r = la.gift_suggestion(budget=5000, recipient="领导")
    assert any("限额" in c and "不送" in c for c in r["compliance"])
