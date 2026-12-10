"""weread-mp — 微信读书公众号采集与简报生成引擎。

模块划分：
  config   路径与运行参数
  db       SQLite schema 与读写（自建，不依赖外部容器）
  extract  正文页 HTML → 原文链接 / 正文
  client   微信读书 API 客户端（Cookie 分层续期）
"""

__version__ = "1.0.0"
__all__ = ["config", "db", "extract", "client"]
