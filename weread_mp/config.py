"""运行路径与参数配置 —— 全部从 config.yaml 读取。

配置来源优先级（高 → 低）：
  1. 环境变量（见 README「配置」章节）
  2. config.yaml（仓库根，不入库）
  3. config.example.yaml（仓库根，入库，作为默认值的来源）
  4. 本文件里的硬编码兜底（当上面两个 yaml 都不存在时）

config.example.yaml 是唯一入库的配置来源，config.yaml 是你的私人覆盖。
两者都缺失时仍能工作（走兜底默认值），但订阅列表会是空的。
"""
import os

try:
    import yaml
except ImportError:  # pragma: no cover - 缺 yaml 时退化到兜底默认值
    yaml = None

# 仓库根目录 = 包目录的上一级
PKG_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PKG_DIR)

BASE = "https://weread.qq.com"

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# ---- 兜底默认值（config*.yaml 都不存在时使用）----
_DEFAULTS = {
    "account": {
        "credentials": "data/wx.lic",
        "browser_profile": "data/weread-chrome-profile",
        "browser_binary": "",
        "login_probe_book_id": "",
    },
    "storage": {
        "database": "data/weread_mp.db",
        "reports": "reports",
        "logs": "logs",
        "workdir": "data/work",
    },
    "collect": {
        "interval_collect": 1.5,
        "interval_backfill": 2.0,
        "interval_fixlink": 1.8,
        "search_count": 20,
        "retain_days": 365,
        "fetch_content_by_default": False,
    },
    "report": {
        "default_tag": "",
        "window_days": 1,
        "fallback_days": 2,
        "auto_collect": True,
        "timezone": "Asia/Shanghai",
    },
    "subscriptions": {},
    "profiles": {},
}


# ---------------------------------------------------------------- 加载

def _deep_merge(base, over):
    """dict 递归合并；标量与 list 直接覆盖。"""
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load_yaml(path):
    if not yaml or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception as e:  # 配置写错时不该让整个程序崩掉，但要吵
        print(f"[config] ⚠️  读取 {path} 失败：{str(e)[:100]}，改用默认值")
        return {}


def _config_path():
    """config.yaml 的实际路径（可用 WEREAD_MP_CONFIG 指定）。"""
    env = os.environ.get("WEREAD_MP_CONFIG")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(ROOT, "config.yaml")


CONFIG_PATH = _config_path()
EXAMPLE_PATH = os.path.join(ROOT, "config.example.yaml")

CFG = _deep_merge(
    _deep_merge(_DEFAULTS, _load_yaml(EXAMPLE_PATH)),
    _load_yaml(CONFIG_PATH),
)

# 数据根目录：WEREAD_MP_HOME > 仓库根
HOME = os.path.abspath(os.path.expanduser(
    os.environ.get("WEREAD_MP_HOME") or ROOT))


def _p(rel):
    """相对路径 → 绝对路径（相对 HOME；`~` 展开）。"""
    rel = os.path.expanduser(str(rel))
    return rel if os.path.isabs(rel) else os.path.join(HOME, rel)


# ---------------------------------------------------------------- 路径

DATA_DIR = _p("data")
DB_PATH = os.environ.get("WEREAD_MP_DB") or _p(CFG["storage"]["database"])
LIC_PATH = os.environ.get("WEREAD_MP_LIC") or _p(CFG["account"]["credentials"])
PROFILE_DIR = _p(CFG["account"]["browser_profile"])
REPORTS_DIR = _p(CFG["storage"]["reports"])
LOGS_DIR = _p(CFG["storage"]["logs"])
WORK_DIR = _p(CFG["storage"]["workdir"])

os.makedirs(DATA_DIR, exist_ok=True)

# ---------------------------------------------------------------- 参数

INTERVAL_COLLECT = float(CFG["collect"]["interval_collect"])
INTERVAL_BACKFILL = float(CFG["collect"]["interval_backfill"])
INTERVAL_FIXLINK = float(CFG["collect"]["interval_fixlink"])
SEARCH_COUNT = int(CFG["collect"]["search_count"])
RETAIN_DAYS = int(CFG["collect"]["retain_days"])
FETCH_CONTENT_DEFAULT = bool(CFG["collect"]["fetch_content_by_default"])

REPORT_DEFAULT_TAG = CFG["report"]["default_tag"] or ""
REPORT_WINDOW_DAYS = int(CFG["report"]["window_days"])
REPORT_FALLBACK_DAYS = int(CFG["report"]["fallback_days"])
REPORT_AUTO_COLLECT = bool(CFG["report"]["auto_collect"])
REPORT_TIMEZONE = CFG["report"]["timezone"]

SUBSCRIPTIONS = CFG.get("subscriptions") or {}
PROFILES = CFG.get("profiles") or {}

BROWSER_BINARY = CFG["account"].get("browser_binary") or ""
LOGIN_PROBE_BOOK_ID = CFG["account"].get("login_probe_book_id") or ""


# ---------------------------------------------------------------- 查询

def profile(name):
    """取某个专题流水线配置；不存在时返回 None。"""
    return PROFILES.get(name)


def profile_names():
    return sorted(PROFILES)


def ensure_dirs():
    """按需创建所有输出目录（幂等）。"""
    for d in (DATA_DIR, REPORTS_DIR, LOGS_DIR, WORK_DIR):
        os.makedirs(d, exist_ok=True)
    return WORK_DIR


def summary():
    """给 status.py 用的配置摘要。"""
    return {
        "config": CONFIG_PATH if os.path.isfile(CONFIG_PATH) else "(未创建，走 config.example.yaml 默认值)",
        "home": HOME,
        "database": DB_PATH,
        "credentials": LIC_PATH,
        "reports": REPORTS_DIR,
        "logs": LOGS_DIR,
        "workdir": WORK_DIR,
        "tags": sorted(SUBSCRIPTIONS),
        "profiles": profile_names(),
    }
