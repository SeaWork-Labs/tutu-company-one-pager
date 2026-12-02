# -*- coding: utf-8 -*-
"""
validate_onepager.py — 弄懂公司一页纸·产出后置校验（SKILL.md 规定的交付前强制步骤）
把 CP3/CP4 从模型自觉变为脚本强制：读取生成的 HTML，校验八项必含要素、
数据标注覆盖、货币单位与市场匹配、正文字数。退出码：0=PASS，1=FAIL。

用法：
    python validate_onepager.py <报告.html> [更多.html ...]
    python validate_onepager.py <报告.html> --json out.json

判定口径与 SKILL.md「三、输出说明」八项必含要素一致；
要素缺失判 FAIL，模糊或部分命中判 WARN（不影响退出码的项单独说明）。
"""
import json
import os
import re
import sys

# 要素定义：(名称, 必过正则列表(全部须命中) 或 任一正则列表, 模式)
ANY = "any"
ALL = "all"

ELEMENTS = [
    ("1 页眉(公司名+代码+日期)", ALL, [
        r"(600|601|603|688|000|001|002|003|300|301)\d{3}|0\d{4}\.HK|\d{4,5}\.HK|[A-Z]{2,6}\b|GOOG|GOOGL",
        r"(19|20)\d{2}[./年\-]",
    ]),
    ("2 关键指标栏", ANY, [
        r"PE|市盈率", r"PB|市净率", r"毛利率", r"市值",
    ]),
    ("3 投资判断(明确倾向)", ANY, [
        r"BUY", r"SELL", r"买入", r"卖出", r"审慎持有",
    ]),
    ("4 四问框架", ANY, [
        r"Q[1-4]", r"问题[一二四]", r"第[一二三四]问",
        r"靠.{0,6}(商品|服务).{0,6}利润", r"客户为何", r"其他资本", r"巨头.{0,4}(挟|参与)",
    ]),
    ("5 长周期资金画像", ANY, [
        r"长周期资金画像", r"长周期资金", r"资金画像", r"累计赚",
    ]),
    ("6 催化事件栏", ANY, [
        r"催化", r"近期.{0,6}(事件|大事)", r"未来.{0,8}催化", r"跟踪指标",
    ]),
    ("6b 反证条件", ANY, [
        r"反证", r"推翻.{0,8}(逻辑|条件|判断|核心)",
    ]),
    ("7 风险提示(概率+影响)", ALL, [
        r"风险",
        r"概率|影响|可能性|幅度",
    ]),
    ("8 页脚(免责声明)", ANY, [
        r"免责声明", r"不构成投资建议", r"免责",
    ]),
]

# 推算型指标词：正文出现而 [推算] 标注为零时告警
EST_MARKERS = ["CAGR", "分位", "年化", "推演", "隐含"]
LABELS = {"推算": r"\[推算\]", "需核实": r"\[需核实\]", "数据暂缺": r"数据暂缺",
          "管理层口径": r"\[管理层口径\]", "外部观点": r"\[外部观点\]"}


def strip_html(html: str) -> str:
    html = re.sub(r"<script[\s\S]*?</script>", "", html, flags=re.I)
    html = re.sub(r"<style[\s\S]*?</style>", "", html, flags=re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    return html


def detect_market(name_and_text: str) -> str:
    if re.search(r"\.HK|港股|港元|HKD|恒生", name_and_text):
        return "HK"
    if re.search(r"\.US|美股|美元|USD|NASDAQ|NYSE|美股ADR", name_and_text):
        return "US"
    return "CN"


def _lum(hexcolor: str) -> float:
    """WCAG 相对亮度；输入 #rgb / #rrggbb。"""
    h = hexcolor.lstrip('#')
    if len(h) == 3:
        h = ''.join(ch * 2 for ch in h)
    if len(h) != 6:
        return None
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return None
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = f(r), f(g), f(b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg: str, bg: str) -> float:
    a, b = _lum(fg), _lum(bg)
    if a is None or b is None:
        return None
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _class_descendants(raw: str) -> dict:
    """返回 {class名: 该 class 元素内部出现的后代标签集合}——用于判断容器内是否真有某元素。"""
    from html.parser import HTMLParser

    VOID = {'br', 'img', 'hr', 'input', 'meta', 'link', 'source', 'area', 'base', 'col', 'embed'}

    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack = []
            self.desc = {}

        def handle_starttag(self, tag, attrs):
            cls = (dict(attrs).get('class') or '').split()
            for t, c in self.stack:
                for cname in c:
                    self.desc.setdefault(cname, set()).add(tag)
            if tag not in VOID:
                self.stack.append((tag, cls))

        def handle_startendtag(self, tag, attrs):
            cls = (dict(attrs).get('class') or '').split()
            for t, c in self.stack:
                for cname in c:
                    self.desc.setdefault(cname, set()).add(tag)

        def handle_endtag(self, tag):
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break

    p = P()
    try:
        p.feed(raw)
    except Exception:
        pass
    return p.desc


def check_dark_block_contrast(raw: str) -> list:
    """深底区块文字对比度闸门（v1.11.1）。

    根因：全局 `strong{color:#111}` 一类规则会把深色容器内的强调词重新压成近黑色——
    CSS 继承不会替它挑颜色，作者不写 `.verdict strong{color:#fff}` 就是近黑压深绿。
    规则：凡 background 亮度 <0.20 的容器，其自身 color 与未被子选择器覆盖的全局元素色，
    一律按 WCAG 计算；<4.5:1 判 FAIL，4.5–7:1 判 WARN（低于 report-style.md 次级 8:1 下限）。
    """
    css = ' '.join(re.findall(r"<style[^>]*>(.*?)</style>", raw, re.S | re.I))
    if not css:
        return []
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bg, fg = {}, {}
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        sels = [s.strip() for s in m.group(1).split(",") if s.strip()]
        body = m.group(2)
        mb = re.search(r"background(?:-color)?\s*:\s*([^;]+)", body, re.I)
        mf = re.search(r"(?:^|;)\s*color\s*:\s*([^;]+)", body, re.I)
        for s in sels:
            if mb:
                hx = re.search(r"#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}\b", mb.group(1))
                if hx:
                    bg[s] = hx.group(0)
            if mf:
                hx = re.search(r"#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}\b", mf.group(1))
                if hx:
                    fg[s] = hx.group(0)

    issues = []
    desc = _class_descendants(raw)
    dark = {s: c for s, c in bg.items() if (_lum(c) is not None and _lum(c) < 0.20)}
    # 全局元素级深色规则（可能被继承进任何容器）
    global_dark = {}
    for s, c in fg.items():
        if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]*", s) and _lum(c) is not None and _lum(c) < 0.30:
            global_dark[s] = c
    for ds, dc in dark.items():
        # ① 容器自身 color
        if ds in fg:
            r = _contrast(fg[ds], dc)
            if r is not None and r < 4.5:
                issues.append((ds, f"自身文字 {fg[ds]}", round(r, 2), "FAIL"))
        # ② 未被反白覆盖、且容器内确实存在的全局元素色
        covered = [s for s in fg if s.startswith(ds + " ") or s.startswith(ds + ">")]
        cname = ds.lstrip('.').split('.')[-1].split(':')[0].strip()
        inside = desc.get(cname, set()) if ds.startswith('.') else set()
        for el, ec in global_dark.items():
            if el not in inside:
                continue
            if any(re.search(r"(?:^|[\s>])" + el + r"\b", s) for s in covered):
                continue
            r = _contrast(ec, dc)
            if r is not None and r < 4.5:
                issues.append((ds, f"未覆盖的全局 {el} 规则 {ec}", round(r, 2), "FAIL"))
            elif r is not None and r < 7:
                issues.append((ds, f"未覆盖的全局 {el} 规则 {ec}", round(r, 2), "WARN"))
    # ③ 内联 style 同时声明 bg 与 color
    for m in re.finditer(r'style="([^"]*)"', raw):
        st = m.group(1)
        mb = re.search(r"background(?:-color)?\s*:\s*([^;]+)", st, re.I)
        mf = re.search(r"(?:^|;)\s*color\s*:\s*([^;]+)", st, re.I)
        if not (mb and mf):
            continue
        hb = re.search(r"#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}\b", mb.group(1))
        hf = re.search(r"#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}\b", mf.group(1))
        if not (hb and hf):
            continue
        r = _contrast(hf.group(0), hb.group(0))
        if r is not None and r < 4.5:
            issues.append(("内联 style", f"{hf.group(0)} on {hb.group(0)}", round(r, 2), "FAIL"))
    # 去重
    seen, out = set(), []
    for it in issues:
        if it[:3] not in seen:
            seen.add(it[:3]); out.append(it)
    return out


def check_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    text = strip_html(raw)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    market = detect_market(os.path.basename(path) + " " + text[:800])

    result = {"file": os.path.basename(path), "cjk_chars": cjk, "market": market, "checks": {}}

    # ① 八要素
    fails = 0
    for name, mode, pats in ELEMENTS:
        hits = {}
        for pat in pats:
            n = len(re.findall(pat, text))
            if n:
                hits[pat] = n
        if mode == ALL:
            ok = len(hits) == len(pats)
        else:
            ok = bool(hits)
        result["checks"][name] = {"status": "PASS" if ok else "FAIL", "hits": hits}
        if not ok:
            fails += 1

    # ② 数据标注覆盖
    label_counts = {k: len(re.findall(v, text)) for k, v in LABELS.items()}
    est_present = [m for m in EST_MARKERS if m in text]
    warn = []
    if est_present and label_counts["推算"] == 0:
        warn.append("正文含推算型指标(" + "/".join(est_present) + ") 但无任何 [推算] 标注")
    total_labels = sum(label_counts.values())
    result["checks"]["数据标注"] = {
        "status": "WARN" if warn else ("PASS" if total_labels > 0 else "WARN"),
        "counts": label_counts,
        "warn": warn,
        "note": "计数为0且无推算型词=可能全为硬数据; WARN 不影响退出码" if total_labels == 0 else "",
    }

    # ③ 货币单位与市场匹配
    cur_patterns = {
        "HK": (r"HKD|港元|港币", "HKD/港元"),
        "US": (r"USD|美元", "USD/美元"),
        "CN": (r"CNY|人民币|亿元|万元", "CNY/人民币"),
    }
    pat, expect = cur_patterns[market]
    cur_ok = bool(re.search(pat, text))
    result["checks"]["货币单位匹配"] = {
        "status": "PASS" if cur_ok else "FAIL",
        "market": market, "expect": expect,
    }
    if not cur_ok:
        fails += 1

    # ④ 字数（1000-1200 软上限，仅超 2600 或低于 600 报 WARN）
    if not (600 <= cjk <= 2600):
        result["checks"]["字数"] = {"status": "WARN", "value": cjk,
                                    "note": "软上限 1000-1200；>2600 疑注水或双页合并，<600 疑要素缩水"}
    else:
        result["checks"]["字数"] = {"status": "PASS", "value": cjk}

    # ⑤ 四问篇幅占比（v1.9.0 新增：四问是文档核心，占比过低=被稀释，结构不合格）
    q_marks = [m.start() for m in re.finditer(
        r"问题[一二三四1-4]|第[一二三四]问|Q[1-4](?![0-9])"
        r"|靠.{0,6}(?:商品|服务).{0,6}利润|客户为何.{0,10}(?:采购|选)|其他资本没有|巨头.{0,6}挟", text)]
    is_multitab = len(re.findall(r"onclick", raw)) >= 2
    if len(q_marks) < 2:
        result["checks"]["四问篇幅占比"] = {
            "status": "WARN",
            "note": "无法定位四问区块（标记<2），请人工确认四问深度（v1.9.0：每题250-400字，合计占正文≥50%，禁罗列化）"}
    else:
        q_start = q_marks[0]
        end_cands = [m.start() for m in re.finditer(
            r"长周期资金|资金画像|催化事件|风险提示|免责声明|不构成投资建议", text)
            if m.start() > q_marks[-1]]
        q_end = end_cands[0] if end_cands else len(text)
        seg_cjk = len(re.findall(r"[\u4e00-\u9fff]", text[q_start:q_end]))
        ratio = seg_cjk / cjk if cjk else 0.0
        note = f"四问区块 {seg_cjk} 字 / 正文 {cjk} 字 = {ratio:.0%}（目标≥50%；每题250-400字，禁罗列化）"
        if ratio < 0.30 and not is_multitab:
            result["checks"]["四问篇幅占比"] = {
                "status": "FAIL", "ratio": round(ratio, 2),
                "note": note + "；<30%=四问被稀释，必须重组"}
            fails += 1
        elif ratio < 0.40:
            tag = "（多tab产物仅提示）" if is_multitab else "；建议扩充四问"
            result["checks"]["四问篇幅占比"] = {
                "status": "WARN", "ratio": round(ratio, 2), "note": note + tag}
        else:
            result["checks"]["四问篇幅占比"] = {
                "status": "PASS", "ratio": round(ratio, 2), "note": note}

    # ⑤.5 Q1 收入构成图（v1.11.0 新增：Q1 必附图表，缺图判结构不合格；降级路径见 SKILL.md 4.1-Q1）
    # 注意：必须在 raw（未剥标签）上定位——text 已去掉标签，检不到 <svg>。
    q1_pat = r"(?:Q1(?![0-9])|问题一|第[1一]问|靠.{0,6}(?:商品|服务).{0,6}(?:利润|赚钱))"
    q1_hits = [m.start() for m in re.finditer(q1_pat, raw)]
    if not q1_hits:
        result["checks"]["Q1收入构成图"] = {
            "status": "WARN", "note": "无法定位 Q1 区块，图表检查跳过，须人工确认"}
    else:
        q1s = q1_hits[0]
        nxt = [m.start() for m in re.finditer(
            r"(?:Q2(?![0-9])|问题二|第[2二]问|客户为何.{0,10}(?:采购|选))", raw)
            if m.start() > q1s]
        q1e = nxt[0] if nxt else min(q1s + 6000, len(raw))
        q1seg = raw[q1s:q1e]
        has_chart = bool(re.search(r"<svg[\s>]|<img[\s>]|<canvas[\s>]", q1seg))
        has_pct = bool(re.search(r"\d+(?:\.\d+)?\s*%", q1seg))
        has_num = bool(re.search(
            r"\d[\d,\.]*\s*(?:亿元|亿|万元|万|百万|bn|B|M|美元|港元|元)", q1seg))
        hmax = None
        for m in re.finditer(r'viewBox\s*=\s*"\s*0\s+0\s+[\d.]+\s+([\d.]+)\s*"', q1seg):
            try:
                h = float(m.group(1))
                hmax = h if hmax is None else max(hmax, h)
            except ValueError:
                pass
        if not has_chart:
            st = "WARN" if is_multitab else "FAIL"
            if st == "FAIL":
                fails += 1
            result["checks"]["Q1收入构成图"] = {
                "status": st,
                "note": "Q1 区块未检出图表（svg/img/canvas）——v1.11.0 规定 Q1 必附收入构成图；"
                        "按 4.1-Q1 三级降级（分部未披露→单一业务+文字标签；无拆分→利润桥），禁以数据缺口省略"}
        elif not (has_pct and has_num):
            result["checks"]["Q1收入构成图"] = {
                "status": "WARN",
                "note": "Q1 已有图，但图区未同时检出「金额」与「占比%」——按 4.1-Q1 须三件齐（名称+金额+占比）"}
        elif hmax is not None and hmax > 260:
            result["checks"]["Q1收入构成图"] = {
                "status": "WARN", "height": hmax,
                "note": f"Q1 图高 {hmax:.0f}px 超 260px 上限，移动端一屏读不全"}
        else:
            result["checks"]["Q1收入构成图"] = {
                "status": "PASS",
                "note": (f"Q1 图已就位（高 {hmax:.0f}px，标尺为 viewBox）"
                         if hmax is not None else "Q1 图已就位（高度未用 viewBox 声明）")}

    # ⑥ 深底区块对比度（v1.11.1：report-style.md「可读性下限」的机械闸门）
    issues = check_dark_block_contrast(raw)
    if not issues:
        result["checks"]["深底对比度"] = {
            "status": "PASS", "note": "深底容器文字对比度 ≥7:1（WCAG AA 为 4.5:1）"}
    else:
        bad = [i for i in issues if i[3] == "FAIL"]
        detail = "；".join(f"{s}：{d} → {r}:1" for s, d, r, lv in issues[:4])
        if bad:
            fails += len(bad)
            result["checks"]["深底对比度"] = {
                "status": "FAIL",
                "note": "低于 4.5:1 —— " + detail +
                        "（修法：给深底容器的强调词补反白，如 `.verdict strong{color:#fff}`）"}
        else:
            result["checks"]["深底对比度"] = {
                "status": "WARN", "note": "4.5–7:1，低于 report-style 次级 8:1 下限 —— " + detail}

    # ⑦ 四问分段（v1.11.3）：单段 ≤200 字；多场景/多要点禁压一段
    q1m = re.search(r"问题一|Q1(?![0-9])|第[1一]问", raw)
    if not q1m:
        result["checks"]["四问分段"] = {"status": "WARN", "note": "无法定位四问区块，分段检查跳过"}
    else:
        epos = [m.start() for m in re.finditer(r"长周期资金|资金画像|催化事件|风险提示", raw)
                if m.start() > q1m.start()]
        qseg = raw[q1m.start(): (epos[0] if epos else len(raw))]
        long_ps, multi_ps = [], 0
        for m in re.finditer(r"<p[^>]*>(.*?)</p>", qseg, re.S):
            inner = re.sub(r"<[^>]+>", "", m.group(1))
            n = len(re.findall(r"[\u4e00-\u9fff]", inner))
            if n > 200:
                long_ps.append(n)
            tags = re.findall(r"场景\s*[A-D一二三四1-4]|其[一二三四][，、]|[①②③④]|第[一二三四][，、]", inner)
            if len(tags) >= 2:
                multi_ps += 1
        if long_ps or multi_ps:
            bits = []
            if multi_ps:
                bits.append(f"{multi_ps} 段把多个并列项压在一起")
            if long_ps:
                bits.append(f"{len(long_ps)} 段超过 200 字（最长 {max(long_ps)} 字）")
            result["checks"]["四问分段"] = {
                "status": "WARN",
                "note": "；".join(bits) + " —— 四问是手机端主读区，一事一段，多场景各占一个 <p>"}
        else:
            result["checks"]["四问分段"] = {
                "status": "PASS", "note": "四问一事一段，单段均 ≤200 字"}

    # ⑧ 绝对最高级（v1.11.4）：出现即 WARN，提示确认分母与排序依据
    SUP = r"极罕见|罕见|唯一|没有之一|绝无仅有|首屈一指|最好|最强|最优|最优秀|最出色|最难得"
    hits = [m.group(0) for m in re.finditer(SUP, text)]
    if hits:
        result["checks"]["绝对最高级"] = {
            "status": "WARN",
            "note": f"检出 {len(hits)} 处绝对最高级（{', '.join(sorted(set(hits)))}）——"
                    "每处须在同句给出分母与排序依据，给不出就删（v1.11.4）"}
    else:
        result["checks"]["绝对最高级"] = {"status": "PASS", "note": "未检出绝对最高级表述"}

    result["verdict"] = "FAIL" if fails else "PASS"
    result["fail_count"] = fails
    return result


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    json_out = None
    if "--json" in sys.argv:
        i = sys.argv.index("--json")
        if i + 1 < len(sys.argv):
            json_out = sys.argv[i + 1]
    if not args:
        print(__doc__)
        sys.exit(2)

    results = [check_file(p) for p in args]
    for r in results:
        print(f"\n=== {r['file']} → {r['verdict']} (FAIL项 {r['fail_count']}) ===")
        for k, v in r["checks"].items():
            status = v["status"]
            line = f"  [{status:<4}] {k}"
            if status == "FAIL":
                hits = v.get("hits") or {}
                if hits:
                    line += "  ← 部分命中: " + ",".join(hits.keys())
                elif v.get("note"):
                    line += "  ← " + v["note"]
                else:
                    line += "  ← 未命中任何判据"
            elif status == "WARN":
                extra = "; ".join(v.get("warn", []))
                if extra:
                    line += "  ← " + extra
                elif v.get("note"):
                    line += "  ← " + v["note"]
            elif status == "PASS" and k in ("四问篇幅占比", "Q1收入构成图", "深底对比度", "四问分段") and v.get("note"):
                line += "  ← " + v["note"]
            print(line)
        if r["verdict"] == "FAIL":
            detail = [k for k, v in r["checks"].items() if v["status"] == "FAIL"]
            print(f"  修正方向: {', '.join(detail)}")
    print("\n注: 要素5(长周期资金画像)为 v1.6.0(2026-09-19) 起必含；要素6b(反证条件)为 v1.8.1(2026-09-28) 起必含；四问篇幅占比检查为 v1.9.0(2026-09-28) 起（每题250-400字、合计占正文≥50%，<40% WARN、<30% FAIL）；Q1收入构成图检查为 v1.11.0(2026-11-03) 起（缺图 FAIL，多tab产物降级 WARN）。此前生成的旧产出 FAIL 属预期。")

    overall = "FAIL" if any(r["verdict"] == "FAIL" for r in results) else "PASS"
    print(f"\n总体判定: {overall}")
    if json_out:
        with open(json_out, "w", encoding="utf-8") as f:
            json.dump({"overall": overall, "results": results}, f, ensure_ascii=False, indent=1)
        print(f"明细已写: {json_out}")
    sys.exit(0 if overall == "PASS" else 1)


if __name__ == "__main__":
    main()
