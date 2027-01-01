"""Oakley 滑雪镜：全新 + PRIZM + 黑色镜带。和衣服的尺寸/面料规则无关，所以单独一套；阈值在 config.yaml 的 goggle 品类里。"""
from __future__ import annotations

import re

import parse as P

I = re.IGNORECASE
MODELS = [  # 先长后短
    ("Line Miner", r"line\s*miner|ラインマイナー"), ("Flight Deck", r"flight\s*deck|フライトデッ[キク]"), ("Flight Tracker", r"flight\s*tracker|フライトトラッカー"),
    ("Flight Path", r"flight\s*path|フライトパス"), ("Flow Scape", r"flow\s*scape|フロースケープ"), ("Mont Scape", r"mont\s*scape|モントスケープ"), ("A-Frame", r"\ba[\s-]*frame|エーフレーム"), ("Fall Line", r"fall\s*line|フォールライン"),
    ("Target Line", r"target\s*line|ターゲットライン"), ("Airbrake", r"air\s*brake|エアブレイク"), ("Canopy", r"canopy|キャノピー"),
    ("Crowbar", r"crowbar|クローバー"), ("O-Frame", r"o[\s-]*frame|オーフレーム"),
]
_MODEL_RX = "|".join(p for _, p in MODELS)
_OAKLEY = r"oakley|オークリー?"
_PRIZM = r"prizm|プリズム|プリズン"
_ONLY_LENS = (r"互換|zero\s*tech|(?:用|専用)\s*(?:の)?\s*(?:交換)?\s*(?:レンズ|lens)|用\s*lens|レンズ(?:のみ|単品|だけ)|replacement\s*lens"
              r"|(?:交換|スペア|替え?|予備)\s*レンズ(?!\s*(?:\d\s*枚\s*)?(?:付|セット|あり|有|つき|も))|レンズカバー|ゴーグルカバー|ゴーグルソック|ケースのみ|ストラップのみ")
_HAS_BODY = r"本体|ゴーグル\s*[+＋&]|(?:スペア|交換|予備|替え?)\s*レンズ\s*(?:\d\s*枚\s*)?(?:付|セット|つき)|レンズ\s*[2２]\s*枚"
_SUNGLASS = r"サングラス|sunglass"  # 有的店把滑雪镜也写成「サングラス」，标题有滑雪镜型号就不算
_OTHER = (r"眼鏡フレーム|corridor|コリドー|sutro|スートロ|radar|レーダー|jacket|ジャケット|パンツ|ウェア|手袋|グローブ|ヘルメット|キャップ|ビーニー|flex\s*scape"
          r"|モトクロス|motocross|\bmx\b|エアブレイク\s*mx|バイク用|ベースレイヤー|baselayer")
_KIDS = r"キッズ|ジュニア|子供|こども|youth|ユース|\bkids?\b|\bjr\b"
_USED = (r"(?<!未)使用(?:回数|感(?:が)?(?:あり|有|ござい|少)|済)|[\d１-９一二三数]\s*[回度日]\s*(?:ほど|程度?|だけ|のみ)?\s*(?:の)?\s*(?:使用|着用|滑)|(?<!未)中古(?!市場|品(?:店|ショップ))|used\b")
_LENS_COLOR = (r"(?:\s*(?:snow|スノー|hi|ハイ|rose|ローズ|iced|アイスド|dark|ダーク|light|ライト|black|ブラック|黒|gr[ea]y|グレー|グレイ|white|ホワイト|sapphire|サファイ[アヤ]|torch|トーチ|jade|ジェイド"
               r"|pink|ピンク|garnet|ガーネット|gold|ゴールド|24\s*k|persimmon|パーシモン|clear|クリアー?|violet|argon|sage|セージ|blue|ブルー|red|レッド|green|グリーン|orange|オレンジ|iridium|イリジウム|ir\b))+")
_BLACK = r"black|ブラック|黒|blackout"
_NONBLACK = (r"white|ホワイト|白|red(?!bull)|レッド|赤|blue|ブルー|青|navy|ネイビー|紺|green|グリーン|緑|pink|ピンク|purple|パープル|紫|yellow|イエロー|黄|orange|オレンジ|gr[ea]y|グレー|グレイ"
             r"|balsam|バルサム|paloma|lilac|sage|khaki|カーキ|camo|カモ|brown|ブラウン|beige|ベージュ|poseidon|jasmine|stonewash|burgundy|gold|ゴールド|heather|ヘザー|grunge|グランジ|グレンシュ|dark\s*brush|ダークブラッシュ")
_STRAP = r"(?:ストラップ|strap|バンド|ベルト|ゴムバンド)"


# Mercari 卖家常用的配色缩写：「Flight Deck L MB/PIIri」= Matte Black 框 / Prizm Iced Iridium 镜片
_ABBR = [(r"(?<![A-Za-z])(?:MB(?:k|lack)?|FPB(?:k|lac?k|lack)?)(?=\s*[/／])", " matte black "), (r"(?<![A-Za-z])(?:MW|GW)(?=\s*[/／])", " white "), (r"(?<![A-Za-z])(?:MCG|MDB)(?=\s*[/／])", " grey ")]


def _expand(t: str) -> str:
    for p, full in _ABBR:
        t = re.sub(p, full, t, flags=I)
    return t


def _color(text: str) -> set[str]:
    return {n for n, p in (("black", _BLACK), ("other", _NONBLACK)) if re.search(p, text, I)}


def strap_color(title: str, desc: str) -> tuple[str, str]:
    """('black'|'other'|'unknown', 依据)。优先看写明的镜带颜色；没写就看镜框配色（Oakley 的镜带通常与配色同色）。"""
    title = _expand(title)
    for t in (title, desc):
        for m in re.finditer(_STRAP + r"(?:の?\s*(?:カラー|色))?\s*(?:[:：=は/]|\s)\s*([^\n。、,]{1,40})", t, I):
            parts = [x for x in re.split(r"[/／]", m.group(1)) if not re.search(r"ロゴ|アイコン|logo|icon|レンズ|lens", x, I)]  # 「ブラック / ホワイトロゴ」只看带身
            if c := _color(" ".join(parts)[:30]):
                return ("black", "写明镜带黑色") if c == {"black"} else ("unknown", "镜带多色") if "black" in c else ("other", f"镜带 {m.group(1).strip()}")
        if re.search(r"(?:黒|ブラック|black)\s*(?:の)?\s*" + _STRAP, t, I):
            return "black", "写明镜带黑色"
    strip = lambda t: re.sub(r"[^\s/／,、]*(?:ミラー|mirror|iridium|イリジウム)[^\s/／,、]*", " ", re.sub(rf"(?:{_PRIZM}){_LENS_COLOR}", " ", t, flags=I), flags=I)
    labelled = " ".join(re.findall(r"(?:フレーム|frame|本体|カラー|color|colour)(?:\s*(?:カラー|color|色))?\s*[:：]\s*([^\n。]{1,40})", desc, I)
                        + re.findall(r"フレーム(?:\s*カラー)?\s+([A-Za-z ]{4,30})", desc, I) + re.findall(r"((?:matte|gloss)\s*(?:black|white))\s*[/／]", desc, I))
    for t in (title, labelled):
        t = strip(re.sub(r"レンズ(?:カラー)?\s*[:：]?\s*[^\s/／]+(?:\s+[A-Za-z]+)*|lens\s*[:：]\s*[^\n/／]+", " ", t, flags=I))
        if c := _color(t):
            return ("black", "黑色配色，镜带按同色推断") if c == {"black"} else ("other", "非黑色配色") if c == {"other"} else ("unknown", "黑＋其他色配色")
    return "unknown", "没写颜色"


def quick(it, cat: dict) -> str | None:
    """搜索结果页的初筛。"""
    t = P.normalize(it.title)
    if not re.search(_OAKLEY, t, I) and not re.search(r"oo7\d{3}", t, I):
        return "款式：非 Oakley"
    if not re.search(rf"ゴーグル|goggle|{_MODEL_RX}|oo7\d{{3}}", t, I):
        return "款式：非滑雪镜"
    if re.search(_OTHER, t, I) or (re.search(_SUNGLASS, t, I) and not re.search(_MODEL_RX, t, I)):
        return "款式：太阳镜/服装/越野镜"
    if re.search(_ONLY_LENS, t, I) and not re.search(_HAS_BODY, t, I):
        return "款式：只有镜片/配件"
    if re.search(rf"(?:{_PRIZM})[\w\s]*(?:レンズ|\blens\b)\s*(?:新品)?\s*(?:$|/)", t, I) and not re.search(r"ゴーグル|goggle|matte|マット", t, I):
        return "款式：只有镜片/配件"
    if re.search(_KIDS, t, I):
        return "款式：儿童款"
    if re.search(r"【中古】|\[中古\]|中古|used\b|難あり|ジャンク", t, I):
        return "状态：二手"
    if (ps := [p for p in (it.price, it.buy_now) if p]) and min(ps) > cat["price_max"]:
        return f"超价 ¥{min(ps):,}"
    if strap_color(t, "")[0] == "other":
        return "颜色：非黑色"
    return None


def evaluate(it, cat: dict, cfg: dict, ev, now):
    t, d = P.normalize(it.title), P.normalize(f"{it.attrs}\n{it.desc}")
    if why := quick(it, cat):
        ev.reject.append(why)
    if it.id in cat.get("not_black_ids", []):
        ev.reject.append("颜色：看过照片，镜带不是黑色")
    ev.brand = "Oakley"
    ev.style = next((n for n, p in MODELS if re.search(p, t, I)), None) or next((n for n, p in MODELS if re.search(p, d, I)), "型号不明")
    size = re.search(r"(?<![A-Za-z0-9])(XL|XM|L|M|S)(?![A-Za-z0-9'])", t)
    ev.label_size = size.group(1) if size else None

    ev.cond = it.cond or P.parse_condition(it.attrs) or P.parse_condition(it.title)  # 状态栏空着时看标题
    if P.condition_rank(ev.cond) != 0:
        ev.reject.append(f"状态：{ev.cond or '不明'}（只要全新）")
    elif m := re.search(_USED, f"{t}\n{P.normalize(it.desc)}", I):
        ev.reject.append(f"状态：正文写有「{m.group(0).strip()}」")
    if re.search(r"(?:キッズ|子供|子ども|こども|ジュニア)(?:用|サイズ|モデル)|youth\s*fit|ユースフィット", d, I):
        ev.reject.append("款式：儿童款（正文）")
    if ev.label_size == "S" or re.search(r"スモールまたはヤング", d):
        ev.warn.append("S 号：小脸/青少年适用")
    if re.search(r"\baoo7\d{3}|レンズ(?:のみ|単品|だけ)(?:の|です|と)", d, I):
        ev.reject.append("款式：只有镜片（正文）")
    if re.search(_PRIZM, f"{t}\n{d}", I):
        ev.material = "PRIZM"
    else:
        ev.reject.append("没写 PRIZM")
    c, why = strap_color(t, d)
    ev.color, ev.color_priority = why, c == "black"
    if c == "other":
        ev.reject.append(f"颜色：{why}")
    elif c == "unknown":
        ev.confirm.append(f"镜带颜色：{why}")

    price = it.buy_now or it.price
    if price and price < cat["fake_suspect_below"] and not (it.platform == "yahoo_auction" and not it.buy_now):
        ev.warn.append("⚠ 疑似假货（全新低价）")
    if it.overseas or re.search(r"海外発送|海外から発送|海外より発送|中国から|香港から|韓国から", d, I):
        ev.warn.append("⚠ 疑似假货（海外发货）")
    if re.search(r"試着のみ|試着程度|試着しました", f"{t}\n{d}"):
        ev.warn.append("⚠ 卖家试戴过")
    if re.search(r"並行輸入", f"{t}\n{d}"):
        ev.warn.append("平行进口")
    if re.search(r"訳あり|箱なし|箱無し|キズあり|傷あり", f"{t}\n{d}"):
        ev.warn.append("⚠ 卖家写有瑕疵/缺件，看正文")
    ev.spec = f"型号 {ev.style}" + (f" {ev.label_size}" if ev.label_size else "") + f"｜镜带：{why}"
    ev.verdict = "reject" if ev.reject else "confirm" if ev.confirm else "match"
    if it.platform == "yahoo_auction" and not it.buy_now and not (it.end and (it.end - now).total_seconds() <= 6 * 3600):
        price = None  # 纯拍卖当前价会涨，临近结束才按当前价判断
    ev.deal = price is not None and price <= cat["deal"]["other"]
    return ev
