"""四个平台。只发 GET（Mercari 走 mercapi 的只读搜索/详情），不登录、不提交表单、不绕过封锁。"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup
from mercapi import Mercapi
from mercapi.requests import SearchRequestData

from parse import normalize, parse_condition

log = logging.getLogger("knitwatch")


class SiteBlocked(Exception):
    """403 / 429 / 验证码。调用方要停掉该平台，不要重试或绕过。"""


@dataclass
class Item:
    """一件商品：搜索结果只填前几项，详情页再补全。"""
    platform: str
    id: str
    url: str
    title: str = ""
    price: int | None = None
    buy_now: int | None = None
    end: datetime | None = None
    cond: str | None = None
    desc: str = ""
    attrs: str = ""       # 属性表（尺码/颜色/状态…）纯文本
    catg: str = ""        # 分类
    brand: str = ""
    closed: bool = False
    overseas: bool = False
    image: str = ""      # 主图 URL（邮件里放在链接前）
    seller: str = ""     # 卖家显示名
    seller_id: str = ""  # 卖家账号 ID（黑名单优先按它匹配）


def yen(s) -> int | None:
    m = re.search(r"(\d[\d,]*)", str(s).replace("，", ",")) if s is not None else None
    return int(m.group(1).replace(",", "")) if m else None


def rx(pat: str, text: str, flags: int = 0) -> str | None:
    m = re.search(pat, text, flags)
    return m.group(1) if m else None


def between(text: str, starts: list[str], ends: list[str], n: int = 6000) -> str:
    for s in starts:
        if (i := text.find(s)) >= 0:
            chunk = text[i + len(s): i + len(s) + n]
            return chunk[:min([j for e in ends if (j := chunk.find(e)) > 0] or [len(chunk)])]
    return ""


def _walk(o):
    stack = [o]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            yield o
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)


def find_dict(obj, need: set[str]) -> dict | None:
    """在嵌套 JSON 里找第一个同时含有 need 这些键的 dict。"""
    return next((o for o in _walk(obj) if need <= set(o)), None)


def jp_datetime(text: str) -> datetime | None:
    m = re.search(r"(?:(\d{4})[./年])?\s*(\d{1,2})[./月]\s*(\d{1,2})日?\s*(?:[（(][^）)]{1,3}[）)])?\s*(\d{1,2})[:時]\s*(\d{1,2})分?", text)
    if not m:
        return None
    now = datetime.now()
    try:
        dt = datetime(int(m.group(1) or now.year), *(int(g) for g in m.groups()[1:]))
    except ValueError:
        return None
    return dt.replace(year=dt.year + 1) if not m.group(1) and (now - dt).days > 300 else dt


class Page:
    def __init__(self, html: str):
        self.html, self.soup = html, BeautifulSoup(html, "html.parser")
        s = self.soup.find("script", id="__NEXT_DATA__")
        try:
            self.next_data = json.loads(s.string) if s and s.string else None
        except ValueError:
            self.next_data = None
        self.ld = []
        for s in self.soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(s.string or "")
                self.ld += [x for x in (d if isinstance(d, list) else [d]) if isinstance(x, dict)]
            except ValueError:
                pass
        for t in self.soup(["script", "style", "noscript", "svg", "template"]):
            t.decompose()
        self.text = normalize(self.soup.get_text("\n"))

    def meta(self, prop: str) -> str:
        el = self.soup.find("meta", attrs={"property": prop}) or self.soup.find("meta", attrs={"name": prop})
        return (el.get("content") or "").strip() if el else ""

    def select(self, selectors: list[str]) -> str:
        for sel in selectors:
            txt = "\n".join(e.get_text("\n") for e in self.soup.select(sel)).strip()
            if len(txt) > 10:
                return txt
        return ""


_BLOCK = re.compile(r"captcha|ロボットではありません|ロボットでない|認証してください|unusual traffic|access denied|request blocked|アクセスが制限|不正なアクセス|too many requests|しばらく時間をおいて", re.I)


class Fetcher:
    """一个平台一个实例；同一平台两次请求间隔 ≥ delay_seconds[0]（随机抖动）。"""

    def __init__(self, cfg: dict, platform: str):
        self.cfg, self.platform, self.requests, self._last = cfg["fetch"], platform, 0, 0.0
        self.client = httpx.Client(headers={"User-Agent": self.cfg["user_agent"], "Accept-Language": "ja-JP,ja;q=0.9,en;q=0.6"},
                                   timeout=self.cfg["timeout_seconds"], follow_redirects=True)

    def wait(self) -> None:
        lo, hi = self.cfg["delay_seconds"]
        time.sleep(max(0.0, self._last + random.uniform(lo, hi) - time.monotonic()))
        self._last, self.requests = time.monotonic(), self.requests + 1

    def get(self, url: str) -> Page | None:
        """404 → None；403/429/验证码 → SiteBlocked。"""
        self.wait()
        r = self.client.get(url)
        head = r.text[:4000]
        title = rx(r"<title[^>]*>(.*?)</title>", head, re.I | re.S) or ""
        if r.status_code in (403, 429) or _BLOCK.search(title + (head if len(r.text) < 30000 else "")):
            raise SiteBlocked(f"HTTP {r.status_code} / 疑似验证码 @ {url}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return Page(r.text)

    def close(self) -> None:
        self.client.close()


def _sold(text: str) -> bool:
    return bool(re.search(r"売り切れ|SOLD OUT|終了しました", text[:3000], re.I))


# ---------------------------------------------------------------------------
# 雅虎拍卖：服务端渲染，httpx 即可
# ---------------------------------------------------------------------------

def yahoo_search(f: Fetcher, q: str, cap: int) -> list[Item]:
    k = quote(q)
    page = f.get(f"https://auctions.yahoo.co.jp/search/search?p={k}&va={k}&exflg=1&b=1&n=100&s1=new&o1=d&aucmaxprice={cap}")
    rows = next((o["items"] for o in _walk(page.next_data or {})
                 if isinstance(o.get("items"), list) and o["items"] and "auctionId" in o["items"][0]), [])
    out = []
    for r in rows:
        it = Item("yahoo_auction", r["auctionId"], SITES["yahoo_auction"]["url"] % r["auctionId"], r.get("title", ""), r.get("price"))
        it.buy_now = r.get("buyNowPrice") or None
        it.end = datetime.fromisoformat(r["endTime"]).replace(tzinfo=None) if r.get("endTime") else None
        it.catg = " ".join(c.get("name", "") for c in r.get("categoryPath") or [])  # 含「レディースファッション」等
        s = r.get("seller") or {}
        it.seller, it.seller_id = s.get("displayName") or "", s.get("userId") or ""
        out.append(it)
    if not out:
        log.warning("[yahoo_auction] 搜索页没解析到商品（页面结构可能变了）：%s", q)
    return out


def yahoo_detail(f: Fetcher, it: Item) -> Item:
    p = f.get(it.url)
    if p is None:
        it.closed = True
        return it
    return yahoo_parse(p, it)


def yahoo_parse(p: Page, it: Item) -> Item:
    """详情页是 Next.js：数据在 __NEXT_DATA__ …/item/detail/item（descriptionHtml 才是完整说明）。"""
    d = find_dict(p.next_data, {"descriptionHtml"}) or {}
    it.title = d.get("title") or re.sub(r"\s*-\s*(Yahoo!オークション|ヤフオク!).*$", "", p.meta("og:title"))
    it.price = yen(d.get("price"))
    it.buy_now = yen(d.get("bidorbuy") or d.get("taxinBidorbuy")) or None
    it.desc = normalize(d.get("descriptionHtml") or "")
    cond = d.get("conditionName") or ""
    it.cond = "新品、未使用" if cond == "未使用" else parse_condition(cond)
    it.attrs = f"商品の状態 {cond}"
    it.catg = " ".join(c.get("name", "") for c in (d.get("category") or {}).get("path", []))
    if e := d.get("endTime"):
        it.end = datetime.fromisoformat(e).replace(tzinfo=None)  # +09:00 = JST
    s = d.get("seller") or {}
    it.seller, it.seller_id = s.get("displayName") or it.seller, s.get("aucUserId") or it.seller_id
    img = d.get("img") or d.get("images") or []
    it.image = (img[0].get("image") or img[0].get("url") or "") if img and isinstance(img[0], dict) else p.meta("og:image")
    it.closed = d.get("status", "open") != "open"
    return it


# ---------------------------------------------------------------------------
# Yahoo!フリマ（PayPay）：先 __NEXT_DATA__ JSON，再 DOM
# ---------------------------------------------------------------------------

def paypay_search(f: Fetcher, q: str, cap: int) -> list[Item]:
    out = paypay_parse_search(f.get(f"https://paypayfleamarket.yahoo.co.jp/search/{quote(q)}?open=1&maxPrice={cap}&sort=openTime&order=desc"))
    if not out:
        log.warning("[paypay] 搜索页没解析到商品：%s", q)
    return out


def paypay_parse_search(page: Page | None) -> list[Item]:
    out: dict[str, Item] = {}
    if page is None:  # 没有结果时 PayPay 返回 404
        return []
    for o in _walk(page.next_data):  # 先 JSON
        if "id" in o and "price" in o and ("title" in o or "name" in o) and str(o.get("itemStatus", "OPEN")).upper() in ("OPEN", "ON_SALE", ""):
            iid = str(o["id"])
            out[iid] = Item("paypay", iid, SITES["paypay"]["url"] % iid, o.get("title") or o.get("name") or "", yen(o["price"]))
    if not out:  # 再 DOM
        for a in page.soup.select("a[href*='/item/']"):
            iid, txt, img = rx(r"/item/([A-Za-z0-9]+)", a["href"]), a.get_text(" ", strip=True), a.find("img")
            if iid and not re.search(r"SOLD|売り切れ", txt, re.I):
                out[iid] = Item("paypay", iid, SITES["paypay"]["url"] % iid, (img.get("alt") if img else "") or txt, yen(rx(r"([\d,]+)\s*円", txt)))
    return list(out.values())


def paypay_detail(f: Fetcher, it: Item) -> Item:
    p = f.get(it.url)
    if p is None:
        it.closed = True
        return it
    d = find_dict(p.next_data, {"description", "price"}) or {}
    b = d.get("brand") or {}
    c = d.get("condition") or d.get("itemCondition") or ""
    it.title = d.get("title") or d.get("name") or re.sub(r"\s*[-|]\s*Yahoo!フリマ.*$", "", p.meta("og:title"))
    it.desc = normalize(d.get("description") or p.select(["[class*='ItemText']", "[class*='Description']", "#itemDescription"]))
    it.price = yen(d.get("price")) or yen(rx(r"([\d,]+)\s*円", p.text))
    it.brand = b.get("name", "") if isinstance(b, dict) else str(b)
    it.attrs = between(p.text, ["商品の情報", "商品情報"], ["配送", "出品者"], 1500)
    it.cond = parse_condition(c.get("name", "") if isinstance(c, dict) else str(c)) or parse_condition(it.attrs) or parse_condition(p.text)
    it.image = p.meta("og:image")
    s = d.get("seller") or d.get("user") or {}
    if isinstance(s, dict):
        it.seller, it.seller_id = str(s.get("name") or s.get("nickname") or s.get("displayName") or ""), str(s.get("id") or s.get("userId") or "")
    it.closed = str(d.get("status") or d.get("itemStatus") or "OPEN").upper() not in ("OPEN", "ON_SALE") or _sold(p.text)
    return it


# ---------------------------------------------------------------------------
# Rakuma：服务端渲染 HTML
# ---------------------------------------------------------------------------

def rakuma_search(f: Fetcher, q: str, cap: int) -> list[Item]:
    return rakuma_parse_search(f.get(f"https://fril.jp/s?query={quote(q)}&max={cap}&transaction=selling&sort=created_at&order=desc"))


def rakuma_parse_search(page: Page) -> list[Item]:
    out: dict[str, Item] = {}
    for a in page.soup.find_all("a", href=re.compile(SITES["rakuma"]["id"])):
        iid = rx(SITES["rakuma"]["id"], a["href"])
        box = a.find_parent(class_="item-box") or a.parent
        txt, img = box.get_text(" ", strip=True), a.find("img")
        name = box.select_one("[class*='item-name'], [class*='item_name']")
        title = (name.get_text(" ", strip=True) if name else "") or (img.get("alt") if img else "") or re.sub(r"の商品詳細ページへのリンク$", "", a.get("title", "")) or a.get_text(" ", strip=True)
        if re.search(r"SOLD|売り切れ", txt, re.I):
            continue
        it = out.setdefault(iid, Item("rakuma", iid, SITES["rakuma"]["url"] % iid))
        it.title, it.price = max(it.title, title, key=len), it.price or yen(rx(r"[¥￥]\s*([\d,]+)|([\d,]+)\s*円", txt))
    return [i for i in out.values() if i.title]


def rakuma_detail(f: Fetcher, it: Item) -> Item:
    p = f.get(it.url)
    if p is None:
        it.closed = True
        return it
    j = next((x for x in p.ld if x.get("@type") == "Product"), {})
    offers = j.get("offers") or {}
    offers = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
    b = j.get("brand") or {}
    it.title = j.get("name") or p.meta("og:title")
    it.desc = normalize(max(j.get("description", ""), p.select([".item__description", "[class*='description']"]), key=len))
    it.price = yen(offers.get("price")) or yen(rx(r"[¥￥]\s*([\d,]+)", p.text))
    it.brand = b.get("name", "") if isinstance(b, dict) else str(b)
    it.attrs = p.select([".item__details", "table[class*='item']", "[class*='item-info']"]) or between(p.text, ["商品の情報", "カテゴリ"], ["配送料", "コメント"], 1500)
    it.cond = parse_condition(it.attrs) or parse_condition(p.text)
    it.catg = between(p.text, ["カテゴリ"], ["ブランド", "サイズ"], 120)
    it.image = p.meta("og:image") or (j.get("image")[0] if isinstance(j.get("image"), list) and j.get("image") else j.get("image") or "")
    it.closed = "OutOfStock" in str(offers.get("availability")) or "SoldOut" in str(offers.get("availability")) or _sold(p.text)
    return it


# ---------------------------------------------------------------------------
# Mercari：mercapi（异步，包一层 asyncio.run）。403/429 → SiteBlocked
# ---------------------------------------------------------------------------

def _mercari(f: Fetcher, job):
    async def guard(r: httpx.Response) -> None:
        if r.status_code in (403, 429):
            raise SiteBlocked(f"HTTP {r.status_code} @ {r.url}")

    async def run():
        async with httpx.AsyncClient(headers={"User-Agent": f.cfg["user_agent"]}, timeout=f.cfg["timeout_seconds"], event_hooks={"response": [guard]}) as c:
            return await job(Mercapi(httpx_client=c))

    f.wait()
    return asyncio.run(run())


def mercari_search(f: Fetcher, q: str, cap: int) -> list[Item]:
    S = SearchRequestData

    async def job(m: Mercapi):
        r = await m.search(q, price_max=cap, status=[S.Status.STATUS_ON_SALE], sort_by=S.SortBy.SORT_CREATED_TIME)
        return [Item("mercari", i.id_, SITES["mercari"]["url"] % i.id_, i.name, i.price) for i in r.items if "on_sale" in str(i.status).lower() and re.fullmatch(r"m\d+", i.id_)]  # Shops 商品 mercapi 读不了详情，跳过
    return _mercari(f, job)


def mercari_detail(f: Fetcher, it: Item) -> Item:
    x = _mercari(f, lambda m: m.item(it.id))
    if x is None:
        it.closed = True
        return it
    it.title, it.price, it.desc = x.name, x.price, normalize(x.description)
    it.cond = parse_condition(x.item_condition.name)
    it.attrs = "色 " + " ".join(c.name for c in x.colors)
    it.catg = x.item_category.name
    it.image = (x.photos or x.thumbnails or [""])[0]
    if x.seller:
        it.seller, it.seller_id = x.seller.name or "", str(x.seller.id_)
    it.closed = "on_sale" not in str(x.status).lower()
    it.overseas = "海外" in str(getattr(x.shipping_from_area, "name", ""))
    return it


SITES = {
    "yahoo_auction": dict(label="雅虎拍卖", search=yahoo_search, detail=yahoo_detail,
                          id=r"auctions\.yahoo\.co\.jp/jp/auction/([a-zA-Z]?\d{6,})", url="https://auctions.yahoo.co.jp/jp/auction/%s"),
    "mercari": dict(label="Mercari", search=mercari_search, detail=mercari_detail, id=r"mercari\.com/item/(m\d+)", url="https://jp.mercari.com/item/%s"),
    "paypay": dict(label="Yahoo!フリマ", search=paypay_search, detail=paypay_detail,
                   id=r"paypayfleamarket\.yahoo\.co\.jp/item/([A-Za-z0-9]+)", url="https://paypayfleamarket.yahoo.co.jp/item/%s"),
    "rakuma": dict(label="Rakuma", search=rakuma_search, detail=rakuma_detail, id=r"item\.fril\.jp/([0-9a-f]{16,})", url="https://item.fril.jp/%s"),
}
