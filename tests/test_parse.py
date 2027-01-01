from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

import parse as P
from match import evaluate, quick_reject
from sites import Item

CFG = yaml.safe_load((Path(__file__).parent.parent / "config.yaml").read_text(encoding="utf-8"))
BRANDS = P.BrandMatcher(CFG["brands"])
KNIT, COAT = CFG["categories"][:2]


# ---------------- normalize ----------------

def test_normalize_html_and_fullwidth():
    s = "肩幅：約４８㎝<BR>身幅&nbsp;５９.５ｃｍ<br/>袖丈&amp;"
    t = P.normalize(s)
    assert "肩幅:約48cm" in t
    assert "身幅 59.5cm" in t
    assert t.splitlines()[-1] == "袖丈&"


def test_normalize_escaped_br():
    assert P.normalize("肩幅48&lt;br&gt;身幅59").splitlines() == ["肩幅48", "身幅59"]


# ---------------- 尺寸 ----------------

@pytest.mark.parametrize(
    "text,sh,ch",
    [
        ("肩幅：約48cm 身幅：約59cm 袖丈：約66cm 着丈：約70cm", 48, 59),
        ("肩幅 ４８ｃｍ／身幅 ６０ｃｍ", 48, 60),          # 全角
        ("肩48 身59.5 袖70 丈72", 48, 59.5),               # 简写
        ("肩幅（平置き）約49.5㎝<BR>身幅（脇下）約61㎝", 49.5, 61),  # 括号 + ㎝ + <BR>
        ("肩幅&nbsp;50<br>身幅&nbsp;60", 50, 60),          # HTML 实体
        ("肩幅/身幅/着丈/袖丈：48/59/70/65", 48, 59),       # 表格写法
        ("肩幅×身幅×着丈 約48×約59×71cm", 48, 59),
        ("Shoulder: 48cm\nPit to pit: 58cm", 48, 58),
    ],
)
def test_sizes_basic(text, sh, ch):
    s = P.parse_sizes(text)
    assert s.shoulder == sh
    assert s.chest == ch
    assert not s.ambiguous


def test_sizes_sleeve_length_and_ignore_cuff():
    s = P.parse_sizes("肩幅48 身幅59 袖丈 約66 袖口 10 着丈 71")
    assert (s.sleeve, s.length) == (66, 71)


def test_chest_circumference_halved():
    s = P.parse_sizes("肩幅：49cm\n胸囲：120cm\n着丈：70cm")
    assert s.chest == 60 and s.chest_from_circ


def test_chest_written_as_circumference_by_mistake():
    s = P.parse_sizes("肩幅 48 身幅 118")
    assert s.chest == 59 and s.chest_from_circ


def test_multiple_groups_pick_by_title():
    text = (
        "【サイズ54】\n肩幅46 身幅56 着丈68\n"
        "【サイズ56】\n肩幅48 身幅59 着丈70\n"
        "【サイズ58】\n肩幅50 身幅62 着丈72"
    )
    s = P.parse_sizes(text, title="クルチアーニ ニット 56")
    assert (s.shoulder, s.chest) == (48, 59)
    assert not s.ambiguous


def test_multiple_groups_ambiguous():
    text = "1点目 肩幅46 身幅56\n2点目 肩幅49 身幅60"
    s = P.parse_sizes(text, title="ニット まとめ")
    assert s.ambiguous


def test_duplicate_group_not_ambiguous():
    s = P.parse_sizes("肩幅48 身幅59\n（再掲）肩幅48 身幅59")
    assert not s.ambiguous and s.shoulder == 48


def test_raglan_yuki():
    s = P.parse_sizes("ラグランスリーブ\n裄丈 約89cm 身幅 60cm 着丈 70cm")
    assert s.yuki == 89 and s.chest == 60 and s.shoulder is None
    assert P.is_raglan("ラグランスリーブ")


def test_insane_values_dropped():
    s = P.parse_sizes("肩幅 2cm ほつれ\n身幅 1200")
    assert s.shoulder is None and s.chest is None


# ---------------- 标签尺码 ----------------

@pytest.mark.parametrize(
    "title,expect",
    [
        ("Cruciani シルクカシミヤ クルーネック 56", "56"),
        ("ロロピアーナ ニット サイズ54", "54"),
        ("Neiman Marcus カシミヤ100% XXL", "XXL"),
        ("ニット IT 50 カシミヤ100%", "50"),
        ("セーター 2XL", "XXL"),
    ],
)
def test_label_size(title, expect):
    assert P.parse_label_size(title) == expect


def test_label_size_ignores_measurements():
    assert P.parse_label_size("肩幅48 身幅60") is None
    assert P.parse_label_size("肩48 身59 ニット") is None
    assert P.parse_label_size("肩幅48 身幅60 サイズ54", strict=True) == "54"
    assert P.parse_label_size("肩幅48 身幅60", strict=True) is None


def test_composition_display():
    assert P.parse_composition("シルク30% カシミヤ70%").display() == "カシミヤ70% シルク30%"


# ---------------- 成分 ----------------

def test_composition_silk_cashmere():
    c = P.parse_composition("素材：カシミヤ７０％ シルク３０％")
    assert c.fibers == {"cashmere": 70, "silk": 30} and c.known
    assert P.evaluate_material(c, "", "A").label == "丝羊绒"


def test_composition_pct_first_english():
    c = P.parse_composition("70% Cashmere 30% Silk")
    assert c.fibers == {"cashmere": 70, "silk": 30}


def test_composition_100_without_percent():
    c = P.parse_composition("カシミヤ100 イタリア製")
    assert c.fibers == {"cashmere": 100}


def test_composition_multilingual_repeat_takes_first_block():
    c = P.parse_composition("カシミヤ70% シルク30%\nCashmere 70% Silk 30%\nリブ:カシミヤ95% ポリウレタン5%")
    assert c.fibers == {"cashmere": 70, "silk": 30}


def test_composition_total_and_synthetic():
    c = P.parse_composition("毛 80% カシミヤ 15% ナイロン 5%")
    assert c.total == 100 and c.synthetic_pct == 5
    assert P.evaluate_material(c, "", "A").status == "bad"  # 羊绒 < 30%


def test_composition_acrylic_rejected():
    c = P.parse_composition("ウール50% アクリル50%")
    assert P.evaluate_material(c, "", "A_lux").status == "bad"


def test_composition_wool_cashmere_30_ok():
    c = P.parse_composition("ウール70% カシミヤ30%")
    assert P.evaluate_material(c, "", "B").status == "ok"


def test_composition_synthetic_within_5_ok():
    c = P.parse_composition("カシミヤ95% ナイロン5%")
    assert P.evaluate_material(c, "", "B").status == "ok"


def test_composition_sum_over_5_synthetic_rejected():
    c = P.parse_composition("カシミヤ90% ナイロン6% ポリウレタン4%")
    assert P.evaluate_material(c, "", "A").status == "bad"


def test_cashmere_touch_rejected():
    c = P.parse_composition("カシミヤタッチのニット アクリル100%")
    assert c.touch
    assert P.evaluate_material(c, "", "A").status == "bad"
    c2 = P.parse_composition("カシミア風 柔らかニット")
    assert c2.touch and P.evaluate_material(c2, "", None).status == "bad"


def test_moudama_not_wool():
    c = P.parse_composition("毛玉 1% 程度")
    assert "wool" not in c.fibers


def test_premium_wool():
    c = P.parse_composition("ウール100%")
    assert P.evaluate_material(c, "Zegna Trofeo wool", "A").status == "ok"
    assert P.evaluate_material(c, "", "A").status == "unknown"
    assert P.evaluate_material(c, "", "B").status == "bad"


def test_vicuna():
    c = P.parse_composition("ビキューナ100%")
    assert P.evaluate_material(c, "", None).label == "骆马毛"


def test_unknown_composition():
    c = P.parse_composition("とても柔らかいニットです")
    assert P.evaluate_material(c, "", "A").status == "unknown"


# ---------------- 款式 ----------------

@pytest.mark.parametrize(
    "title,ok,style",
    [
        ("ロロピアーナ カシミヤ クルーネック ニット", True, "圆领"),
        ("Brunello Cucinelli Vネック セーター", True, "V领"),
        ("ゼニア 長袖 ニットポロ", True, "针织POLO"),
        ("ロロピアーナ カシミヤ カーディガン", False, ""),
        ("クチネリ タートルネック ニット", False, ""),
        ("ゼニア ハーフジップ ニット", False, ""),
        ("ゼニア 半袖 ニットポロ", False, ""),
        ("ロロピアーナ レディース ニット", False, ""),
        ("ロロピアーナ カシミヤ マフラー", False, ""),
        ("ロロピアーナ ベビーカシミヤ ニット", True, "领型不明"),  # ベビー≠童装
    ],
)
def test_style(title, ok, style):
    v = P.detect_style(title, "", KNIT["style"], CFG["not_mens"])
    assert v.ok is ok
    if ok:
        assert v.kind == style


# ---------------- 瑕疵（含否定） ----------------

def test_defects_negation():
    assert P.detect_defects("目立った穴やシミはありません。")[0] == []
    assert P.detect_defects("シミ・穴・毛玉なし")[0] == []
    assert P.detect_defects("カシミヤ100%")[0] == []           # カシミヤ 里的 シミ
    assert P.detect_defects("お楽しみください")[0] == []
    assert P.detect_defects("ボタン穴に問題なし")[0] == []
    assert "シミ" in P.detect_defects("前身頃に小さなシミがあります")[0]
    assert "虫食い" in P.detect_defects("袖に虫食いがあります")[0]
    assert "シミ" in P.detect_defects("シミがありますが目立たないです")[0]
    assert P.detect_defects("全体に毛玉があります")[1] == ["毛玉"]


def test_condition_parse():
    assert P.parse_condition("商品の状態\n目立った傷や汚れなし") == "目立った傷や汚れなし"
    assert P.parse_condition("商品の状態: やや傷や汚れあり") == "やや傷や汚れあり"
    assert P.parse_condition("商品の状態 傷や汚れあり") == "傷や汚れあり"


# ---------------- 品牌 ----------------

def test_brand_longest_match():
    assert BRANDS.find("バーバリー カシミヤ").name == "Burberry"
    assert BRANDS.find("Z Zegna ニット").name == "Z Zegna"
    assert BRANDS.find("エンポリオアルマーニ ニット").tier == "B"
    assert BRANDS.find("ジョルジオアルマーニ ニット").tier == "A_lux"
    assert BRANDS.find("Loro Piana").tier == "A"
    assert BRANDS.find("ロロ・ピアーナ").name == "Loro Piana"
    assert BRANDS.find("無印良品 ニット") is None


# ---------------- 第 12 节 验证用例（按其描述构造的正文） ----------------

def _yahoo(item_id, title, desc, price=20000, cond="目立った傷や汚れなし", cat=KNIT):
    it = Item("yahoo_auction", item_id, f"https://auctions.yahoo.co.jp/jp/auction/{item_id}", title, price,
              desc=desc, cond=cond, end=datetime.now() + timedelta(days=2))
    return evaluate(it, cat, CFG, BRANDS)


@pytest.mark.parametrize(
    "iid,title,desc",
    [
        ("e427655635", "CRUCIANI クルチアーニ シルクカシミヤ クルーネック ニット 56 ネイビー",
         "サイズ:56<br>肩幅:約48cm<br>身幅:約59cm<br>袖丈:約66cm<br>着丈:約70cm<br>素材:カシミヤ70% シルク30%"),
        ("r394205610", "クルチアーニ シルクカシミヤ Vネック ニット 56 チャコール",
         "肩幅 50cm / 身幅 60cm / 袖丈 68cm / 着丈 71cm\n組成 シルク 30% カシミヤ 70%"),
        ("e1053479045", "Cruciani シルク カシミヤ クルーネック 54",
         "実寸（平置き）\n肩幅：５０ｃｍ\n身幅：６１ｃｍ\n素材：絹30% カシミヤ70%"),
        ("p1256075909", "Neiman Marcus ニーマンマーカス カシミヤ100% ニット XXL グレー",
         "肩幅48 身幅58 袖丈67 着丈70 カシミヤ100%"),
    ],
)
def test_section12_matches(iid, title, desc):
    ev = _yahoo(iid, title, desc)
    assert ev.verdict == "match", (ev.reject, ev.confirm)


def test_section12_reject_shoulder_53():
    ev = _yahoo("l1213337078", "クルチアーニ シルクカシミヤ ニット 56",
                "肩幅 53cm 身幅 60cm 素材 カシミヤ70% シルク30%")
    assert ev.verdict == "reject"
    assert any("肩宽 53" in r for r in ev.reject)


def test_no_measure_a_tier_label_xl_is_confirm():
    ev = _yahoo("x1", "ロロピアーナ カシミヤ100% クルーネック ニット XL", "カシミヤ100%")
    assert ev.verdict == "confirm" and "无实测" in ev.confirm


def test_raglan_confirm():
    ev = _yahoo("x2", "ゼニア カシミヤ100% ラグラン クルーネック ニット",
                "裄丈 約88cm 身幅 60cm 着丈 70cm カシミヤ100%")
    assert ev.verdict == "confirm" and any("插肩" in r for r in ev.confirm)


def test_condition_slightly_dirty_rejected():
    ev = _yahoo("x3", "ロロピアーナ カシミヤ クルーネック ニット", "肩幅48 身幅59 カシミヤ100%",
                cond="やや傷や汚れあり")
    assert ev.verdict == "reject"


def test_price_cap():
    ev = _yahoo("x4", "ロロピアーナ カシミヤ クルーネック ニット", "肩幅48 身幅59 カシミヤ100%", price=45000)
    assert ev.verdict == "reject"


def test_size_mismatch_flag():
    ev = _yahoo("x5", "ロロピアーナ カシミヤ クルーネック ニット 46", "サイズ46 肩幅49 身幅59 カシミヤ100%")
    assert any("尺寸存疑" in w for w in ev.warn)


def test_rare_and_instant():
    ev = _yahoo("x6", "ロロピアーナ ベビーカシミヤ クルーネック ニット ネイビー", "肩幅48 身幅59 カシミヤ100%")
    assert ev.verdict == "match" and ev.rare and ev.instant and ev.color_priority


def test_quick_reject():
    L = lambda t, p=10000: Item("mercari", "m1", "u", t, p)
    assert quick_reject(L("ロロピアーナ カーディガン"), KNIT, CFG, BRANDS)
    assert quick_reject(L("無印 ニット"), KNIT, CFG, BRANDS)
    assert quick_reject(L("ロロピアーナ ニット", 90000), KNIT, CFG, BRANDS)
    assert quick_reject(L("ロロピアーナ カシミヤ ニット"), KNIT, CFG, BRANDS) is None


# ---------------- 外套 ----------------

def _coat(title, desc, price=30000, **kw):
    return _yahoo("c1", title, desc, price, cat=COAT, **kw)


CT = "ロロピアーナ カシミヤ100% チェスターコート 54 ネイビー"
CD = "肩幅50 身幅62 袖丈66 着丈100 カシミヤ100%"


def test_coat_size_ranges():
    assert _coat(CT, CD).verdict == "match"
    assert _coat(CT, "肩幅52 身幅65 カシミヤ100%").verdict == "match"
    assert _coat(CT, "肩幅53 身幅62 カシミヤ100%").verdict == "reject"
    assert _coat(CT, "肩幅50 身幅66 カシミヤ100%").verdict == "reject"
    assert _coat(CT, "肩幅50 身幅58 カシミヤ100%").verdict == "reject"   # 羊绒衫的身宽，外套不够
    assert _coat(CT, "肩幅50 胸囲 124 カシミヤ100%").verdict == "match"   # 胸囲÷2=62


def test_coat_soft_sleeve_and_length_only_warn():
    ev = _coat(CT, "肩幅50 身幅62 袖丈75 着丈110 カシミヤ100%")
    assert ev.verdict == "match" and any("袖长" in w for w in ev.warn) and not any("衣长" in w for w in ev.warn)


def test_coat_no_measure():
    ev = _coat(CT, "カシミヤ100%")
    assert ev.verdict == "confirm" and "无实测" in ev.confirm
    assert _coat("ロロピアーナ カシミヤ100% チェスターコート 52", "カシミヤ100%").verdict == "reject"
    assert _coat("無名 チェスターコート 54 XL", "カシミヤ100%").verdict == "reject"


def test_coat_price_cap():
    assert _coat(CT, CD, price=40000).verdict == "match"
    assert _coat(CT, CD, price=41000).verdict == "reject"
    assert _yahoo("k", "ロロピアーナ カシミヤ クルーネック ニット", "肩幅48 身幅59 カシミヤ100%", price=35000).verdict == "reject"


def test_coat_lining_ignored():
    for fab in ("表地 ウール100% 裏地 ポリエステル100%", "裏地：ポリエステル100%\n表地：ウール100%", "表地:ウール100%\n裏地\nキュプラ100%"):
        ev = _coat("ロロピアーナ チェスターコート 54", f"肩幅50 身幅62 {fab}")
        assert ev.verdict == "match", (fab, ev.reject)
    assert P.parse_composition("表地:ウール100% 裏地:ポリエステル100%").fibers == {"wool": 100}


def test_coat_wool_rules():
    d = "肩幅50 身幅62 "
    assert _coat("ゼニア チェスターコート", d + "ウール100%").verdict == "match"             # A 档品牌
    assert _coat("エンポリオアルマーニ チェスターコート", d + "ウール90% カシミヤ10%").verdict == "match"   # B 档
    assert _coat("ゼニア チェスターコート", d + "ウール85% ナイロン15%").verdict == "reject"
    assert _coat("ゼニア チェスターコート", d + "ウール92% ナイロン8%").verdict == "reject"      # 化纤 >5%
    assert _coat("ロロピアーナ ステンカラーコート", d + "キャメルヘア100%").verdict == "match"
    assert _coat("ロロピアーナ ステンカラーコート", d + "ビキューナ100%").vicuna


def test_coat_mill_fabric_not_brand():
    assert BRANDS.find("ロロピアーナ生地 チェスターコート") is None
    assert BRANDS.find("Zegna fabric coat") is None
    assert BRANDS.find("ゼニア チェスターコート").name == "Ermenegildo Zegna"
    ev = _coat("日本製 ロロピアーナ生地 チェスターコート 54", "肩幅50 身幅62 ウール100%")
    assert ev.verdict == "match" and ev.brand is None and ev.mill == "Loro Piana"
    assert _coat("Super150's チェスターコート", "肩幅50 身幅62 ウール100%").mill == "Super 1xx's"
    assert _coat("無名 チェスターコート", "肩幅50 身幅62 ウール100%").verdict == "reject"        # 无品牌无面料厂


@pytest.mark.parametrize("title,ok,kind", [
    ("ロロピアーナ チェスターコート", True, "チェスター"), ("ゼニア ステンカラーコート", True, "ステンカラー"),
    ("ブリオーニ バルマカーンコート", True, "バルマカーン"), ("ロロピアーナ ピーコート", False, ""),
    ("ゼニア ダブル コート", True, "ダブルコート"), ("ロロピアーナ カシミヤ コート", True, "コート"),
    ("ロロピアーナ ダウンコート", False, ""), ("バーバリー トレンチコート", False, ""), ("ゼニア レインコート", False, ""),
    ("ロロピアーナ モッズコート", False, ""), ("ブリオーニ ジャケット", True, "ショートジャケット"), ("ゼニア ブルゾン", True, "ブルゾン"), ("キートン スーツ ジャケット", False, ""), ("ブリオーニ カーディガン ニットジャケット", False, ""), ("ゼニア カシミヤ ベスト", False, ""),
    ("ロロピアーナ レディース コート", False, ""), ("ロロピアーナ キッズ コート", False, ""),
])
def test_coat_style(title, ok, kind):
    v = P.detect_style(title, "", COAT["style"], CFG["not_mens"])
    assert v.ok is ok and (not ok or v.kind == kind)


def test_coat_quick_reject_and_queries():
    assert quick_reject(Item("m", "1", "u", "ロロピアーナ生地 コート", 20000), COAT, CFG, BRANDS) is None
    assert quick_reject(Item("m", "1", "u", "ロロピアーナ ダウンコート", 20000), COAT, CFG, BRANDS)
    assert quick_reject(Item("m", "1", "u", "ロロピアーナ コート", 45000), COAT, CFG, BRANDS)
    assert {"ロロピアーナ コート", "カシミヤ100% コート メンズ", "ロロピアーナ生地 コート", "ゼニア生地 コート", "ビキューナ コート"} <= set(COAT["queries"])


# ---------------- 真实页面快照（离线） ----------------

FIX = Path(__file__).parent / "fixtures"


def test_yahoo_real_detail_page():
    import sites
    it = sites.yahoo_parse(sites.Page((FIX / "yahoo_e427655635.html").read_text(encoding="utf-8")), Item("yahoo_auction", "e427655635", "u"))
    assert "CRUCIANI" in it.title and it.price == 32800 and "未使用" in it.cond and it.end and not it.closed
    s = P.parse_sizes(it.desc)
    assert (s.shoulder, s.chest, s.sleeve, s.length) == (48, 59, 70, 72)
    assert P.parse_composition(it.desc).fibers == {"cashmere": 70, "silk": 30}
    ev = evaluate(it, KNIT, CFG, BRANDS)
    assert ev.verdict == "reject" and any("价格" in r for r in ev.reject)   # ¥32,800 > 3 万上限


def test_real_search_pages():
    import sites
    for fn, name in ((sites.paypay_parse_search, "paypay_search"), (sites.rakuma_parse_search, "rakuma_search")):
        r = fn(sites.Page((FIX / f"{name}.html").read_text(encoding="utf-8")))
        assert len(r) > 10 and all(i.id and i.title and i.price for i in r[:10])


def test_defect_disclaimer_hedge_ignored():
    assert P.detect_defects("着用に問題ない小さなシミ、傷毛玉などの見落としあるかもしれません。")[0] == []
    assert "シミ" in P.detect_defects("前身頃にシミがあります。")[0]


def test_cotton_only_mention_is_bad():
    c = P.parse_composition("ブルネロクチネリ コットン ニットポロシャツ")
    assert P.evaluate_material(c, "", "A").status == "bad"


def test_yahoo_search_fixture():
    import sites as S
    from pathlib import Path
    html = (Path(__file__).parent / "fixtures" / "yahoo_search.html").read_text(encoding="utf-8")
    page = S.Page(html)

    class F:
        def get(self, url):
            return page
    items = S.yahoo_search(F(), "x", 30000)
    assert len(items) >= 20 and all(i.id and i.title and i.price for i in items)
    assert any("レディース" in i.catg for i in items)


def test_size_table_rows():
    from match import evaluate
    table = "サイズ表\\n52 肩幅46 身幅56\\n54 肩幅47 身幅58\\n56 肩幅49 身幅60\\nカシミヤ100%"
    ev = _yahoo("t1", "ロロピアーナ カシミヤ クルーネック ニット", table)
    assert ev.verdict == "match" and ev.sizes.shoulder == 49
    ev = _yahoo("t2", "ロロピアーナ カシミヤ クルーネック ニット", "52 肩幅44 身幅52\\n54 肩幅45 身幅54\\nカシミヤ100%")
    assert ev.verdict == "reject"


def test_moth_licking_and_womens_brand():
    assert "虫食い" in P.detect_defects("背中に虫舐め跡があります。")[0]
    ev = _yahoo("w1", "レリアン カシミヤ100% コート", "肩幅50 身幅60 カシミヤ100%", cat=COAT)
    assert ev.verdict == "reject"


def test_image_before_link():
    import sites
    import notify
    from sites import Item
    it = sites.yahoo_parse(sites.Page((FIX / "yahoo_e427655635.html").read_text(encoding="utf-8")), Item("yahoo_auction", "e427655635", "u"))
    assert it.image.startswith("https://") and it.image.endswith(".jpg")
    h = notify._block_html(f"标题\n{notify.IMG}{it.image}\nhttps://x/item")
    assert h.index("<img") < h.index(">https://x/item<") and notify.IMG not in h


def test_cruciani_focus():
    t, d = "クルチアーニ シルクカシミヤ Vネック ニット 56 チャコール", "肩幅 50cm / 身幅 60cm / 袖丈 68cm / 着丈 71cm\n組成 シルク 30% カシミヤ 70%"
    ev = _yahoo("x1", t, d, price=19800)
    assert ev.focus == "CRUCIANI" and ev.instant
    assert _yahoo("x2", t, d, price=21000).focus == ""                      # 超 2 万
    assert _yahoo("x3", t, d.replace("身幅 60", "身幅 55"), price=15000).focus == ""   # 尺寸不符
    assert _yahoo("x4", t.replace("チャコール", "オレンジ"), d, price=15000).focus == ""  # 颜色不符
    assert _yahoo("x5", "ブリオーニ シルクカシミヤ Vネック ニット チャコール", d, price=15000).focus == ""  # 别的牌子


def test_dotted_separator_mercari_template():
    s = P.parse_sizes("サイズ:54 / 肩幅···44cm / 身幅···52cm / 袖丈･･･62cm / 着丈…70cm")
    assert (s.shoulder, s.chest, s.sleeve, s.length) == (44, 52, 62, 70)


def test_coat_category_takes_short_jackets_first():
    d = "肩幅 49cm / 身幅 60cm / 袖丈 65cm / 着丈 68cm\n表地 カシミヤ100% イタリア製"
    ev = _yahoo("j1", "ロロピアーナ カシミヤ100% ブルゾン ネイビー メンズ", d, price=30000, cat=COAT)
    assert ev.verdict == "match" and ev.style == "ブルゾン" and ev.short
    ev = _yahoo("j2", "ロロピアーナ カシミヤ ジャケット ネイビー メンズ", d, price=30000, cat=COAT)
    assert ev.verdict == "match" and ev.short
    ev = _yahoo("j3", "ロロピアーナ カシミヤ チェスターコート ネイビー", d.replace("着丈 68", "着丈 105"), price=30000, cat=COAT)
    assert ev.verdict == "match" and not ev.short
    assert _yahoo("j4", "ロロピアーナ カシミヤ スーツ ネイビー", d, price=30000, cat=COAT).verdict == "reject"   # 西装套装不要
    import notify
    rows = [{"price": 30000, "ev": {"focus": "", "short": False, "color_priority": True}}, {"price": 35000, "ev": {"focus": "", "short": True, "color_priority": False}}]
    assert sorted(rows, key=notify.sort_key)[0]["ev"]["short"]


def test_jacket_focus_length_and_color():
    d = "肩幅 49cm / 身幅 60cm / 袖丈 65cm / 着丈 70cm\n表地 カシミヤ100%"
    ev = _yahoo("f1", "ロロピアーナ カシミヤ ジャケット ネイビー", d, price=30000, cat=COAT)
    assert ev.focus == "夹克 衣长69–72" and ev.instant and ev.short
    assert _yahoo("f2", "ロロピアーナ カシミヤ ジャケット ネイビー", d.replace("着丈 70", "着丈 78"), price=30000, cat=COAT).focus == ""
    assert _yahoo("f3", "ロロピアーナ カシミヤ ジャケット キャメル", d, price=30000, cat=COAT).focus == ""
    assert _yahoo("f4", "ロロピアーナ カシミヤ ジャケット グレー", d, price=30000, cat=COAT).focus == ""        # 浅灰不算
    assert _yahoo("f5", "ロロピアーナ カシミヤ ジャケット チャコール", d, price=30000, cat=COAT).focus
    assert _yahoo("f6", "ロロピアーナ カシミヤ チェスターコート 黒", d, price=30000, cat=COAT).focus == ""  # 大衣款不算


def test_no_tailored_jackets():
    d = "肩幅 49cm / 身幅 60cm / 袖丈 65cm / 着丈 70cm\n表地 カシミヤ100%"
    for t in ("ロロピアーナ カシミヤ テーラードジャケット ネイビー", "ゼニア カシミヤ ジャケット 2B ネイビー", "ゼニア生地 ジャケット AB7 紺"):
        assert any("西装夹克" in r for r in _yahoo("t", t, d, price=30000, cat=COAT).reject), t
    ev = _yahoo("t4", "ロロピアーナ カシミヤ ジャケット ネイビー", d + "\nノッチドラペル 2つボタン 背抜き", price=30000, cat=COAT)
    assert any("西装版型（正文）" in r for r in ev.reject)
    assert _yahoo("t5", "ロロピアーナ カシミヤ ブルゾン ネイビー", d, price=30000, cat=COAT).verdict == "match"
    assert _yahoo("t6", "ロロピアーナ カシミヤ ピークドラペル チェスターコート ネイビー", d.replace("着丈 70", "着丈 105"), price=30000, cat=COAT).verdict == "match"


def test_no_lapel_cut_short_coats():
    d = "肩幅 50cm / 身幅 60cm / 袖丈 65cm / 着丈 78cm\n表地 カシミヤ100%"
    assert any("P大衣" in r for r in _yahoo("p1", "ロロピアーナ カシミヤ Pコート ネイビー", d, price=30000, cat=COAT).reject)
    assert any("短款西装版型" in r for r in _yahoo("p2", "ロロピアーナ カシミヤ チェスターコート ネイビー", d, price=30000, cat=COAT).reject)
    assert any("西装版型（正文）" in r for r in _yahoo("p3", "ロロピアーナ カシミヤ ショートコート ネイビー", d + "\nダブルブレスト", price=30000, cat=COAT).reject)
    assert _yahoo("p4", "ロロピアーナ カシミヤ チェスターコート ネイビー", d.replace("着丈 78", "着丈 100"), price=30000, cat=COAT).verdict == "match"   # 长款不动
    assert _yahoo("p5", "ロロピアーナ カシミヤ ブルゾン ネイビー", d, price=30000, cat=COAT).verdict == "match"


def test_coat_kind_from_title_before_category():
    st = COAT["style"]
    assert P.detect_style("イヴサンローラン ダッフルコート L", "ジャケット/アウター ダッフルコート", st, CFG["not_mens"]).kind == "ダッフル"
    assert P.detect_style("ゼニア カシミヤ100% ステンカラーコート", "ジャケット/アウター ステンカラーコート", st, CFG["not_mens"]).kind == "ステンカラー"
    assert not P.detect_style("ロロピアーナ カシミヤ テーラードジャケット 3つボタン", "メンズ ジャケット ブルゾン", st, CFG["not_mens"]).ok


def test_long_coat_title_not_short_from_category():
    st = COAT["style"]
    assert P.detect_style("CANALI ロングコート カシミヤ混 ネイビー", "ジャケット/アウター", st, CFG["not_mens"]).kind == "コート"
    d = "肩幅 50cm / 身幅 60cm / 袖丈 65cm / 着丈 90cm\n表地 カシミヤ100%"
    assert not _yahoo("h1", "ロロピアーナ カシミヤ ハーフコート ネイビー", d, price=30000, cat=COAT).short


def test_blocked_seller_horiuchi():
    from match import quick_reject
    it = Item("yahoo_auction", "p1", "u", "KITON キトン メンズニットポロシャツ ネイビー 56サイズ", 16811)
    it.seller, it.seller_id = "堀内", "5MZQUH579wGXcMjdwgPAMVLDyfE5z"
    assert "堀内" in quick_reject(it, KNIT, CFG, BRANDS)
    ev = _yahoo("p2", "クルチアーニ シルクカシミヤ Vネック ニット 56 チャコール", "肩幅 50cm / 身幅 60cm / 袖丈 68cm\\nシルク 30% カシミヤ 70%", price=15000)
    assert ev.verdict == "match"
    it2 = Item("yahoo_auction", "p3", "u", "クルチアーニ シルクカシミヤ Vネック ニット 56 チャコール", 15000,
               desc="肩幅 50cm / 身幅 60cm / 袖丈 68cm\nシルク 30% カシミヤ 70%", cond="目立った傷や汚れなし", end=datetime.now() + timedelta(days=2))
    it2.seller = "堀内"   # 只知道显示名也能挡住
    assert any("卖家黑名单" in r for r in evaluate(it2, KNIT, CFG, BRANDS).reject)


def test_yahoo_seller_parsed():
    import sites
    it = sites.yahoo_parse(sites.Page((FIX / "yahoo_e427655635.html").read_text(encoding="utf-8")), Item("yahoo_auction", "e427655635", "u"))
    assert it.seller == "gimmicks" and it.seller_id == "B8FfSqBDEoy2JgZ6BkaLsrddkpEMM"


def test_defect_not_cancelled_by_later_disclaimer_on_same_line():
    import parse as P
    t = "【状態】・表面に薄汚れがございます。 ・表面に小穴がございます。 その他に目立ったダメージはなく、問題なくご使用いただける商品です。 ※あくまでも中古品ですので掲載写真や記載内容をご確認いただき、ご理解の上ご購入ください。"
    assert "穴あき" in P.detect_defects(t)[0]
