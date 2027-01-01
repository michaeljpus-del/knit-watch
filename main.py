"""knit-watch 入口（只读监视，从不登录/出价/购买/留言）。

  uv run python main.py scan [--dry-run]   # 扫描一轮（launchd 每小时）；dry-run 只在终端打印
  uv run python main.py digest             # 发当天汇总（launchd 每天 22:00）
  uv run python main.py check URL [URL…]   # 只检查指定商品（支持 yahoo:e123456789）
  uv run python main.py test-email
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import logging
import random
import re
import sys
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

import notify
import parse as P
from db import DB, iso, parse_dt
from match import Eval, evaluate, quick_reject
from sites import SITES, Fetcher, Item, SiteBlocked

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("knitwatch")
FOOT = "knit-watch：只读监视，从不登录/出价/购买/留言。"


def now_jst() -> datetime:
    """商品时间（结束时间等）一律按日本时间、不带时区保存。"""
    return datetime.now(ZoneInfo("Asia/Tokyo")).replace(tzinfo=None)


def load_cfg() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def in_quiet_hours(cfg: dict, now_local: datetime | None = None) -> bool:
    start, end = cfg["schedule"]["quiet_hours"]
    h = (now_local or now_jst()).hour  # 全部按日本时间
    return (start <= h or h < end) if start > end else (start <= h < end)


def item_to_json(it: Item) -> str:
    return json.dumps(asdict(it), ensure_ascii=False, default=lambda d: d.isoformat())


def item_from_json(s: str) -> Item:
    x = json.loads(s)
    x["end"] = parse_dt(x["end"])
    return Item(**x)


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------

def scan(cfg: dict, dry: bool, only: list[str] | None = None, max_queries: int | None = None) -> None:
    db = DB(":memory:" if dry else ROOT / "data" / "knitwatch.db")
    brands, now = P.BrandMatcher(cfg["brands"]), now_jst()
    cats = {c["name"]: c for c in cfg["categories"]}
    queries = [(c["name"], q) for c in cfg["categories"] for q in c["queries"]]
    if max_queries:
        queries = queries[:max_queries]
    results: list[tuple[Item, Eval]] = []
    stats: Counter = Counter()

    def run_platform(platform: str, site: dict) -> None:  # 每个平台一个线程；同一网站内部仍按 3–6 秒间隔
        if not cfg["platforms"].get(platform) or (only and platform not in only):
            return
        until = parse_dt(db.get_meta(f"blocked_until:{platform}"))
        if until and until > now:
            log.warning("[%s] 封锁冷却中，%s 前跳过", platform, until)
            return
        f, seen, details = Fetcher(cfg, platform), {}, 0
        try:
            split = cfg["fetch"].get("query_split", {}).get(platform, 1)  # 搜索量大的平台每轮只跑一部分查询，轮流覆盖，减轻对网站的压力
            mine = [x for n, x in enumerate(queries) if n % split == now.hour % split]
            order = random.sample(mine, len(mine))
            for cname, q in order:
                try:
                    for it in site["search"](f, q, cats[cname]["price_max"]):
                        seen.setdefault(it.id, (cats[cname], it))
                except SiteBlocked:
                    raise
                except Exception as e:  # 单个查询失败不影响其它
                    log.warning("[%s] 搜索「%s」失败：%s", platform, q, e)
            log.info("[%s] %d 个查询，%d 个不重复商品", platform, len(mine), len(seen))

            # 详情页每轮有上限：先看从没见过的商品（羊绒衫在前），再刷新旧缓存，免得新上架的一直排不上
            rows = {i: db.get(platform, i) for i in seen}
            corder = {c["name"]: c.get("detail_order", n) for n, c in enumerate(cfg["categories"])}
            for cat, it in sorted(seen.values(), key=lambda x: (rows[x[1].id] is not None, corder[x[0]["name"]])):
                row = rows[it.id]
                if row is None and (why := quick_reject(it, cat, cfg, brands)):
                    stats[f"初筛：{why.split('¥')[0]}"] += 1
                    continue
                if row and row["closed"]:
                    continue
                # 已排除的商品（尺寸/面料/款式不会变，价格每轮从搜索结果更新）缓存更久，把详情页额度留给新商品
                ttl = cfg["fetch"]["detail_cache_hours"] * (cfg["fetch"].get("reject_cache_factor", 1) if row and row["verdict"] == "reject" else 1)
                fresh = row and row["fetched_at"] and row["item_json"] and now - parse_dt(row["fetched_at"]) < timedelta(hours=ttl)
                try:
                    cached = item_from_json(row["item_json"]) if fresh else None  # 用缓存的详情，只刷新价格
                except (ValueError, TypeError, KeyError):
                    log.warning("[%s] %s 缓存损坏，重新抓详情", platform, it.id)
                    cached = None
                if cached:
                    cached.price, cached.buy_now = it.price if it.price is not None else cached.price, it.buy_now or cached.buy_now
                    cached.seller, cached.seller_id = it.seller or cached.seller, it.seller_id or cached.seller_id
                    it, fetched = cached, row["fetched_at"]
                elif details < cfg["fetch"]["max_details_per_platform"]:
                    price, buy_now = it.price, it.buy_now
                    try:
                        it = site["detail"](f, it)
                    except SiteBlocked:
                        raise
                    except Exception as e:
                        log.warning("[%s] 详情页失败 %s：%s", platform, it.url, e)
                        continue
                    it.price, it.buy_now = it.price if it.price is not None else price, it.buy_now or buy_now
                    details, fetched = details + 1, iso(now)
                else:
                    stats["本轮详情页已达上限，下轮再看"] += 1
                    continue
                ev = evaluate(it, cat, cfg, brands, now)
                if not dry:
                    record(db, cfg, it, cat["name"], ev, row, fetched, now)
                if ev.verdict == "reject":
                    stats[ev.reject[0].split("（")[0]] += 1
                results.append((it, ev))
        except SiteBlocked as e:
            log.error("[%s] 被拦截，停止该平台：%s", platform, e)
            # 暂停时长：第一次 block_cooldown_hours，48 小时内再次被拦截就翻倍（最长 block_cooldown_max_hours）
            last = parse_dt(db.get_meta(f"last_block:{platform}"))
            n = int(db.get_meta(f"block_streak:{platform}") or 0) + 1 if last and now - last < timedelta(hours=48) else 1
            hours = min(cfg["fetch"]["block_cooldown_hours"] * 2 ** (n - 1), cfg["fetch"].get("block_cooldown_max_hours", 24))
            until = now + timedelta(hours=hours)
            if not dry:
                db.set_meta(f"last_block:{platform}", iso(now))
                db.set_meta(f"block_streak:{platform}", str(n))
                db.set_meta(f"blocked_until:{platform}", iso(until))
                db.add_event(None, None, "alert", True, {"text": f"⛔ {site['label']} 返回 403/429/验证码，已暂停该平台到 {until:%m-%d %H:%M}（日本时间）。没有尝试绕过。\n{e}"}, now)
        finally:
            f.close()
        log.info("[%s] 共请求 %d 次（详情页 %d）", platform, f.requests, details)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda kv: run_platform(*kv), SITES.items()))

    if dry:
        return print_dry_run(cfg, results, stats, now)
    for row in db.ending_soon(now, cfg["schedule"]["ending_reminder_hours"]):  # 结束前提醒（雅虎拍卖「符合」）
        db.add_event(row["platform"], row["id"], "ending", True, {}, now)
        db.update(row["platform"], row["id"], ending_reminded=1)
    if n := db.close_ended(now):
        log.info("%d 个拍卖已结束，标记 closed", n)
    if in_quiet_hours(cfg):
        log.info("静默时段，即时提醒延后")
    else:
        send_events(db, cfg, instant=True, now=now)
    # 每天 digest_hour 点之后的第一轮顺带发汇总（GitHub Actions 只需一个每小时任务）
    end = now_jst()  # 用跑完时的时间判断：一轮要十几分钟，GitHub 定时又常推迟，21:5x 开始的那轮跑完已过 22 点
    today = f"{end:%Y-%m-%d}"
    if end.hour >= cfg["schedule"]["digest_hour"] and db.get_meta("last_digest") != today:
        db.set_meta("last_digest", today)
        digest(cfg)


def record(db: DB, cfg: dict, it: Item, cat: str, ev: Eval, row, fetched: str, now: datetime) -> None:
    """入库；新商品 → new 事件，已通知过且降价 ≥ price_drop_pct → drop 事件。"""
    db.upsert({"platform": it.platform, "id": it.id, "cat": cat, "url": it.url, "title": it.title, "price": it.price, "buy_now": it.buy_now,
               "verdict": ev.verdict, "ev_json": json.dumps(ev.dump(), ensure_ascii=False), "item_json": item_to_json(it), "fetched_at": fetched,
               "first_seen": iso(now), "end_time": iso(it.end), "closed": int(it.closed)})
    if it.closed or ev.verdict == "reject":
        return
    if not (row and row["notified"]):
        db.add_event(it.platform, it.id, "new", ev.instant, {}, now)
        db.update(it.platform, it.id, notified=1, notified_price=it.price)
        log.info("新%s：%s %s ¥%s", "【即时】" if ev.instant else "", it.platform, it.title[:40], it.price)
    elif (old := row["notified_price"]) and it.price and it.price <= old * (1 - cfg["schedule"]["price_drop_pct"] / 100):
        db.add_event(it.platform, it.id, "drop", ev.instant, {"old": old, "new": it.price}, now)
        db.update(it.platform, it.id, notified_price=it.price)
        log.info("降价：%s ¥%s→¥%s", it.title[:40], old, it.price)


# ---------------------------------------------------------------------------
# 邮件：一封里先羊绒衫（符合→要确认），再外套（符合→要确认）
# ---------------------------------------------------------------------------

def _info(row) -> dict:
    image = json.loads(row["item_json"] or "{}").get("image", "") if "item_json" in row.keys() else ""
    return dict(row) | {"ev": json.loads(row["ev_json"]), "image": image}


def cat_sections(cfg: dict, items: list[tuple[dict, str, dict]], now: datetime) -> tuple[list, list[str]]:
    """items：[(info, kind, payload)]。返回 (sections, 各品类计数文字)；品类顺序 = config 里的顺序。"""
    secs, counts = [], []
    for c in cfg["categories"]:
        mine = sorted((x for x in items if x[0]["cat"] == c["name"]), key=lambda x: notify.sort_key(x[0]))
        blk = lambda match: [notify.format_item(i, now, SITES[i["platform"]]["label"], k, p) for i, k, p in mine if (i["ev"]["verdict"] == "match") == match]
        m, cf = blk(True), blk(False)
        secs += [(f"{c['emoji']} {c['label']} · ✅ 符合", m), (f"{c['emoji']} {c['label']} · ❓ 要确认", cf)]
        counts.append(f"{c['label']} 符合 {len(m)}／要确认 {len(cf)}")
    return secs, counts


def collect(db: DB, events, now: datetime):
    items, alerts, seen = [], [], set()
    for e in events:
        if e["kind"] == "alert":
            alerts.append(json.loads(e["payload"])["text"])
            continue
        row = db.get(e["platform"], e["item_id"])
        key = (e["platform"], e["item_id"], e["kind"])
        if row is None or row["closed"] or row["verdict"] == "reject" or key in seen or (row["end_time"] and parse_dt(row["end_time"]) <= now):
            continue
        seen.add(key)
        items.append((_info(row), e["kind"], json.loads(e["payload"] or "{}")))
    return items, alerts, [e["id"] for e in events]


def send_events(db: DB, cfg: dict, instant: bool, now: datetime, ending_secs: list | None = None, footer: str = FOOT, title: str = "即时", always: bool = False) -> None:
    """即时提醒 / 日报共用：把待发事件合成一封邮件。"""
    events = db.pending(instant=instant)
    items, alerts, ids = collect(db, events, now)
    secs, counts = cat_sections(cfg, items, now)
    secs = [("⚠ 平台提醒", alerts)] + secs + (ending_secs or [])
    if not any(b for _, b in secs):
        if not always:
            return db.mark_sent(ids, now) if ids else None
        secs = [("今天没有新的符合/要确认商品", ["监视正常运行中；有新商品会在这里汇总。"])]
    text, body = notify.build_message(secs, footer)
    focus = sorted({i["ev"].get("focus") for i, _, _ in items} - {None, ""})
    subj = f"{cfg['notify']['subject_prefix']} " + "".join(f"🎯{x} " for x in focus) + f"{title}：" + "｜".join(counts)
    if n := sum(k == "ending" for _, k, _ in items):
        subj += f"｜⏰即将结束 {n}"
    subj += " 🦙" * any(i["ev"]["vicuna"] for i, _, _ in items)
    if notify.send_email(subj, text, body):
        db.mark_sent(ids, now)


def digest(cfg: dict, dry: bool = False) -> None:
    db, now = DB(ROOT / "data" / "knitwatch.db"), now_jst()
    db.close_ended(now)
    ending = [notify.format_item(_info(r), now, SITES[r["platform"]]["label"]) for r in db.ending_before(now, now + timedelta(hours=14))]
    footer = f"过去 24 小时已即时提醒 {db.sent_count(now - timedelta(hours=24), True)} 条。{FOOT}"
    if dry:
        items, _, _ = collect(db, db.pending(instant=False), now)
        secs, counts = cat_sections(cfg, items, now)
        print(f"今日汇总 {now:%m/%d}：" + "｜".join(counts) + "\n\n" + notify.build_message(secs + [("⏰ 今晚至明早结束的拍卖", ending)], footer)[0])
        return
    send_events(db, cfg, instant=False, now=now, ending_secs=[("⏰ 今晚至明早结束的拍卖", ending)], footer=footer, title=f"今日汇总 {now:%m/%d}", always=True)
    log.info("今日汇总已处理")


# ---------------------------------------------------------------------------
# dry-run / check
# ---------------------------------------------------------------------------

def print_dry_run(cfg: dict, results: list[tuple[Item, Eval]], stats: Counter, now: datetime) -> None:
    keep = [(it, ev) for it, ev in results if ev.verdict != "reject"]
    items = [({"platform": it.platform, "cat": ev.cat, "title": it.title, "url": it.url, "price": it.price, "buy_now": it.buy_now,
               "end_time": iso(it.end), "ev": ev.dump()}, "new", {}) for it, ev in keep]
    secs, counts = cat_sections(cfg, items, now)
    print(f"\n{'=' * 70}\nDRY RUN {now:%Y-%m-%d %H:%M} JST —— 不写数据库、不发通知\n{'=' * 70}\n" + "｜".join(counts))
    print(notify.build_message(secs)[0] or "（无）")
    print(f"\n其中会「立即提醒」的：{sum(ev.instant for _, ev in keep)} 条；其余进 22:00 汇总。")
    print(f"\n===== 排除（详情页看过的）=====")
    for it, ev in (r for r in results if r[1].verdict == "reject"):
        print(f"- [{SITES[it.platform]['label']}] {it.title[:50]} ¥{it.price} → {'；'.join(ev.reject)}\n    {ev.sizes.short()}｜{ev.composition[:60]}｜{it.url}")
    print("\n===== 排除原因统计 =====")
    for k, v in stats.most_common():
        print(f"{v:5d}  {k}")


def check(cfg: dict, urls: list[str]) -> None:
    brands, now = P.BrandMatcher(cfg["brands"]), now_jst()
    for url in urls:
        url = SITES["yahoo_auction"]["url"] % url[6:] if url.startswith("yahoo:") else url
        hit = next(((n, m.group(1)) for n, s in SITES.items() if (m := re.search(s["id"], url))), None)
        if not hit:
            print(f"不认识的链接：{url}")
            continue
        platform, iid = hit
        f = Fetcher(cfg, platform)
        try:
            it = SITES[platform]["detail"](f, Item(platform, iid, url))
        except SiteBlocked as e:
            print(f"被拦截：{e}")
            continue
        finally:
            f.close()
        evs = [evaluate(it, c, cfg, brands, now) for c in cfg["categories"]]
        ev = next((e for e in evs if not any(r.startswith("款式") for r in e.reject)), evs[0])  # 款式对得上的那个品类
        info = {"platform": platform, "cat": ev.cat, "title": it.title, "url": url, "price": it.price, "buy_now": it.buy_now, "end_time": iso(it.end), "ev": ev.dump(), "image": it.image}
        print("-" * 70 + "\n" + notify.format_item(info, now, SITES[platform]["label"]))
        print(f"→ 品类：{ev.cat}｜结论：{ev.verdict}\n  排除原因：{'；'.join(ev.reject)}\n  要确认：{'；'.join(ev.confirm)}")
        print(f"  尺寸组：{ev.sizes.groups}｜状态：{'已结束' if it.closed else '在售'}｜结束：{it.end}｜即时提醒：{ev.instant}｜正文 {len(it.desc)} 字")


def main() -> None:
    ap = argparse.ArgumentParser(description="二手高端针织/外套监视器（只读）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--platform", action="append", choices=list(SITES))
    s.add_argument("--max-queries", type=int, help="只跑前 N 个搜索词（测试用）")
    s.add_argument("-v", "--verbose", action="store_true")
    sub.add_parser("digest").add_argument("--dry-run", action="store_true")
    sub.add_parser("check").add_argument("urls", nargs="+")
    sub.add_parser("test-email")
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "data").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = TimedRotatingFileHandler(ROOT / "logs" / "knitwatch.log", when="midnight", backupCount=30, encoding="utf-8")  # 按天滚动，留 30 天
    sh = logging.StreamHandler(sys.stderr)
    sh.setLevel(logging.DEBUG if getattr(args, "verbose", False) else logging.INFO)
    log.setLevel(logging.DEBUG)
    for h in (fh, sh):
        h.setFormatter(fmt)
        log.addHandler(h)
    cfg = load_cfg()

    lock = open(ROOT / "data" / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return log.warning("上一轮还在运行，跳过")

    if args.cmd == "scan":
        scan(cfg, args.dry_run, args.platform, args.max_queries)
    elif args.cmd == "digest":
        digest(cfg, args.dry_run)
    elif args.cmd == "check":
        check(cfg, args.urls)
    else:
        ok = notify.send_email(f"{cfg['notify']['subject_prefix']} 测试邮件", "knit-watch 邮件通道正常。", "<p>knit-watch 邮件通道正常。</p>")
        print("已发送" if ok else "发送失败，看 logs/knitwatch.log")


if __name__ == "__main__":
    main()
