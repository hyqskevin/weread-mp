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


def renew(cookies):
    """用 wr_rt 换新的 wr_skey。Cookie 必须注入 session jar。

    ⚠️ wr_rt 是**轮换式 refresh token**：续期时服务端会签发新的 wr_rt
    并**立即作废旧的**。所以必须接受服务端返回的 wr_rt —— 丢弃它的话，
    下次续期必然 -2013 鉴权失败，只能重新扫码。

    历史教训：曾以为「不覆盖 wr_rt 更安全」而丢弃服务端返回的值，
    结果每次续期都在消耗旧 token 却不保存新的，一轮之后 wr_rt 彻底作废。
    而且当时测不出来 —— verify() 靠的是 wr_skey（1-2h 有效），
    wr_rt 坏了要等 skey 过期才暴露。

    另注：续期失败时服务端会通过 Set-Cookie 把 wr_skey / wr_vid 清空
    （Expires=1970），所以失败后必须重新扫码，不能靠旧 skey 硬撑。
    """
    s = requests.Session()
    s.headers.update(hdrs(cookies))
    s.headers["Content-Type"] = "application/json"
    for k, v in cookies.items():
        s.cookies.set(k, v, domain="weread.qq.com", path="/")
    try:
        r = s.post(BASE + "/web/login/renewal",
                   data='{"rq":"%2Fweb%2Fbook%2Fread","ql":true}', timeout=20)
    except Exception as e:
        print("[renew] 异常:", str(e)[:80])
        return cookies
    # 续期失败时服务端会清空凭据，此时返回原 cookies 也没用，
    # 调用方（load_cookies）会继续 verify 并最终判定失效。
    try:
        j = r.json()
    except (ValueError, TypeError):
        j = {}
    code = j.get("errCode", j.get("errcode"))
    if code:
        print(f"[renew] 续期失败 errCode={code}（{j.get('errMsg', '')}）"
              f" —— wr_rt 可能已失效，需重新扫码")
        return cookies
    for c in s.cookies:
        if c.name in ("wr_skey", "wr_rt", "wr_vid") and c.value:
            cookies[c.name] = c.value
    return cookies


def verify(cookies):
    """登录态验证。userVid 必须传空字符串，否则触发 -2012。

    注意：这里验的是 wr_skey（1-2h 有效）。**wr_rt 是否有效测不出来** ——
    要等 skey 过期、真正需要续期时才会暴露。所以 verify=True 不代表
    明天还能用，只代表此刻能请求。
    """
    try:
        r = requests.get(BASE + "/web/shelf/sync",
                         params={"userVid": "", "synckey": 0},
                         headers=hdrs(cookies), timeout=20)
        j = r.json()
        return not j.get("errCode", j.get("errcode", 0))
    except Exception:
        return False


def probe_rt(cookies):
    """探测 wr_rt 是否还活着（不看 skey）。

    发一个必然需要鉴权的请求后，看服务端是否返回 -2013（鉴权失败）——
    这说明 wr_rt 已作废。返回 (alive, detail)。

    仅用于诊断，别放进常规流程（会额外消耗一次续期机会）。
    """
    s = requests.Session()
    s.headers.update(hdrs(cookies))
    s.headers["Content-Type"] = "application/json"
    for k, v in cookies.items():
        s.cookies.set(k, v, domain="weread.qq.com", path="/")
    try:
        r = s.post(BASE + "/web/login/renewal",
                   data='{"rq":"%2Fweb%2Fbook%2Fread","ql":true}', timeout=20)
        j = r.json()
    except Exception as e:
        return False, f"异常 {str(e)[:60]}"
    code = j.get("errCode", j.get("errcode"))
    if code == -2013:
        return False, "wr_rt 已作废（-2013 鉴权失败），需重新扫码"
    if code:
        return False, f"errCode={code} {j.get('errMsg', '')}"
    return True, "wr_rt 有效"


def load_cookies(auto_renew=True):
    """读取 Cookie 并确保可用（自动续期）。失败返回 (None, vid)，需扫码。

    续期会轮换 wr_rt，renew() 必须保存服务端返回的新值（见其 docstring）。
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
    print("[auth] ❌ 续期 4 轮后仍不可用，wr_rt 很可能已作废，请重新扫码：")
    print("        ./scripts/run.sh login.py")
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
