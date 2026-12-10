"""内容页 HTML 解析：提取真实原文链接与正文。

关键事实（来自实测踩坑）：
- 微信读书 reviewId 末段是**微信读书内部 ID**，不是 mp.weixin.qq.com 的
  短链 token。直接拼成 https://mp.weixin.qq.com/s/<内部ID> 打开只会
  「参数错误」。真实链接必须从内容页 HTML 里提取。
- 匹配 __biz 时要用 base64 编码后的值（不是 fakeid 数字）。
- 付费文章微信读书只给标题，正文解析为空属正常。
"""
import base64
import re

MSG_LINK = re.compile(r"var\s+msg_link\s*=\s*['\"]([^'\"]{20,400})")
OG_URL = re.compile(r'property="og:url"[^>]*content="([^"]+)"')
LINK_FULL = re.compile(r"https?://mp\.weixin\.qq\.com/s\?__biz=[^\s\"'<>\\]+")
LINK_SHORT = re.compile(r"https?://mp\.weixin\.qq\.com/s/[A-Za-z0-9_\-~]{8,32}(?![A-Za-z0-9_\-~])")
BAD_LINK = ("shop/", "bizcard", "profile", "home?", "appmsg", "/mp/wap")


def biz_to_book_id(biz):
    """__biz(base64) → MP_WXS_{fakeid}"""
    return "MP_WXS_" + base64.b64decode(biz).decode()


def extract_link(html, book_id=""):
    """从内容页 HTML 提取真实原文链接，取不到返回空串。

    绝不伪造链接 —— 空串由 fix_links 流程后续补齐。
    """
    if not html:
        return ""
    html = html.replace("&amp;", "&")
    biz_b64 = ""
    if book_id:
        biz_b64 = base64.b64encode(book_id.replace("MP_WXS_", "").encode()).decode()

    for pat in (MSG_LINK, OG_URL):
        m = pat.search(html)
        if m:
            link = m.group(1).strip()
            if not biz_b64 or f"__biz={biz_b64}" in link:
                return link

    cands = []
    for m in LINK_FULL.findall(html):
        if any(b in m for b in BAD_LINK):
            continue
        if biz_b64 and f"__biz={biz_b64}" in m:
            cands.append((3 if ("&mid=" in m and "&sn=" in m) else 1, m))
    if cands:
        cands.sort(reverse=True)
        return cands[0][1]

    for m in LINK_SHORT.findall(html):
        if any(b in m for b in BAD_LINK):
            continue
        cands.append((2, m))
    if cands:
        cands.sort(reverse=True)
        return cands[0][1]
    return ""


def extract_content(html):
    """从内容页 HTML 提取正文（付费文章返回空串，属正常）。"""
    if not html or len(html) < 200:
        return ""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")
        node = soup.find(id="js_content") or soup.find(
            attrs={"class": "rich_media_content"})
        if not node:
            return ""
        for tag in node(["script", "style"]):
            tag.decompose()
        return node.decode_contents().strip()
    except Exception:
        return ""


OG_TITLE = re.compile(r'property="og:title" content="([^"]*)"')


def extract_og_title(html):
    """从微信文章页提取 og:title。"""
    m = OG_TITLE.search(html or "")
    return m.group(1).strip() if m else ""


def normalize_title(s):
    """标题归一化：去空白 + 反转义，便于前缀比对。

    微信文章 og:title 里换行常被转义成字面量 `\\n`，需还原后再去空白。
    """
    s = (s or "").replace("\\n", " ").replace("\\r", " ").replace("\\t", " ")
    s = s.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    return re.sub(r"\s+", "", s)


def titles_match(a, b, head=14):
    """两个标题是否指向同一篇文章（按前 head 个字符比对）。"""
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    return na[:head] in nb or nb[:head] in na
