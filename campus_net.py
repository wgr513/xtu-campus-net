# -*- coding: utf-8 -*-
"""
湘潭大学 XTU-STUDENT 校园网自动重连 / 保活脚本

原理说明（重要）
------------------------------------------------------------
宿舍上网是「先连 Wi-Fi，再做 Portal 认证」两步：
  1. Wi-Fi 关联：Windows 记住 XTU-STUDENT 后一般会自己连上，不需要脚本干预；
  2. Portal 认证：账号密码认证后的会话有闲置超时，长时间无流量后认证会话被
     踢下线（Wi-Fi 图标还是满格，但上不了网）——这就是你说的"自动断连"。

所以本脚本做两件事：
  * 保活（keepalive）：每隔一段时间给认证会话发心跳，从源头减少被踢；
  * 掉线自动重登（relogin）：一旦检测到上不了网，自动重新走认证流程。

认证接口来自湘大新版锐捷 v5 门户（zz.xtu.edu.cn），已在本机抓包逆向确认。
不需要管理员权限（重新认证走 HTTPS，不碰 Wi-Fi 网卡）。
仅当 Wi-Fi 本身没关联时才需要管理员权限去执行 netsh wlan connect。

用法
------------------------------------------------------------
  python campus_net.py            常驻守护：掉线自动重登 + 定时保活（桌面快捷方式用这个）
  python campus_net.py --once     只检测一次，掉线就重登一次，然后退出
  python campus_net.py --check    只报告当前是否在线，不登录
  python campus_net.py --login    强制走一次登录流程（不管当前是否在线）
  python campus_net.py --diag     打印诊断信息（IP/MAC/会话/门户地址）
"""

import os
import re
import sys
import time
import json
import socket
from datetime import datetime
from urllib.parse import urlparse, parse_qs, quote

# 说明：为了省内存，argparse / traceback / uuid / requests 全部改成「用到才导入」。
# 守护进程常驻时只加载 socket + http.client + ssl + json + re，
# 比带 requests 的那套省 8~10MB 私有内存。

# ============================ 用户配置 ============================
# 账号密码等配置在 config.json 里（首次运行会自动生成），不要把真实账号写进代码。
# 这里的值只是运行期从 config.json 读出来的结果，改代码没用，改 config.json 或
# 用图形面板的「设置」页改才有效。
from config import (load_config, ensure_config, is_configured, mask,
                    CONFIG_FILE, save_config)

_CFG, _CFG_CREATED = ensure_config()

ACCOUNT = _CFG["account"]
PASSWORD = _CFG["password"]
SSID = _CFG["ssid"]

PORTAL = _CFG["portal"]

# 多久检查一次是否在线（秒）
CHECK_INTERVAL = _CFG["check_interval"]
# 多久发一次保活心跳（秒）。合理值 120~300，太频繁会被风控
KEEPALIVE_INTERVAL = _CFG["keepalive_interval"]
# 连续多少次检测不到网络才认为掉线（避免一次网络抖动就重登）
FAIL_THRESHOLD = _CFG["fail_threshold"]
# 单个 HTTP 请求超时（秒）
HTTP_TIMEOUT = _CFG["http_timeout"]
# 登录失败后的最短重试间隔（秒），避免账号被锁
RETRY_BACKOFF = _CFG["retry_backoff"]
# 接口认证连续失败几次后，改用浏览器打开认证页（走学校的无感知认证）
BROWSER_FALLBACK_AFTER = _CFG["browser_fallback_after"]
# =================================================================

# Windows 控制台默认 GBK，中文/符号会崩，这里强制 UTF-8 并允许替换
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "campus_net.log")
STATE_FILE = os.path.join(BASE_DIR, "state.json")
MAX_LOG_BYTES = 2 * 1024 * 1024

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 用于探测"是否被劫持到认证页"的明文地址（必须用 http，不能 https，
# 否则掉线时 https 会直接失败而不是被重定向）
PROBE_URLS = [
    "http://www.msftconnecttest.com/connecttest.txt",
    "http://connect.rom.miui.com/generate_204",
    "http://wifi.vivo.com.cn/generate_204",
]
EXPECT_MSFT = "Microsoft Connect Test"


# ============================ 日志 ============================
def _rotate_log():
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > MAX_LOG_BYTES:
            backup = LOG_FILE + ".1"
            if os.path.exists(backup):
                os.remove(backup)
            os.rename(LOG_FILE, backup)
    except Exception:
        pass


def log(msg, level="INFO"):
    line = "[%s] [%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), level, msg)
    # 守护进程跑在 pythonw 下没有控制台，print 会抛异常，先兜一下
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        _rotate_log()
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ============================ 内存优化 ============================
def trim_memory():
    """
    把进程的工作集（working set）还给系统。

    守护进程 60 秒才醒一次，绝大部分时间在 time.sleep 里。
    唤醒期间碰过的内存页会停留在工作集里，任务管理器看着就很占内存。
    EmptyWorkingSet 让这些页换出去（不释放、不丢数据，只是移到页面文件），
    任务管理器里的内存数字会明显下降，被换出的页在需要时由系统自动换回。

    ⚠️ 必须用 OpenProcess 拿到的真实句柄：GetCurrentProcess() 返回的是伪句柄 -1，
    psapi.EmptyWorkingSet 不接受它，会静默返回 0（失败）。
    """
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        PROCESS_QUERY_INFORMATION = 0x0400
        PROCESS_SET_QUOTA = 0x0100
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False,
                            k32.GetCurrentProcessId())
        if not h:
            return False
        try:
            return bool(ctypes.windll.psapi.EmptyWorkingSet(h))
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def tune_gc():
    """
    Python 的循环垃圾回收默认每 700 次分配就扫一遍，常驻进程里没意义。
    这里把阈值调大、并 freeze 掉启动阶段的常驻对象，减少 GC 扫描开销。
    """
    try:
        import gc
        gc.collect()
        gc.freeze()                 # 把当前存活对象移出后续 GC 扫描范围
        gc.set_threshold(20000, 50, 50)
    except Exception:
        pass


# ============================ 状态持久化 ============================
def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ============================ 本机信息 ============================
def get_local_ip():
    """取本机在校园网内的 IPv4（不产生实际流量）"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "0.0.0.0"
    finally:
        s.close()


def get_mac():
    """
    取**当前上网那块网卡**的 MAC（12 位小写十六进制，认证接口要求这种格式）。

    注意不能直接用 uuid.getnode()：它返回的是第一块网卡（常常是有线网卡）的 MAC，
    和校园网认证用的 WLAN 网卡 MAC 不是同一个，会导致认证失败。

    实现要点：ipconfig 的中文输出是 GBK 编码，在 pythonw 下（无控制台）用 utf-8
    解码会把「物理地址」变成替换字符，匹配必然失败。所以这里**在字节层面**做正则，
    完全绕开编码问题。
    """
    want_ip = get_local_ip().encode("ascii", "ignore")

    raw = b""
    try:
        import subprocess
        r = subprocess.run(["ipconfig", "/all"], capture_output=True,
                           timeout=10, stdin=subprocess.DEVNULL)
        raw = r.stdout or b""
    except Exception:
        raw = b""

    if raw:
        # 物理地址后面一定是一串 XX-XX-XX-XX-XX-XX
        mac_pat = re.compile(rb"([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})")

        # 用空行（\r\n\r\n 或 \n\n）切块
        blocks = re.split(rb"\r?\n[ \t\r]*\r?\n", raw)

        # 1) 优先找包含本机 IP 的那一块
        if want_ip:
            for blk in blocks:
                if want_ip in blk:
                    cands = mac_pat.findall(blk)
                    for c in cands:
                        mac = norm_mac(c.decode("ascii", "ignore"))
                        if len(mac) == 12 and mac not in ("000000000000",):
                            return mac

        # 2) 退一步：找无线网卡段（中文「无线局域网适配器 WLAN」/英文 "Wireless LAN adapter WLAN"）
        #    字节层面 unicode 文本不通用，用「含 WLAN 且含大量 MAC」启发式：
        for blk in blocks:
            if b"WLAN" in blk or b"Wi-Fi" in blk:
                cands = mac_pat.findall(blk)
                for c in cands:
                    mac = norm_mac(c.decode("ascii", "ignore"))
                    if len(mac) == 12 and mac not in ("000000000000",):
                        return mac

    # 最后兜底
    try:
        import uuid
        return "%012x" % uuid.getnode()
    except Exception:
        return ""


def norm_mac(mac):
    return re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()


# ============================ 极简 HTTP 客户端 ============================
# 只用标准库 http.client，不依赖 requests。
# 理由：requests + urllib3 私有内存约 19MB，纯标准库这套只要约 10MB，
# 常驻守护进程能省下近 10MB。

class Resp(object):
    """极简响应对象，接口对齐原来用到的 requests.Response 子集"""
    __slots__ = ("status_code", "headers", "_body", "url")

    def __init__(self, status_code, headers, raw_body, url=""):
        self.status_code = status_code
        self.headers = headers      # 普通 dict，key 小写
        self._body = raw_body or b""
        self.url = url

    @property
    def text(self):
        # 门户接口一律 UTF-8；解不开就用替换字符，绝不抛异常
        try:
            return self._body.decode("utf-8", "replace")
        except Exception:
            return ""

    def json(self):
        return json.loads(self.text)

    def header(self, name, default=""):
        return self.headers.get(name.lower(), default)


class Session(object):
    """
    持有 cookie 的极简会话。只实现本项目用到的 GET / POST。
    verify=False 的等价物：用不校验证书的 SSLContext。
    """
    __slots__ = ("cookies", "_ssl_ctx", "headers")

    def __init__(self):
        self.cookies = {}           # {(domain, path, name): value}
        self._ssl_ctx = None
        self.headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}

    def _ctx(self):
        if self._ssl_ctx is None:
            import ssl
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            try:
                # 学校门户是 RSA 证书，个别旧环境要放开这些
                ctx.set_ciphers("DEFAULT@SECLEVEL=1")
            except Exception:
                pass
            self._ssl_ctx = ctx
        return self._ssl_ctx

    # ---------- cookie ----------
    def _cookie_header(self, host, path):
        out = []
        for (dom, cpath, name), val in self.cookies.items():
            if host.endswith(dom) and path.startswith(cpath):
                out.append("%s=%s" % (name, val))
        return "; ".join(out)

    def _store_cookies(self, host, path, set_cookie_list):
        for sc in set_cookie_list or []:
            parts = sc.split(";")
            if not parts or "=" not in parts[0]:
                continue
            name, _, val = parts[0].partition("=")
            name, val = name.strip(), val.strip()
            cdom, cpath = host, "/"
            for attr in parts[1:]:
                a = attr.strip()
                low = a.lower()
                if low.startswith("path="):
                    cpath = a[5:].strip() or "/"
                elif low.startswith("domain="):
                    cdom = a[7:].strip().lstrip(".") or host
            self.cookies[(cdom, cpath, name)] = val

    def get_cookie(self, name, host="zz.xtu.edu.cn", path="/"):
        for (dom, cpath, cname), val in self.cookies.items():
            if cname == name and host.endswith(dom) and path.startswith(cpath):
                return val
        # 退一步：不看路径，取任意同名 cookie
        for (dom, cpath, cname), val in self.cookies.items():
            if cname == name:
                return val
        return None

    def set_cookie(self, name, value, host="zz.xtu.edu.cn", path="/"):
        self.cookies[(host, path, name)] = value

    # ---------- 请求 ----------
    def request(self, method, url, body=None, headers=None, timeout=HTTP_TIMEOUT):
        import http.client
        u = urlparse(url)
        host = u.hostname or ""
        port = u.port or (443 if u.scheme == "https" else 80)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query

        hdrs = dict(self.headers)
        if headers:
            hdrs.update(headers)
        ck = self._cookie_header(host, path.split("?")[0])
        if ck:
            hdrs["Cookie"] = ck

        if u.scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=timeout,
                                               context=self._ctx())
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)

        try:
            conn.request(method, path, body=body, headers=hdrs)
            r = conn.getresponse()
            raw = r.read()
            hdr = {}
            for k, v in r.getheaders():
                kl = k.lower()
                hdr[kl] = (hdr[kl] + ", " + v) if kl in hdr else v
            self._store_cookies(host, "/", hdr.get("set-cookie"))
            return Resp(r.status, hdr, raw, url)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def get(self, url, timeout=HTTP_TIMEOUT, **kw):
        return self.request("GET", url, timeout=timeout, **kw)

    def post(self, url, json_body=None, form=None, timeout=HTTP_TIMEOUT, headers=None):
        hdrs = dict(headers or {})
        body = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json;charset=UTF-8"
        elif form is not None:
            body = form.encode("utf-8") if isinstance(form, str) else form
            hdrs["Content-Type"] = "application/x-www-form-urlencoded;charset=UTF-8"
        return self.request("POST", url, body=body, headers=hdrs, timeout=timeout)


def make_session():
    return Session()


def _http_get(session, url, allow_redirects=False, timeout=HTTP_TIMEOUT):
    """
    名字沿用旧代码。标准库版不自动跟随重定向，
    所以 allow_redirects 参数保留但不起作用（本项目所有调用都是 False）。
    """
    return session.get(url, timeout=timeout)


def fix_jsessionid(session):
    """
    门户下发 JSESSIONID 时带 Path=/eportal，导致后续 /api/aggregation/* 不带该 cookie。
    这里把它复制一份到根路径。
    """
    v = session.get_cookie("JSESSIONID")
    if v:
        session.set_cookie("JSESSIONID", v, host="zz.xtu.edu.cn", path="/")


def probe_once(session):
    """
    返回 (state, detail)
      state = "online"  正常联网
      state = "portal"  被劫持到认证页（掉线）
      state = "down"    完全没网 / 没连 Wi-Fi
    """
    for url in PROBE_URLS:
        try:
            r = _http_get(session, url, allow_redirects=False)
        except Exception as e:
            continue

        loc = r.header("location")
        body = ""
        try:
            body = r.text or ""
        except Exception:
            body = ""

        # 302 到认证页 —— 明确的掉线信号
        if r.status_code in (301, 302, 303, 307, 308) and (
                "eportal" in loc or "zz.xtu.edu.cn" in loc or "portal" in loc):
            return "portal", {"url": url, "location": loc, "status": r.status_code}

        # 直接返回认证页 HTML（有些网关是 200 + 页面）
        if "eportal/index.jsp" in body or "top.self.location.href" in body:
            m = re.search(r"top\.self\.location\.href='([^']+)'", body)
            return "portal", {"url": url, "location": m.group(1) if m else "", "status": r.status_code}

        # 正常的探测响应
        if url.endswith("connecttest.txt"):
            if EXPECT_MSFT in body:
                return "online", {"url": url, "status": r.status_code}
        elif r.status_code in (200, 204):
            # generate_204 正常应返回 204；被网关篡改成 200 + 空也算通
            if len(body.strip()) == 0:
                return "online", {"url": url, "status": r.status_code}

    return "down", {"url": None, "location": "", "status": None}


def is_online(session):
    st, _ = probe_once(session)
    return st == "online"


# ============================ Portal 会话 ============================
def portal_session_from_query(session, query_string):
    """
    用 eportal/index.jsp 的 query 串换取本次认证会话的 sessionId。
    返回 (sessionId, redirect_url) 或 (None, None)
    """
    url = "%s/eportal/index.jsp?%s" % (PORTAL, query_string)
    try:
        r = _http_get(session, url)
    except Exception as e:
        log("获取会话失败: %s" % e, "WARN")
        return None, None

    loc = r.header("location")
    if not loc:
        return None, None

    sid = (parse_qs(urlparse(loc).query).get("sessionId") or [None])[0]
    fix_jsessionid(session)
    return sid, loc


def discover_query_string(session):
    """
    掉线时访问 http 探测地址会被网关重定向到认证页，从重定向地址里拿到
    本次真实可用的 query 串（含 wlanuserip / nasip / wlanacname / mac）。
    这是官方推荐做法，比自己拼参数可靠得多。
    """
    for url in PROBE_URLS + ["http://123.123.123.123", "http://2.2.2.2"]:
        try:
            r = _http_get(session, url)
        except Exception:
            continue

        loc = r.header("location")
        if "eportal/index.jsp" in loc and "?" in loc:
            return loc.split("?", 1)[1]

        body = ""
        try:
            body = r.text or ""
        except Exception:
            pass
        m = re.search(r"top\.self\.location\.href='([^']*eportal/index\.jsp\?[^']*)'", body)
        if m:
            return m.group(1).split("?", 1)[1]
        m = re.search(r"eportal/index\.jsp\?([^'\"<\s]+)", body)
        if m:
            return m.group(1)

    return None


def build_local_query(ip, mac):
    """拿不到网关重定向时的兜底：用本机 IP/MAC + 已知 nasIp 拼 query 串"""
    return ("wlanuserip=%s&wlanacname=776e154f4e46ba9648c96a73c8d36a07&ssid=&"
            "nasip=8a2882ecf31e329fafc8d6e52baccbe3&mac=%s" % (ip, mac))


# ============================ 登录 ============================
def do_login_once(session):
    """
    完整的一次认证尝试。成功返回 True。

    依次尝试三条路子（前一条失败才走后面）：
      1) 网关重定向拿到的真实 queryString → /portal/portalAuthen/login
      2) 本地拼的 queryString          → /portal/portalAuthen/login
      3) 工作流接口 flowIdentityVerify（新版流程认证，兜底）

    三条都失败且允许弹浏览器时，直接把认证页面打开，让无感知认证接管。
    """
    ip = get_local_ip()
    mac = get_mac()
    log("本机 IP=%s MAC=%s" % (ip, mac))

    # 记进 state，供 GUI 显示
    try:
        _st = load_state()
        _st["ip"] = ip
        _st["mac"] = mac
        save_state(_st)
    except Exception:
        pass

    # 拿不到有效 IP 说明 Wi-Fi 根本没关联上，认证接口打了也没用
    if not ip or ip.startswith("0.") or not mac:
        log("没有有效的 IP/MAC（Wi-Fi 可能没连上），本次跳过认证", "WARN")
        return False

    candidates = []
    qs = discover_query_string(session)
    if qs:
        log("从网关重定向取得真实 queryString")
        candidates.append(("网关", qs))
    candidates.append(("本地拼接", build_local_query(ip, mac)))

    for idx, (src, query_string) in enumerate(candidates):
        sid, redirect_url = portal_session_from_query(session, query_string)
        if not sid:
            log("%s 的 queryString 没换到 sessionId，跳过" % src, "WARN")
            continue
        log("sessionId=%s（来自%s，第 %d 个）" % (sid, src, idx + 1))

        if try_portal_login(session, sid, query_string, mac):
            return True
        if try_flow_verify(session, sid, ip, mac, query_string):
            return True

    log("所有接口认证方式均失败", "ERROR")
    return False


def open_portal_in_browser(session):
    """
    最后手段：用默认浏览器打开认证页。
    学校已开启「无感知认证」，浏览器里往往不用输密码就自动过了。
    """
    ip = get_local_ip()
    mac = get_mac()
    url = "%s/eportal/index.jsp?%s" % (PORTAL, build_local_query(ip, mac))
    try:
        os.startfile(url)   # Windows 专用，用默认浏览器打开
        log("已用浏览器打开认证页，请在浏览器里确认（无感知认证通常会自动通过）", "ACTION")
        return True
    except Exception as e:
        log("打开浏览器失败: %s" % e, "WARN")
    return False


def _json_of(r):
    """安全地把响应解析成 dict，解不开返回 {}"""
    try:
        t = (r.text or "").strip()
        if t.startswith("{"):
            return r.json()
    except Exception:
        pass
    return {}


def try_portal_login(session, sid, query_string, mac):
    body = {
        "password": PASSWORD,
        "queryString": query_string,
        "service": None,
        "userId": ACCOUNT,
        "autoLogin": True,
        "macAddr": norm_mac(mac),
        "mode": "pc",
        "sessionId": sid,
    }
    try:
        r = session.post(PORTAL + "/api/aggregation/portal/portalAuthen/login",
                         json_body=body, timeout=HTTP_TIMEOUT + 6)
        data = _json_of(r)
    except Exception as e:
        log("portalAuthen/login 请求异常: %s" % e, "WARN")
        return False

    d = data.get("data") or {}
    msg = d.get("message") or data.get("message") or ""
    if d.get("result") == "success" or data.get("code") == 200 and d.get("userIndex"):
        log("认证成功（portalAuthen/login），userIndex=%s" % d.get("userIndex"))
        return True

    log("portalAuthen/login 失败: %s" % (msg or json.dumps(data, ensure_ascii=False)[:200]), "WARN")
    explain(msg)
    return False


def try_flow_verify(session, sid, ip, mac, query_string):
    """工作流接口兜底（新版流程认证）"""
    node = None
    try:
        r = session.post(PORTAL + "/eportal/workFlow/getCurrentNode",
                         json_body={"sessionId": sid, "flowKey": "portal_auth"},
                         timeout=HTTP_TIMEOUT)
        node = (_json_of(r).get("data") or {})
    except Exception:
        node = {}

    flow_sid = None
    fsi = node.get("flowSessionInfo") or {}
    if isinstance(fsi, dict):
        flow_sid = (fsi.get("flowParam") or {}).get("flowSessionId")
    flow_sid = flow_sid or node.get("sessionId") or sid

    body = {
        "nodeIp": ip,
        "nodeMac": norm_mac(mac),
        "flowParam": {
            "currentStage": "AUTHENTICATION",
            "flowSessionId": flow_sid,
            "code": "no",
            "state": None,
            "queryString": query_string,
            "mode": None,
        },
        "userName": ACCOUNT,
        "userPassword": PASSWORD,
        "isEncrypted": False,
        "authenticationMethod": "ACCOUNT_PASSWORD",
        "mode": "pc",
        "sessionId": sid,
    }
    try:
        r = session.post(PORTAL + "/api/aggregation/portal/flowProcedure/flowIdentityVerify",
                         json_body=body, timeout=HTTP_TIMEOUT + 6)
        data = _json_of(r)
    except Exception as e:
        log("flowIdentityVerify 请求异常: %s" % e, "WARN")
        return False

    d = data.get("data") or {}
    if d.get("verifySuccess"):
        log("认证成功（flowIdentityVerify）")
        return True
    msg = d.get("message") or data.get("message") or ""
    log("flowIdentityVerify 失败: %s" % (msg or json.dumps(data, ensure_ascii=False)[:200]), "WARN")
    explain(msg)
    return False


ERROR_HINTS = [
    ("密码错误", "账号或密码不对，请打开图形面板「设置」页修改，或编辑 config.json"),
    ("密码不正确", "账号或密码不对，请打开图形面板「设置」页修改，或编辑 config.json"),
    ("用户不存在", "学号写错了，请检查 config.json 里的 account"),
    ("达到同时在线用户数量上限", "已有 2 台设备在线。等约 15 分钟让旧会话释放，或先在别的设备上注销"),
    ("在线用户数量上限", "已有 2 台设备在线。等约 15 分钟让旧会话释放，或先在别的设备上注销"),
    ("RD103", "运营商侧认证失败（移动/联通/电信链路问题），需联系网络中心"),
    ("RD204", "运营商侧认证失败（账号在运营商侧有问题），需联系网络中心"),
    ("已经在线", "当前已经在线，无需重复登录"),
]


def explain(msg):
    msg = msg or ""
    for key, hint in ERROR_HINTS:
        if key in msg:
            log("提示: %s" % hint, "HINT")
            return


# ============================ 保活 ============================
def keepalive(session, state):
    """
    给认证会话发心跳，减少闲置被踢的概率。

    湘大新版门户的心跳接口是 flowProcedure/heartbeat，服务端返回
    {"heartBeat": 300} 表示要求每 300 秒心跳一次。
    """
    sid = state.get("sessionId")
    if not sid:
        refresh_session(session, state)
        sid = state.get("sessionId")
        if not sid:
            return False
    try:
        r = session.post(PORTAL + "/api/aggregation/portal/flowProcedure/heartbeat",
                         json_body={"sessionId": sid}, timeout=HTTP_TIMEOUT)
        data = _json_of(r)
    except Exception as e:
        log("保活心跳请求异常: %s" % e, "WARN")
        return False

    d = data.get("data") or {}
    if data.get("code") == 200:
        beat = d.get("heartBeat")
        state["keepalive_ok"] = datetime.now().isoformat(timespec="seconds")
        if isinstance(beat, int) and beat > 0:
            state["heartbeat_sec"] = beat
        save_state(state)
        log("已发送保活心跳%s" % ("（服务端要求 %ss/次）" % beat if beat else ""))
        return True

    # session 过期就换一个新的，下次再发
    state["sessionId"] = None
    save_state(state)
    log("保活心跳失败: %s" % (data.get("message") or "未知原因"), "WARN")
    return False


def refresh_session(session, state):
    """重新获取一个 sessionId 存进 state，供保活使用"""
    qs = discover_query_string(session) or build_local_query(get_local_ip(), get_mac())
    sid, _ = portal_session_from_query(session, qs)
    if sid:
        state["sessionId"] = sid
        state["queryString"] = qs
        save_state(state)
    return sid


# ============================ Wi-Fi 关联 ============================
def ensure_wifi():
    """
    确保已关联 SSID。netsh wlan connect 在非管理员下会报 error 5，
    所以失败时只提示，不影响后续流程（大多数情况 Wi-Fi 本来就是连着的）。
    """
    try:
        import subprocess
        out = subprocess.run(["netsh", "wlan", "show", "interfaces"],
                             capture_output=True, text=True, timeout=10,
                             encoding="utf-8", errors="replace").stdout
        if SSID in out and "已连接" in out or "connected" in out.lower() and SSID in out:
            return True
    except Exception:
        pass

    try:
        import subprocess
        r = subprocess.run(["netsh", "wlan", "connect", "name=%s" % SSID],
                           capture_output=True, text=True, timeout=15,
                           encoding="utf-8", errors="replace")
        if r.returncode == 0:
            log("已发起 Wi-Fi 连接: %s" % SSID)
            time.sleep(6)
            return True
        log("Wi-Fi 连接需要管理员权限（error 5）。如果 Wi-Fi 已自动连上可忽略此提示。", "WARN")
    except Exception as e:
        log("Wi-Fi 连接异常: %s" % e, "WARN")
    return False


# ============================ 主流程 ============================
PID_FILE = os.path.join(BASE_DIR, "daemon.pid")


def _pid_alive(pid):
    """判断某个进程号是否还活着（Windows 下用 tasklist）"""
    try:
        import subprocess
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                           capture_output=True, text=True, timeout=10,
                           encoding="utf-8", errors="replace")
        return str(pid) in (r.stdout or "")
    except Exception:
        return False


def acquire_lock():
    """
    单实例锁：防止重复双击启动出好几个守护进程，
    多个进程同时打认证接口会增加账号被风控的风险。
    """
    try:
        if os.path.exists(PID_FILE):
            old = io_read_pid()
            if old and old != os.getpid() and _pid_alive(old):
                return old
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass
    return None


def io_read_pid():
    try:
        with open(PID_FILE, "r", encoding="utf-8") as f:
            return int((f.read() or "").strip())
    except Exception:
        return None


def release_lock():
    try:
        if io_read_pid() == os.getpid():
            os.remove(PID_FILE)
    except Exception:
        pass


def relogin(session, state):
    log("检测到离线，开始重新认证 ...", "ACTION")
    ensure_wifi()

    if do_login_once(session):
        time.sleep(2)
        # 认证完再确认一次，避免接口说成功实际没通
        for _ in range(3):
            if is_online(session):
                log("网络已恢复 ✅", "OK")
                state["last_login"] = datetime.now().isoformat(timespec="seconds")
                state["fail_count"] = 0
                state["relogin_fail"] = 0
                refresh_session(session, state)
                save_state(state)
                return True
            time.sleep(3)
        log("认证接口返回成功，但网络探测仍不通（可能是运营商链路问题）", "WARN")
        return False

    # 接口全挂：累计失败次数，攒够就弹浏览器交给「无感知认证」
    n = int(state.get("relogin_fail") or 0) + 1
    state["relogin_fail"] = n
    save_state(state)

    if n >= BROWSER_FALLBACK_AFTER:
        log("接口认证连续失败 %d 次，改用浏览器打开认证页" % n, "ACTION")
        if open_portal_in_browser(session):
            # 给用户/无感认证留点时间
            for _ in range(10):
                time.sleep(3)
                if is_online(session):
                    log("网络已恢复 ✅（浏览器认证生效）", "OK")
                    state["last_login"] = datetime.now().isoformat(timespec="seconds")
                    state["fail_count"] = 0
                    state["relogin_fail"] = 0
                    save_state(state)
                    return True
            log("浏览器认证未在 30 秒内生效，稍后重试", "WARN")
    return False


def run_once(session, state):
    st, detail = probe_once(session)
    if st == "online":
        return True
    log("网络状态: %s (%s)" % (st, detail.get("location", "")[:120]), "WARN")
    return relogin(session, state)


def run_watch(interval=CHECK_INTERVAL):
    other = acquire_lock()
    if other:
        log("已有守护进程在运行（PID %d），本次启动退出，避免重复认证" % other, "WARN")
        print("已经在运行了（PID %d），无需重复启动。" % other)
        print("日志: %s" % LOG_FILE)
        return

    try:
        _watch_loop(interval)
    finally:
        release_lock()


def _watch_loop(interval):
    session = make_session()
    state = load_state()

    tune_gc()          # 常驻前先做一次 GC 调优

    log("=" * 60)
    log("校园网自动重连守护已启动 (PID %d)" % os.getpid())
    log("账号=%s  SSID=%s  检查间隔=%ds  保活间隔=%ds"
        % (mask(ACCOUNT), SSID, CHECK_INTERVAL, KEEPALIVE_INTERVAL))
    if not is_configured(_CFG):
        log("还没有填写账号密码！请打开图形面板的「设置」页填写，否则无法自动认证", "WARN")
    log("日志: %s" % LOG_FILE)
    log("=" * 60)

    fail = 0
    last_ka = 0.0
    last_try = 0.0

    # 把 IP/MAC 写进 state，GUI 才能显示（每轮复查 IP，DHCP 续约后可能变）
    def _touch_ipmac(stt):
        try:
            stt["ip"] = get_local_ip()
            if not stt.get("mac"):
                stt["mac"] = get_mac()
            save_state(stt)
        except Exception:
            pass

    _touch_ipmac(state)

    # 启动时先来一次
    st, _ = probe_once(session)
    if st == "online":
        log("当前在线 ✅")
        refresh_session(session, state)
    else:
        relogin(session, state)
        last_try = time.time()

    while True:
        try:
            time.sleep(interval)

            st, detail = probe_once(session)
            _touch_ipmac(state)

            if st == "online":
                if fail:
                    log("网络已恢复 ✅", "OK")
                fail = 0
                state["fail_count"] = 0

                # 定时保活
                now = time.time()
                if KEEPALIVE_INTERVAL and now - last_ka >= KEEPALIVE_INTERVAL:
                    keepalive(session, state)
                    last_ka = now
                trim_memory()       # 休眠前把工作集还给系统
                continue

            # 离线
            fail += 1
            state["fail_count"] = fail
            save_state(state)
            log("第 %d 次探测失败（%s），阈值 %d" % (fail, st, FAIL_THRESHOLD), "WARN")

            if fail < FAIL_THRESHOLD:
                continue

            # 失败退避，避免高频打认证接口把账号锁了
            if time.time() - last_try < RETRY_BACKOFF:
                continue
            last_try = time.time()

            if relogin(session, state):
                fail = 0
                last_ka = time.time()
            else:
                log("本次重连失败，%d 秒后重试" % RETRY_BACKOFF, "ERROR")

        except KeyboardInterrupt:
            log("收到退出信号，守护结束")
            return
        except Exception as e:
            log("主循环异常: %s" % e, "ERROR")
            try:
                import traceback      # 只在真出异常时才加载，平时不占内存
                log(traceback.format_exc()[:800], "ERROR")
            except Exception:
                pass
            time.sleep(10)


def run_diag(interval=0):
    session = make_session()
    ip = get_local_ip()
    mac = get_mac()
    st, detail = probe_once(session)
    print("=" * 60)
    print("配置文件    :", CONFIG_FILE,
          "" if is_configured(_CFG) else "（账号或密码为空！）")
    print("账号        :", mask(ACCOUNT) if ACCOUNT else "（未填写）")
    print("本机 IP     :", ip)
    print("本机 MAC    :", mac)
    print("目标 SSID   :", SSID)
    print("网络状态    :", {"online": "在线 ✅", "portal": "被劫持到认证页（离线）",
                          "down": "不通（可能是 Wi-Fi 没连上）"}.get(st, st))
    if detail.get("location"):
        print("跳转地址    :", detail["location"][:200])
    qs = discover_query_string(session)
    print("可用 query  :", (qs[:160] + "...") if qs else "（未取到，说明当前在线）")
    if qs:
        sid, loc = portal_session_from_query(session, qs)
        print("sessionId   :", sid)
        print("门户地址    :", (loc or "")[:200])
    print("日志文件    :", LOG_FILE)
    print("=" * 60)


def main():
    import argparse          # 只有命令行模式才需要，守护进程不加载

    ap = argparse.ArgumentParser(description="XTU 校园网自动重连")
    ap.add_argument("--once", action="store_true", help="检测一次并尝试恢复，然后退出")
    ap.add_argument("--check", action="store_true", help="只检测是否在线")
    ap.add_argument("--login", action="store_true", help="强制登录一次")
    ap.add_argument("--diag", action="store_true", help="打印诊断信息")
    ap.add_argument("--interval", type=int, default=CHECK_INTERVAL, help="检查间隔（秒）")
    args = ap.parse_args()

    session = make_session()
    state = load_state()

    if args.check:
        st, detail = probe_once(session)
        print({"online": "在线 ✅", "portal": "离线（需要认证）",
               "down": "不通（Wi-Fi 可能没连）"}.get(st, st))
        return 0 if st == "online" else 1

    if args.diag:
        run_diag()
        return 0

    if args.login:
        ok = do_login_once(session)
        print("登录结果:", "成功 ✅" if ok else "失败 ❌")
        if ok:
            refresh_session(session, state)
        return 0 if ok else 1

    if args.once:
        ok = run_once(session, state)
        print("结果:", "在线 ✅" if ok else "仍未恢复 ❌")
        return 0 if ok else 1

    run_watch(args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
