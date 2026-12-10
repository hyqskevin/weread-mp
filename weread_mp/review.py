"""reviewId 与文章 id 的换算规则（供 db / collect / backfill / fix_links 共用）。

## 为什么需要单独一个模块

`articles.id` 形如 `{fake}-{mp_id}_{唯一键}`，但「唯一键」有两种来源，
语义完全不同：

1. **有原文链接时** —— `collect.py` 的 `url_key()` 取 sn 参数
   （24 位 hex）。sn 是**微信文章的摘要哈希**，不是微信读书内部 ID，
   把它拼成 `MP_WXS_{fake}_{sn}` 请求内容页，服务端一律返回
   `{"errCode":-2957}`。→ **无法还原 reviewId**。
2. **没链接时** —— `collect.py` 退而用 reviewId 末段做键。这个才是
   真实 reviewId 尾段，能拼回 `MP_WXS_{fake}_{tail}` 正常请求内容页。

于是产生一个长期矛盾：**凡是已经拿到链接的老文章，恰恰是回补不了链接的
那一批**（它们的 id 里丢了 reviewId）。修法是新增 `articles.review_id`
列持久化真实 reviewId，从源头保住这个信息。

## 形态约定

- 采集数据：`{fake}-MP_WXS_{fake}_<tail>`
- 回补数据：`{fake}-MP_WXS_{fake}_WR12gBG5k...`（裸 WR 串本身即可用）
- 旧格式：`{fake}-{fake}_2QATdZQ4h0g-EIdnJAPgoQ`

历史 bug：曾无条件给尾段加 `MP_WXS_` 前缀，拼出 `MP_WXS_MP_WXS_...`
的双前缀，导致内容页全部返回空壳。
"""
import re
from urllib.parse import quote

# sn 摘要哈希：24 位小写 hex。**不是** reviewId，不能用于请求内容页。
SN_KEY_RE = re.compile(r"^[0-9a-f]{24}$")

# 微信读书内部 ID 尾段：base64url 风格，含大写字母 / 数字 / - / _
TOKEN_KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{12,}$")


def is_sn_key(key):
    """判断一个「唯一键」是不是 sn 摘要哈希（是则无法还原 reviewId）。"""
    return bool(SN_KEY_RE.match(key or ""))


def tail_of(aid):
    """取 id 的尾段（`{fake}-{mp_id}_` 之后的部分）。"""
    parts = (aid or "").split("-", 1)
    return parts[1] if len(parts) >= 2 else ""


def strip_prefixes(tail):
    """剥掉所有重复的 `MP_WXS_<数字>_` 前缀。"""
    tail = tail or ""
    while True:
        m = re.match(r"^MP_WXS_(\d+)_(.+)$", tail)
        if not m:
            return tail
        tail = m.group(2)


def strip_fakeid(tail, fake):
    """剥掉尾段里重复的 fakeid 前缀（如 `{fake}_{token}` → `{token}`）。

    只剥「数字段与当前公众号 fakeid 一致」的前缀，避免误剥 token 本身。
    """
    tail = tail or ""
    while True:
        m = re.match(r"^(?:MP_WXS_)?(\d+)_(.+)$", tail)
        if not m or m.group(1) != str(fake):
            break
        tail = m.group(2)
    return tail


def short_token_of(aid, mp_id):
    """从文章 id 推导 **mp.weixin.qq.com 短链 token**（尾段去掉 fakeid）。

    实测（2026-11-27）：微信读书 reviewId 的末段本身**就是**微信文章
    短链 token —— 只要剥掉 fakeid 前缀，并把微信读书写成的 `~` 还原成 `_`。

        id 尾段  {fake}_oO8QI~i6ID7NKOr-PxMYTQ
        → token  oO8QI_i6ID7NKOr-PxMYTQ
        → 链接   https://mp.weixin.qq.com/s/oO8QI_i6ID7NKOr-PxMYTQ

    验证 10/10 可正常打开且 og:title 与库标题一致。

    注意：sn 摘要哈希（24 位 hex）不是 token，返回空串。
    """
    fake = (mp_id or "").replace("MP_WXS_", "")
    body = strip_prefixes(tail_of(aid))
    body = strip_fakeid(body, fake)
    if not body or is_sn_key(body):
        return ""
    body = body.replace("~", "_")
    return body if TOKEN_KEY_RE.match(body) else ""


def short_url_of(aid, mp_id):
    """由文章 id 推导短链原文 URL，取不到返回空串。"""
    tok = short_token_of(aid, mp_id)
    if not tok:
        return ""
    return f"https://mp.weixin.qq.com/s/{quote(tok, safe='')}"


def short_url_from_review_id(review_id, mp_id):
    """由 reviewId 直接推导短链原文 URL。

    reviewId 形如 `MP_WXS_{fake}_{token}`，剥掉 fakeid 前缀后即为短链 token。
    """
    rid = (review_id or "").strip()
    if not rid:
        return ""
    fake = (mp_id or "").replace("MP_WXS_", "")
    body = strip_prefixes(rid)
    body = strip_fakeid(body, fake)
    body = body.replace("~", "_")
    if not body or is_sn_key(body):
        return ""
    if not TOKEN_KEY_RE.match(body):
        return ""
    return f"https://mp.weixin.qq.com/s/{quote(body, safe='')}"


def review_id_of(aid, mp_id):
    """从文章 id 还原**可直接请求内容页**的 reviewId。

    返回空串表示无法还原（尾段是 sn 哈希）。
    """
    tail = strip_prefixes(tail_of(aid))
    if not tail:
        return ""
    fake = (mp_id or "").replace("MP_WXS_", "")
    # 回补数据的裸 WR 串，本身就是可用 reviewId
    if tail.startswith("WR"):
        return tail
    if is_sn_key(tail):
        # sn 哈希不是 reviewId，拼出来必然 -2957
        return ""
    if tail.startswith(f"{fake}_"):
        return f"MP_WXS_{tail}"
    return f"MP_WXS_{fake}_{tail}"


def review_id_from_token(tail, mp_id):
    """由 reviewId 尾段 + mp_id 组装完整 reviewId。"""
    fake = (mp_id or "").replace("MP_WXS_", "")
    if not tail:
        return ""
    if tail.startswith("WR"):
        return tail
    if tail.startswith(f"{fake}_"):
        return f"MP_WXS_{tail}"
    return f"MP_WXS_{fake}_{tail}"
