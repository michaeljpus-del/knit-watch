

def test_unbranded_new_shop_jacket_rejected():
    """无牌全新「一枚限定 イタリア製 カシミヤ100%」网店货（同款多尺码）不推。"""
    import match as Mt, parse as Pp
    from datetime import datetime
    from sites import Item
    import main as M
    cfg = M.load_cfg()
    coat = next(c for c in cfg["categories"] if c["name"] == "coat")
    it = Item("yahoo_auction", "u1", "https://x/u1", "一枚限定 ジャケット イタリア製 カシミヤ100％ 肌触り極上 保温 立ち襟 アウター ジャンパー SIZE:XL", 25990,
              desc="肩幅49 胸囲124 袖丈61 着丈71 カシミヤ100% ダークグレー イタリア製", cond="新品、未使用")
    ev = Mt.evaluate(it, coat, cfg, Pp.BrandMatcher(cfg["brands"]), datetime(2026, 12, 25, 20))
    assert ev.verdict == "reject" and any("无牌全新" in r for r in ev.reject)


def test_paul_smith_lanvin_jacket_focus():
    import match as Mt, parse as Pp
    from datetime import datetime
    from sites import Item
    import main as M
    cfg = M.load_cfg()
    coat = next(c for c in cfg["categories"] if c["name"] == "coat")
    bm = Pp.BrandMatcher(cfg["brands"])
    for title in ["ポールスミス ウール ジップ ブルゾン ネイビー L", "ランバンコレクション カシミヤ ブルゾン 黒 50"]:
        it = Item("mercari", "m1", "https://x/m1", title, 28000,
                  desc="肩幅49 身幅60 袖丈64 着丈70 ウール90% カシミヤ10%", cond="目立った傷や汚れなし")
        ev = Mt.evaluate(it, coat, cfg, bm, datetime(2026, 12, 26, 12))
        assert ev.verdict == "match" and ev.focus == "Paul Smith／Lanvin 夹克" and ev.instant, (title, ev.reject, ev.confirm)


def test_favored_brand_unknown_material_goes_to_confirm():
    import match as Mt, parse as Pp
    from datetime import datetime
    from sites import Item
    import main as M
    cfg = M.load_cfg()
    coat = next(c for c in cfg["categories"] if c["name"] == "coat")
    it = Item("mercari", "m2", "https://x/m2", "ランバン ブルゾン ネイビー 50", 18000, desc="肩幅49 身幅60 袖丈64 着丈70", cond="目立った傷や汚れなし")
    ev = Mt.evaluate(it, coat, cfg, Pp.BrandMatcher(cfg["brands"]), datetime(2026, 12, 26, 12))
    assert ev.verdict == "confirm", ev.reject
