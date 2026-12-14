# -*- coding: utf-8 -*-
"""置业顾问、投资顾问、吃喝玩乐顾问。

合规与安全边界（重要）
- 不做任何收益承诺、保本表述或个股/产品推荐；所有投资类输出带 `confidence: indicative` 与免责声明，
  结论只到"框架、测算、适当性核对"层面，决策权在用户。
- 政策参数（首付比例、利率、限购条件、税费税率）随时因地而异：本模块**只按用户传入值测算**；
  使用默认值时一律标 `assumed: true` + `requires_verification: true`，并指明核验渠道。
- 不掌握实时数据：商家营业时间、价格、余位、房源在售状态等一律进 `verification_needed`，绝不编造。
- 金额全程 Decimal，不用 float 直加。
"""
import sys as _sys

_sys.dont_write_bytecode = True

import math
import re
from decimal import Decimal, ROUND_HALF_UP, ROUND_UP

from . import store

DISCLAIMER = ("本内容基于用户提供的参数作框架性测算与风险提示，不构成投资建议，不指向任何具体产品，"
              "不预测收益。实际决策请以持牌机构意见、合同条款与官方披露信息为准。")
POLICY_NOTE = "涉及政策与税率的参数随时因地而异，签约或申报前须向当地官方渠道核验。"

D_LEVELS = ("保守型", "稳健型", "平衡型", "成长型", "激进型")
LEVEL_RANK = {n: i + 1 for i, n in enumerate(D_LEVELS)}

# 大类资产配置区间（相对比例，非建议具体产品）；键为风险等级
ALLOCATION_BANDS = {
    "保守型": {"现金与货币类": (20, 40), "固收类": (45, 65), "权益类": (0, 15),
               "另类与保障": (5, 15)},
    "稳健型": {"现金与货币类": (10, 25), "固收类": (40, 60), "权益类": (10, 25),
               "另类与保障": (5, 15)},
    "平衡型": {"现金与货币类": (5, 20), "固收类": (30, 50), "权益类": (25, 45),
               "另类与保障": (5, 15)},
    "成长型": {"现金与货币类": (5, 15), "固收类": (20, 35), "权益类": (45, 65),
               "另类与保障": (5, 15)},
    "激进型": {"现金与货币类": (0, 10), "固收类": (10, 25), "权益类": (60, 85),
               "另类与保障": (5, 15)},
}

_MEAL_TAGS = {
    "商务宴请": {"quiet": True, "formal": True, "budget_default": 300, "per": "人"},
    "朋友聚餐": {"quiet": False, "formal": False, "budget_default": 150, "per": "人"},
    "家庭聚会": {"quiet": False, "formal": False, "budget_default": 120, "per": "人"},
    "工作简餐": {"quiet": False, "formal": False, "budget_default": 60, "per": "人"},
    "约会": {"quiet": True, "formal": False, "budget_default": 200, "per": "人"},
    "本地小吃": {"quiet": False, "formal": False, "budget_default": 50, "per": "人"},
}

_SCENE_TAGS = {
    "亲子": ("儿童友好", "安全", "室内备选"),
    "运动": ("场地可预约", "装备存放", "淋浴"),
    "放松": ("安静", "时长可控", "就近"),
    "团建": ("可容纳整队", "有议程空间", "餐食配套"),
    "接待": ("交通便利", "形象合适", "可包间"),
}


def _dec(value, default="0"):
    return store.money(value if value is not None else default)


def _pct_of(part, whole):
    if not whole:
        return None
    return float(round(_dec(part) / _dec(whole) * 100, 2))


def _f(text, default=None):
    try:
        return float(str(text).strip().replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return default


_COST_CORE = re.compile(r"(服务费?|费用?|基金|资金|及附加|及相关)$")


def _cost_match(name, tokens):
    """费用项名的宽容匹配：'中介费' 要能认到 '中介服务费'。

    清单名带括号说明（评估费（如需贷款）），所以先去括号再比，
    再把结尾的"费/资金"之类抹掉比一次；两边都比，防止用户写全称。
    """
    flat = re.sub(r"[（(].*?[)）]", "", str(name or "")).strip()
    core = _COST_CORE.sub("", flat)
    for token in tokens:
        t = str(token or "").strip()
        if not t:
            continue
        if t in flat or flat in t:
            return True
        t_core = _COST_CORE.sub("", t)
        if t_core and core and (t_core in core or core in t_core):
            return True
    return False


class LifestyleAdvisor(object):
    # ==================================================================
    # 一、置业顾问
    # ==================================================================
    def mortgage_plan(self, principal=None, annual_rate_pct=None, years=None,
                      method="等额本息", down_payment=None, home_price=None,
                      monthly_income=None, extra_payment=None, count=12):
        """月供与总利息测算；支持等额本息 / 等额本金，可带提前还款。"""
        if principal is None and home_price is not None and down_payment is not None:
            principal = float(_dec(home_price) - _dec(down_payment))
        p = _f(principal)
        rate = _f(annual_rate_pct)
        yrs = _f(years)
        if p is None or p <= 0:
            return {"ok": False, "reason": "缺少贷款本金", "need": ["principal 或 home_price+down_payment"],
                    "questions_to_ask": ["贷款本金或房屋总价与首付是多少？"]}
        if rate is None:
            return {"ok": False, "reason": "缺少年利率（不采用默认值，避免误导）", "need": ["annual_rate_pct"],
                    "hint": "以银行批复或合同约定利率填写"}
        if yrs is None or yrs <= 0:
            return {"ok": False, "reason": "缺少贷款年限", "need": ["years"]}
        i = rate / 100.0 / 12.0
        n = int(round(yrs * 12))
        extra = _f(extra_payment) or 0.0
        extra_applied = 0.0
        rows = []
        if method in ("等额本金", "equal_principal"):
            base_principal = p / n
            total_interest = Decimal("0")
            balance = Decimal(str(p))
            for k in range(1, n + 1):
                interest = Decimal(str(balance)) * Decimal(str(i))
                payment = Decimal(str(base_principal)) + interest
                balance = Decimal(str(balance)) - Decimal(str(base_principal))
                total_interest += interest
                if k <= int(count) or k == n:
                    rows.append({"period": k, "payment": float(round(payment, 2)),
                                 "principal": round(base_principal, 2),
                                 "interest": float(round(interest, 2)),
                                 "balance": float(round(max(Decimal("0"), balance), 2))})
                if balance <= 0:
                    break
            first = rows[0]["payment"] if rows else None
            summary = {"method": "等额本金", "first_month_payment": first,
                       "last_month_payment": (rows[-1]["payment"] if rows and rows[-1]["period"] == n
                                              else None),
                       "monthly_decrease": round(p / n * 1.0, 2) if n else None,
                       "total_interest": float(round(total_interest, 2)),
                       "total_payment": round(p + float(total_interest), 2)}
        else:
            if i == 0:
                monthly = p / n
            else:
                monthly = p * i * (1 + i) ** n / ((1 + i) ** n - 1)
            balance = Decimal(str(p))
            total_interest = Decimal("0")
            month = 0
            while balance > Decimal("0.005") and month < n + 12:
                month += 1
                interest = (balance * Decimal(str(i))).quantize(Decimal("0.01"), ROUND_HALF_UP)
                principal_part = Decimal(str(round(monthly, 2))) - interest
                if month >= n or principal_part >= balance:  # 末期结清剩余本金，避免多算一期
                    principal_part = balance
                pay = principal_part + interest
                balance = balance - principal_part
                total_interest += interest
                if extra and month % 12 == 0 and balance > 0:
                    ep = min(Decimal(str(extra)), balance)
                    balance -= ep
                    extra_applied += float(ep)
                if month <= int(count) or balance <= 0:
                    rows.append({"period": month, "payment": float(round(pay, 2)),
                                 "principal": float(round(principal_part, 2)),
                                 "interest": float(interest),
                                 "balance": float(round(max(Decimal("0"), balance), 2))})
                if balance <= 0:
                    break
            summary = {"method": "等额本息", "monthly_payment": round(monthly, 2),
                       "total_interest": float(round(total_interest, 2)),
                       "total_payment": round(p + float(total_interest), 2),
                       "actual_periods": month,
                       "periods_saved_vs_schedule": max(0, n - month),
                       "extra_principal_applied": round(extra_applied, 2)}
        out = {"ok": True, "inputs": {"principal": round(p, 2), "annual_rate_pct": rate,
                                      "years": yrs, "method": summary["method"],
                                      "extra_payment_per_year": _f(extra_payment) or 0},
               "summary": summary, "schedule_head": rows,
               "confidence": "indicative",
               "checks": self._mortgage_checks(summary.get("monthly_payment") or
                                               (summary.get("first_month_payment")), monthly_income, p)}
        return out

    @staticmethod
    def _mortgage_checks(monthly, monthly_income, principal):
        checks = []
        if monthly and monthly_income:
            inc = _f(monthly_income) or 0
            if inc <= 0:
                return checks
            ratio = monthly / inc
            checks.append({"item": "月供收入比", "value": round(ratio * 100, 1), "unit": "%",
                           "threshold_note": "多数贷款审批参考线为月供不超过月收入的 50%（以经办行要求为准）",
                           "verdict": "偏紧" if ratio > 0.5 else "可承受" if ratio > 0.35 else "宽松"})
        if monthly:
            checks.append({"item": "建议预留应急金", "value": round(monthly * 6, 2), "unit": "元",
                           "note": "至少覆盖 6 个月月供加基本生活支出"})
        return checks

    def affordability(self, monthly_income=None, savings=None, existing_debt_monthly=None,
                      down_payment_ratio=0.3, annual_rate_pct=None, years=30,
                      comfortable_ratio=0.4, city=None):
        """反向测算：按收入与存款最多能买总价多少的房子。"""
        inc, sav = _f(monthly_income), _f(savings)
        if inc is None or sav is None:
            return {"ok": False, "reason": "需要月收入与可用首付款", "need": ["monthly_income", "savings"],
                    "questions_to_ask": ["家庭月结余大约多少？可用于首付的现金有多少？"]}
        rate = _f(annual_rate_pct)
        if rate is None:
            return {"ok": False, "reason": "缺少年利率（不默认，避免测算失真）",
                    "need": ["annual_rate_pct"], "hint": "填当前可获得的房贷利率，如 3.1"}
        debt = _f(existing_debt_monthly) or 0.0
        budget = inc * _f(comfortable_ratio, 0.4) - debt
        if budget <= 0:
            return {"ok": True, "conclusion": "现有月供已占满可承受额度，建议先降杠杆",
                    "available_monthly_budget": round(budget, 2),
                    "manual_steps": ["清理高息负债后再评估", "或延长年限、降低生活开支"]}
        i = rate / 100.0 / 12.0
        n = int((_f(years, 30) or 30) * 12)
        if i == 0:
            principal = budget * n
        else:
            principal = budget * ((1 + i) ** n - 1) / (i * (1 + i) ** n)
        ratio = _f(down_payment_ratio, 0.3) or 0.3
        if not 0 <= ratio < 1:
            return {"ok": False, "reason": "首付比例需在 0-1 之间", "value": down_payment_ratio}
        total_by_loan = principal / (1 - ratio)
        total_by_cash = sav / ratio
        total = min(total_by_loan, total_by_cash)
        binding = "贷款额度（月供上限）" if total_by_loan <= total_by_cash else "首付款（现金上限）"
        return {"ok": True, "inputs": {"monthly_income": inc, "savings": sav,
                                      "existing_debt_monthly": debt, "rate_pct": rate,
                                      "years": n / 12, "down_payment_ratio": ratio,
                                      "comfortable_ratio": _f(comfortable_ratio, 0.4)},
                "max_monthly_payment": round(budget, 2),
                "max_loan_principal": round(principal, 2),
                "affordable_total_price": round(total, 2),
                "binding_constraint": binding,
                "scenario": {"by_loan": round(total_by_loan, 2), "by_cash": round(total_by_cash, 2)},
                "city_note": ("参数按通用口径测算，%s 的首付与利率下限需以当地政策为准" % city if city
                              else "未指定城市，政策口径需自行核验"),
                "confidence": "indicative", "requires_verification": True,
                "disclaimer": DISCLAIMER, "policy_note": POLICY_NOTE,
                "suggestions": ["总价预算留出 5%-8% 作税费与中介等摩擦成本",
                                "看房时按可承受总价的 90% 筛选，避免超预算"]}

    def purchase_costs(self, home_price=None, area=None, first_home=True,
                       deed_tax_rate=None, vat_rate=None, agency_rate=None,
                       fund_rate=None, loan_principal=None, include=None):
        """购房摩擦成本清单：逐项列示，税率未提供时给常见区间并标 assumed。"""
        price = _f(home_price)
        if price is None or price <= 0:
            return {"ok": False, "reason": "缺少房屋成交价", "need": ["home_price"]}
        items, assumed = [], []

        def add(name, amount, basis, is_assumed, note=None):
            items.append({"item": name, "amount": round(amount, 2), "basis": basis,
                          "assumed": bool(is_assumed)})
            if is_assumed:
                assumed.append(name)
            if note:
                items[-1]["note"] = note

        if deed_tax_rate is None:
            rate = 0.01 if first_home else 0.015
            if area and _f(area, 0) and _f(area) > 144:
                rate = 0.015 if first_home else 0.03
            add("契税", price * rate, "首套 %s／非首套 %s 的常见区间" % (
                "1%-1.5%" if first_home else "1%-3%", "按当地适用税率"), True,
                "面积、套数认定与税率随时因地而异，须向税务部门核验")
        else:
            add("契税", price * (_f(deed_tax_rate) / 100.0), "用户提供税率 %s%%" % _f(deed_tax_rate), False)

        if vat_rate is not None:
            add("增值税及附加", price * (_f(vat_rate) / 100.0), "用户税率 %s%%" % _f(vat_rate), False)
        else:
            add("增值税及附加", 0.0, "未满两年转让才涉及；本测算按 0 列示，实际以房屋取得时间与当地政策判定",
                True, "确认房屋是否满足免征条件")

        if agency_rate is not None:
            add("中介服务费", price * (_f(agency_rate) / 100.0), "用户费率 %s%%" % _f(agency_rate), False)
        else:
            add("中介服务费", price * 0.01, "常见 1%-3%，此处按 1% 估算", True)

        add("登记与工本费", 550.0, "住宅登记费常见标准", True)
        add("评估费（如需贷款）", (loan_principal or price) * 0.001, "按贷款额 0.1%-0.5% 估算", True)
        if fund_rate is not None:
            add("住宅专项维修资金", price * (_f(fund_rate) / 100.0), "用户比例 %s%%" % _f(fund_rate), False)
        else:
            add("住宅专项维修资金", (area or 0) * 60.0 or price * 0.005,
                "常按建筑面积每平方米计缴；无面积时按总价 0.5% 估算", True)
        add("贷款相关费用", 0.0, "担保费、手续费等以银行与担保机构报价为准，暂列 0", True)

        full = list(items)
        excluded_items = []
        wanted = store.as_list(include)
        if wanted:
            unknown = [t for t in wanted if not any(_cost_match(x["item"], [t]) for x in full)]
            if unknown:
                return {"ok": False, "reason": "不认识的费用项: %s" % "、".join(unknown),
                        "valid_items": [x["item"] for x in full],
                        "manual_steps": ["照 valid_items 写，可用简写（契税、中介、维修资金都能认）",
                                         "include 留空表示全部计入"]}
            kept = [x for x in full if _cost_match(x["item"], wanted)]
            kept_names = set(x["item"] for x in kept)
            excluded_items = [x["item"] for x in full if x["item"] not in kept_names]
            items = kept
            assumed = [a for a in assumed if a in kept_names]

        total = sum(_dec(x["amount"]) for x in items)
        out = {"ok": True, "home_price": round(price, 2), "area": _f(area),
               "first_home": bool(first_home), "items": items,
               "estimated_total": float(total),
               "total_pct_of_price": _pct_of(total, Decimal(str(price))),
               "assumed_items": assumed, "requires_verification": True,
               "verification_channels": ["当地不动产登记中心", "主管税务机关或 12366",
                                         "贷款经办银行", "住建部门（维修资金标准）"],
               "policy_note": POLICY_NOTE,
               "note": "以上为清单式估算，用于预算准备；实际以合同与官方核定为准"}
        if excluded_items:
            out["items_excluded"] = excluded_items
            out["note"] = ("只统计了 include 选中的项目，总额不含未列出项；" + out["note"])
        return out

    def home_checklist(self, purpose="自住", budget=None, city=None, must_haves=None,
                       deal_breakers=None, weights=None, family=None):
        """看房核对清单 + 打分模板（含权重），字段留空供实地填写。"""
        base = [
            ("证件与产权", "房屋所有权证/不动产权证编号、产权人一致性、抵押查封情况、土地年限", True),
            ("交易主体", "卖方身份与产权一致、共有人是否全部到场签字、婚姻状况影响", True),
            ("房龄与结构", "竣工年代、承重结构改动、外墙与楼顶渗漏痕迹", True),
            ("水电燃气", "水表电表燃气表读数与欠费、容量是否够用电需求", True),
            ("物业与费用", "物业公司、单价、历史欠费、公共收益分配、停车位政策", True),
            ("周边配套", "交通、医疗、学校（以当年划片公告为准，勿信口头承诺）、商超", True),
            ("环境与邻里", "楼层采光、噪音源、电梯等待时间、邻里构成", False),
            ("合同与资金", "网签时间、资金监管账户、税费承担方、违约责任、交房标准、户口迁出时限", True),
            ("验房", "空鼓、渗水、门窗密闭、下水、电路接地、精装材料品牌型号", True),
            ("贷款可行性", "房屋年限是否影响贷款年限、评估价与成交价差异对首付的影响", True),
        ]
        if str(purpose) == "投资":
            base.append(("出租与变现", "同小区在租水平、空置期、成交周期、板块供应节奏", True))
        if family:
            base.append(("适老适幼", "无障碍、电梯、楼层高低对老人小孩的影响、就近就医", False))
        checklist = []
        for i, (cat, detail, hard) in enumerate(base, 1):
            checklist.append({"id": "H%02d" % (i), "category": cat, "check_items": detail,
                              "is_deal_breaker_capable": hard, "result": "【待填】",
                              "evidence": "【待填：照片/单据编号】"})
        w = {"价格与预算": 0.3, "通勤配套": 0.2, "房屋品质": 0.2,
             "产权与交易安全": 0.2, "居住体验": 0.1}
        w.update(weights or {})
        return {"ok": True, "purpose": purpose, "city": city, "budget": _f(budget),
                "checklist": checklist, "scoring_weights": w,
                "must_haves": [str(x) for x in (must_haves or [])],
                "deal_breakers": [str(x) for x in (deal_breakers or [])],
                "usage": "每项按 1-5 打分，加权求和；deal_breaker 命中则直接淘汰，不参与打分",
                "warnings": ["学区以当年官方划片公告为准，中介与卖方口头承诺不作为依据",
                             "任何'包过户''包贷款'的承诺须写进合同",
                             "资金必须走监管账户，不私下转账"],
                "requires_verification": True}

    def compare_properties(self, options=None, weights=None, deal_breakers=None):
        """多套房源加权对比；只接受用户提供的数据，缺失项标 未体现。"""
        opts, bad = store.object_rows(
            options, "options",
            example='{"name":"A 苑","scores":{"总价":8,"地段通勤":7,"配套":"未体现"}}')
        if bad:
            return {"ok": False, "reason": bad, "need": ["options"]}
        if len(opts) < 2:
            return {"ok": False, "reason": "至少需要两套房源才能对比", "input_count": len(opts),
                    "need": ["options"]}
        w = {"总价": 0.35, "地段通勤": 0.25, "房龄品质": 0.15,
             "配套": 0.15, "交易安全": 0.1}
        for k, v in (weights or {}).items():
            num = _f(v)
            if num is None:
                return {"ok": False, "reason": "权重 %s 不是数字：%r" % (k, v), "need": ["weights"]}
            w[str(k)] = num
        # scores 不是对象的先挡下来：必须在分制扫描之前，否则 .values() 直接抛异常
        for o in opts:
            if not isinstance(o.get("scores") or {}, dict):
                return {"ok": False,
                        "reason": "%s 的 scores 须是对象（维度: 分值）" % (
                            o.get("name") or o.get("id") or "房源"),
                        "need": ["options"]}
        # 分制不写死 5 分：按用户给的最高分推断（超过 5 就当成 10 分制，超过 50 当成百分制）。
        # 写死 5 分会把 8/9/10 一律截成 5，两套房源算出同一个总分，排序就成了掷硬币。
        nums = [_f(v) for o in opts for v in (o.get("scores") or {}).values() if _f(v) is not None]
        scale = 100.0 if (nums and max(nums) > 50) else (10.0 if (nums and max(nums) > 5) else 5.0)
        scored = []
        for o in opts:
            name = str(o.get("name") or o.get("id") or "房源")
            scores = o.get("scores") or {}
            filled, missing = {}, []
            for k in w:
                v = _f(scores.get(k))
                if v is None:
                    missing.append(k)
                    filled[k] = None
                else:
                    filled[k] = max(0.0, min(scale, v))
            eff = {k: w[k] for k, v in filled.items() if v is not None}
            tot = sum(_dec(filled[k]) * _dec(eff[k]) for k in eff)
            wsum = sum(_dec(v) for v in eff.values())
            norm = round(float(tot) / float(wsum) / scale * 100, 2) if wsum else 0.0
            hit = [db for db in (deal_breakers or []) if str(db) in str(o.get("notes") or "")]
            scored.append({"name": name, "total_price": _f(o.get("total_price")),
                           "unit_price": _f(o.get("unit_price")), "area": _f(o.get("area")),
                           "scores": filled, "weighted_score": norm,
                           "missing_dimensions": missing,
                           "deal_breaker_hit": hit,
                           "eliminable": bool(hit)})
        scored.sort(key=lambda x: (x["eliminable"], -x["weighted_score"]))
        for i, s in enumerate(scored, 1):
            s["rank"] = i if not s["eliminable"] else None
        best = next((s for s in scored if not s["eliminable"]), None)
        unevidenced = dict((s["name"], s["missing_dimensions"]) for s in scored
                           if s["missing_dimensions"])
        out = {"ok": True, "weights": w, "score_scale": scale, "ranking": scored,
               "leader": best["name"] if best else None,
               "score_spread": (round(scored[0]["weighted_score"] - scored[1]["weighted_score"], 2)
                                if len(scored) > 1 else None),
               "caveat": "缺项按剩余权重归一，可能高估；补齐后再看排序。评分反映用户偏好，不代表客观优劣",
               "confidence": "indicative"}
        if unevidenced:
            out["unevidenced"] = unevidenced
            out["note"] = "以下维度材料未体现（分值上限按 %s 分制推断）：%s" % (
                ("%g" % scale), "；".join("%s：%s" % (k, "、".join(v)) for k, v in unevidenced.items()))
        return out

    # ==================================================================
    # 二、投资顾问（框架与测算，不荐标的）
    # ==================================================================
    def risk_profile(self, age=None, horizon_years=None, max_drawdown_pct=None,
                     experience=None, income_stable=None, liquidity_need=None,
                     purpose=None, answers=None, loss_tolerance_pct=None):
        """投资者适当性自评：输出风险等级与匹配范围，不作产品推荐。"""
        a = dict(answers or {})
        box = [0]
        detail = []
        # 期限
        h = _f(horizon_years if horizon_years is not None else a.get("horizon"))
        if h is None:
            detail.append({"question": "可投资期限", "answer": "未提供", "score": 0, "note": "不计入分母"})
        else:
            d = -3 if h <= 0.25 else -1 if h <= 1 else 1 if h <= 3 else 3
            box[0] += d
            detail.append({"question": "可投资期限", "answer": "%s 年" % h, "score": d})
        # 回撤承受
        dd = _f(max_drawdown_pct if max_drawdown_pct is not None else a.get("drawdown"))
        dd = _f(loss_tolerance_pct, dd) if dd is None else dd
        if dd is None:
            detail.append({"question": "可接受账面回撤", "answer": "未提供", "score": 0,
                           "note": "这是最关键的一题，建议补齐"})
        else:
            d = -3 if dd <= 0 else -1 if dd <= 5 else 1 if dd <= 15 else 3 if dd <= 30 else 4
            box[0] += d
            detail.append({"question": "可接受账面回撤", "answer": "%s%%" % dd, "score": d})
        # 经验
        exp = str(a.get("experience") or experience or "").strip()
        if exp:
            d = {"无": -2, "少": -1, "无经验": -2, "少量": -1, "一般": 0,
                 "多年": 2, "丰富": 3}.get(exp, 0)
            box[0] += d
            detail.append({"question": "投资经验", "answer": exp, "score": d})
        # 收入稳定性
        inc = income_stable if income_stable is not None else a.get("income_stable")
        if inc is not None:
            d = -2 if str(inc).lower() in ("0", "false", "no", "不稳定") else 2 \
                if str(inc).lower() in ("1", "true", "yes", "稳定") else 0
            box[0] += d
            detail.append({"question": "收入稳定性", "answer": str(inc), "score": d})
        # 用钱需求
        liq = liquidity_need if liquidity_need is not None else a.get("liquidity_need")
        if liq is not None:
            d = -2 if str(liq).lower() in ("1", "true", "yes", "近期需要") else 1
            box[0] += d
            detail.append({"question": "近一年是否可能动用", "answer": str(liq), "score": d})
        # 用途
        pur = str(purpose or a.get("purpose") or "").strip()
        if pur:
            d = -2 if "周转" in pur else 1 if any(k in pur for k in ("教育", "养老", "增值")) else 0
            box[0] += d
            detail.append({"question": "资金用途", "answer": pur, "score": d})
        if age is not None and _f(age) is not None:
            detail.append({"question": "年龄", "answer": "%s" % age, "score": 0,
                           "note": "仅作参考记录，不因年龄直接判定风险承受能力"})
        raw = box[0]
        pct = 100.0 * (raw + 10) / 25.0
        pct = max(0.0, min(100.0, pct))
        if pct < 25:
            level = "保守型"
        elif pct < 45:
            level = "稳健型"
        elif pct < 65:
            level = "平衡型"
        elif pct < 82:
            level = "成长型"
        else:
            level = "激进型"
        bands = ALLOCATION_BANDS[level]
        return {"ok": True, "risk_level": level, "score": raw, "score_pct": round(pct, 1),
                "answered_items": len([x for x in detail if "未提供" not in str(x.get("answer"))]),
                "detail": detail,
                "allocation_bands_pct": {k: list(v) for k, v in bands.items()},
                "matching_principle": "只可配置与自身风险等级相同或更低风险等级的产品；"
                                      "高于自身等级的产品应拒绝或要求书面风险揭示",
                "hard_rules": ["用不影响生活的钱投资", "先备足 3-6 个月应急金",
                               "看不懂的产品不投", "承诺保本高收益的一律视为警示信号",
                               "单一大类与单一发行人分别设置集中度上限"],
                "red_flags": ["预期收益写死且明显高于市场", "资金打给个人账户或非持牌主体",
                              "拉人头返佣", "所谓内部额度/原始股/代客操作"],
                "confidence": "indicative",
                "disclaimer": DISCLAIMER,
                "note": "自评为简化工具，正式适当性匹配须由持牌经营机构按监管问卷执行"}

    def allocation_check(self, holdings=None, risk_level=None, single_issuer_limit_pct=20,
                         single_class_limit_pct=None, liquidity_reserve_months=6,
                         monthly_expense=None):
        """持仓体检：集中度、流动性储备、与风险等级的偏离。不给买卖指令。"""
        hs, bad = store.object_rows(
            holdings, "holdings",
            example='[{"name":"货基","class":"现金与货币类","value":50000}]')
        if bad:
            return {"ok": False, "reason": bad, "need": ["holdings"]}
        if not hs:
            return {"ok": False, "reason": "需要持仓明细", "need": ["holdings"],
                    "hint": "示例 [{\"name\":\"货基\",\"class\":\"现金与货币类\",\"value\":50000}]"}
        total = sum(_dec(h.get("value")) for h in hs)
        if total <= 0:
            return {"ok": False, "reason": "持仓市值合计为零"}
        by_class, by_issuer = {}, {}
        for h in hs:
            v = _dec(h.get("value"))
            cls = str(h.get("class") or h.get("asset_class") or "未分类")
            iss = str(h.get("issuer") or h.get("name") or "未知发行人")
            by_class[cls] = by_class.get(cls, Decimal("0")) + v
            by_issuer[iss] = by_issuer.get(iss, Decimal("0")) + v
        classes = [{
            "class": k, "value": float(v), "weight_pct": _pct_of(v, total),
            "band_pct": (list(ALLOCATION_BANDS[risk_level][k])
                         if risk_level in ALLOCATION_BANDS and k in ALLOCATION_BANDS[risk_level] else None),
            "deviation": (None if risk_level not in ALLOCATION_BANDS or k not in ALLOCATION_BANDS[risk_level]
                          else ("低于区间" if _pct_of(v, total) < ALLOCATION_BANDS[risk_level][k][0]
                                else "高于区间" if _pct_of(v, total) > ALLOCATION_BANDS[risk_level][k][1]
                                else "区间内")),
        } for k, v in sorted(by_class.items(), key=lambda kv: -kv[1])]
        issuer_rows = [{"issuer": k, "value": float(v), "weight_pct": _pct_of(v, total),
                        "breach": _pct_of(v, total) > float(single_issuer_limit_pct)}
                       for k, v in sorted(by_issuer.items(), key=lambda kv: -kv[1])]
        breach = [x for x in issuer_rows if x["breach"]]
        top_class = classes[0] if classes else None
        class_limit = single_class_limit_pct or (
            ALLOCATION_BANDS[risk_level][top_class["class"]][1]
            if risk_level in ALLOCATION_BANDS and top_class and top_class["class"] in
            ALLOCATION_BANDS[risk_level] else None)
        findings = []
        if breach:
            findings.append({"finding": "单一发行人集中", "evidence": [x["issuer"] for x in breach],
                             "severity": "high",
                             "suggestion": "超出 %s%% 上限，需评估是否分散（不指定具体操作时点）"
                                           % single_issuer_limit_pct})
        if top_class and class_limit and top_class["weight_pct"] and \
                top_class["weight_pct"] > float(class_limit) * 1.5:
            findings.append({"finding": "大类偏离风险等级区间较多",
                             "evidence": "%s 占比 %s%%，等级区间上限 %s%%" % (
                                 top_class["class"], top_class["weight_pct"], class_limit),
                             "severity": "medium",
                             "suggestion": "复核风险等级自评是否变化，或再平衡纪律是否失效"})
        if monthly_expense:
            need = _dec(monthly_expense) * int(liquidity_reserve_months or 6)
            liquid = sum(_dec(h.get("value")) for h in hs
                         if str(h.get("class") or "") in ("现金与货币类", "固收类")
                         and str(h.get("liquidity") or "high").lower() in ("high", "t+0", "t+1"))
            if liquid < need:
                findings.append({"finding": "应急流动性储备不足",
                                 "evidence": "高流动资产 %s 元 < 建议储备 %s 元（%s 个月支出）" % (
                                     float(liquid), float(need), liquidity_reserve_months),
                                 "severity": "high", "suggestion": "优先补足应急金，再谈配置"})
        if not any(c["class"] != "未分类" for c in classes):
            findings.append({"finding": "持仓未标注大类", "severity": "low",
                             "suggestion": "补充 class 字段后才能判断与风险等级是否匹配"})
        return {"ok": True, "total_value": float(total), "risk_level": risk_level,
                "by_class": classes, "by_issuer": issuer_rows[:15],
                "concentration_limit_pct": float(single_issuer_limit_pct),
                "findings": findings, "counts": {"holdings": len(hs), "classes": len(classes)},
                "no_trade_instruction": "本模块不输出买入/卖出指令与时点建议",
                "confidence": "indicative", "disclaimer": DISCLAIMER}

    def growth_projection(self, principal=None, monthly=None, annual_return_pct=None,
                          years=None, inflation_pct=None, scenarios=None,
                          annual_fee_pct=None):
        """复利与定投测算：悲观/中性/乐观三档，输出终值、购买力与回撤提示。"""
        p = _f(principal) or 0.0
        m = _f(monthly) or 0.0
        yrs = _f(years)
        if yrs is None or yrs <= 0:
            return {"ok": False, "reason": "缺少测算年数", "need": ["years"]}
        if p <= 0 and m <= 0:
            return {"ok": False, "reason": "缺少本金或月投入", "need": ["principal 或 monthly"]}
        base = _f(annual_return_pct)
        sc = {str(k): _f(v) for k, v in (scenarios or {}).items() if _f(v) is not None}
        if not sc:
            if base is None:
                return {"ok": False,
                        "reason": "必须提供预期收益率或情景区间（本模块不代填假设收益）",
                        "need": ["annual_return_pct 或 scenarios"],
                        "hint": "示例 scenarios={\"悲观\": 0, \"中性\": 3, \"乐观\": 6}"}
            sc = {"中性": base}
            if base > 0:
                sc["悲观"] = round(-abs(base) * 0.5, 2)
                sc["乐观"] = round(base * 1.5, 2)
        n = int(round(yrs * 12))
        infl = _f(inflation_pct)
        fee = _f(annual_fee_pct) or 0.0
        principal_total = p + m * n
        out = []
        for name, r in sorted(sc.items(), key=lambda kv: -(kv[1] or 0)):
            net = r - fee
            i = net / 100.0 / 12.0
            if i == 0:
                fv = Decimal(str(principal_total))
            else:
                fv = Decimal(str(p)) * (Decimal(str(1 + i)) ** n)
                fv += Decimal(str(m)) * ((Decimal(str(1 + i)) ** n - 1) / Decimal(str(i)))
            fv = float(fv.quantize(Decimal("0.01"), ROUND_HALF_UP))
            row = {"scenario": name, "annual_return_pct": r, "net_return_pct": round(net, 2),
                   "months": n, "contributed_total": round(principal_total, 2),
                   "future_value": fv, "gain": round(fv - principal_total, 2),
                   "gain_pct": round((fv - principal_total) / principal_total * 100, 2)
                   if principal_total else None}
            if infl is not None:
                defl = Decimal(str(fv)) / (Decimal(str(1 + infl / 100.0)) ** int(yrs))
                row["real_value_at_inflation_pct"] = round(infl, 2)
                row["purchasing_power_value"] = float(defl.quantize(Decimal("0.01"), ROUND_HALF_UP))
            out.append(row)
        worst = out[-1] if out else None
        return {"ok": True, "inputs": {"principal": p, "monthly": m, "years": yrs,
                                       "annual_fee_pct": fee, "inflation_pct": infl},
                "scenarios": out,
                "drawdown_note": ("若中途出现 20%% 回撤，%s 情景的终值可能下修约 %s%%；"
                                  "定投的意义在于摊薄成本而非规避回撤" % (
                                      worst["scenario"], "需按实际波动另行模拟")) if worst else None,
                "risk_warning": ["测算基于恒定收益率假设，真实收益不会均匀发生",
                                 "任何机构承诺达到乐观档收益，均应视为重大警示信号",
                                 "历史上单一资产长期高收益不等于未来可重复"],
                "confidence": "indicative", "disclaimer": DISCLAIMER}

    _R_MAP = {"R1": "保守型", "R2": "稳健型", "R3": "平衡型", "R4": "成长型", "R5": "激进型"}

    def suitability_gate(self, product=None, risk_level=None, user_risk_level=None,
                         horizon_years=None, min_invest=None, available_cash=None,
                         claimed_return_pct=None, issuer_type=None, custody=None):
        """适当性闸门：能不能买（只做合规与匹配判断，不判断产品好坏）。

        `risk_level` 指**产品**风险等级（R1-R5 或中文等级）；`user_risk_level` 指本人评定等级。
        """
        prod = product if isinstance(product, dict) else {}
        name = str(prod.get("name") if prod else product or "").strip()
        raw_level = str(risk_level or prod.get("risk_level") or "").strip()
        if not raw_level:
            return {"ok": False, "reason": "缺少产品风险等级", "need": ["risk_level"],
                    "hint": "以产品说明书/风险揭示书标注的等级为准，不自行推断"}
        prod_level = self._R_MAP.get(raw_level.upper(), raw_level)
        if prod_level not in LEVEL_RANK:
            return {"ok": False, "reason": "产品风险等级无法识别", "value": raw_level,
                    "allowed": list(self._R_MAP.keys()) + list(D_LEVELS),
                    "note": "如产品使用 R1-R5 标注，请直接填入 R1-R5"}
        if not name:
            return {"ok": False, "reason": "缺少产品名称", "need": ["product"]}
        checks, blockers = [], []
        user_level = str(user_risk_level or prod.get("user_risk_level") or "").strip()
        user_level = self._R_MAP.get(user_level.upper(), user_level)
        if user_level:
            if user_level not in LEVEL_RANK:
                return {"ok": False, "reason": "自身风险等级无法识别", "value": user_risk_level,
                        "allowed": list(D_LEVELS),
                        "manual_steps": ["先跑 life_risk_profile 得到自身等级"]}
            ok = LEVEL_RANK[prod_level] <= LEVEL_RANK[user_level]
            checks.append({"item": "风险等级匹配", "value": "产品 %s vs 自身 %s" % (prod_level, user_level),
                           "verdict": "符合" if ok else "不符合"})
            if not ok:
                blockers.append("产品风险等级高于本人评定的风险承受能力，需经营机构重新评估或拒绝购买")
        else:
            checks.append({"item": "风险等级匹配", "value": "未提供自身等级",
                           "verdict": "先做 lifestyle_risk_profile 自评"})
        h = _f(horizon_years)
        if h is not None:
            need = 1.0 if prod_level in ("保守型", "稳健型") else 3.0 if prod_level == "平衡型" else 5.0
            checks.append({"item": "期限匹配", "value": "可投 %s 年 vs 建议不短于 %s 年" % (h, need),
                           "verdict": "符合" if h >= need else "不符合"})
            if h < need and prod_level in ("成长型", "激进型"):
                blockers.append("投资期限短于该类资产建议持有期，回撤时可能被迫卖出")
        if min_invest is not None and available_cash is not None:
            mi, ac = _dec(min_invest), _dec(available_cash)
            fits = ac >= mi
            checks.append({"item": "起投金额", "value": "%s vs 可用 %s" % (float(mi), float(ac)),
                           "verdict": "符合" if fits else "不符合"})
            if fits and ac - mi < ac * Decimal("0.2"):
                checks.append({"item": "投入占比", "value": "买入后剩余现金不足两成", "verdict": "偏紧"})
        cr = _f(claimed_return_pct)
        if cr is not None and cr >= 8:
            checks.append({"item": "宣称收益", "value": "%s%%" % cr,
                           "verdict": "警示：明显高于无风险利率，须核验底层资产与发行人"})
            if cr >= 15:
                blockers.append("宣称收益率 %s%% 属重大风险信号，建议停止并核实是否涉非吸" % cr)
        if issuer_type and str(issuer_type).lower() in ("未持牌", "个人", "unknown", "unlicensed"):
            blockers.append("发行人非持牌机构，不参与")
        if custody and str(custody).lower() in ("无", "none", "no"):
            blockers.append("无第三方托管，资金安全无法核验，不参与")
        verdict = "不予参与" if blockers else "可在完成尽调后考虑" if checks else "信息不足"
        return {"ok": True, "product": name, "product_risk_level": prod_level,
                "verdict": verdict, "checks": checks, "blockers": blockers,
                "due_diligence_before_buy": ["读完整说明书与风险揭示书，不看宣传页",
                                             "核实发行人牌照与管理人备案（官方公示渠道）",
                                             "确认资金流向为募集监管账户",
                                             "了解费用结构（认申购、管理费、赎回费）",
                                             "确认退出机制与巨额赎回条款"],
                "confidence": "indicative", "disclaimer": DISCLAIMER,
                "note": "本判断只做适当性与合规筛查，不构成对该产品的推荐或评价"}

    def investment_journal_template(self, topic=None, cadence="月度"):
        topic = topic or "投资组合"
        return {"ok": True, "title": "%s复盘（%s）" % (topic, cadence),
                "template": "\n".join([
                    "# %s 复盘（%s）" % (topic, cadence), "",
                    "## 1. 目标与纪律（写死，不因行情改）",
                    "- 本笔资金用途：", "- 目标期限：", "- 可承受最大回撤：",
                    "- 单一发行人上限：　%- 大类区间：",
                    "## 2. 本期事实",
                    "| 项目 | 期初 | 期末 | 变动 | 变动原因 |",
                    "|---|---|---|---|---|",
                    "## 3. 偏离检查",
                    "- 是否偏离既定区间：", "- 是否因情绪操作：", "- 违反纪律的具体动作：",
                    "## 4. 假设验证",
                    "- 当时买入的理由是否成立：", "- 反面证据：",
                    "## 5. 下期只做三件事",
                    "1. ", "2. ", "3. ",
                    "## 6. 需要外部帮助的问题", "- （持牌机构/税务师/律师）"]),
                "usage": "每次决策前先填第 1 节，事后只改 2-6 节；纪律条款不得在行情波动时修改"}

    # ==================================================================
    # 三、吃喝玩乐顾问
    # ==================================================================
    def dining_shortlist(self, scene="朋友聚餐", city=None, party_size=6, budget_total=None,
                         per_person_budget=None, preferences=None, avoid=None,
                         constraints=None, candidates=None, need_private_room=None):
        """按场景与约束给出筛选标准与打分排序；无实时数据，候选须用户提供或实地核验。"""
        tags = _MEAL_TAGS.get(str(scene)) or {}
        size = int(_f(party_size, 6) if party_size is not None else 6)
        if size <= 0:
            return {"ok": False, "reason": "人数需大于 0"}
        pp = _f(per_person_budget)
        total = _f(budget_total)
        if pp is None and total is not None:
            pp = float(_dec(total) / Decimal(str(size)))
        if pp is None:
            pp = tags.get("budget_default", 150)
        hard = []
        hard.append("座位容量 ≥ %d（不足需拼桌或分两桌）" % size)
        hard.append("人均预算 ≤ %.0f 元" % pp)
        for a in (avoid or []):
            s = str(a).strip()
            if s:
                hard.append("忌口/排除：%s" % s)
        if need_private_room or str(scene) in ("商务宴请", "接待"):
            hard.append("需包间或安静区域，能容纳整桌谈话")
        if str(scene) in ("商务宴请", "接待", "约会"):
            hard.append("离办事地点车程 ≤ 30 分钟，便于把控时间")
        soft = ["口味与场景匹配（宴请忌过于随意）", "有招牌菜便于待宾", "可预约并支持改期",
                "停车或地铁便利", "发票与对公结算能力", "上菜速度（商务场景 40 分钟内齐菜）"]
        rows = []
        for c in (candidates or []):
            if isinstance(c, str):
                c = {"name": c}
            sc = c.get("scores") or {}
            filled = {k: _f(v) for k, v in sc.items()}
            filled = {k: v for k, v in filled.items() if v is not None}
            score = round(sum(filled.values()) / max(1, len(filled)) * 20, 1) if filled else None
            rows.append({"name": c.get("name"), "cuisine": c.get("cuisine"),
                         "per_person": _f(c.get("per_person")), "score": score,
                         "fit_budget": (_f(c.get("per_person")) or pp) <= pp * 1.1,
                         "notes": c.get("notes")})
        rows.sort(key=lambda x: (not x["fit_budget"], -(x["score"] or 0)))
        return {"ok": True, "scene": scene, "city": city, "party_size": size,
                "per_person_budget": round(pp, 2),
                "total_budget": round(pp * size, 2) if total is None else round(total, 2),
                "hard_constraints": hard, "soft_preferences": soft,
                "preference_note": [str(p) for p in (preferences or [])],
                "other_constraints": [str(x) for x in (constraints or [])],
                "candidates_ranked": rows or None,
                "table_plan": self._table_plan(size, scene),
                "booking_checklist": ["确认到店时间与等位风险，重要场合提前 1-2 天订",
                                      "说明忌口与人数变动上限",
                                      "确认能否开发票、是否支持对公或刷卡",
                                      "问清最低消费与包间费用",
                                      "预留一种备选，防止临时满座"],
                "verification_needed": ["营业时间、余位、价格、评分均需实时核验",
                                        "本模块不掌握实时商户数据，不生成店名与价格"],
                "note": "候选需你提供（或让平台侧联网检索后填入），本模块负责筛选标准与排序"}

    @staticmethod
    def _table_plan(size, scene):
        size = int(size or 1)
        if size <= 10:
            return {"tables": 1, "seats_per_table": size, "note": "一桌即可"}
        if str(scene) in ("商务宴请", "接待"):
            tables = max(1, int(math.ceil(size / 10.0)))
            return {"tables": tables, "seats_per_table": int(math.ceil(size / tables)),
                    "note": "多桌需设主桌与桌次排序，主人位面向入口"}
        return {"tables": int(math.ceil(size / 8.0)), "seats_per_table": 8,
                "note": "分桌后需指定每桌牵头人便于通知"}

    _STAGE_KEYS = ("stage", "环节", "阶段", "name", "项目")
    _MIN_KEYS = ("minutes", "分钟", "时长", "duration")
    _OWNER_KEYS = ("owner", "承办", "负责人", "责任人")
    _NOTE_KEYS = ("notes", "备注", "要点", "note")

    def _host_flow(self, schedule):
        """自定义流程：认对象数组，也认 ["迎宾","入席"] 这种纯环节名数组。

        缺时长时补 15 分钟并标 minutes_assumed——方案要能直接打印，
        但用户必须看得见哪一段是我们替他填的。
        """
        if schedule is None or schedule == "":
            return None, None
        schedule = store.coerce(schedule, "array", "object")
        if isinstance(schedule, str) and not schedule.strip().startswith(("[", "{")):
            schedule = store.as_list(schedule)
        rows, err = store.object_rows(
            schedule, "schedule",
            example='{"stage":"迎宾","minutes":20,"owner":"陪同人","notes":"门口迎接"}',
            accept_str="stage")
        if err:
            return None, {"ok": False, "reason": err, "need": ["schedule"],
                          "manual_steps": ["每个环节写成对象（环节名、分钟数、承办人）",
                                            "只给环节名也行：[\"迎宾\",\"座谈\",\"送客\"]",
                                            "不传 schedule 则用默认五段流程"]}
        if not rows:
            return None, {"ok": False, "reason": "schedule 是空的，没有环节可排",
                          "need": ["schedule"],
                          "manual_steps": ["至少给一个环节", "或去掉 schedule 用默认流程"]}
        flow = []
        for i, item in enumerate(rows):
            stage = ""
            for key in self._STAGE_KEYS:
                if item.get(key):
                    stage = str(item.get(key)).strip()
                    break
            if not stage:
                return None, {"ok": False, "reason": "第 %d 个环节没有环节名" % (i + 1),
                              "need": ["schedule"],
                              "manual_steps": ["每项要有 stage（或写\"环节\"）"]}
            raw = None
            for key in self._MIN_KEYS:
                if item.get(key) not in (None, ""):
                    raw = item.get(key)
                    break
            minutes = _f(raw)
            if minutes is None and raw is not None:
                m = re.search(r"\d+(?:\.\d+)?", str(raw))
                minutes = float(m.group()) if m else None
            if raw is not None and (minutes is None or minutes <= 0):
                return None, {"ok": False,
                              "reason": "环节「%s」的时长看不懂：%s" % (stage, str(raw)[:20]),
                              "need": ["schedule"],
                              "manual_steps": ["时长写分钟数，如 20 或「20 分钟」"]}
            entry = {"seq": i + 1, "stage": stage,
                     "minutes": int(round(minutes)) if minutes else 15,
                     "owner": next((str(item[k]).strip() for k in self._OWNER_KEYS if item.get(k)),
                                   "主人"),
                     "notes": next((str(item[k]).strip() for k in self._NOTE_KEYS if item.get(k)), "")}
            if not minutes:
                entry["minutes_assumed"] = True
            flow.append(entry)
        return flow, None

    def host_plan(self, occasion="商务宴请", party_size=8, budget_total=None, city=None,
                  menu_style=None, toasts=None, schedule=None, dietary=None):
        """宴请/接待方案：桌数、预算分配、流程与祝酒词要点、接待分工。"""
        size = int(_f(party_size, 8) or 8)
        total = _f(budget_total)
        tables = max(1, int(math.ceil(size / 10.0)))
        alloc = []
        if total:
            parts = [("餐食", 0.62), ("酒水", 0.18), ("场地或服务费", 0.12),
                     ("伴手礼或备用", 0.08)]
            used = Decimal("0")
            for i, (k, r) in enumerate(parts):
                amt = (_dec(total) * Decimal(str(r))).quantize(Decimal("0.01"), ROUND_HALF_UP)
                if i == len(parts) - 1:
                    amt = _dec(total) - used
                used += amt
                alloc.append({"item": k, "amount": float(amt),
                              "per_person": round(float(amt) / size, 2)})
        custom_flow, flow_err = self._host_flow(schedule)
        if flow_err:
            return flow_err
        flow = custom_flow or [
            {"seq": 1, "stage": "迎客", "minutes": 15, "owner": "陪同人",
             "notes": "门口迎接、引至休息区、确认人数"},
            {"seq": 2, "stage": "入席与开场", "minutes": 10, "owner": "主人",
             "notes": "介绍来宾、说明今日安排、控制开场时长"},
            {"seq": 3, "stage": "正餐", "minutes": 60, "owner": "陪同人",
             "notes": "巡菜节奏、话题以对方为主、忌劝酒"},
            {"seq": 4, "stage": "交流或参观", "minutes": 30, "owner": "业务对口人",
             "notes": "如有议程，安排在此段"},
            {"seq": 5, "stage": "送客", "minutes": 15, "owner": "主人",
             "notes": "确认回程、伴手礼递送、当日致谢"},
        ]
        lines = ["%s方案" % occasion, ""]
        lines.append("　　人数 %d，桌数 %d，地点 %s。" % (size, tables, city or "待定"))
        if alloc:
            lines.append("　　预算 %s 元，分配如下：%s" % (
                round(total, 2), "；".join("%s %s 元" % (a["item"], a["amount"]) for a in alloc)))
        minutes = sum(int(f["minutes"]) for f in flow)
        lines.append("　　流程：%s（合计 %d 分钟）" % (
            "→".join("%s(%d 分钟)" % (f["stage"], int(f["minutes"])) for f in flow), minutes))
        if custom_flow and any(f.get("minutes_assumed") for f in flow):
            lines.append("　　注：未给时长的环节按 15 分钟计，请自行核对。")
        if menu_style:
            lines.append("　　菜式取向：%s" % menu_style)
        if dietary:
            lines.append("　　忌口与特殊需求：%s" % "、".join(str(d) for d in dietary))
        lines.append("　　祝酒要点：")
        for i, t in enumerate(toasts or ["感谢远道而来", "回顾合作进展", "展望下一步并祝顺遂"], 1):
            lines.append("　　　　%d．%s" % (i, t))
        return {"ok": True, "occasion": occasion, "party_size": size, "tables": tables,
                "budget_total": round(total, 2) if total else None,
                "budget_allocation": alloc or None, "flow": flow,
                "flow_minutes": minutes, "flow_source": "custom" if custom_flow else "default",
                "body": "\n".join(lines),
                "seating_notes": ["主桌居中或面门，主人位背墙", "译员或记录人坐主宾侧",
                                  "桌次卡与席卡提前放置"],
                "risk_tips": ["不劝酒、不拼酒，出现身体不适立即停止供酒并就近就医",
                              "涉及礼品与宴请标准须先对照本单位接待规定与合规红线",
                              "账务留痕：发票、事由、参与人清单三样齐全"],
                "requires_compliance_check": True}

    def itinerary(self, day=None, city=None, interests=None, party=None,
                  pace="适中", budget=None, must_include=None, constraints=None,
                  start_hour=9, end_hour=20):
        """一日动线骨架：按时段编排、预留缓冲与交通，条目待实时核验。"""
        s, e = int(_f(start_hour, 9) or 9), int(_f(end_hour, 20) or 20)
        if e - s < 3:
            return {"ok": False, "reason": "活动时段过短，至少 3 小时"}
        buffer = {"适中": 0.2, "紧凑": 0.1, "宽松": 0.35}.get(str(pace), 0.2)
        span = max(3, e - s)
        cuts = [s, s + max(2, int(round(span * 0.28))), s + max(3, int(round(span * 0.42))),
                s + max(5, int(round(span * 0.77)))]
        labels = ("上午", "中午", "下午", "傍晚及夜间")
        slots = [(labels[i], cuts[i], cuts[i + 1] if i + 1 < len(cuts) else e)
                 for i in range(len(labels)) if cuts[i] < e]
        blocks = []
        items = [str(x) for x in (must_include or []) if str(x).strip()]
        for kw in (interests or []):
            if str(kw).strip() and str(kw) not in " ".join(items):
                items.append(str(kw).strip())
        if not items:
            items = ["（待补充：想看的、想吃的、想去的）"]
        per = max(1, int(math.ceil(len(items) / max(1, len(slots)))))
        for i, (name, a, b) in enumerate(slots):
            if a >= e:
                break
            take = items[i * per:(i + 1) * per] or (["自由安排"] if name == "傍晚及夜间" else [])
            blocks.append({"period": name, "from_hour": a, "to_hour": b,
                           "items": take,
                           "slot_minutes": (b - a) * 60,
                           "usable_minutes": int((b - a) * 60 * (1 - buffer)),
                           "note": "含交通与排队缓冲" if i else "含早餐或酒店退房缓冲"})
        return {"ok": True, "date": str(day or ""), "city": city, "party": party,
                "pace": pace, "blocks": blocks, "buffer_ratio": buffer,
                "budget": _f(budget),
                "transport_hints": ["把相邻的排一起，减少折返", "预留一次打车预算应对天气变化",
                                    "热门场馆需提前预约，未预约就换备选"],
                "backup_rule": "每半天备一个 indoor 备选，下雨或人满立即切换",
                "verification_needed": ["开放时间、是否预约、票价、当日客流、天气均需实时核验",
                                        "本模块只出结构与时间预算，不生成具体商家与时段承诺"],
                "printable": "\n".join("%s｜%02d:00-%02d:00｜%s" % (
                    b["period"], b["from_hour"], b["to_hour"], "、".join(b["items"]))
                    for b in blocks),
                "constraints": [str(c) for c in (constraints or [])]}

    def cost_split(self, participants=None, payments=None, equal_by="head",
                   payer=None, total=None, round_to=1):
        """AA 分账：谁垫了多少、谁该给谁多少，输出最小转账笔数的结清方案。"""
        if isinstance(participants, str):  # "张三,李四、王五" 也收
            participants = re.split(r"[,，、;；/|\s]+", participants)
        people = [str(x).strip() for x in (participants or []) if str(x).strip()]
        if not people:
            return {"ok": False, "reason": "缺少参与人名单", "need": ["participants"]}
        pays, bad = store.object_rows(
            payments, "payments",
            example='[{"payer":"张三","amount":300,"shared_by":["张三","李四"]}]')
        if bad:
            return {"ok": False, "reason": bad, "need": ["payments"]}
        net = {p: Decimal("0") for p in people}
        detail = []
        grand = Decimal("0")
        for pay in pays:
            amt = _dec(pay.get("amount"))
            if amt <= 0:
                continue
            who = str(pay.get("payer") or payer or "").strip()
            if who not in net:
                return {"ok": False, "reason": "垫付人不在参与人名单中", "payer": who,
                        "participants": people}
            shares = pay.get("shared_by") or people
            shares = [str(s).strip() for s in shares if str(s).strip() in net]
            if not shares:
                continue
            if str(pay.get("basis") or equal_by) == "weight":
                weights = pay.get("weights") or {}
                wsum = sum(_f(weights.get(s), 1) or 1 for s in shares)
                for s in shares:
                    w = _f(weights.get(s), 1) or 1
                    net[s] -= (amt * Decimal(str(w)) / Decimal(str(wsum))).quantize(
                        Decimal("0.01"), ROUND_HALF_UP)
            else:
                per = (amt / Decimal(str(len(shares)))).quantize(Decimal("0.01"), ROUND_HALF_UP)
                leftover = amt - per * len(shares)
                for i, s in enumerate(shares):
                    net[s] -= per + (leftover if i == 0 else Decimal("0"))
            grand += amt
            net[who] += amt
            detail.append({"payer": who, "amount": float(amt), "shared_by": len(shares),
                           "per_person": float(amt / len(shares))})
        if total is not None and _dec(total) != grand:
            detail.append({"payer": "(核对)", "amount": None,
                           "per_person": None,
                           "shared_by": None,
                           "warning": "提供的总额 %s 与逐笔合计 %s 不一致，以逐笔为准" % (
                               float(_dec(total)), float(grand))})
        creditors = sorted([(k, v) for k, v in net.items() if v > 0], key=lambda kv: -kv[1])
        debtors = sorted([(k, v) for k, v in net.items() if v < 0], key=lambda kv: kv[1])
        transfers = []
        ci = di = 0
        cred = [[k, v] for k, v in creditors]
        debt = [[k, -v] for k, v in debtors]
        while ci < len(cred) and di < len(debt):
            amt = min(cred[ci][1], debt[di][1])
            if amt > 0:
                rt = _dec(amt).quantize(Decimal("1"), ROUND_UP) if round_to >= 1 else \
                    _dec(amt).quantize(Decimal("0.01"), ROUND_HALF_UP)
                transfers.append({"from": debt[di][0], "to": cred[ci][0],
                                  "amount": float(rt)})
            cred[ci][1] -= amt
            debt[di][1] -= amt
            if cred[ci][1] <= Decimal("0.005"):
                ci += 1
            if debt[di][1] <= Decimal("0.005"):
                di += 1
        return {"ok": True, "participants": people, "total_spend": float(grand),
                "per_head": float(grand / len(people)), "detail": detail,
                "balances": {k: float(v) for k, v in net.items()},
                "settlement": transfers,
                "round_to": round_to,
                "note": "结清单按四舍五入取整，多出的零星部分由收款人承担",
                "tip": "垫付时优先用同一支付方式，避免多币种与红包手续费误差"}

    def gift_suggestion(self, occasion="商务往来", budget=None, recipient=None,
                        city=None, relation=None, avoid=None, count=1):
        """伴手礼/致谢礼方向建议：按场合与预算给品类方向与合规提醒，不指定商品与商家。"""
        b = _f(budget)
        kinds = {
            "商务往来": [("地方特产或时令食品", "轻便、易分享、注意保质期与冷链"),
                         ("茶叶或咖啡", "了解对方口味后再选，避免重复"),
                         ("文创小件", "有单位标识的更稳妥，避免贵重")],
            "感谢帮助": [("手写致谢卡 + 实用小件", "真诚度高于价格"),
                         ("对方明确提过的东西", "记住需求比预算更重要")],
            "节日问候": [("节令食品", "注意禁忌与家庭情况"), ("鲜花", "确认场所是否允许摆放")],
            "探访长辈": [("易咀嚼的食品、保暖或日用", "避免高糖高盐"), ("实用小家电", "操作简单优先")],
        }.get(str(occasion), [("对方用得上的日常品", "以对方需求为准")])
        # 关系/对象/所在城市决定的是"分寸"和"要不要现地核验"，不是买什么牌子
        considerations = []
        rel = str(relation or "").strip()
        if rel:
            if any(k in rel for k in ("客户", "甲方", "公务", "政府", "供应商")):
                considerations.append(
                    "对方 %s：先查其单位收受礼品的限额与登记口径，超线一律改赠致谢函或集体分享型小食" % rel)
            elif any(k in rel for k in ("长辈", "师", "老")):
                considerations.append("对方 %s：以实用与健康为先，避免高糖高盐与需要复杂操作的物品" % rel)
            elif any(k in rel for k in ("同事", "平级", "朋友")):
                considerations.append("对方 %s：规格与其他人保持一致，避免厚此薄彼" % rel)
            else:
                considerations.append("对方 %s：按具体场合把握分寸，宁可轻不可重" % rel)
        who = str(recipient or "").strip()
        if who:
            considerations.append("受赠对象：%s——口味、家庭情况、有无忌口需在赠送前确认" % who)
        where = str(city or "").strip()
        if where:
            considerations.append("所在城市：%s——地方风物类建议需实时确认当地商家库存、保质期与携运限制" % where)
        verification_needed = []
        if where:
            verification_needed.append("%s 本地商家的在售品类、价格与库存（无实时数据）" % where)
        if any("特产" in d["category"] or "时令" in d["category"] for d in
               [{"category": k} for k, _ in kinds]):
            verification_needed.append("生鲜/时令类的保质期与冷链携运条件")
        return {"ok": True, "occasion": occasion, "budget": b,
                "relation": rel or None, "recipient": who or None, "city": where or None,
                "considerations": considerations,
                "verification_needed": verification_needed,
                "count": int(_f(count, 1) or 1),
                "directions": [{"category": k, "why": v} for k, v in kinds],
                "avoid": [str(x) for x in (avoid or [])],
                "etiquette": ["当面赠送时说明心意与来由，不强调价格",
                              "统一规格，避免同场人有差别",
                              "注意谐音与文化禁忌（钟表、伞、梨等按对方习惯判断）",
                              "包装简洁，避免明显奢侈标识"],
                "compliance": ["公职人员、客户方人员收受礼品有明确限额与登记要求，"
                               "须先对照本单位与对方单位的廉洁规定，超限额一律不送",
                               "不得以礼品换取交易机会或影响决策",
                               "发票与发放登记留痕"],
                "requires_compliance_check": True,
                "note": "不指定品牌与商家；具体采购需实时比价与库存核验"}
