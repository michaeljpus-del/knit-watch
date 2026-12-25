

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
