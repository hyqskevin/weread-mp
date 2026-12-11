# weread-mp

微信读书公众号采集引擎 —— 增量抓取公众号最新文章，按标签生成 Markdown 日报简报。

从 [we-mp-rss](https://github.com/rachelos/we-mp-rss) 的 `scripts/weread_*.py` 独立迁移而来，
去掉了对上游 Docker 容器 / SQLAlchemy 模型的依赖，改成自建 schema 的轻量 SQLite 引擎。

---

## 目录

- [能力](#能力)
- [快速开始](#快速开始)
- [配置](#配置)
- [连接微信读书](#连接微信读书)
- [通过 API 获取公众号信息](#通过-api-获取公众号信息)
- [脚本一览](#脚本一览)
- [专题流水线](#专题流水线)
- [定时任务](#定时任务)
- [数据模型](#数据模型)
- [踩坑记录](#踩坑记录)
- [安全](#安全)

---

## 能力

| 能力 | 说明 |
|---|---|
| 增量采集 | 拉取每个订阅号的最新一篇文章入库，默认只存标题+链接（快、低风控） |
| 标签聚合 | 按 `config.yaml` 里声明的标签圈定公众号集合，生成日报 |
| 窗口回退 | 24h 窗口为空时自动采集一次，仍为空则回退到更宽的窗口 |
| 自动续期 | `wr_rt` 长效凭据自动换新 `wr_skey`，无需重复扫码 |
| 链接修复 | 从内容页 HTML 提取真实 `mp.weixin.qq.com` 原文链接 |
| 专题抽取 | 对单个公众号做深度结构化（讲座/活动时间、地点、嘉宾、报名方式） |
| 本地检索 | 按关键词在已采文章库里打分检索 |
| 滚动留存 | 只保留近 N 天文章，自动 VACUUM |

---

## 快速开始

### 1. 装依赖

```bash
git clone https://github.com/hyqskevin/weread-mp.git
cd weread-mp

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

> **所有脚本都用 `./scripts/run.sh` 跑。** 它会探测一个装了 `requests`/`pyyaml`
> 的解释器（优先仓库内的 `.venv`），避免系统 python3 缺依赖报 ImportError。
> 也可以 `PYTHON_BIN=/path/to/python3 ./scripts/run.sh collect.py` 强制指定。

扫码登录需要 playwright（可选）：

```bash
.venv/bin/pip install playwright && .venv/bin/playwright install chromium
```

### 2. 写配置

```bash
cp config.example.yaml config.yaml
```

编辑 `config.yaml`，至少填好 `subscriptions`：

```yaml
subscriptions:
  科技:
    - 某某科技媒体
    - 某某开发者社区
  人文:
    - 某某读书
    - MP_WXS_1234567890     # 也可以直接写 ID，跳过名称解析
```

### 3. 扫码登录

```bash
./scripts/run.sh login.py
```

会弹出浏览器窗口，用微信扫码登录微信读书。凭据存到 `data/wx.lic`（权限 600）。
`wr_rt` 约 30 天有效，期间采集脚本会自动续期，不用重复扫。

### 4. 把公众号加进书架

**这一步得在微信读书里做** —— 采集只能读到书架里的号（原因见
[接口现状](#接口现状)）。在 App 或网页版把想订阅的公众号加进书架。

已经知道 `bookId` 或 `__biz` 的话可以让脚本代劳：

```bash
# 由微信文章链接里的 __biz 反查并订阅
./scripts/run.sh search.py --biz MTIzNDU2Nzg5 --sub

# 直接用 bookId 订阅
./scripts/run.sh search.py --sub MP_WXS_1234567890
```

### 5. 同步订阅列表

```bash
./scripts/run.sh sync.py --dry-run    # 先看解析结果
./scripts/run.sh sync.py              # 写库
```

### 6. 采集 + 出简报

```bash
./scripts/run.sh collect.py           # 增量采集
./scripts/run.sh report.py --tag 人文  # 生成日报
./scripts/run.sh status.py            # 状态总览
```

日报写到 `reports/<标签>_daily_<YYYY-MM-DD>.md`，格式是微信友好的 Markdown
（`**公众号名**` + `- [标题](链接)（MM-DD）`），可直接复制到微信预览。

---

## 配置

所有配置集中在仓库根的 `config.yaml`（**不入库**）。
`config.example.yaml` 是带完整注释的模板，也是默认值来源。

优先级：**环境变量 > `config.yaml` > `config.example.yaml` > 代码兜底**。

| 段 | 键 | 说明 | 默认 |
|---|---|---|---|
| `account` | `credentials` | 登录凭据文件路径 | `data/wx.lic` |
| | `browser_profile` | 扫码登录的浏览器 profile 目录 | `data/weread-chrome-profile` |
| | `browser_binary` | 浏览器可执行文件；留空自动探测 | `""` |
| | `login_probe_book_id` | 登录后做严格校验的公众号 bookId；留空跳过 | `""` |
| `storage` | `database` | SQLite 路径 | `data/weread_mp.db` |
| | `reports` | 日报输出目录 | `reports` |
| | `logs` | 日志目录 | `logs` |
| | `workdir` | 流水线中间产物目录 | `data/work` |
| `collect` | `interval_collect` | 增量采集间隔（秒） | `1.5` |
| | `interval_backfill` | 历史回补间隔 | `2.0` |
| | `interval_fixlink` | 补链接间隔 | `1.8` |
| | `search_count` | 单次搜索返回条数 | `20` |
| | `retain_days` | 文章保留天数 | `365` |
| | `fetch_content_by_default` | 采集时是否顺带抓正文 | `false` |
| `report` | `default_tag` | 不传 `--tag` 时用哪个标签 | `""` |
| | `window_days` | 默认统计窗口（天） | `1` |
| | `fallback_days` | 窗口为空时回退到多少天 | `2` |
| | `auto_collect` | 窗口为空时是否自动采集 | `true` |
| | `timezone` | 时区 | `Asia/Shanghai` |
| `subscriptions` | `<标签>: [名称...]` | 订阅列表，按标签分组 | `{}` |
| `profiles` | `<名字>: {...}` | 专题流水线配置 | `{}` |

路径支持 `~` 和相对仓库根的写法。

### 环境变量

| 变量 | 作用 |
|---|---|
| `WEREAD_MP_CONFIG` | 指定 `config.yaml` 的路径（多实例/测试用） |
| `WEREAD_MP_HOME` | 数据根目录（默认仓库根） |
| `WEREAD_MP_DB` | 覆盖数据库路径 |
| `WEREAD_MP_LIC` | 覆盖凭据文件路径 |
| `PYTHON_BIN` | 给 `run.sh` 指定解释器 |

---

## 连接微信读书

### 登录态分层

微信读书的 Cookie 分两层：

| Cookie | 有效期 | 作用 |
|---|---|---|
| `wr_skey` | 约 1-2 小时 | 短效会话键，请求接口时必须带 |
| `wr_rt` | 约 30 天 | 长效刷新令牌，用来换新的 `wr_skey` |
| `wr_vid` | 同 `wr_rt` | 用户标识 |

`weread_mp/client.py` 里的 `load_cookies()` 每次启动都会：

1. 读 `data/wx.lic` 拿 Cookie
2. 用 `/web/shelf/sync?userVid=&synckey=0` 验活
3. 失效就 `POST /web/login/renewal` 用 `wr_rt` 换新 `wr_skey`，最多重试 4 轮
4. 还是不行才报错让你重新扫码

所以正常情况下一个月扫一次码就够了。

### 扫码登录

```bash
./scripts/run.sh login.py
```

脚本用 playwright 开一个可见的浏览器窗口（独立 profile，不污染你的日常浏览器），
打开微信读书页面。你扫码登录后，脚本轮询窗口里的 `wr_*` Cookie，
拿到后用 `/api/mp/cover` + `/web/mp/content` 做**严格校验** ——
只有真的能取到文章正文才算成功，避免存进一个半废的凭据。

校验用的公众号由 `account.login_probe_book_id` 指定（任意一个书架里的号即可）。
留空则只检测 Cookie 存在，不做严格校验。

### 手动写凭据

不想用 playwright 的话，可以自己在浏览器登录微信读书，从 DevTools 复制 Cookie
字符串（至少含 `wr_rt`）写进 `data/wx.lic`：

```yaml
weread_data:
  cookie: "wr_rt=xxxxx; wr_skey=yyyyy; wr_vid=123456"
  vid: "123456"
```

记得 `chmod 600 data/wx.lic`。

### 续期的坑

`POST /web/login/renewal` 必须把 Cookie **注入 `requests.Session` 的 cookie jar**
（`domain=weread.qq.com`），只放在 `Cookie` 请求头里的话，服务端会按游客处理返回 `-2013`。

**`wr_rt` 是轮换式 refresh token —— 必须保存服务端返回的新值。**
续期时服务端签发新的 `wr_rt` 并**立即作废旧的**。`renew()` 无条件接受
服务端返回的 `wr_skey` / `wr_rt` / `wr_vid`，这是正确做法。

> 历史教训：曾误以为「不覆盖 `wr_rt` 更安全」，改成只保存 `wr_skey`。
> 结果每次续期都在消耗旧 token 却不保存新的，一轮之后 `wr_rt` 彻底作废，
> 只能重新扫码。**而且当时测不出来** —— `verify()` 靠的是 `wr_skey`（1-2h 有效），
> `wr_rt` 坏了要等 skey 过期才暴露。

续期失败时服务端会通过 `Set-Cookie` 把 `wr_skey` / `wr_vid` 清空（`Expires=1970`），
所以失败后只能重新扫码，不能靠旧 skey 硬撑。

### 错误码速查

| errCode | 含义 | 处理 |
|---|---|---|
| `-2010` | 用户不存在（没带 Cookie） | 检查凭据是否读对 |
| `-2012` | 登录超时（`wr_skey` 过期） | 续期；续期也失败则扫码 |
| `-2013` | 鉴权失败（`wr_rt` 已作废） | **必须重新扫码** |
| `-2003` | 文章已删除/下架 | 无解，别重试 |
| `-2041` | 业务层拒绝（登录态有效时） | 接口本身的问题，非鉴权 |
| `-2957` | reviewId 无效（拿 sn 哈希当 reviewId） | 该行无法回补链接 |

> 排查问题时**不要手动反复调 `renew()`** —— 每次调用都会消耗并轮换 `wr_rt`。
> 要测续期就走完整的 `load_cookies()` 流程，或用 `probe_rt()`（诊断用，同样消耗一次）。

---

## 通过 API 获取公众号信息

微信读书没有公开的公众号 API，下面这些是网页版在用的内部接口。
所有接口都在 `weread_mp/client.py` 的 `Weread` 类里封装好了，自动带 Cookie 和续期重试。

### 接口总览

| 接口 | 方法 | 用途 | 状态 |
|---|---|---|---|
| `/web/shelf/sync` | GET | 书架列表（**订阅号的来源**）、登录态验活 | ✅ 可用 |
| `/api/mp/cover` | GET | 某公众号最新一篇文章的元信息 | ✅ 可用 |
| `/web/mp/review/single` | GET | **单篇文章元信息（轻量，含 `doc_url` 原文链接）** | ✅ 可用 |
| `/web/mp/content` | GET | 文章内容页 HTML（正文、图片、原文链接都在这） | ✅ 可用 |
| `/mp/shelf/addToShelf` | POST | 把公众号加入书架 | ✅ 可用 |
| `/api/store/search` | GET | 按关键词搜索 | ❌ **已失效** |
| `/web/mp/articles` | GET | 历史推文翻页 | ❌ **已失效** |

### 接口现状

**2026-12 实测**，两个接口已经不能用了：

- `/api/store/search` 不再返回公众号条目，响应里只剩「电子书 / 书单 / 网络小说 / 待上架」
  四个分组（`results[].type` 分别是 1/7/2/3/5），`MP_WXS_` 出现 0 次。
  试过 `scope=16..20,0,1,100` 各种组合，都拿不到公众号。
- `/web/mp/articles` 对所有公众号一律返回 `{"errCode":-2041}`，
  换 Referer、换参数名（`maxIdx`/`count`/`synckey`/`page`/`mpId`）、换 UA、换域名都一样。

`articles` 的失效时间点可以从库里反推：**2026-11-04 之后**。
那天有 938 篇入库、覆盖到 1 月发布的老文章，是回补最后一次成功；
11-05 起每天入库的 `min(publish_time)` 都等于入库日期，即纯增量。

⚠️ 前端 JS 里**仍在调用** `/web/mp/articles`（有 `FETCH_MP_ARTICLES` 代码），
所以不是接口被删，是服务端主动返回 `-2041` —— 更像风控或灰度，值得隔段时间复测。

**`-2041` 不是鉴权问题**。错误码对照（实测）：

| 场景 | 返回 |
|---|---|
| 完全不带 Cookie | `-2010 用户不存在` |
| Cookie 失效（`wr_skey` 过期） | `-2012 登录超时` |
| `wr_rt` 已作废 | `-2013 鉴权失败` |
| **`articles`，登录态有效** | **`-2041`** |

`articles` 只在登录态有效时返回 `-2041`，失效时返回的是 `-2012`。
两者不同码，说明服务端认出了你的身份、但拒绝了这个操作 —— 典型的风控/灰度特征，
而不是权限或凭据问题。

影响：

- 「按名称搜号」走不通 → 改用**书架**作为订阅来源（`sync.py` 从书架按名称匹配）
- 「历史回补」走不通 → `backfill.py` 会明确报错退出，不假装「没有更多历史」。
  增量采集（`collect.py`）走 `/api/mp/cover`，**不受影响**。

如果哪天这两个接口恢复了，脚本里的逻辑都还在，改一下报错分支就能接着用。

### /web/mp/review/single —— 轻量元信息（推荐）

这个接口前端在用但没文档，是从 reader 页的 JS bundle 里挖出来的。
**只要有 `reviewId` 就能查单篇文章**，不依赖 `articles` 列表。

```
GET /web/mp/review/single?reviewId=MP_WXS_{fake}_{token}
```

```python
mp, reason = wr.review_single(review_id)
# mp = {
#   "title":    "文章标题",
#   "doc_url":  "https://mp.weixin.qq.com/s?__biz=...&sn=...",  ← 真实原文链接
#   "content":  "摘要文本（不是正文 HTML）",
#   "mp_name":  "公众号名",
#   "pic_url":  "封面图",
#   "avatar":   "头像",
#   "time":     1796867766,   # 发布时间戳
# }
# reason: "" | "err_-2003"（文章已删除/下架）| "err_xxx" | "no_mpInfo" | "not_json"
```

相比 `content()`（3-4 MB HTML）：

| | `review/single` | `content` |
|---|---|---|
| 响应大小 | ~2.5 KB | 3-4 MB |
| 原文链接 | 直接给 `doc_url` | 要解析 `msg_link` / `og:url` |
| 正文 HTML | ❌ 只有摘要 | ✅ 完整 |
| 海报图片 | ❌ | ✅ `data-src` |

**补链接优先用它**：`fix_links.py` 已改成三条路径 —— `review/single` → 内容页 → 短链推导。
需要正文或海报图时才用 `content()`。

实测（2026-12-10）：库内 2125 条有 `review_id` 的文章里，25 条缺链接，
用这个接口补齐 16 条；剩下 9 条返回 `err_-2003`（已被删除/下架），
其中 8 条有人工补录的镜像链接，1 条确实无链接。

### 怎么拿 bookId

公众号在微信读书里的标识是 `MP_WXS_<fakeid>`，fakeid 是数字。三条路：

**① 书架里读（推荐）**

```bash
./scripts/run.sh search.py --list
```

**② `__biz` 反查**

微信文章链接里有 `__biz` 参数，它就是 fakeid 的 base64 编码：

```
https://mp.weixin.qq.com/s?__biz=MTIzNDU2Nzg5&mid=2247727327&idx=1&sn=...
                            └──────┬──────┘
                            base64decode → 123456789
                                          ↓
                            bookId = MP_WXS_123456789
```

```bash
./scripts/run.sh search.py --biz MTIzNDU2Nzg5
# → MTIzNDU2Nzg5 = MP_WXS_123456789  「某某公众号」
```

**③ 直接试**

`cover` 接口对没订阅的号也可能返回数据，拿到 bookId 就能试。

### 核心接口用法

#### `/api/mp/cover` —— 最新一篇文章

```python
from weread_mp.client import Weread

wr = Weread()
cov = wr.cover("MP_WXS_1234567890")
# {
#   "name":     "公众号名",
#   "title":    "最新文章标题",
#   "pic":      "封面图 URL",
#   "avatar":   "头像 URL",
#   "reviewId": "MP_WXS_1234567890_0sppo-A3TmbpVVbhMR3QYw",
#   "template": "3",
#   "coverBoxInfo": "{...}"
# }
```

`reviewId` 是取内容页的钥匙。**注意**：`cover` 在 Cookie 失效时仍可能返回 200，
不能用它判登录态。

#### `/web/mp/content` —— 文章内容页

```python
html = wr.content(cov["reviewId"])          # 完整 HTML（约 3-4 MB）
html, reason = wr.content_detail(reviewId)  # 区分失败原因
```

`content_detail` 返回 `(html, reason)`，reason 取值：

| reason | 含义 |
|---|---|
| `""` | 正常 |
| `api_error_-2957` | reviewId 无效（常见于把 sn 哈希当 reviewId 用） |
| `empty` | 空响应，文章已删除/下架 |
| `http_4xx` / `http_5xx` | HTTP 错误 |
| `short` | 响应过短，不是内容页 |

从 HTML 里能提取：

```python
from weread_mp.extract import extract_link, extract_content, extract_og_title

extract_link(html, book_id)   # 真实原文链接（mp.weixin.qq.com）
extract_content(html)         # 正文 HTML（#js_content 节点）
extract_og_title(html)        # 文章标题（og:title）
```

#### `/web/shelf/sync` —— 书架

```python
mps = wr.shelf_mps()   # 书架里所有 MP_WXS_* 条目
```

验活时 **`userVid` 必须传空字符串**，传非空反而触发 `-2012`。

#### `/mp/shelf/addToShelf` —— 订阅

```bash
./scripts/run.sh search.py --sub MP_WXS_1234567890
```

body 是 `{"bookIds": ["MP_WXS_xxx"]}`，返回 `{"succ":1,"errCode":0}` 即成功。
**微信读书没有退订接口**，加进去只能自己在 App 里手动移除 —— 所以脚本订阅前要你输 `yes`。

### 一个完整例子

```python
import sys
sys.path.insert(0, ".")
from weread_mp.client import Weread
from weread_mp.extract import extract_link
from weread_mp.review import short_url_from_review_id

wr = Weread()

# 1. 书架里有哪些号
for b in wr.shelf_mps():
    print(b["bookId"], b["title"])

# 2. 某号最新一篇文章
book_id = "MP_WXS_1234567890"
cov = wr.cover(book_id)
print(cov["name"], "→", cov["title"])

# 3. 取内容页，提取真实原文链接
html = wr.content(cov["reviewId"])
link = extract_link(html, book_id)

# 4. 拿不到链接时，用 reviewId 推导短链并校验
if not link:
    link = short_url_from_review_id(cov["reviewId"], book_id)
    ok, page_title = wr.verify_short_url(link, cov["title"])
    print("短链可用:", ok, page_title)
```

### 请求节流

实测风控值，改小会触发限流（`config.yaml` 的 `collect` 段）：

| 场景 | 间隔 |
|---|---|
| 增量采集 | 1.5s |
| 补链接 | 1.8s |
| 历史回补 | 2.0s |

---

## 脚本一览

| 脚本 | 作用 |
|---|---|
| `scripts/run.sh` | **解释器自举包装器**，所有脚本的推荐入口 |
| `scripts/login.py` | 扫码登录，Cookie 存 `data/wx.lic` |
| `scripts/sync.py` | **把 `config.yaml` 的订阅列表同步进库** |
| `scripts/search.py` | 列出书架 / `__biz` 反查 / 加书架 |
| `scripts/tags.py` | 标签管理（临时调整用，会被 `sync.py` 覆盖） |
| `scripts/collect.py` | 增量采集最新文章 |
| `scripts/backfill.py` | 历史回补（⚠️ 接口已失效） |
| `scripts/fix_links.py` | 补真实原文链接（优先 `review/single` 快速路径） |
| `scripts/prune.py` | 清理过期文章（`collect` 自动调用） |
| `scripts/report.py` | **生成标签日报简报** |
| `scripts/status.py` | 状态总览（配置 / 凭据 / 订阅量 / 标签） |
| `scripts/weread_query.py` | 本地文章库关键词检索 |
| `scripts/weread_mp_batch.py` | 批量定位公众号（`__biz` 反查） |
| `scripts/migrate_review_id.py` | 一次性迁移：给 articles 补 `review_id` 列 |
| `scripts/event_*.py` | 专题流水线（见下节） |

### 常用命令

```bash
# 状态
./scripts/run.sh status.py

# 同步订阅（config.yaml → 库）
./scripts/run.sh sync.py --tag 人文
./scripts/run.sh sync.py --dry-run
./scripts/run.sh sync.py --prune            # 顺便删掉已不在 yaml 的号

# 采集
./scripts/run.sh collect.py                 # 全部号
./scripts/run.sh collect.py MP_WXS_xxx      # 指定号
./scripts/run.sh collect.py --fetch-content # 带正文（慢，易风控）
./scripts/run.sh fix_links.py --all         # 补原文链接
./scripts/run.sh fix_links.py --all --no-light  # 跳过 review/single，只用内容页（慢）

# 日报
./scripts/run.sh report.py                  # 用 config.yaml 的 report.default_tag
./scripts/run.sh report.py --tag AI
./scripts/run.sh report.py --tag AI --days 3
./scripts/run.sh report.py --list-tags
./scripts/run.sh report.py --quiet --out /tmp/today.md

# 本地检索
./scripts/run.sh weread_query.py "关键词"
./scripts/run.sh weread_query.py "AI" --days 7 --mp 某公众号 --full --json
```

---

## 专题流水线

对**单个公众号**做深度结构化抽取（讲座/活动的时间、地点、嘉宾、报名方式）。
规则全部在 `config.yaml` 的 `profiles` 段，脚本里不硬编码任何号名或正则。

### 配置一个 profile

```yaml
profiles:
  library:
    title: 某图书馆讲座
    report_title: 某图书馆 · 讲座信息
    mp_name: 某某图书馆        # 用名称（在书架里匹配）或直接给 mp_id
    mp_id: ""

    keywords: [讲座, 讲堂, 分享会, 沙龙, 读书会, 主讲, 开讲, 嘉宾]
    strong_keywords: [讲座, 讲堂, 讲席, 分享会, 读书会, 沙龙, 公开课, 论坛]

    # 栏目识别：名称 → 标题里的正则
    series:
      - {name: 阅读分享会, pattern: '阅读分享会'}
      - {name: 电影沙龙, pattern: '电影沙龙|影话'}

    # 地点识别：机构前缀 + 分馆名 + 场馆后缀
    venue:
      org_prefixes: [某某图书馆, 某某少年儿童图书馆]
      branch_names: [总馆, 分馆, 少儿馆]
      room_suffixes: [报告厅, 多功能厅, 会议室, 展厅, 阅览室, 大厅]
      online_keywords: [线上, 直播]

    # 人工补录数据（微信读书内容页返回空壳时用）
    recovered_file: data/work/library_recovered.json
    timezone: Asia/Shanghai
```

### 两种用法

**快速浏览**（只读本地库，不抓正文）：

```bash
./scripts/run.sh event_list.py library --limit 20
```

**完整流水线**（抓正文 → 提字段 → 出报告）：

```bash
# 1. 抓正文 HTML + 海报图片 URL
./scripts/run.sh event_fetch.py library --all --resume
#    输出 data/work/library_raw.json

# 2. （可选）用 description 摘要补齐空壳文章
./scripts/run.sh event_fix_missing.py library

# 3. （可选）套用人工补录数据
./scripts/run.sh event_recover.py library --show-missing   # 看哪些还没抓到
./scripts/run.sh event_recover.py library

# 4. 抽字段 / 导出结构化 JSON
./scripts/run.sh event_extract.py library
./scripts/run.sh event_export.py library

# 5. 出报告 / 列 OCR 优先级
./scripts/run.sh event_report.py library
./scripts/run.sh event_ocr_priority.py library
```

### 人工补录

有些文章微信读书的内容页只返回空壳（无正文、无图片、无 `msg_link`），
得从官方镜像渠道人工核实后补录。数据放 profile 指定的 JSON（**不入库**）：

```json
{
  "文章标题": {
    "text": "正文全文",
    "url": "https://example.com/article/123",
    "link_type": "官网镜像",
    "source_ref": "https://example.com/article/123"
  }
}
```

---

## 定时任务

以 macOS launchd 为例（Linux 用 cron / systemd timer 同理）。

plist 放 `~/Library/LaunchAgents/`，例如 `local.weread.collect.plist`：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.weread.collect</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>-c</string>
    <string>cd /path/to/weread-mp &amp;&amp; exec .venv/bin/python3 scripts/collect.py</string>
  </array>
  <key>StartInterval</key><integer>7200</integer>
  <key>StandardOutPath</key><string>/path/to/weread-mp/logs/collect.log</string>
  <key>StandardErrorPath</key><string>/path/to/weread-mp/logs/collect.err</string>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
```

```bash
launchctl load ~/Library/LaunchAgents/local.weread.collect.plist
launchctl list | grep weread
```

⚠️ launchd 沙箱**不允许执行 shell 脚本**，所以 plist 里直接 `exec python3`，
不要走 `run.sh`。把 `/path/to/weread-mp` 换成你的实际路径。

建议任务：

| Label | 频率 | 命令 |
|---|---|---|
| `local.weread.collect` | 每 2 小时 | `scripts/collect.py` |
| `local.weread.fixlinks` | 每天 04:30 | `scripts/fix_links.py --all` |
| `local.weread.report` | 每天 08:00 | `scripts/report.py --quiet` |

---

## 数据模型

三张表，首次运行自动创建（`weread_mp/db.py`）：

**`feeds`** —— 订阅关系

| 列 | 说明 |
|---|---|
| `id` | 主键，`MP_WXS_<fakeid>` |
| `mp_name` | 公众号名 |
| `mp_cover` / `mp_intro` | 封面 / 简介 |
| `faker_id` | fakeid 的 base64（= `__biz`） |
| `sync_time` / `update_time` | 上次同步 / 更新 |

**`articles`** —— 文章

| 列 | 说明 |
|---|---|
| `id` | 主键，`{fake}-{mp_id}_{唯一键}` |
| `mp_id` | 关联 `feeds.id` |
| `title` / `url` / `pic_url` | 标题 / 原文链接 / 封面 |
| `description` / `content` | 摘要 / 正文 HTML |
| `publish_time` / `create_time` | 发布时间 / 入库时间 |
| `review_id` | **真实 reviewId**（用于回补链接，见踩坑记录） |
| `has_content` | 正文是否已抓 |

**`tags`** —— 标签

| 列 | 说明 |
|---|---|
| `id` | UUID |
| `name` | 标签名 |
| `mps_id` | JSON 数组：`[{"id": "MP_WXS_xxx"}, ...]` |

---

## 踩坑记录

**原文链接必须从内容页 HTML 提取**

微信读书 `reviewId` 末段（如 `~pFcV15fut...`）是微信读书**内部 ID**，
不是 `mp.weixin.qq.com/s/` 的短链 token，直接拼出来打开只会「参数错误」。
真实链接要从 `/web/mp/content` 返回的 HTML 里用 `msg_link` / `og:url` 提取。

**`reviewId` 末段其实就是短链 token**

实测（2026-11）：`reviewId` 末段剥掉 fakeid 前缀、把 `~` 还原成 `_` 之后，
就是可用的微信短链 token：

```
reviewId  MP_WXS_{fake}_0sppo-A3TmbpVVbhMR3QYw
token     0sppo-A3TmbpVVbhMR3QYw
链接      https://mp.weixin.qq.com/s/0sppo-A3TmbpVVbhMR3QYw
```

`verify_short_url()` 会用 `og:title` 校验推导出的短链是否真能打开到目标文章。
失效页没有 `og:title`；**不能**用「参数错误」当失效标志 —— 它会出现在正常页面的 JS 里。

**文章 id 唯一键不能乱取**

优先取原文链接的 `sn` 参数（24 位 hex），短链取末段 token。
**绝不能**用 `url.rsplit('/', 1)[-1].split('?')[0]` —— 对长链
`https://mp.weixin.qq.com/s?__biz=..&mid=..&sn=..` 取到的是 `'s'`，
会导致同账号下所有文章 id 相同、互相覆盖。

**`sn` 哈希不是 `reviewId`**

id 尾段如果是 `sn` 摘要哈希（24 位 hex），拼成 `MP_WXS_{fake}_{sn}` 去请求内容页
一律返回 `{"errCode":-2957}`。所以 `articles.review_id` 列持久化真实 reviewId，
从源头保住这个信息。老库里 sn 型 id 的行无法离线还原 reviewId，
只能靠后续 `collect` 重新写入。

**取不到链接时留空，不伪造**

伪造 `https://mp.weixin.qq.com/s/<内部ID>` 是必然失效的假链接，会污染库。
正确做法是留空 + 标记待补，由 `fix_links.py` 补齐。

**登录态**

- 续期必须把 Cookie 注入 `requests.Session` 的 cookie jar（`domain=weread.qq.com`），
  否则服务端按游客处理返回 `-2013`
- 验活用 `/web/shelf/sync?userVid=&synckey=0`，**`userVid` 必须传空字符串**，
  非空反而触发 `-2012`
- `/api/mp/cover` 在 Cookie 失效时仍可能返回 200，**不能用它判活**

**抓微信原文页别带 `Origin`**

回退到直接抓 `mp.weixin.qq.com` 时，带上 `weread.qq.com` 的 `Origin` 头
会触发微信「环境异常」拦截。`Referer` 用 `https://mp.weixin.qq.com/`。

---

## 安全

- `config.yaml` 含你的订阅列表，**已在 `.gitignore` 中排除**
- `data/` 整个目录不入库（数据库、浏览器 profile、凭据、流水线产物）
- `data/wx.lic` 含登录凭据，不入库，本地权限 600
- `logs/` / `reports/` 不入库
- 采集只读微信读书接口，不写任何内容到第三方

上传前建议自查一遍：

```bash
git status --short          # 确认没有意外文件
git ls-files | xargs grep -l "你的用户名\|/Users/" 2>/dev/null
```

---

## License

MIT
