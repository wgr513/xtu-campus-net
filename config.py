# -*- coding: utf-8 -*-
"""
配置读写模块（校园网自动重连）

账号密码不写死在代码里，统一放在同目录的 config.json。
这样把代码公开/分享出去时，只要不带上自己的 config.json 就不会泄露账号。

config.json 已在 .gitignore 里，不会被提交到 git。
首次运行如果找不到 config.json，会自动用 config.example.json 的模板生成一份。
"""

import os
import json

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
EXAMPLE_FILE = os.path.join(BASE_DIR, "config.example.json")

# 默认值 / 模板（不含真实账号密码）
DEFAULTS = {
    "account": "",                    # 学号
    "password": "",                   # 校园网密码
    "ssid": "XTU-STUDENT",            # 要连接的 Wi-Fi 名称（SSID）
    "portal": "https://zz.xtu.edu.cn",  # 认证门户地址
    "check_interval": 60,             # 多久检查一次是否在线（秒）
    "keepalive_interval": 240,        # 多久发一次保活心跳（秒），建议 120~300
    "fail_threshold": 2,              # 连续几次探测失败才判定掉线
    "http_timeout": 8,                # 单个 HTTP 请求超时（秒）
    "retry_backoff": 45,              # 登录失败后最短重试间隔（秒）
    "browser_fallback_after": 2,      # 接口认证连续失败几次后改用浏览器
}

# 允许用户改的数值项的合法范围，防止手改成离谱的值
_RANGES = {
    "check_interval": (10, 3600),
    "keepalive_interval": (60, 3600),
    "fail_threshold": (1, 20),
    "http_timeout": (3, 60),
    "retry_backoff": (5, 3600),
    "browser_fallback_after": (1, 20),
}


def _coerce(default, value):
    """把读进来的值转成和默认值同类型，转不了就用默认值。"""
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, int):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    if value is None:
        return default
    return str(value)


def load_config(path=None):
    """
    读配置。文件不存在或损坏时返回带默认值的配置（不会抛异常）。
    任何一项缺失或类型不对，都用默认值补上。
    """
    path = path or CONFIG_FILE
    raw = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            raw = loaded
    except Exception:
        raw = {}

    cfg = {}
    for key, default in DEFAULTS.items():
        cfg[key] = _coerce(default, raw.get(key, default))

    # 数值项夹到合法范围
    for key, (lo, hi) in _RANGES.items():
        try:
            cfg[key] = max(lo, min(hi, int(cfg[key])))
        except Exception:
            cfg[key] = DEFAULTS[key]

    return cfg


def save_config(cfg, path=None):
    """写配置。只保留 DEFAULTS 里认识的键，写入时带缩进方便手改。"""
    path = path or CONFIG_FILE
    out = {}
    for key, default in DEFAULTS.items():
        out[key] = _coerce(default, cfg.get(key, default))

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)   # 原子替换，写一半断电不会把配置写坏
    return out


def ensure_config(path=None):
    """
    确保 config.json 存在。不存在就从模板生成一份空账号的，并返回 (cfg, created)。
    """
    path = path or CONFIG_FILE
    if os.path.exists(path):
        return load_config(path), False

    template = dict(DEFAULTS)
    # 如果仓库里带了 config.example.json，优先用它的内容当模板
    try:
        with open(EXAMPLE_FILE, "r", encoding="utf-8") as f:
            example = json.load(f)
        if isinstance(example, dict):
            for key in DEFAULTS:
                if key in example:
                    template[key] = _coerce(DEFAULTS[key], example[key])
    except Exception:
        pass

    save_config(template, path)
    return load_config(path), True


def is_configured(cfg=None):
    """账号和密码都填了才算配置好。"""
    cfg = cfg or load_config()
    return bool(cfg.get("account", "").strip() and cfg.get("password", "").strip())


def mask(value, keep=2):
    """日志里打码用：123456789012 -> 12********12"""
    s = str(value or "")
    if len(s) <= keep * 2:
        return "*" * len(s) if s else ""
    return s[:keep] + "*" * (len(s) - keep * 2) + s[-keep:]
