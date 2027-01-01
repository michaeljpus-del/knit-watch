from datetime import datetime

import pytest

import main as M
import match
import parse as P
from sites import Item

CFG = M.load_cfg()
CAT = next(c for c in CFG["categories"] if c["name"] == "goggle")


def ev(title, desc="", cond="新品、未使用", price=18000):
    it = Item("mercari", "m1", "https://x/m1", title, price, desc=desc, cond=cond)
    return match.evaluate(it, CAT, CFG, P.BrandMatcher(CFG["brands"]), datetime(2027, 1, 1, 12))


@pytest.mark.parametrize("title,desc,verdict", [
    ("【新品】OAKLEY LINE MINER L - BLACK - PRIZM SAPPHIRE IRIDIUM", "", "match"),
    ("24-25OAKLEY FLIGHT DECK L カラー:MATTE BLACK レンズ:PRIZM 24K IRIDIUM オークリー", "", "match"),
    ("オークリー ゴーグル フライトデッキ PRIZM", "ストラップ：ブラック", "match"),
    ("オークリー ゴーグル フライトデッキ PRIZM", "", "confirm"),                                  # 没写颜色
    ("OAKLEY Fall Line L Prizm Snow Black Iridium", "", "confirm"),                            # 黑的是镜片，不是镜带
    ("【新品】OAKLEY LINE MINER L - WHITE - PRIZM ROSE GOLD IRIDIUM", "", "reject"),
    ("OAKLEY LINE MINER L MATTE BLACK PRIZM", "ストラップ：ホワイト", "reject"),                    # 黑框白带
    ("OAKLEY LINE MINER L MATTE BLACK", "", "reject"),                                         # 没写 PRIZM
    ("OAKLEY LINE MINER PRO L用LENS/Prizm Clear/", "", "reject"),                               # 只有镜片
    ("オークリー ゴーグル 交換レンズ ラインマイナー L 互換レンズ PRIZM black", "", "reject"),
    ("OAKLEY SUTRO LITE PRIZM サングラス ブラック ゴーグル", "", "reject"),
    ("OAKLEY Line Miner Youth PRIZM BLACK ゴーグル", "", "reject"),
    ("OAKLEY Flight Deck L FPB/PSIri 新品", "PRIZM", "match"),                                   # 配色缩写
    ("OAKLEY Flight Deck M MW/ PIIriレンズ 新品", "PRIZM", "reject"),
    ("オークリー ラインマイナー L PRIZM 24K IRIDIUM レンズ 新品", "", "reject"),                     # 只有镜片
    ("【新品】OAKLEY LINE MINER M - BLACK - PRIZM SAGE GOLD IRIDIUM", "", "match"),
    ("新品OAKLEY スノーボードゴーグル PRIZMレンズ", "新品です。キッズ用です! カラー: ブラック", "reject"),
    ("OAKLEY LINE MINER L ゴーグル PRIZM", "・ベルトカラー: ブラック / ホワイトアイコン", "match"),
    ("OAKLEY LINE MINER L ゴーグル PRIZM", "・ベルトカラー: ブラック/グレー / 薄いグレーアイコン", "confirm"),
    ("OAKLEY LINE MINER L ゴーグル PRIZM", "■ストラップ色:ヘザード グレンシュ ブラック", "confirm"),
    ("OAKLEY Flight Path L 7110-23 ゴーグル", "◆フレームカラー Matte Black ◆レンズカラー :Prizm Dark Grey", "match"),
    ("OAKLEY LINEMINER M プリズム 新品タグ付き", "LINE MINER M MATTE BLACK / PRIZM GARNET 2027", "match"),
    ("OAKLEY FLIGHT DECK MDB/PDGrey 新品", "FLIGHT DECK M DARK BRUSH/Prizm Snow Dark Grey", "reject"),
    ("オークリー ラインマイナー L PRIZM Garnet 晴れ〜降雪時 対応", "型番 101-643-040 AOO7070LS-00002000", "reject"),
    ("OAKLEY LINE MINER L ゴーグル PRIZM", "・ベルトカラー: グレー / ブラックロゴ", "reject"),
    ("OAKLEY LINE MINER L MATTE BLACK PRIZM", "2回使用しました", "reject"),
])
def test_goggle_rules(title, desc, verdict):
    e = ev(title, desc)
    assert e.verdict == verdict, (e.reject, e.confirm)


def test_goggle_must_be_new_and_deal_is_instant():
    t = "OAKLEY FLIGHT TRACKER L MATTE BLACK PRIZM GARNET ゴーグル"
    assert ev(t, cond="未使用に近い").verdict == "reject"
    assert ev(t, price=12990).instant and not ev(t, price=20000).instant


def test_goggle_email_block_has_no_clothing_lines():
    e = ev("OAKLEY FLIGHT TRACKER L MATTE BLACK PRIZM GARNET ゴーグル")
    info = {"ev": e.dump(), "price": 18000, "buy_now": None, "end_time": None, "title": "t", "url": "u"}
    txt = M.notify.format_item(info, datetime(2027, 1, 1), "Mercari")
    assert "型号 Flight Tracker L" in txt and "成分" not in txt and "肩" not in txt
