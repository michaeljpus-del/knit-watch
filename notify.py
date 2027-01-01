"""通知格式化 + Resend 邮件（只发给你自己）。一封邮件：先羊绒衫（符合→要确认），再外套（符合→要确认）。"""
from __future__ import annotations

import html
import re
import logging
import os
from datetime import datetime

import httpx

log = logging.getLogger("knitwatch")


def _yen(v) -> str:
    return f"¥{v:,}" if v else "¥?"


def format_item(info: dict, now: datetime, label: str, kind: str = "new", extra: dict | None = None) -> str:
    """info：items 表一行（dict），ev_json 已展开到 info['ev']。label=平台名。"""
    ev, extra = info["ev"], extra or {}
    star = " ★" if ev["color_priority"] else ""
    head = f"✅ 符合{star}" if ev["verdict"] == "match" else f"❓ 要确认（{'／'.join(ev['confirm'])}）{star}"
    tags = [f"🎯 重点：{ev['focus']}"] if ev.get("focus") else []
    tags += ["🔸短款"] if ev.get("short") else []
    tags += ["🦙 骆马毛"] if ev["vicuna"] else ["💎 稀有"] if ev["rare"] else []
    tags += ["💰 特别划算"] * ev["deal"]
    tags += [f"📉 降价 {_yen(extra.get('old'))}→{_yen(extra.get('new'))}"] * (kind == "drop")
    tags += ["⏰ 3 小时内结束（只提醒，不出价）"] * (kind == "ending")
    price = _yen(info["price"]) + (f"（即决 {_yen(info['buy_now'])}）" if info["buy_now"] and info["buy_now"] != info["price"] else "")
    bits = [price]
    if info["end_time"]:
        h = (datetime.fromisoformat(info["end_time"]) - now).total_seconds() / 3600
        bits.append("已结束" if h <= 0 else f"剩余 {h:.0f} 小时" if h < 48 else f"剩余 {h / 24:.0f} 天")
    bits.append(ev["cond"] or "状态不明")
    lines = [
        f"{head} | {ev['brand'] or '其他'} | {ev['material']} {ev['style']} | {label}" + (f"  {' '.join(tags)}" if tags else ""),
        " | ".join(bits),
        *([ev["spec"]] if ev.get("spec") else [
            ev["sizes_short"] + (f"｜标签 {ev['label_size']}" if ev["label_size"] else ""),
            f"成分：{ev['composition']}" + (f"｜面料：{ev['mill']}" if ev["mill"] else ""),
            f"颜色：{ev['color']}{' ★' if ev['color_priority'] else ''}",
        ]),
        "；".join(ev["warn"]) or "⚠ 无",
        info["title"],
    ]
    if info.get("image"):
        lines.append(IMG + info["image"])
    lines.append(info["url"])
    return "\n".join(lines)


def sort_key(info: dict):
    return (0 if info["ev"].get("focus") else 1, 0 if info["ev"].get("short") else 1, 0 if info["ev"]["color_priority"] else 1, info["price"] or 10**9)


def build_message(sections: list[tuple[str, list[str]]], footer: str = "") -> tuple[str, str]:
    """sections：[(标题, [块…])]，按给定顺序，空段跳过。返回 (纯文本, HTML)。"""
    txt, htm = [], []
    for title, blocks in sections:
        if blocks:
            txt.append(f"===== {title}（{len(blocks)}）=====\n\n" + "\n\n".join(blocks))
            htm.append(f"<h3 style='margin:18px 0 8px'>{html.escape(title)}（{len(blocks)}）</h3>" + "".join(_block_html(b) for b in blocks))
    if footer:
        txt.append(footer)
        htm.append(f"<p style='color:#888;font-size:12px'>{html.escape(footer)}</p>")
    return "\n\n".join(txt), "<div style='font-family:-apple-system,Helvetica,sans-serif'>" + "".join(htm) + "</div>"


IMG = "🖼 "  # 块里以此开头的行 = 主图 URL；HTML 里显示成图片（点图片也能打开商品）


def _block_html(block: str) -> str:
    *lines, url = block.split("\n")
    u = html.escape(url)
    imgs = [x[len(IMG):] for x in lines if x.startswith(IMG + "http")]
    lines = [x for x in lines if not x.startswith(IMG + "http")]
    pic = "".join(f"<a href='{u}'><img src='{html.escape(i)}' alt='' style='display:block;max-width:260px;max-height:260px;border-radius:6px;margin:8px 0'></a>" for i in imgs[:1])
    return ("<div style='border:1px solid #ddd;border-radius:8px;padding:10px 12px;margin:8px 0;line-height:1.5'>"
            + "<br>".join(html.escape(x) for x in lines) + pic + f"<a href='{u}'>{u}</a></div>")


def send_email(subject: str, text: str, html_body: str) -> bool:
    key, sender, to = (os.environ.get(k) for k in ("RESEND_API_KEY", "NOTIFY_FROM", "NOTIFY_TO"))
    if not (key and sender and to):
        log.error("缺少 RESEND_API_KEY / NOTIFY_TO（GitHub 仓库 Settings → Secrets），邮件未发送")
        return False
    try:
        r = httpx.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"}, timeout=30,
                       json={"from": sender, "to": [a.strip() for a in to.split(",")], "subject": subject, "text": text, "html": html_body})
    except httpx.HTTPError as e:
        log.error("Resend 请求失败：%s", _mask(str(e)))
        return False
    if r.status_code >= 300:
        log.error("Resend 返回 %s：%s", r.status_code, _mask(r.text[:300]))  # 仓库公开，日志里不留邮箱
        return False
    log.info("邮件已发送：%s", subject)
    return True


def _mask(s: str) -> str:
    return re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "***@***", s)
