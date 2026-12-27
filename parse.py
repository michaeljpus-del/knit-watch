"""尺寸 / 成分 / 款式 / 颜色 / 状态 / 品牌 解析。纯函数，不做任何网络请求，方便测试。"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from typing import NamedTuple

I = re.IGNORECASE


def normalize(text: str | None) -> str:
    """HTML → 纯文本，并做 NFKC（全角数字→半角、㎝→cm、％→%、：→: 等）。"""
    if not text:
        return ""
    t = re.sub(r"(?i)<\s*br\s*/?\s*>|</\s*(?:p|div|li|tr|h\d|dd|dt|section)\s*>", "\n", text)
    t = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", html.unescape(t))  # 卖家正文里转义过一次的 &lt;br&gt;
    t = unicodedata.normalize("NFKC", re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ").replace("\u3000", " ")
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    return re.sub(r" *\n[ \n]*", "\n", t).strip()


# ---------------------------------------------------------------------------
# 尺寸
# ---------------------------------------------------------------------------

_ALIASES = {
    "yuki": ["裄丈", "ゆき丈", "裄"],
    "shoulder": ["肩幅", "肩巾", "肩", "shoulder width", "shoulder"],
    "circ": ["胸囲", "胸回り", "胸周り", "バスト", "bust", "chest circumference"],
    "chest": ["身幅", "身巾", "胸幅", "脇下", "脇幅", "身", "pit to pit", "p2p", "chest", "width"],
    "sleeve": ["袖丈", "袖の長さ", "袖長さ", "袖長", "袖", "sleeve length", "sleeve"],
    "length": ["着丈", "総丈", "身丈", "丈", "length"],
}
_KEY = {a.lower(): k for k, al in _ALIASES.items() for a in al}
_LAB = "|".join(re.escape(a) for a in sorted(_KEY, key=len, reverse=True))
_SANE = {"shoulder": (30, 70), "chest": (35, 80), "circ": (80, 165), "sleeve": (40, 95), "length": (45, 100), "yuki": (60, 105)}
_APX = r"(?:約|およそ|ca\.?|approx\.?|about)?"
_SINGLE = re.compile(
    rf"(?<![A-Za-z])({_LAB})\s*(?:[(\[（【][^)\]）】\n]{{0,15}}[)\]）】])?\s*(?:[:=\-・/·…~〜.]\s*){{0,4}}{_APX}\s*(\d{{2,3}}(?:\.\d+)?)(?!\d)\s*(?:cm|センチ)?", I)
_SEP = r"\s*[/×xX*・,、|]\s*"
_NUMCM = rf"{_APX}\s*\d{{2,3}}(?:\.\d+)?\s*(?:cm)?"
_TAB = re.compile(rf"((?:{_LAB})(?:{_SEP}(?:{_LAB}))+)\s*(?:\(cm\))?\s*[:\n]?\s*({_NUMCM}(?:{_SEP}{_NUMCM})+)", I)


@dataclass
class Sizes:
    shoulder: float | None = None
    chest: float | None = None
    sleeve: float | None = None
    length: float | None = None
    yuki: float | None = None
    chest_from_circ: bool = False
    ambiguous: bool = False
    groups: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def short(self) -> str:
        f = lambda v: "?" if v is None else f"{v:g}"
        s = f"肩{f(self.shoulder)} / 身{f(self.chest)} / 袖{f(self.sleeve)} / 长{f(self.length)}"
        s += f" / 裄{f(self.yuki)}" if self.yuki is not None else ""
        return s + ("（身宽由胸围÷2）" if self.chest_from_circ else "")


def _raw(text: str) -> list[tuple[int, str, float]]:
    found, spans = [], []
    for m in _TAB.finditer(text):
        labels, nums = re.split(_SEP, m.group(1)), re.findall(r"\d{2,3}(?:\.\d+)?", m.group(2))
        if len(labels) == len(nums):
            found += [(m.start() + i, _KEY[a.strip().lower()], float(n)) for i, (a, n) in enumerate(zip(labels, nums)) if a.strip().lower() in _KEY]
            spans.append((m.start(), m.end()))
    for m in _SINGLE.finditer(text):
        if not any(a <= m.start() < b for a, b in spans):
            found.append((m.start(), _KEY[m.group(1).lower()], float(m.group(2))))
    return sorted(found)


def _sanitize(key: str, val: float):
    lo, hi = _SANE[key]
    if lo <= val <= hi:
        return key, val
    if key == "chest" and _SANE["circ"][0] <= val <= _SANE["circ"][1]:  # 卖家把一圈写成「身幅 118」
        return "circ", val
    return None


_LETTER = re.compile(r"(?<![A-Za-z0-9])(XXXL|3XL|XXL|2XL|XL|XS|L|M|S)(?![A-Za-z0-9])")
_SZ_WORD = r"(?:サイズ|size|sz|表記|表示|IT|EU|ITA)"


def _letter(s: str) -> str:
    return {"2XL": "XXL", "XXXL": "3XL"}.get(s.upper(), s.upper())


def parse_label_size(text: str, strict: bool = False) -> str | None:
    """标签尺码：'54' / 'XL' / 'XXL' / 'M' …  strict=True（用于正文）：只认写明「サイズ/size/IT」的。"""
    t = normalize(text)
    m = re.search(rf"{_SZ_WORD}\s*:?\s*(?:IT|EU|ITA)?\s*(4[4-9]|5[0-9]|60|XXXL|3XL|XXL|2XL|XL|XS|L|M|S)(?![A-Za-z0-9.])", t, I)
    if m:
        return _letter(m.group(1))
    if strict:
        return None
    if m := _LETTER.search(t):
        return _letter(m.group(1))
    for m in re.finditer(r"(?<![A-Za-z0-9.])(4[4-9]|5[0-8])(?![0-9.%]|\s*(?:cm|センチ|円|年|歳|%))", t):  # 裸数字，前面不能是部位名
        if not re.search(rf"(?:{_LAB})\s*[:約]?\s*$", t[max(0, m.start() - 4): m.start()], I):
            return m.group(1)
    return None


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"(?<![0-9.])(?:4[4-9]|5[0-9]|60)(?![0-9.])", text)) | {_letter(m) for m in _LETTER.findall(text.upper())}


def parse_sizes(text: str, title: str | None = None) -> Sizes:
    """从正文解析平铺实测。多组尺寸时用标题里的尺码去对应；分不清→ambiguous。"""
    t = normalize(text)
    res = Sizes()
    groups, cur, prev = [], {}, 0
    for start, key, val in _raw(t):
        s = _sanitize(key, val)
        if not s:
            continue
        key, val = s
        if key in cur:  # 同一部位再次出现 → 新的一组
            groups.append(cur)
            cur = {}
        if not cur:
            cur["_h"] = t[prev:start][-60:]
        cur[key] = val
        prev = start
    if cur:
        groups.append(cur)
    uniq, seen = [], set()
    for g in groups:  # 去重（卖家把同一组写了两遍）
        v = tuple(sorted((k, x) for k, x in g.items() if k != "_h"))
        if v and v not in seen:
            seen.add(v)
            uniq.append(g)
    res.groups = [{k: x for k, x in g.items() if k != "_h"} for g in uniq]
    if not uniq:
        return res
    chosen = uniq[0]
    if len(uniq) > 1:
        main = [g for g in uniq if {"shoulder", "chest", "circ"} & set(g)]
        hits = [g for g in main if _tokens(normalize(title or "")) & _tokens(g["_h"])]
        if len(main) == 1:
            chosen = main[0]
        elif len(hits) == 1:
            chosen = hits[0]
            res.notes.append("多组尺寸，已按标题尺码选取")
        else:
            res.ambiguous = True
    res.shoulder, res.sleeve, res.length, res.yuki = (chosen.get(k) for k in ("shoulder", "sleeve", "length", "yuki"))
    if "chest" in chosen:
        res.chest = chosen["chest"]
    elif "circ" in chosen:
        res.chest, res.chest_from_circ = round(chosen["circ"] / 2, 1), True
    return res


def is_raglan(text: str) -> bool:
    return bool(re.search(r"ラグラン|raglan", text, I))


# ---------------------------------------------------------------------------
# 成分
# ---------------------------------------------------------------------------

_FIBERS = {
    "vicuna": ["ビキューナ", "ヴィキューナ", "ビクーニャ", "ヴィクーニャ", "ビキュナ", "vicuna", "vicuña", "vigogna"],
    "cashmere": ["カシミヤ", "カシミア", "cashmere", "cachemire", "cashmire", "kaschmir", "cashmer", "cachemir"],
    "camel": ["キャメルヘア", "キャメル", "ラクダ", "らくだ", "camel hair", "camelhair", "camel"],
    "silk": ["シルク", "絹", "silk", "seta", "soie", "seide"],
    "wool": ["ウール", "羊毛", "毛", "wool", "lana", "laine", "merino", "メリノ", "ヴァージンウール"],
    "cotton": ["コットン", "綿", "cotton", "cotone"],
    "linen": ["リネン", "麻", "linen", "lino"],
    "nylon": ["ナイロン", "ポリアミド", "nylon", "polyamide", "poliammide"],
    "polyester": ["ポリエステル", "polyester", "poliestere"],
    "acrylic": ["アクリル", "acrylic", "acrilico", "acryl"],
    "rayon": ["レーヨン", "ビスコース", "モダール", "rayon", "viscose", "viscosa", "modal"],
    "pu": ["ポリウレタン", "elastane", "elastan", "spandex", "lycra"],
    "other_animal": ["アンゴラ", "モヘア", "アルパカ", "ヤク", "angora", "mohair", "alpaca", "yak"],
}
SYNTHETIC = {"nylon", "polyester", "acrylic", "rayon", "pu"}
_JP = {"vicuna": "ビキューナ", "cashmere": "カシミヤ", "camel": "キャメル", "silk": "シルク", "wool": "ウール", "cotton": "コットン", "linen": "リネン",
       "nylon": "ナイロン", "polyester": "ポリエステル", "acrylic": "アクリル", "rayon": "レーヨン", "pu": "ポリウレタン", "other_animal": "その他獣毛"}
_ALIAS = {a.lower(): k for k, al in _FIBERS.items() for a in al}
_FIB = "|".join(r"(?<![羊玉])毛(?!玉|羽|布|皮|足|糸)" if a == "毛" else re.escape(a) for a in sorted(_ALIAS, key=len, reverse=True))
_PCT = r"(\d{1,3}(?:\.\d+)?)"
_F_FIRST = re.compile(rf"({_FIB})\s*:?\s*{_PCT}\s*%", I)
_F_100 = re.compile(rf"({_FIB})\s*:?\s*(100)(?![\d.%])", I)
_P_FIRST = re.compile(rf"{_PCT}\s*%\s*({_FIB})", I)
_TOUCH = re.compile(r"(カシミ[ヤア]|cashmere)\s*(タッチ|風|ライク|調|like|touch|feel)|カシミ[ヤア]のような|カシミ[ヤア]みたい", I)
# 里地（裏地/lining）成分不算：从标记删到「表地/本体/身頃」或行尾
_LINING = re.compile(r"(?:裏地|袖裏|lining)(?:[^\n%]*\n)?[^\n]*?(?=表地|本体|身頃|\n|$)", I)


@dataclass
class Composition:
    fibers: dict = field(default_factory=dict)
    mentions: set = field(default_factory=set)
    touch: bool = False
    total: float = 0.0

    @property
    def known(self) -> bool:
        return abs(self.total - 100) <= 1.5

    @property
    def synthetic_pct(self) -> float:
        return sum(v for k, v in self.fibers.items() if k in SYNTHETIC)

    def display(self) -> str:
        return " ".join(f"{_JP[k]}{v:g}%" for k, v in sorted(self.fibers.items(), key=lambda kv: -kv[1]))


def _line_pairs(line: str):
    a = [(m.start(), _ALIAS[m.group(1).lower()], float(m.group(2))) for m in _F_FIRST.finditer(line)]
    a += [(m.start(), _ALIAS[m.group(1).lower()], 100.0) for m in _F_100.finditer(line) if not any(p == m.start() for p, _, _ in a)]
    b = [(m.start(), _ALIAS[m.group(2).lower()], float(m.group(1))) for m in _P_FIRST.finditer(line)]
    return sorted(a if len(a) >= len(b) else b)


def parse_composition(text: str) -> Composition:
    t = _LINING.sub("", normalize(text))
    comp = Composition(touch=bool(_TOUCH.search(t)))
    pairs = [(f, v) for line in t.split("\n") for _, f, v in _line_pairs(line) if 0 < v <= 100]
    comp.mentions = {_ALIAS[m.group(0).lower()] for m in re.finditer(_FIB, t, I)}
    blocks, cur = [], {}  # 拆成合计 100% 的块，取第一块（本体；后面可能是英文重复或罗纹）
    for f, v in pairs:
        if f in cur:
            blocks.append(cur)
            cur = {}
        cur[f] = v
        if abs(sum(cur.values()) - 100) <= 1.5:
            blocks.append(cur)
            cur = {}
    blocks += [cur] if cur else []
    full = [b for b in blocks if abs(sum(b.values()) - 100) <= 1.5]
    if full:
        comp.fibers = dict(full[0])
    else:
        for b in blocks:
            for f, v in b.items():
                comp.fibers.setdefault(f, v)
    comp.total = round(sum(comp.fibers.values()), 1)
    return comp


_PREMIUM = re.compile(
    r"extra\s*fine|super\s*fine|super\s*1[0-9]0|\bwish\b|ウィッシュ|trofeo|トロフェオ|cashco|カシコ|エクストラ\s*ファイン|スーパー\s*ファイン|スーパー1[0-9]0|"
    r"geelong|ジーロン|sea\s*island|シーアイランド|海島綿|1[45](?:\.5)?\s*(?:micron|ミクロン)|baby\s*cashmere|ベビー\s*カシミ[ヤア]|ロイヤル\s*ベビー", I)


class Material(NamedTuple):
    status: str  # ok / unknown / bad
    label: str
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def evaluate_material(comp: Composition, text: str, tier: str | None, cfg: dict | None = None) -> Material:
    """tier：品牌档次 A/A_lux/B；外套里点名顶级面料厂时由调用方传 "mill"。cfg.rule：knit（默认）/ coat。"""
    cfg = cfg or {}
    syn, min_cash = cfg.get("max_synthetic_pct", 5), cfg.get("min_cashmere_pct", 30)
    t, f = normalize(text), comp.fibers
    coat = cfg.get("rule") == "coat"
    if comp.touch:
        return Material("bad", "仿羊绒", "カシミヤタッチ／風")
    if f.get("acrylic", 0) > syn:
        return Material("bad", "含腈纶", f"アクリル{f['acrylic']:g}%")
    if comp.synthetic_pct > syn:
        return Material("bad", "化纤过多", f"化纤合计{comp.synthetic_pct:g}%")
    if not f and comp.mentions and not comp.mentions & {"cashmere", "wool", "silk", "vicuna", "camel"}:
        return Material("bad", "面料不符", "只提到" + "/".join(sorted(comp.mentions)))
    if not f:
        lab = "骆马毛?" if "vicuna" in comp.mentions else "羊绒?" if "cashmere" in comp.mentions else "成分不明"
        return Material("unknown", lab, "成分不明")
    cash, silk, wool, vic, camel = (f.get(k, 0) for k in ("cashmere", "silk", "wool", "vicuna", "camel"))
    natural = vic + cash + silk + wool + camel
    if vic > 0:
        return Material("ok", "骆马毛" if vic >= 95 else f"骆马毛{vic:g}%")
    if cash >= 95:
        return Material("ok", "100% 羊绒")
    if coat and camel >= 95 and natural >= 100 - syn:
        return Material("ok", "驼毛")
    if cash > 0 and silk > 0 and cash + silk >= 100 - syn and not coat:
        return Material("ok", "丝羊绒")
    if cash >= min_cash and natural >= 100 - syn:
        return Material("ok", "羊毛羊绒" if wool else "羊绒混纺")
    if coat:
        if wool >= cfg.get("min_wool_pct", 90) and wool + cash + camel + vic >= 100 - syn:
            return Material("ok", "羊毛") if tier else Material("bad", "普通羊毛", "无目标品牌/面料厂")
    else:
        if wool > 0 and silk > 0 and natural >= 100 - syn:
            return Material("ok", "羊毛真丝")
        if wool > 0 and cotton_sea(f, t):
            return Material("ok", "海岛棉混纺")
        if wool >= 100 - syn and natural >= 100 - syn:
            if _PREMIUM.search(t):
                return Material("ok", "顶级羊毛")
            if re.search(r"merino|メリノ", t, I) and tier in ("A", "A_lux"):
                return Material("ok", "美丽诺羊毛")
            return Material("unknown", "羊毛", "羊毛等级不明") if tier in ("A", "A_lux") else Material("bad", "普通羊毛", "非顶级羊毛")
    if 0 < cash < min_cash:
        return Material("bad", "羊绒不足", f"カシミヤ{cash:g}%")
    if not comp.known:
        return Material("unknown", "成分不全", f"成分合计{comp.total:g}%")
    return Material("bad", "面料不符", ", ".join(f"{k}{v:g}%" for k, v in f.items()))


def cotton_sea(f: dict, t: str) -> bool:
    return f.get("cotton", 0) > 0 and bool(re.search(r"sea\s*island|シーアイランド|海島綿", t, I))


# ---------------------------------------------------------------------------
# 款式（规则全在 config.yaml 的 categories[].style）
# ---------------------------------------------------------------------------


class Style(NamedTuple):
    ok: bool
    kind: str = ""
    reason: str = ""


def detect_style(title: str, category: str, cfg: dict, not_mens: str = "") -> Style:
    """exclude 只查标题；include 查标题+分类；not_mens（女装/童装）查标题+分类。"""
    tt, tc = normalize(title), normalize(f"{title}\n{category}")
    if not_mens and (m := re.search(not_mens, tc, I)):
        return Style(False, reason=f"女装/童装：{m.group(0)}")
    tg = normalize(category)
    for name, pat in cfg["exclude"].items():  # 标题、分类分开查（分类里的「ブルゾン」不该替标题里的「テーラード」打掩护）
        if re.search(pat, tt, I) or (name in cfg.get("exclude_in_category", []) and tg and re.search(pat, tg, I)):
            return Style(False, reason=name)
    if not re.search(cfg["include"], tc, I):
        return Style(False, reason="款式不符")
    srcs = (tt,) if cfg.get("title_only_kinds_if") and re.search(cfg["title_only_kinds_if"], tt, I) else (tt, tc)
    for src in srcs:  # 款式先看标题；标题看不出再看分类（分类常是「ジャケット/アウター > コート」这种大类）
        for name, pat in cfg.get("kinds", {}).items():
            if re.search(pat, src, I):
                return Style(True, name)
    return Style(True, cfg.get("default_kind", ""))


# ---------------------------------------------------------------------------
# 颜色 / 状态 / 瑕疵
# ---------------------------------------------------------------------------


class Color(NamedTuple):
    status: str  # priority / ok / bad / unknown
    name: str = ""
    reason: str = ""


def detect_color(title: str, attributes: str, description: str, cfg: dict) -> Color:
    head, body = normalize(f"{title}\n{attributes}"), normalize(description)
    for key, label in (("exclude_patterns", "图案/款式"), ("exclude", "颜色")):
        for pat in cfg.get(key, []):
            if m := re.search(pat, head, I):
                return Color("bad", m.group(0), f"{label}：{m.group(0)}")
    for src in (head, body):
        for key, st in (("priority", "priority"), ("acceptable", "ok")):
            for pat in cfg.get(key, []):
                if m := re.search(pat, src, I):
                    return Color(st, m.group(0))
    return Color("unknown", "", "颜色不明")


CONDITIONS = [
    ("新品、未使用", r"新品[、・,]?\s*未使用|新品同様|新品|未使用(?!に近い)"), ("未使用に近い", r"未使用に近い"), ("目立った傷や汚れなし", r"目立った傷や汚れなし"),
    ("やや傷や汚れあり", r"やや傷や汚れあり"), ("傷や汚れあり", r"(?<!やや)傷や汚れあり"), ("全体的に状態が悪い", r"全体的に状態が悪い"),
]


def parse_condition(text: str) -> str | None:
    """平台统一的商品状态等级（日文原文），找不到返回 None。"""
    t = normalize(text)
    m = re.search(r"(?:商品の状態|状態|コンディション)\s*:?\s*\n?(.{0,30})", t)
    for c in ([m.group(1)] if m else []) + [t]:
        for name, pat in CONDITIONS[1:] + CONDITIONS[:1]:
            if re.search(pat, c):
                return name
    return None


def condition_rank(level: str | None) -> int | None:
    return next((i for i, (n, _) in enumerate(CONDITIONS) if n == level), None)


_NEG = re.compile(r"^[^。\n!?]{0,25}?(?<!目立た)(?<!気になら)(?<!わから)(?<!分から)(なし|無し|ナシ|ない|無い|ありません|ございません|見当たりません|見られません|なく|無く|ゼロ|no\b|none)", I)
_NEG_LIST = re.compile(r"^(?:\s*[・、,/]\s*[^\s。\n、・,/]{1,6}){0,5}\s*(?:など|等)?\s*(?:の[^\s。\n]{0,8})?(?:は|が|も)?\s*(なし|無し|ありません|ございません|ない(?!で))")
DEFECTS_EXCLUDE = {
    "穴あき": r"穴あき|穴空き|穴開き|(?<!ボタン)穴(?!場)|ピンホール", "虫食い": r"虫食い|虫喰い|虫食|虫穴|虫舐め|虫に食われ|虫喰|moth",
    "シミ": r"(?<!カ)シミ(?![ヤア])|染み(?!込)|しみ汚れ", "ジャンク": r"ジャンク|junk",
    "縮み": r"縮み|縮んで|縮んだ|shrunk|shrink", "フェルト化": r"フェルト化|フェルト状|felted",
}
DEFECTS_FLAG = {"毛玉": r"毛玉|ピリング|pilling"}


_HEDGE = re.compile(r"かもしれ|見落とし|可能性|場合があ|場合もあ|ご了承|ご理解|神経質|完璧を求め")


def _present(pat: str, text: str) -> bool:
    for m in re.finditer(pat, text, I):
        after = text[m.end(): m.end() + 40]
        a = max(text.rfind("\n", 0, m.start()), text.rfind("。", 0, m.start()))
        ends = [i for i in (text.find("\n", m.end()), text.find("。", m.end())) if i >= 0]
        sentence = text[a + 1: min(ends) if ends else None]  # 只看瑕疵所在的这一句：同一行后面的免责声明不能把它抵消
        if _HEDGE.search(sentence):  # 「小さなシミ等の見落としがあるかもしれません」这类免责声明不算
            continue
        if not (_NEG.search(after) or _NEG_LIST.match(after) or re.search(r"(?:無|ノン|非)$", text[max(0, m.start() - 6): m.start()])):
            return True
    return False


def detect_defects(text: str) -> tuple[list[str], list[str]]:
    """(排除原因, 标注)。会处理「シミなし」「穴やシミはありません」这类否定。"""
    t = normalize(text)
    return [n for n, p in DEFECTS_EXCLUDE.items() if _present(p, t)], [n for n, p in DEFECTS_FLAG.items() if _present(p, t)]


# ---------------------------------------------------------------------------
# 品牌
# ---------------------------------------------------------------------------


class Brand(NamedTuple):
    name: str
    tier: str  # A / A_lux / B


# 「ロロピアーナ生地」「Zegna fabric」是面料厂，不是品牌
_FABRIC_AFTER = r"(?!\s*(?:の?生地|社?製?生地|fabric|cloth|素材))"


class BrandMatcher:
    """最长匹配优先：「バーバリー」不会被当成「バリー」，「Z Zegna」不会被当成「Zegna」。"""
    _ORDER = {"A": 0, "A_lux": 1, "B": 2}

    def __init__(self, brands_cfg: dict):
        alias = {}
        for tier in ("B", "A_lux", "A"):  # 同一别名出现在多档时，高档覆盖低档
            for b in brands_cfg.get(tier, []):
                for a in [b["name"], *b.get("aliases", [])]:
                    alias[normalize(a).lower()] = Brand(b["name"], tier)
        self.patterns = [(re.compile(_alias_rx(a) + _FABRIC_AFTER, I), br) for a, br in sorted(alias.items(), key=lambda kv: -len(kv[0]))]

    def find(self, *texts: str) -> Brand | None:
        """按顺序在各段文本里找；先在标题找到就不看后面的。返回档次最高的。"""
        for text in texts:
            t, taken, out = normalize(text or ""), [], []
            for rx, br in self.patterns:
                for m in rx.finditer(t):
                    if not any(m.start() < b and a < m.end() for a, b in taken):
                        taken.append((m.start(), m.end()))
                        out.append(br)
            if out:
                return min(out, key=lambda b: self._ORDER[b.tier])
        return None


def _alias_rx(alias: str) -> str:
    body = r"[\s・.\-]?".join(re.escape(p) for p in re.split(r"[\s・.\-]+", alias) if p)
    return rf"(?<![a-z]){body}(?![a-z])" if re.fullmatch(r"[a-z0-9 .\-&']+", alias) else body
