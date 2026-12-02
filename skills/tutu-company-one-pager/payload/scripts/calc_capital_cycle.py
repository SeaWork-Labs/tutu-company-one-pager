#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
弄懂公司一页纸 — 长周期资金分析计算脚本（赚 / 融 / 用 三维，防 LLM 心算与口径漂移）
用法: python calc_capital_cycle.py <资金数据.json> [--out 输出.json]

输入 JSON 结构（每年一个对象；金额均为"正数"，方向由字段名决定）：
  company / code / currency / unit                     标识与单位
  period: {start, end, years, note}                    观察区间（如 FY2021-FY2025）
  source: 数据来源字符串（写进产物脚注）
  years: [
    {"fy":"FY2021",
     "net_profit": 归母净利润,
     "ocf":         经营活动现金流量净额,
     "invest_net":  投资活动现金流量净额（可为负）,
     "finance_net": 筹资活动现金流量净额（可为负）,
     "cash_delta":  现金及现金等价物净增加额,
     "capex":       购建固定资产/无形资产及其他长期资产支付的现金（流出，正数）,
     "acquisition": 取得子公司及其他营业单位支付的现金净额（流出，正数）,
     "rd_expense":  研发费用（利润表口径，费用化+资本化；仅作投向参照，不进现金加总）,
     "dividend_paid": 分配股利/利润或偿付利息支付的现金（流出，正数；含利息与少数股东股利时须在 dividend_includes_interest 标 true）,
     "buyback":     股份回购支付的现金（流出，正数）,
     "equity_raise": 吸收投资收到的现金（流入，正数）,
     "debt_raise":   取得借款+发行债券收到的现金（流入，正数）,
     "debt_repay":   偿还债务支付的现金（流出，正数）,
     "revenue":      营业总收入（用于研发费用率与首尾 CAGR）}
  ]
缺数据字段省略（禁填 0 伪装）；脚本按年统计缺失并输出缺口清单。

符号约定：所有流出/流入均以"金额正数"录入，方向由字段语义决定，脚本统一换算为现金流量表符号。
单位与币种在全文一致（如 unit=亿元 / currency=CNY）；跨币种须先换算再录入。
"""
import json, argparse, os, re

FLOW_OUT = ("capex", "acquisition", "dividend_paid", "buyback", "debt_repay")
FLOW_IN = ("equity_raise", "debt_raise")
NET_ITEMS = ("net_profit", "ocf", "invest_net", "finance_net", "cash_delta", "rd_expense", "revenue")


def skill_version():
    """版本号唯一源 = SKILL.md frontmatter；脚本不自持副本。"""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "SKILL.md")
    try:
        m = re.search(r'^version:\s*"?([\d.]+)"?', open(p, encoding="utf-8").read(), re.M)
        return m.group(1) if m else "unknown"
    except OSError:
        return "unknown"


def r2(x):
    return round(x, 2) if isinstance(x, (int, float)) else None


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def div(a, b):
    """安全除法：分母缺失或为 0 返回 None（不返回 0，避免把"无数据"伪装成"零比率"）"""
    if not is_num(a) or not is_num(b) or b == 0:
        return None
    return a / b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    d = json.load(open(args.input, encoding="utf-8"))
    yrs = d.get("years", [])
    out = {
        "skill": "company-one-pager",
        "module": "长周期资金分析",
        "version": skill_version(),
        "company": d.get("company"),
        "code": d.get("code"),
        "currency": d.get("currency"),
        "unit": d.get("unit"),
        "period": d.get("period"),
        "source": d.get("source"),
        "years_covered": len(yrs),
        "calculation_guarantee": "同一输入同一输出；缺数据字段禁止 0 填充，按年统计缺失并列入 data_gaps",
    }

    # ---- 1. 逐年累计（缺失年单独计数）----
    sums, miss = {}, {}
    for k in NET_ITEMS + FLOW_OUT + FLOW_IN:
        vals = [y[k] for y in yrs if is_num(y.get(k))]
        sums[k] = round(sum(vals), 2) if vals else None
        miss[k] = len(yrs) - len(vals)
    out["累计（原始符号）"] = {k: sums[k] for k in NET_ITEMS}
    out["累计（流出为正）"] = {k: sums[k] for k in FLOW_OUT}
    out["累计（流入为正）"] = {k: sums[k] for k in FLOW_IN}

    # ---- 2. 三维主指标 ----
    np_sum, ocf = sums["net_profit"], sums["ocf"]
    capex, acq = sums["capex"], sums["acquisition"]
    div_paid, buyback = sums["dividend_paid"], sums["buyback"]
    eq, debt_in, debt_out = sums["equity_raise"], sums["debt_raise"], sums["debt_repay"]

    net_debt_flow = None
    if is_num(debt_in) or is_num(debt_out):
        net_debt_flow = round((debt_in or 0) - (debt_out or 0), 2)          # 正=净举债，负=净还债
    net_equity_flow = None
    if is_num(eq) or is_num(buyback):
        net_equity_flow = round((eq or 0) - (buyback or 0), 2)              # 正=净募集，负=净回报
    net_external_fin = None
    if is_num(net_debt_flow) or is_num(net_equity_flow):
        net_external_fin = round((net_debt_flow or 0) + (net_equity_flow or 0), 2)

    out["一·累计赚了多少"] = {
        "累计归母净利润": np_sum,
        "累计经营活动现金流净额": ocf,
        "累计净现比(OCF/归母净利)": r2(div(ocf, np_sum)),
        "口径": "归母净利润=利润表归母口径；OCF=合并经营活动现金流量净额；净现比<0.8 需在正文解释利润含金量",
    }
    external_gross = round((eq or 0) + (debt_in or 0), 2) if (is_num(eq) or is_num(debt_in)) else None
    fin_missing = [k for k in ("equity_raise", "debt_raise", "debt_repay", "buyback")
                   if all(not is_num(y.get(k)) for y in yrs)]
    out["二·累计融了多少"] = {
        "外部融资毛额(股权+债务)": external_gross,
        "股权融资毛额(吸收投资)": eq,
        "债务融资毛额(借款+发债)": debt_in,
        "债务净额(正=净举债)": net_debt_flow,
        "股权净额(正=净募集)": net_equity_flow,
        "外部融资净额(正=净融入，已扣回购与偿债)": net_external_fin,
        "口径": ("毛额用于与『用』勾稽（回购、偿还债务只在『用』侧列示一次，禁两侧重复扣减）；"
                 "净额为摘要指标（毛融入−偿还债务−回购）；分红不在本节，属『用』"),
        "融资科目完整性": ("⚠️ 以下融资科目全部年度均无值：" + "、".join(fin_missing)
                          + "——须人工判定是『该公司确无此项』还是『数据源未覆盖』；若系该公司主要融资方式则必须换源复核")
                          if fin_missing else "完整（股权/债务/回购四项至少有一年有值）",
    }

    # ---- 3. 资金去向（互斥分解，现金口径，全部用毛额）----
    # 互斥原则：回购、偿债只在此处出现一次；"融"侧只报毛融入，净额为摘要指标不参与本表加总，
    # 否则回购会被"融资扣减"与"资金用途"双重计算（实测：Alphabet 未解释差额曾虚高至 53%）。
    uses = {}
    if is_num(capex): uses["资本开支"] = capex
    if is_num(acq):   uses["并购净支出"] = acq
    if is_num(div_paid): uses["分红（含息，见口径）"] = div_paid
    if is_num(buyback):  uses["股份回购"] = buyback
    if is_num(debt_out): uses["偿还债务"] = debt_out
    uses_total = round(sum(uses.values()), 2) if uses else None
    out["三·赚的钱用在哪"] = {
        "明细": uses,
        "合计（现金口径）": uses_total,
        "附:累计研发费用（利润表口径，不进现金加总）": sums["rd_expense"],
        "口径": "资本开支/并购/分红/回购/偿还债务五项互斥且均为毛额；研发费用为利润表口径、已含在经营现金流内，单列作投向参照不加总",
        "分红科目是否含利息": d.get("dividend_includes_interest", True),
    }

    # ---- 4. 匹配性比率（阈值见 SKILL.md 4.11）----
    invest_gross = None
    if is_num(capex) or is_num(acq):
        invest_gross = round((capex or 0) + (acq or 0), 2)
    shareholder_return = None
    if is_num(div_paid) or is_num(buyback):
        shareholder_return = round((div_paid or 0) + (buyback or 0), 2)

    revs = [y["revenue"] for y in yrs if is_num(y.get("revenue"))]
    rev_cagr = None
    if len(revs) >= 2 and revs[0] > 0 and len(yrs) >= 2:
        n = len(revs) - 1
        rev_cagr = round(((revs[-1] / revs[0]) ** (1 / n) - 1) * 100, 2)

    # 分母可能是"资本开支+并购"与"研发"二者之一缺失 → 缺失项按 0 计，两项全缺才判 None
    invest_plus_rd = None
    if is_num(invest_gross) or is_num(sums["rd_expense"]):
        invest_plus_rd = (invest_gross or 0) + (sums["rd_expense"] or 0)

    def ratio(v, need):
        """比率不可算时给出可读缺口说明，避免产物出现空白格"""
        return r2(v) if v is not None else f"数据暂缺（缺：{need}）"

    ret_ocf = div(shareholder_return, ocf)
    ratio_vals = {
        "自给率(OCF/(资本开支+并购))": ratio(div(ocf, invest_gross), "经营现金流或资本开支"),
        "股东回报率((分红+回购)/累计归母净利)": ratio(div(shareholder_return, np_sum), "分红/回购 或 归母净利"),
        "股东回报占OCF((分红+回购)/OCF)": ratio(ret_ocf, "分红/回购 或 经营现金流"),
        "外部融资依赖度(净外部融资/(资本开支+并购+研发))": ratio(div(net_external_fin, invest_plus_rd),
                                                    "净外部融资 或 资本开支/研发"),
        "资本开支占OCF": ratio(div(capex, ocf), "资本开支或经营现金流"),
        "累计研发费用率(研发/营收)": ratio(div(sums["rd_expense"], sum(revs) if revs else None), "研发费用或营收"),
        "区间营收CAGR(%)": rev_cagr if rev_cagr is not None else "数据暂缺（缺：营收序列）",
    }
    out["四·匹配性比率"] = ratio_vals

    # ---- 5. 类型判定（规则优先级自上而下，命中即停）----
    # 阈值经 9 家跨市场实测校准：原"自给率≥0.8 即内生扩张"会把资本开支已超过 OCF 的公司（赛轮 0.87、
    # 资本开支占 OCF 115%）误判为自给；原"回报率≥50% 才算现金牛"会把大额回购型（腾讯 46%）误判为扩张型。
    self_suff = div(ocf, invest_gross)
    ret = div(shareholder_return, np_sum)
    dep = div(net_external_fin, invest_plus_rd)
    capex_first = next((y["capex"] for y in yrs if is_num(y.get("capex"))), None)
    capex_last = next((y["capex"] for y in reversed(yrs) if is_num(y.get("capex"))), None)
    shrinking = is_num(capex_first) and is_num(capex_last) and capex_last < capex_first * 0.8
    net_repay_positive = is_num(debt_out) and is_num(debt_in) and (debt_out - debt_in) > 0

    if is_num(np_sum) and is_num(ocf) and np_sum > 0 and ocf < 0:
        typ, why = ("F 利润与现金背离型",
                    "累计归母净利为正但累计经营现金流为负——赚的是账面利润、现金在流出，须优先核查应收/存货/预付款占款")
    elif self_suff is None:
        typ, why = "数据不足", "自给率不可计算（经营现金流或资本开支缺失），须补源后判定"
    elif self_suff >= 1.3 and ((ret is not None and ret >= 0.5) or (ret_ocf is not None and ret_ocf >= 0.3)):
        typ, why = "A 现金牛回报型", "自给率≥1.3 且股东回报率≥50%（或回报占 OCF≥30%）"
    elif shrinking and net_repay_positive and (ret_ocf is None or ret_ocf < 0.3):
        typ, why = "E 收缩还债型", "资本开支较期初收缩≥20%、处于净偿债、股东回报占 OCF<30%"
    elif self_suff >= 1.0:
        typ, why = "B 内生扩张型", "经营现金流覆盖全部投入（自给率≥1.0），缺口靠留存利润补，须用营收/利润增速检验投入产出"
    elif self_suff >= 0.6:
        typ, why = "C 融资扩张型", "自给率 0.6–1.0，经营现金流不足以覆盖投入，需外部资金或存量现金补足"
    else:
        typ, why = "D 融资依赖型", "自给率<0.6，投入高度依赖外部资金，须检验利润是否同步改善"
    out["五·类型判定"] = {"类型": typ, "判据": why,
                       "关键输入": {"自给率": r2(self_suff), "股东回报率": r2(ret),
                                 "股东回报占OCF": r2(ret_ocf), "外部融资依赖度": r2(dep),
                                 "外部依赖度>60%": (dep is not None and dep > 0.6)},
                       "注": "机械初判，须由分析者结合业务与增长质量裁断；F 型为最强预警信号，优先于其他类型"}

    # ---- 6. 勾稽闸 ----
    recon = {}
    miss_recon = [k for k in ("ocf", "invest_net", "finance_net", "cash_delta") if not is_num(sums[k])]
    if not miss_recon:
        lhs = round(sums["ocf"] + sums["invest_net"] + sums["finance_net"], 2)
        diff = round(lhs - sums["cash_delta"], 2)
        base = max(abs(sums["cash_delta"]), 1)
        recon["恒等式 O+I+F vs Δ现金"] = {
            "左值": lhs, "右值(现金净增加额)": sums["cash_delta"], "差额": diff,
            "相对误差(%)": round(abs(diff) / base * 100, 2),
            "判定": "通过" if abs(diff) / base <= 0.02 else "未通过（须回源核对科目或期间）"}
    else:
        recon["恒等式 O+I+F vs Δ现金"] = f"未执行（缺：{'、'.join(miss_recon)}；须补源后再校验）"

    external_gross = None
    if is_num(eq) or is_num(debt_in):
        external_gross = round((eq or 0) + (debt_in or 0), 2)
    if is_num(uses_total) and is_num(ocf) and external_gross is not None:
        src = round(ocf + external_gross, 2)
        unexp = round(src - uses_total, 2)
        recon["去向分解覆盖率"] = {
            "资金来源(OCF+毛外部融资)": src, "已解释去向": uses_total, "未解释差额": unexp,
            "未解释占比(%)": r2(div(abs(unexp), abs(src)) * 100) if src else None,
            "提示": ("未解释占比>25% 须在正文说明（常见于理财/证券投资净买入、存款增加、利息收入、汇兑、少数股东往来）"
                     if r2(div(abs(unexp), abs(src)) * 100) is not None and div(abs(unexp), abs(src)) * 100 > 25
                     else "覆盖率可接受")}
    elif is_num(uses_total) and is_num(ocf):
        # 融资科目全部缺失时，按"无外部融资"假设计算一次，但显式标注假设，供分析者确认
        unexp = round(ocf - uses_total, 2)
        recon["去向分解覆盖率"] = {
            "资金来源(仅 OCF，假设无外部融资·待确认)": ocf, "已解释去向": uses_total, "未解释差额": unexp,
            "未解释占比(%)": r2(div(abs(unexp), abs(ocf)) * 100) if ocf else None,
            "提示": "⚠️ 融资科目未取得，本覆盖率按『无外部融资』假设计算；若该公司存在借款/增发/回购，须补源后重算"}
    out["六·勾稽检验"] = recon

    # ---- 7. 数据缺口（禁 0 填充的证据）----
    gaps = [{"字段": k, "缺失年数": v, "处理": "按 0 计入并在产物标注（若为该公司主要融资/投向方式须换源复核）"}
            for k, v in miss.items() if v > 0]
    out["data_gaps"] = gaps or "无缺失（全部年度各字段均有值）"
    if len(yrs) < 5:
        out["区间警示"] = f"仅覆盖 {len(yrs)} 个完整财年（不足 5 年），结论的时间代表性受限，须在产物标注"

    s = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        open(args.out, "w", encoding="utf-8").write(s)
        print(f"written: {args.out}")
    else:
        print(s)


if __name__ == "__main__":
    main()
