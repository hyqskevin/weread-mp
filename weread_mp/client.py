"""微信读书 API 客户端。

设计要点（都来自实测踩坑）：
- Cookie 分层：wr_skey 短效（约1-2h），wr_rt 长效（约30天）。用 wr_rt 调
  /web/login/renewal 换新的 wr_skey，实现无感续期；只有 wr_rt 过期才需扫码。
- 续期必须把 Cookie 注入 requests.Session 的 cookie jar（domain=weread.qq.com），
  否则服务端按游客处理返回 -2013。
- 登录态验证用 /web/shelf/sync?userVid=&synckey=0，**userVid 必须传空字符串**，
  非空反而触发 -2012。
"""
import json
import os
import time

import requests
import yaml

from .config import BASE, LIC_PATH, UA
from .extract import extract_og_title, titles_match


def read_lic():
    if not os.path.exists(LIC_PATH):
        return {}
    with open(LIC_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_lic(cookies, vid=""):
    doc = read_lic()
    data = doc.get("weread_data") or {}
    data["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    if vid:
        data["vid"] = vid
    doc["weread_data"] = data
    with open(LIC_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)


def cookie_dict(s):
    out = {}
    for part in (s or "").split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            if v and v != "NaN":
                out[k] = v
    return out


def hdrs(cookies):
    return {
        "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Origin": BASE,
        "Referer": BASE + "/",
    }


def renew(cookies, keep_rt=True):
    """用 wr_rt 换新的 wr_skey。Cookie 必须注入 session jar。

    keep_rt=True（默认）：只接受服务端返回的 wr_skey，不覆盖 wr_rt。
      续期时服务端可能同时轮换 wr_rt，但拿到的值有时是「即将失效」的那一版，
      直接覆盖会把长效凭据冲掉，导致后续所有请求 -2012（需重新扫码）。
      保守做法是只换 skey —— skey 每次都会重新签发，够用。
    keep_rt=False：接受服务端返回的 wr_rt（仅在确认要跟随轮换时用）。
    """
    s = requests.Session()
    s.headers.update(hdrs(cookies))
    s.headers["Content-Type"] = "application/json"
    for k, v in cookies.items():
        s.cookies.set(k, v, domain="weread.qq.com", path="/")
    try:
        s.post(BASE + "/web/login/renewal",
               data='{"rq":"%2Fweb%2Fbook%2Fread","ql":true}', timeout=20)
    except Exception as e:
        print("[renew] 异常:", str(e)[:80])
        return cookies
    accept = {"wr_skey", "wr_vid"} | (set() if keep_rt else {"wr_rt"})
    for c in s.cookies:
        if c.name in accept and c.value:
            cookies[c.name] = c.value
    return cookies


def verify(cookies):
    """登录态验证。userVid 必须传空字符串，否则触发 -2012。"""
    try:
        r = requests.get(BASE + "/web/shelf/sync",
                         params={"userVid": "", "synckey": 0},
                         headers=hdrs(cookies), timeout=20)
        j = r.json()
        return not j.get("errCode", j.get("errcode", 0))
    except Exception:
        return False


def load_cookies(auto_renew=True):
    """读取 Cookie 并确保可用（自动续期）。失败返回 (None, vid)，需扫码。

    续期只换 wr_skey（见 renew 的 keep_rt 说明），避免把 wr_rt 冲掉。
    """
    lic = read_lic()
    cookies = cookie_dict((lic.get("weread_data") or {}).get("cookie", ""))
    vid = (lic.get("weread_data") or {}).get("vid", "")
    if not cookies.get("wr_rt"):
        return None, vid
    if not auto_renew:
        return cookies, vid
    for i in range(4):
        if verify(cookies):
            save_lic(cookies, vid)
            return cookies, vid
        print(f"[auth] 第 {i + 1} 轮续期…")
        cookies = renew(cookies)
        time.sleep(2)
    return None, vid


class Weread:
    """微信读书 API 客户端（自动续期重试）。"""

    def __init__(self):
        self.cookies, self.vid = load_cookies()
        if not self.cookies:
            raise SystemExit(
                "❌ 登录态失效，请运行 python3 scripts/login.py 重新扫码")

    def _get(self, path, params=None):
        r = requests.get(BASE + path, params=params,
                         headers=hdrs(self.cookies), timeout=30)
        if r.status_code == 200 and "-2012" in r.text[:120]:
            self.cookies = renew(self.cookies)
            save_lic(self.cookies, self.vid)
            r = requests.get(BASE + path, params=params,
                             headers=hdrs(self.cookies), timeout=30)
        return r

    def cover(self, book_id):
        """取公众号最新一篇文章元信息。"""
        d = self._get("/api/mp/cover", {"bookId": book_id}).json()
        return d if d.get("reviewId") else None

    def content(self, review_id):
        """取文章正文 HTML（内容页），失败返回空串。"""
        r = self._get("/web/mp/content", {"reviewId": review_id})
        return r.text if r.status_code == 200 and len(r.text) > 500 else ""

    def content_detail(self, review_id):
        """取内容页并区分失败原因。

        返回 (html, reason)：
          ("ok", "")             正常拿到 HTML
          ("api_error", errMsg)  接口返回 errCode JSON（如 -2957 reviewId 无效）
          ("empty", "")          空响应（文章已被删除 / 下架）
        """
        r = self._get("/web/mp/content", {"reviewId": review_id})
        body = r.text or ""
        if r.status_code != 200:
            return "", f"http_{r.status_code}"
        if not body.strip():
            return "", "empty"
        if body.lstrip().startswith("{"):
            # 接口错误 JSON：{"errCode":-2957,...}
            try:
                j = json.loads(body)
                code = j.get("errCode", j.get("errcode", "?"))
                return "", f"api_error_{code}"
            except (ValueError, TypeError):
                return "", "api_error"
        if len(body) <= 500:
            return "", "short"
        return body, "ok"

    def verify_short_url(self, url, expect_title=""):
        """校验短链是否真能打开到目标文章。

        返回 (ok, page_title)：
        - 以 og:title 判定是否有效 —— 失效页没有 og:title。
          注意：**不能**用「参数错误」当失效标志，它会出现在正常页面的 JS 里。
        - expect_title 传入时还会做标题比对，防止张冠李戴。
        """
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
        except Exception:
            return False, ""
        if r.status_code != 200:
            return False, ""
        page_title = extract_og_title(r.text)
        if not page_title:
            return False, ""
        if expect_title and not titles_match(page_title, expect_title):
            return False, page_title
        return True, page_title

    def review_single(self, review_id):
        """取单篇文章的结构化元信息（轻量，替代 content 页）。

        GET /web/mp/review/single?reviewId=xxx  —— 2026-12 实测可用。

        返回 (mpInfo, reason)：
          ({...}, "")          成功，mpInfo 含 title / doc_url / pic_url /
                               mp_name / content(摘要) / time / avatar
          (None, "err_xxx")    接口返回 errCode
          (None, "no_mpInfo")  响应里没有 mpInfo（文章已删除 / 下架）

        相比 content()（3-4 MB HTML）：
          - 响应只有 ~2.5 KB，快约 3 个数量级
          - **直接给 doc_url 真实原文链接**，不必解析 HTML
          - 不含正文 HTML，需要正文时仍用 content()
        """
        r = self._get("/web/mp/review/single", {"reviewId": review_id})
        try:
            j = r.json()
        except (ValueError, TypeError):
            return None, "not_json"
        code = j.get("errCode", j.get("errcode"))
        if code:
            return None, f"err_{code}"
        mp = (j.get("review") or {}).get("mpInfo") or {}
        if not mp:
            return None, "no_mpInfo"
        return mp, ""

    def articles_page(self, book_id, offset=0):
        """历史推文列表。

        ⚠️ 2026-12 起该接口对所有公众号返回 {"errCode":-2041}，
        上游疑似改版或加了风控。此时抛 RuntimeError 而不是静默返回空列表，
        避免 backfill.py 把「接口不可用」误报成「没有更多历史」。
        """
        j = self._get("/web/mp/articles",
                      {"bookId": book_id, "offset": offset}).json()
        if "reviews" in j:
            return j.get("reviews") or []
        code = j.get("errCode", j.get("errcode"))
        if code:
            raise RuntimeError(
                f"/web/mp/articles 返回 errCode={code}（bookId={book_id}）"
                f" —— 接口不可用，非「没有更多历史」")
        return []

    def add_shelf(self, book_id):
        r = requests.post(BASE + "/mp/shelf/addToShelf",
                          data=json.dumps({"bookIds": [book_id]}),
                          headers=hdrs(self.cookies), timeout=20)
        try:
            j = r.json()
            return j.get("succ") == 1 or j.get("errCode") == 0
        except Exception:
            return False

    def shelf_mps(self):
        """书架里的公众号列表。"""
        d = self._get("/web/shelf/sync", {"userVid": "", "synckey": 0}).json()
        return [b for b in (d.get("books") or [])
                if str(b.get("bookId", "")).startswith("MP_WXS_")]
