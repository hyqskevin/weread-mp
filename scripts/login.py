#!/usr/bin/env python3
"""微信读书扫码登录：可见窗口扫码，登录态持久化到独立 profile。

登录态分层：wr_skey 短效(1-2h)，wr_rt 长效(30天)。
wr_rt 有效时采集脚本可自动续期，无需重复扫码。

用法：
    ./scripts/run.sh login.py

相关配置（config.yaml）：
    account.browser_binary        浏览器可执行文件；留空 = 自动探测
    account.browser_profile       持久化 profile 目录
    account.login_probe_book_id   登录后做严格校验用的公众号 bookId；留空则跳过
"""
import os
import sys
import time
import urllib.parse
import urllib.request

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.config import (BROWSER_BINARY, LIC_PATH,  # noqa: E402
                              LOGIN_PROBE_BOOK_ID, PROFILE_DIR, UA)

# 浏览器可执行文件候选（配置优先，其次自动探测）
BROWSER_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/microsoft-edge",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def find_browser():
    """定位浏览器可执行文件。配置了但找不到会报错，不静默降级。"""
    if BROWSER_BINARY:
        p = os.path.expanduser(BROWSER_BINARY)
        if not os.path.isfile(p):
            raise SystemExit(
                f"❌ config.yaml 的 account.browser_binary 指向的文件不存在：{p}")
        return p
    for c in BROWSER_CANDIDATES:
        if os.path.isfile(c):
            return c
    return ""  # 交给 playwright 用它自带的 chromium


def read_lic():
    if not os.path.exists(LIC_PATH):
        return {}
    with open(LIC_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def write_lic(cookie, vid):
    doc = read_lic()
    data = doc.get("weread_data") or {}
    data["cookie"] = cookie
    data["vid"] = vid
    doc["weread_data"] = data
    os.makedirs(os.path.dirname(os.path.abspath(LIC_PATH)), exist_ok=True)
    with open(LIC_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
    try:
        os.chmod(LIC_PATH, 0o600)
    except OSError:
        pass
    print(f"[login] 凭据已写入 {LIC_PATH}（权限 600）")


def strict_verify(cookie):
    """用 content 接口严格校验 Cookie 是否真的可用。

    注意：/api/mp/cover 在 Cookie 失效时仍可能返回 200，不能用它判活。

    未配置 account.login_probe_book_id 时跳过严格校验（返回 True），
    因为此时没有可用的 reviewId 可查。
    """
    if not LOGIN_PROBE_BOOK_ID:
        return True, "未配置 login_probe_book_id，跳过严格校验"

    # 先取该号最新一篇的 reviewId，再请求内容页
    url = ("https://weread.qq.com/api/mp/cover?bookId="
           + urllib.parse.quote(LOGIN_PROBE_BOOK_ID))
    headers = {
        "Cookie": cookie,
        "Referer": "https://weread.qq.com/",
        "Origin": "https://weread.qq.com",
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=25) as r:
            import json as _json
            cov = _json.loads(r.read().decode("utf-8", "ignore"))
        rid = cov.get("reviewId") or ""
        if not rid:
            return False, f"cover 接口未返回 reviewId（errCode={cov.get('errCode')}）"

        url2 = ("https://weread.qq.com/web/mp/content?reviewId="
                + urllib.parse.quote(rid))
        req2 = urllib.request.Request(url2, headers=headers)
        with urllib.request.urlopen(req2, timeout=25) as r:
            body = r.read().decode("utf-8", "ignore")
    except Exception as e:
        return False, f"请求异常 {e}"
    if len(body) < 500:
        return False, body[:120]
    return (("js_content" in body) or ("rich_media_content" in body)), \
        f"正文 {len(body)} 字节"


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("❌ 缺少 playwright，请先：")
        print("   pip install playwright && playwright install chromium")
        return 1

    browser = find_browser()
    os.makedirs(PROFILE_DIR, exist_ok=True)
    print("[login] 打开浏览器窗口，请在窗口中用微信扫码登录微信读书…")
    print(f"[login] profile : {PROFILE_DIR}")
    print(f"[login] 浏览器  : {browser or '(playwright 自带 chromium)'}")
    if LOGIN_PROBE_BOOK_ID:
        print(f"[login] 校验号  : {LOGIN_PROBE_BOOK_ID}")
    else:
        print("[login] 校验    : 未配置 login_probe_book_id，仅检测 wr_* Cookie")

    launch_kw = dict(
        user_data_dir=PROFILE_DIR,
        headless=False,  # 可见窗口，方便扫码
        args=["--no-first-run", "--no-default-browser-check", "--start-maximized"],
        timeout=60000,
    )
    if browser:
        launch_kw["executable_path"] = browser

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(**launch_kw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        target = ("https://weread.qq.com/web/mp/reader/"
                  + urllib.parse.quote(LOGIN_PROBE_BOOK_ID)) \
            if LOGIN_PROBE_BOOK_ID else "https://weread.qq.com/"
        try:
            page.goto(target, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print("[login] 打开页面异常:", str(e)[:150])

        cookie_str, vid = "", ""
        deadline = time.time() + 600  # 最长等 10 分钟
        attempt = 0
        while time.time() < deadline:
            attempt += 1
            time.sleep(5)
            cookies = ctx.cookies()
            wr = [c for c in cookies
                  if c["name"].startswith("wr_") and c["value"] not in (None, "")]
            if not wr:
                continue
            candidate = "; ".join(f"{c['name']}={c['value']}" for c in wr)
            ok, detail = strict_verify(candidate)
            if ok:
                cookie_str = candidate
                vid = ""
                for c in wr:
                    if c["name"] == "wr_vid":
                        vid = c["value"]
                print(f"[login] ✅ 登录成功并通过严格校验（{detail}）")
                break
            if attempt % 6 == 0:
                print(f"[login] 等待扫码…（第 {attempt} 次检测，状态: {detail[:60]}）")

        ctx.close()

    if not cookie_str:
        print("[login] ❌ 超时未完成登录")
        return 1

    write_lic(cookie_str, vid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
