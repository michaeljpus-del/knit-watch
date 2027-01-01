"""把解析结果套进规则：符合 / 要确认 / 排除，并给出标注、是否「特别划算/稀有」。每个品类用自己的 cat 配置。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

import goggles
import parse as P
from sites import Item

I = re.IGNORECASE
TOP = ("A", "A_lux")


@dataclass
class Eval:
    verdict: str = "reject"          # match / confirm / reject
    cat: str = ""                    # 品类 name
    brand: str | None = None
    tier: str = "other"
    style: str = ""
    material: str = ""
    mill: str | None = None          # 点名的面料厂（「ロロピアーナ生地」）
    composition: str = ""
    sizes: P.Sizes = field(default_factory=P.Sizes)
    label_size: str | None = None
    color: str = ""
    color_priority: bool = False
    cond: str | None = None
    reject: list = field(default_factory=list)
    confirm: list = field(default_factory=list)
    warn: list = field(default_factory=list)
    deal: bool = False
    rare: bool = False
    vicuna: bool = False
    short: bool = False             # 短款外套（夹克/布鲁森/短大衣，或衣长 ≤ short_max_length）
    spec: str = ""                 # 非服装品类的规格行（有值时邮件用它代替 尺寸/成分/颜色）
    focus: str = ""                # 「重点关注」命中时 = 标签（如 CRUCIANI），立即单独提醒

    @property
    def instant(self) -> bool:
        return (self.verdict == "match" and (self.deal or self.rare or bool(self.focus))) or (self.vicuna and self.verdict != "reject")

    def dump(self) -> dict:
        """存库/发邮件用的扁平结果。"""
        d = {k: v for k, v in self.__dict__.items() if k != "sizes"}
        return d | {"sizes_short": self.sizes.short()}


def _in(v, rng) -> bool:
    return v is not None and rng[0] <= v <= rng[1]


def blocked_seller(it: Item, cfg: dict) -> str | None:
    """卖家黑名单（config.yaml 的 blocked_sellers）：按账号 ID 或显示名匹配。"""
    for b in cfg.get("blocked_sellers", []):
        if b.get("platform", it.platform) != it.platform:
            continue
        if (b.get("id") and it.seller_id == b["id"]) or (b.get("name") and it.seller and it.seller.strip() == b["name"]):
            return f"卖家黑名单：{b.get('name') or b.get('id')}（{b.get('reason', '')}）"
    return None


def quick_reject(it: Item, cat: dict, cfg: dict, brands: P.BrandMatcher) -> str | None:
    """搜索结果页的初筛（不进详情页）。返回排除原因，None 表示值得看详情。"""
    if why := blocked_seller(it, cfg):
        return why
    if cat.get("type") == "goggle":
        return goggles.quick(it, cat)
    if not (sv := P.detect_style(it.title, it.catg, cat["style"], cfg["not_mens"])).ok:
        return sv.reason
    if brands.find(it.title) is None and not re.search(cat["material_hint"], P.normalize(it.title), I):
        return "无目标品牌"
    if prices := [p for p in (it.price, it.buy_now) if p]:
        if min(prices) > cat["price_max"]:
            return f"超价 ¥{min(prices):,}"
    if excl := P.detect_defects(it.title)[0]:
        return "瑕疵:" + "/".join(excl)
    if (cv := P.detect_color(it.title, "", "", cfg["color"])).status == "bad":
        return cv.reason
    return None


def evaluate(it: Item, cat: dict, cfg: dict, brands: P.BrandMatcher, now: datetime | None = None) -> Eval:
    now = now or datetime.now()
    if cat.get("type") == "goggle":
        ev = Eval(cat=cat["name"])
        if why := blocked_seller(it, cfg):
            ev.reject.append(why)
        return goggles.evaluate(it, cat, cfg, ev, now)
    S, mcfg = cat["size"], cat["material"]
    full = "\n".join([it.title, it.attrs, it.desc])
    nfull = P.normalize(full)
    ev = Eval(cat=cat["name"])
    reject, confirm, warn = ev.reject, ev.confirm, ev.warn

    # ---- 品牌 / 面料厂 ----
    br = brands.find(it.title, it.brand)
    ev.brand, tier = (br.name, br.tier) if br else (None, "other")
    ev.tier = tier
    ev.mill = next((n for n, p in mcfg.get("mills", {}).items() if re.search(p, nfull, I)), None)
    favored = bool(br and br.name in cfg.get("favored_brands", []))  # 用户点名的牌：成分/实测缺失时进「要确认」而不是排除
    strong = tier in TOP or bool(ev.mill) or favored

    # ---- 款式 ----
    if why := blocked_seller(it, cfg):
        reject.append(why)
    sv = P.detect_style(it.title, it.catg, cat["style"], cfg["not_mens"])
    ev.style = sv.kind
    if (dx := cat["style"].get("desc_exclude")) and sv.ok and sv.kind in dx["kinds"] and re.search(dx["pattern"], P.normalize(it.desc), I):
        sv = P.Style(False, reason=dx["reason"])
    if not sv.ok:
        reject.append(f"款式：{sv.reason}")

    # ---- 面料（外套只看表地，里地在 parse_composition 里已剔除）----
    comp = P.parse_composition(full)
    mv = P.evaluate_material(comp, full, tier if br else "mill" if ev.mill else None, mcfg)
    ev.material = mv.label
    ev.composition = comp.display() or ("提到" + "/".join(P._JP[m] for m in sorted(comp.mentions)) + "，无比例" if comp.mentions else "未写明")
    ev.vicuna = comp.fibers.get("vicuna", 0) > 0 or (not comp.fibers and "vicuna" in comp.mentions)
    if mv.status == "bad":
        reject.append(f"面料：{mv.reason or mv.label}")
    elif mv.status == "unknown":
        if strong or ev.vicuna:
            confirm.append(mv.reason or "成分不明")
        else:
            reject.append(f"面料：{mv.reason or '成分不明'}（非A档品牌）")
    if br is None and not ev.mill and not ev.vicuna:  # 无品牌：必须 100% 羊绒／丝羊绒 + 意大利/苏格兰产
        if not (mv.ok and mv.label in ("100% 羊绒", "丝羊绒") and re.search(cfg["other_brand_origin"], nfull, I)):
            reject.append("其他品牌：非意大利/苏格兰产 100% 羊绒或丝羊绒")

    # ---- 颜色 / 状态 / 瑕疵 ----
    cv = P.detect_color(it.title, it.attrs, it.desc, cfg["color"])
    ev.color, ev.color_priority = cv.name or "颜色不明", cv.status == "priority"
    if cv.status == "bad":
        reject.append(cv.reason)
    ev.cond = it.cond or P.parse_condition(it.attrs) or P.parse_condition(it.desc)
    rank, worst = P.condition_rank(ev.cond), P.condition_rank(cfg["condition"]["worst_allowed"])
    if rank is not None and rank > worst:
        reject.append(f"状态：{ev.cond}")
    if br is None and not ev.mill and not ev.vicuna and rank == 0:  # 无牌全新「意大利产 100% 羊绒」= 网店批量货，同款多尺码反复上架
        reject.append("其他品牌：无牌全新（网店批量货，产地/成分常虚标）")
    excl, flags = P.detect_defects(f"{it.title}\n{it.desc}")
    if excl:
        reject.append("瑕疵：" + "/".join(excl))
    if "毛玉" in flags:
        warn.append("⚠ 有毛玉")

    # ---- 价格 ----
    cap = cat["price_max"]
    if prices := [p for p in (it.price, it.buy_now) if p]:
        if min(prices) > cap:
            reject.append(f"价格 ¥{min(prices):,} > 上限 ¥{cap:,}")

    # ---- 尺寸 ----
    sz = ev.sizes = P.parse_sizes(f"{it.desc}\n{it.attrs}", title=it.title)
    ev.label_size = ls = P.parse_label_size(it.title) or P.parse_label_size(it.attrs, True) or P.parse_label_size(it.desc, True)
    rng = lambda k: f"{S[k][0]:g}–{S[k][1]:g}"
    yuki_rng = S.get("raglan_yuki")
    if sz.ambiguous:  # 卖家贴了整张尺码表：没有一行符合→排除；恰好一行→用它；多行→要确认
        def fits(g):
            ch = g.get("chest") or (g["circ"] / 2 if g.get("circ") else None)
            return _in(g.get("shoulder"), S["shoulder"]) and _in(ch, S["chest"])
        hits = [g for g in sz.groups if fits(g)]
        if not hits:
            reject.append("多组尺寸均不符")
        elif len(hits) == 1:
            g = hits[0]
            sz.shoulder, sz.sleeve, sz.length = g.get("shoulder"), g.get("sleeve"), g.get("length")
            sz.chest = g.get("chest") or g["circ"] / 2
            warn.append("尺码表多行，已取唯一符合的一行，请核对对应尺码")
        else:
            confirm.append("多组尺寸")
    elif sz.shoulder is not None and sz.chest is not None:
        if not _in(sz.shoulder, S["shoulder"]):
            reject.append(f"肩宽 {sz.shoulder:g} 不在 {rng('shoulder')}")
        if not _in(sz.chest, S["chest"]):
            reject.append(f"身宽 {sz.chest:g} 不在 {rng('chest')}")
    elif sz.chest is not None and yuki_rng and (P.is_raglan(nfull) or sz.yuki is not None):
        if not _in(sz.chest, S["chest"]):
            reject.append(f"身宽 {sz.chest:g} 不符")
        elif _in(sz.yuki, yuki_rng):
            confirm.append("插肩袖（裄丈）")
        elif sz.yuki is not None:
            reject.append(f"裄丈 {sz.yuki:g} 不在 {rng('raglan_yuki')}")
        else:
            confirm.append("插肩袖（无肩宽/裄丈）")
    elif sz.chest is not None or sz.shoulder is not None:
        if sz.chest is not None and not _in(sz.chest, S["chest"]):
            reject.append(f"身宽 {sz.chest:g} 不符")
        elif sz.shoulder is not None and not _in(sz.shoulder, S["shoulder"]):
            reject.append(f"肩宽 {sz.shoulder:g} 不符")
        else:
            confirm.append("缺肩宽" if sz.shoulder is None else "缺身宽")
    elif (tier in TOP or favored) and mv.ok and ls in S["label_sizes_ok"]:
        confirm.append("无实测")
    else:
        reject.append(f"无实测（标签 {ls or '不明'}）" + ("" if tier in TOP else "，非A档"))
    if sk := cat["style"].get("short_kinds"):
        mx = cat["style"].get("short_max_length", 80)
        ev.short = (sz.length is not None and sz.length <= mx) or (ev.style in sk and sz.length is None)
        if ev.short and ev.style in cat["style"].get("short_reject_kinds", []):
            reject.append(f"款式：短款西装版型（{ev.style}）")
    for k, name in (("sleeve", "袖长"), ("length", "衣长")):  # 软条件：只标注
        v = getattr(sz, k)
        if v is not None and S.get(k) and not _in(v, S[k]):
            warn.append(f"{name} {v:g}（偏{'短' if v < S[k][0] else '长'}）")

    # ---- 风险标记 ----
    if sz.shoulder is not None and ls:
        small = (ls.isdigit() and int(ls) <= S["label_mismatch_max_small"]) or ls in ("XS", "S", "M")
        big = (ls.isdigit() and int(ls) >= 58) or ls == "3XL"
        if (small and sz.shoulder >= 48) or (big and sz.shoulder < 46):
            warn.append(f"⚠ 尺寸存疑（标 {ls}，肩 {sz.shoulder:g}）")
    price = it.price
    if tier in TOP and rank is not None and rank <= 1 and price and price < cat["fake_suspect_below"]:
        warn.append("⚠ 疑似假货（全新低价）")
    if it.overseas or re.search(r"海外発送|海外から発送|海外より発送|中国から|香港から|韓国から|発送元.{0,6}海外|international shipping", nfull, I):
        warn.append("⚠ 疑似假货（海外发货）")
    if re.search(r"公式画像|イメージ画像|画像はイメージ|公式サイトより|拾い画", P.normalize(it.desc)):
        warn.append("⚠ 疑似假货（官网图）")
    if comp.fibers and not comp.known:
        warn.append(f"成分合计 {comp.total:g}%")
    warn += [n for n in sz.notes if "已按标题" in n]

    ev.verdict = "reject" if reject else "confirm" if confirm else "match"

    # ---- 特别划算 / 特别稀有 ----
    deal_price = it.buy_now or price
    if it.platform == "yahoo_auction" and not it.buy_now and not (it.end and (it.end - now).total_seconds() <= 6 * 3600):
        deal_price = None  # 纯拍卖：当前价会涨，临近结束（≤6 小时）才按当前价判断
    ev.deal = deal_price is not None and deal_price <= cat["deal"]["top" if tier in TOP else "other"]
    ev.rare = ev.vicuna or any(re.search(p, nfull, I) for p in cfg["rare"]["keywords"]) or bool(
        br and br.name in cfg["rare"]["brands_with_silk_cashmere"] and mv.label == "丝羊绒")
    # ---- 重点关注：指定品牌 + 尺寸/颜色/面料全符合（verdict=match）+ 价格 ≤ 上限 → 立即提醒 ----
    fp = min(p for p in (price, it.buy_now) if p) if (price or it.buy_now) else None
    for f in cfg.get("focus", []):  # 每条：可选 brand / kinds（款式）/ length（衣长范围）/ color（颜色正则）/ price_max / cat
        ok = (ev.verdict == "match" and f.get("cat", cat["name"]) == cat["name"]
              and (not f.get("brand") or (br and br.name in ([f["brand"]] if isinstance(f["brand"], str) else f["brand"])))
              and (not f.get("kinds") or ev.style in f["kinds"])
              and (not f.get("length") or _in(sz.length, f["length"]))
              and (not f.get("color") or bool(ev.color and re.search(f["color"], ev.color, I)))
              and (not f.get("price_max") or (fp is not None and fp <= f["price_max"])))
        if ok and not ev.focus:
            ev.focus = f.get("label") or f.get("brand", "")
    return ev
