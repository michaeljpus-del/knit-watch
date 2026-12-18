# knit-watch：二手高端羊绒衫 / 外套监视器

每小时搜索一次 **雅虎拍卖 / Mercari / Yahoo!フリマ / Rakuma**，按尺寸、面料、款式、品牌筛选男士针织和大衣，用 Resend 发邮件。程序跑在 **GitHub Actions** 上，不需要开着任何电脑，运行时也不调用 AI。

**只读**：不登录、不出价、不购买、不点赞、不留言。遇到 403、429 或验证码就暂停该平台 12 小时，并发邮件告诉你，**不会尝试绕过**。

## 通知（每次只发一封：上面羊绒衫，下面外套）

| 什么 | 什么时候 |
|---|---|
| 💰 特别划算 / 💎 稀有（骆马毛、Wish、Baby Cashmere…） | 发现后立即发 |
| 其他「符合」「要确认」、降价 ≥10% | 每天 22:00（日本时间）后汇总发一封 |
| ⏰ 雅虎拍卖「符合」商品结束前 3 小时 | 立即发（只提醒，不出价） |
| 静默 23:00–8:00 | 即时提醒攒到 8 点后发；22:00 的汇总会列出「今晚至明早结束的拍卖」 |

## 怎么改条件

在 GitHub 网页上打开 **`config.yaml`** → 点铅笔图标编辑 → Commit。下一轮（每小时）自动生效。

- `categories` → `knit`（羊绒衫）/ `coat`（外套）：各自的尺寸、价格上限、「特别划算」阈值、搜索词、款式
- `condition.worst_allowed`：可接受的最差成色
- `brands`：品牌和别名；`color`：颜色；`schedule`：汇总时间、静默时段

## 暂停 / 恢复 / 手动运行

仓库的 **Actions** 页面 → 左边选 **watch**：
- 暂停：右上角 `···` → **Disable workflow**；恢复：**Enable workflow**
- 立刻跑一次：**Run workflow**

## 看日志

Actions 页面 → 点某一次运行 → 底部 **Artifacts** 里的 `logs`（保留 7 天）。也可以直接点 **扫描** 那一步看输出。

## 本地调试（可选）

```bash
uv sync && uv run pytest                         # 测试（离线）
uv run python main.py scan --dry-run --max-queries 3   # 真实抓取，只打印，不写库不发信
uv run python main.py check https://jp.mercari.com/item/m123   # 只检查某一件
```

## 文件

```
config.yaml   所有条件        main.py   入口（scan / digest / check / test-email）
parse.py      尺寸/成分/款式解析   match.py  套规则：符合 / 要确认 / 排除
sites.py      四个平台（Mercari 用 mercapi）   db.py  SQLite（存在 Actions 缓存里）
notify.py     邮件格式 + Resend   .github/workflows/watch.yml  每小时运行
```
