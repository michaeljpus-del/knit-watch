"""离线测试整条流程：假平台 → 入库 → 即时提醒 / 日报 / 降价 / 结束提醒 / 封锁 / 合并邮件。不联网。"""
from datetime import timedelta

import pytest

import main as M
from sites import Item


class FakeSite:
    def __init__(self):
        self.items, self.detail_calls = {}, 0

    def search(self, f, q, cap):  # 查询词 k / c 对应 id 前缀
        return [Item("yahoo_auction", i, f"https://x/{i}", d.title, d.price) for i, d in self.items.items() if i.startswith(q)]

    def detail(self, f, it):
        self.detail_calls += 1
        return self.items[it.id]


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    cfg = M.load_cfg()
    monkeypatch.setattr(M, "ROOT", tmp_path)
    site = FakeSite()
    monkeypatch.setattr(M, "SITES", {"yahoo_auction": {"label": "雅虎拍卖", "search": site.search, "detail": site.detail}})
    monkeypatch.setattr(M, "in_quiet_hours", lambda cfg, now=None: False)
    sent = []
    monkeypatch.setattr(M.notify, "send_email", lambda s, t, h: sent.append((s, t)) or True)
    cfg["categories"][0]["queries"], cfg["categories"][1]["queries"] = ["k"], ["c"]
    cfg["categories"] = cfg["categories"][:2]  # 这些流程测试只用羊绒衫/外套
    cfg["fetch"]["delay_seconds"] = [0, 0]
    cfg["schedule"]["digest_hour"] = 99  # 这些测试里日报只由显式调用 M.digest 触发，不受测试运行时刻影响
    return site, sent, cfg, tmp_path


def _d(id_, title, price, desc="肩幅48 身幅59 袖丈66 着丈70 カシミヤ70% シルク30%", hours=48):
    return Item("yahoo_auction", id_, f"https://x/{id_}", title, price, desc=desc, cond="目立った傷や汚れなし", end=M.now_jst() + timedelta(hours=hours))


def _scan(cfg, dry=False):
    M.scan(cfg, dry)


def test_flow(env):
    site, sent, cfg, root = env
    site.items["k1"] = _d("k1", "クルチアーニ シルクカシミヤ クルーネック ニット 56 ネイビー", 25000)       # 普通 → 日报
    site.items["k2"] = _d("k2", "ロロピアーナ ベビーカシミヤ クルーネック ニット 54", 25000)              # 稀有 → 即时
    site.items["k3"] = _d("k3", "クルチアーニ ニット 56", 20000, "肩幅53 身幅60 カシミヤ100%")          # 排除
    _scan(cfg)
    assert len(sent) == 1 and "Loro Piana" in sent[0][1] and "Cruciani" not in sent[0][1]

    calls = site.detail_calls  # 第二轮：详情页走缓存，不重复抓；无新事件
    _scan(cfg)
    assert site.detail_calls == calls and len(sent) == 1

    M.digest(cfg)  # 日报：只有 k1
    assert len(sent) == 2 and "Cruciani" in sent[1][1] and "肩宽 53" not in sent[1][1]
    M.digest(cfg)  # 没有新东西也发一封「今天没有新的」，让你知道监视还在跑
    assert len(sent) == 3 and "今天没有新的" in sent[2][1]

    site.items["k1"].price = 22000  # 降价 ≥10%（仍高于 CRUCIANI 重点线 2 万）
    _scan(cfg)
    M.digest(cfg)
    assert "¥25,000→¥22,000" in sent[-1][1]

    site.items["k1"].end = M.now_jst() + timedelta(hours=2)  # 结束前 3 小时提醒
    db = M.DB(root / "data" / "knitwatch.db")
    db.update("yahoo_auction", "k1", fetched_at="2000-01-01T00:00:00")  # 让缓存过期
    db.conn.close()
    n = len(sent)
    _scan(cfg)
    assert len(sent) == n + 1 and "3 小时内结束" in sent[-1][1]


def test_combined_email_knit_block_before_coat_block(env):
    site, sent, cfg, root = env
    site.items["c1"] = _d("c1", "ロロピアーナ カシミヤ100% チェスターコート 54", 35000, "肩幅50 身幅62 袖丈66 着丈100 カシミヤ100%")
    site.items["c2"] = _d("c2", "ゼニア カシミヤ100% ステンカラーコート 54", 38000, "カシミヤ100%")                      # 外套：要确认
    site.items["k1"] = _d("k1", "クルチアーニ シルクカシミヤ クルーネック ニット 56 ネイビー", 25000)
    site.items["k2"] = _d("k2", "ゼニア カシミヤ100% クルーネック ニット XL", 22000, "カシミヤ100%")                      # 羊绒衫：要确认
    _scan(cfg)
    assert sent == []  # 都不是划算/稀有 → 不即时
    M.digest(cfg)
    assert len(sent) == 1  # 只有一封
    subj, text = sent[0]
    assert "羊绒衫 符合 1／要确认 1" in subj and "外套 符合 1／要确认 1" in subj
    pos = [text.index(x) for x in ("羊绒衫 · ✅ 符合", "羊绒衫 · ❓ 要确认", "外套 · ✅ 符合", "外套 · ❓ 要确认")]
    assert pos == sorted(pos)
    assert text.index("Cruciani") < text.index("Loro Piana") and text.index("クルチアーニ") < text.index("ロロピアーナ カシミヤ100% チェスター")


def test_blocked_platform_alert(env):
    site, sent, cfg, root = env

    def boom(f, q, cap):
        raise M.SiteBlocked("HTTP 429")

    M.SITES["yahoo_auction"]["search"] = boom
    _scan(cfg)
    assert len(sent) == 1 and "429" in sent[0][1]
    _scan(cfg)  # 冷却中，不再请求、不再通知
    assert len(sent) == 1


def test_dry_run_writes_nothing(env, capsys):
    site, sent, cfg, root = env
    site.items["k1"] = _d("k1", "クルチアーニ シルクカシミヤ クルーネック ニット 56", 20000)
    _scan(cfg, dry=True)
    assert sent == [] and not (root / "data" / "knitwatch.db").exists()
    assert "羊绒衫 · ✅ 符合（1）" in capsys.readouterr().out


def test_db_threads_do_not_corrupt_reads(tmp_path):
    """四个平台并行读写同一个连接：曾经因为在锁外 fetchall 而随机崩溃。"""
    import json
    from concurrent.futures import ThreadPoolExecutor
    db = M.DB(tmp_path / "t.db")
    blob = json.dumps({"x": "あ" * 2000}, ensure_ascii=False)

    def work(p):
        for i in range(300):
            db.upsert({"platform": p, "id": str(i), "item_json": blob, "verdict": "reject"})
            row = db.get(p, str(i))
            assert json.loads(row["item_json"])["x"].startswith("あ")
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(work, ["a", "b", "c", "d"]))


def test_item_from_json_bad_cache_is_refetched():
    import pytest as _p
    with _p.raises((ValueError, TypeError)):
        M.item_from_json("")


def test_digest_uses_finish_time(env, monkeypatch):
    """21:5x 开始、22:0x 跑完的那一轮要发日报；而且空的日子也发一封。"""
    from datetime import datetime
    site, sent, cfg, root = env
    cfg["schedule"]["digest_hour"] = 22
    times = iter([datetime(2026, 12, 22, 21, 53), datetime(2026, 12, 22, 22, 9)] + [datetime(2026, 12, 22, 22, 9)] * 50)
    monkeypatch.setattr(M, "now_jst", lambda: next(times))
    _scan(cfg)
    assert len(sent) == 1 and "今日汇总 12/22" in sent[0][0] and "今天没有新的" in sent[0][1]


def test_detail_budget_goes_to_new_items_first(env):
    """详情页额度有限时：新商品先看，已排除的旧商品缓存 14 天不重抓。"""
    site, sent, cfg, root = env
    site.items["k1"] = _d("k1", "クルチアーニ カシミヤ クルーネック ニット 52", 25000, desc="肩幅40 身幅50 カシミヤ100%")  # 尺寸不合 → 排除
    _scan(cfg)
    db = M.DB(root / "data" / "knitwatch.db")
    db.update("yahoo_auction", "k1", fetched_at=(M.now_jst() - timedelta(days=3)).isoformat(timespec="seconds"))
    db.conn.close()
    cfg["fetch"]["max_details_per_platform"] = 1
    site.items["k2"] = _d("k2", "クルチアーニ シルクカシミヤ クルーネック ニット 52", 25000)
    calls = site.detail_calls
    _scan(cfg)
    assert site.detail_calls == calls + 1  # 只抓了新的 k2；k1 用缓存
    db = M.DB(root / "data" / "knitwatch.db")
    assert db.get("yahoo_auction", "k2")["verdict"] == "match"


def test_block_cooldown_doubles_when_blocked_again(env, monkeypatch):
    from datetime import datetime
    site, sent, cfg, root = env
    M.SITES["yahoo_auction"]["search"] = lambda f, q, cap: (_ for _ in ()).throw(M.SiteBlocked("HTTP 403"))
    t = [datetime(2026, 12, 27, 10)]
    monkeypatch.setattr(M, "now_jst", lambda: t[0])
    _scan(cfg)
    assert "12-27 14:00" in sent[-1][1]          # 第一次停 4 小时
    t[0] = datetime(2026, 12, 27, 14, 30)
    _scan(cfg)
    assert "12-27 22:30" in sent[-1][1]          # 48 小时内再被拦截：8 小时


def test_query_split_rotates(env, monkeypatch):
    from datetime import datetime
    site, sent, cfg, root = env
    asked = []
    M.SITES["yahoo_auction"]["search"] = lambda f, q, cap: asked.append(q) or []
    cfg["categories"][0]["queries"], cfg["categories"][1]["queries"] = ["a", "b", "c"], ["d"]
    cfg["fetch"]["query_split"] = {"yahoo_auction": 2}
    for h in (10, 11):
        monkeypatch.setattr(M, "now_jst", lambda h=h: datetime(2026, 12, 27, h))
        _scan(cfg)
    assert sorted(asked) == ["a", "b", "c", "d"] and len(asked) == 4
