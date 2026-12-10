"""专题流水线（profiles）的公共部分：把 config.yaml 里的 profile 编译成正则。

一个 profile 描述「针对单个公众号做深度结构化抽取」所需的全部规则：

    profiles:
      library:
        title: 某某图书馆讲座
        mp_name: 某某图书馆          # 或直接给 mp_id
        keywords: [讲座, 讲堂, ...]
        strong_keywords: [讲座, 讲席, ...]
        series:
          - {name: 阅读分享会, pattern: '阅读分享会'}
        venue:
          org_prefixes: [某某图书馆]
          branch_names: [总馆, 少儿馆]
          room_suffixes: [报告厅, 展厅]
          online_keywords: [线上, 直播]
        recovered_file: data/work/library_recovered.json

所有脚本（event_*.py）都从这里取规则，不再各自硬编码。
"""
import re

from .config import profile as _profile
from .db import query

# ---- 与具体公众号无关的通用正则 ----

DATE_FULL_RE = re.compile(
    r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
    r"[（(]?\s*(?:周[一二三四五六日天])?\s*[)）]?"
    r"(?:\s*(\d{1,2})[:：](\d{2})(?:\s*[-—~至]\s*(\d{1,2})[:：](\d{2}))?)?")
DATE_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日")
TIME_RE = re.compile(r"(?<!\d)(\d{1,2})[:：](\d{2})")
PHONE_RE = re.compile(r"(0\d{2,3}-?\d{7,8})")

# 主办/主讲方单位后缀
UNIT_RE = re.compile(
    r"([一-龥A-Za-z]{2,12}(?:大学|学院|研究院|研究所|博物馆|出版社|编辑部|"
    r"作协|家协会|基金会|报社|杂志社|中心|集团|公司|设计院|文联|"
    r"剧团|乐团|话剧院|美术馆|档案馆|图书馆))")

SPEAKER_LABEL_RE = re.compile(
    r"(?:嘉宾简介|主讲嘉宾|主讲人|主讲|分享嘉宾|分享人|领读人|领读|"
    r"演讲者|讲师|授课|对谈嘉宾)")
SPEAKER_COLON_RE = re.compile(
    r"(?:主讲嘉宾|主讲人|主讲|嘉宾|分享人|领读人|领读|讲师)[：:]\s*([^\n]{2,40})")
NAME_LINE_RE = re.compile(r"^([一-龥]{2,4})(?:[，,、]|\s*[|｜/])")
PAREN_NAME_RE = re.compile(r"([一-龥]{2,4})[（(]([^）)]{2,40})[）)]")

SIGNUP_LABEL_RE = re.compile(
    r"(报名方式|参与方式|报名渠道|报名入口|如何报名|扫码报名|参与对象|"
    r"报名对象|参与人数|活动对象|咨询电话|联系电话)")
SIGNUP_COLON_RE = re.compile(
    r"(?:报名方式|参与方式|报名渠道|参与对象|活动对象)[：:\s]*([^\n]{2,60})")
QR_RE = re.compile(r"(?:扫描下方二维码|扫码|二维码|小程序|公众号|回复|点击)")
VOL_RE = re.compile(r"Vol\.?\s*(\d+)")

IMG_RE = re.compile(r'data-src="(https?://[^"]+)"')
TAG_RE = re.compile(r"<[^>]+>")

# 姓名候选过滤：2-8 个汉字/字母/间隔号
NAME_OK_RE = re.compile(r"^[一-龥A-Za-z·]{2,8}$")
NAME_STOPWORDS = ("有热爱", "一起来", "我们一起", "如果你")


# ---------------------------------------------------------------- profile

def load_profile(name):
    """取 profile；不存在时抛 SystemExit 并列出可选项。"""
    from .config import profile_names
    p = _profile(name)
    if not p:
        avail = "、".join(profile_names()) or "（无）"
        raise SystemExit(
            f"❌ config.yaml 的 profiles 里没有「{name}」。\n"
            f"   可用：{avail}\n"
            f"   参考 config.example.yaml 的 profiles 段补充。")
    return p


def resolve_mp_id(p):
    """profile → 目标公众号 bookId。

    mp_id 优先；否则按 mp_name 在 feeds 表里查；都拿不到就报错。
    """
    mid = (p.get("mp_id") or "").strip()
    if mid:
        return mid
    name = (p.get("mp_name") or "").strip()
    if not name:
        raise SystemExit("❌ profile 缺少 mp_id 和 mp_name，至少要有一个")
    rows = query("SELECT id, mp_name FROM feeds WHERE mp_name LIKE ?",
                 (f"%{name}%",))
    if not rows:
        raise SystemExit(
            f"❌ feeds 表里找不到公众号「{name}」。\n"
            f"   先跑 ./scripts/run.sh sync.py 把它同步进来，"
            f"或在 profile 里直接写 mp_id。")
    exact = [r for r in rows if r["mp_name"] == name]
    return (exact or rows)[0]["id"]


def resolve_mp_name(p):
    """profile → 目标公众号显示名。"""
    name = (p.get("mp_name") or "").strip()
    if name:
        return name
    mid = (p.get("mp_id") or "").strip()
    rows = query("SELECT mp_name FROM feeds WHERE id=?", (mid,))
    return rows[0]["mp_name"] if rows else mid


# ---------------------------------------------------------------- 规则

def keyword_re(p):
    """讲座判定关键词（标题/摘要/正文任一命中即算）。"""
    kws = p.get("keywords") or []
    if not kws:
        return None
    return re.compile("|".join(re.escape(k) for k in kws))


def strong_keyword_re(p):
    """强讲座型关键词（用于 OCR 优先级判定）。"""
    kws = p.get("strong_keywords") or p.get("keywords") or []
    if not kws:
        return None
    return re.compile("|".join(re.escape(k) for k in kws))


def title_keyword_re(p):
    """标题里的讲座关键词（比 keyword_re 更严格，只看标题）。"""
    kws = p.get("title_keywords") or p.get("keywords") or []
    if not kws:
        return None
    return re.compile("|".join(re.escape(k) for k in kws))


def series_rules(p):
    """栏目识别规则 → [(name, compiled_pattern)]。"""
    out = []
    for item in (p.get("series") or []):
        if isinstance(item, dict):
            nm, pat = item.get("name", ""), item.get("pattern", "")
        else:  # 允许写成 "名称: 正则" 的简写
            nm, _, pat = str(item).partition(":")
        if nm and pat:
            out.append((nm, re.compile(pat)))
    return out


def classify_series(rules, title):
    """标题 → 栏目名，匹配不到返回空串。"""
    for name, pat in rules:
        if pat.search(title or ""):
            return name
    return ""


def venue_re(p):
    """地点识别：机构前缀 + 分馆名 + 场馆后缀。"""
    v = p.get("venue") or {}
    orgs = v.get("org_prefixes") or []
    branches = v.get("branch_names") or []
    rooms = v.get("room_suffixes") or []
    if not rooms:
        return None
    branch = "(?:" + "|".join(re.escape(b) for b in branches) + ")?" if branches else ""
    org = "(?:" + "|".join(re.escape(o) for o in orgs) + ")?" if orgs else ""
    tail = r"[^\s，。；、的]{0,10}?"
    return re.compile(
        f"({org}{branch}馆?{tail}(?:{'|'.join(re.escape(r) for r in rooms)}))")


def online_re(p):
    """线上活动关键词。"""
    kws = (p.get("venue") or {}).get("online_keywords") or []
    if not kws:
        return None
    return re.compile("|".join(re.escape(k) for k in kws))


def venue_label_re():
    """「活动地点：xxx」这种带标签的地点行。"""
    return re.compile(r"(?:活动地点|举办地点|地点|场地)[:：\s]*([^\n]{2,40})")


def addr_re():
    """「XX区XX路XX号」形式的地址。"""
    return re.compile(r"([一-龥]{2,8}(?:区|县)[^\n]{0,20}?(?:路|街|号)[^\n]{0,15}号)")


# ---------------------------------------------------------------- 文本

def strip_html(html):
    """HTML → 纯文本（保留换行结构）。"""
    body = html or ""
    m = re.search(r'<div[^>]*id="js_content"[^>]*>(.*?)(?:<script|<div[^>]*id="js_)',
                  body, re.S)
    if m:
        body = m.group(1)
    body = re.sub(r"<br\s*/?>", "\n", body)
    body = re.sub(r"</(p|section|div|h\d|li|tr)>", "\n", body)
    body = TAG_RE.sub(" ", body)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&quot;", '"'),
                 ("&lt;", "<"), ("&gt;", ">"), ("&ldquo;", '"'),
                 ("&rdquo;", '"'), ("&#39;", "'")):
        body = body.replace(a, b)
    body = re.sub(r"[ \t\xa0]+", " ", body)
    body = re.sub(r"\n\s*\n+", "\n", body)
    return body.strip()


def flat_text(html):
    """HTML → 单行纯文本（用于正则 haystack）。"""
    return re.sub(r"\s+", " ", TAG_RE.sub(" ", html or "")).strip()


def norm_img(u):
    """图片 URL 归一化：去掉防盗链参数。"""
    u = (u or "").replace("&amp;", "&")
    u = re.sub(r"&tp=(webp|png|jpeg)", "", u)
    u = re.sub(r"\?tp=(webp|png|jpeg)&?", "?", u)
    return u


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def clip(s, n=90):
    s = clean(s)
    return s[:n] + ("…" if len(s) > n else "")


def find_dates(text):
    """正文里所有完整日期 → ['YYYY-MM-DD HH:MM-HH:MM', ...]"""
    out = []
    for m in DATE_FULL_RE.finditer(text or ""):
        y, mo, d, hh, mm = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        s = f"{y}-{int(mo):02d}-{int(d):02d}"
        if hh:
            s += f" {int(hh):02d}:{mm}"
            if m.group(6):
                s += f"-{int(m.group(6)):02d}:{m.group(7)}"
        out.append(s)
    return out


def find_speakers(text, limit=8):
    """找「嘉宾/主讲」标签后的姓名与单位。返回 [{'name','unit'}]

    只保留有姓名的条目 —— 「（某某机构）」「（活动最终解释权归XX）」这种
    只有单位没有人的候选没有信息量，会污染报告。
    """
    res = []
    lines = [l.strip() for l in (text or "").split("\n") if l.strip()]
    for i, l in enumerate(lines):
        if SPEAKER_LABEL_RE.search(l):
            seg = l
            if len(seg) < 6 and i + 1 < len(lines):
                seg = seg + " " + lines[i + 1]
            for nm, unit in PAREN_NAME_RE.findall(seg):
                if unit and (UNIT_RE.search(unit) or len(unit) >= 4):
                    res.append({"name": nm, "unit": clip(unit, 40)})
            m = SPEAKER_COLON_RE.search(seg)
            if m:
                v = m.group(1).strip()
                nm = NAME_LINE_RE.match(v)
                if nm:
                    res.append({"name": nm.group(1), "unit": clip(v, 40)})
                else:
                    res.append({"name": clip(v, 20), "unit": ""})
            for u in UNIT_RE.findall(seg):
                res.append({"name": "", "unit": u})
        for u in UNIT_RE.findall(l):
            if len(l) <= 30 and not SPEAKER_LABEL_RE.search(l):
                res.append({"name": "", "unit": u})
    seen, out = set(), []
    for r in res:
        nm, unit = r["name"], r["unit"]
        # 姓名必须像姓名：2-4 个汉字/字母，且不在停用词表里
        if not nm or not NAME_OK_RE.match(nm) or nm in NAME_STOPWORDS:
            continue
        if unit and ("解释权" in unit or "所有" in unit):
            continue
        k = (nm, unit)
        if k in seen:
            continue
        seen.add(k)
        out.append({"name": nm, "unit": unit})
    return out[:limit]


def find_signup(text, limit=5):
    out = []
    for m in SIGNUP_LABEL_RE.finditer(text or ""):
        tail = text[m.end():m.end() + 90]
        out.append(clip(m.group(1) + ":" + tail, 100))
    return out[:limit]


def find_phones(text, limit=3):
    return list(dict.fromkeys(PHONE_RE.findall(text or "")))[:limit]
