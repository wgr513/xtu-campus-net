# -*- coding: utf-8 -*-
"""
XTU 校园网自动重连 —— 图形控制面板

设计要点
------------------------------------------------------------
1. GUI 是**独立进程**，只在用户打开面板时运行，关掉就退出，不常驻；
   常驻的守护进程（campus_net.py）保持无 GUI，一个窗口都不开。
2. 所有重活（diag / 重连 / 开关守护）都通过 subprocess 调用 campus_net.py，
   GUI 自己不导入认证逻辑，避免把网络逻辑和界面绑死。
3. 纯 tkinter/ttk（标准库自带），不需要装 PyQt。
4. 每 2 秒刷新一次状态，数据来源是 daemon.pid + state.json + 日志尾部，
   不直接打网络，所以界面本身不吃 CPU。
5. 账号密码存在 config.json（不在代码里），本面板负责读写它。
"""

import os
import re
import sys
import json
import time
import subprocess
import threading
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import tkinter as tk
from tkinter import scrolledtext, messagebox

import config as cfgmod

SCRIPT = os.path.join(BASE, "campus_net.py")
PID_FILE = os.path.join(BASE, "daemon.pid")
STATE_FILE = os.path.join(BASE, "state.json")
LOG_FILE = os.path.join(BASE, "logs", "campus_net.log")
VBS = os.path.join(BASE, "_silent_start.vbs")
CONFIG_FILE = cfgmod.CONFIG_FILE
PYEXE = sys.executable

CREATE_NO_WINDOW = 0x08000000

# ============================ 配色 ============================
C_SIDEBAR = "#1f2733"
C_SIDEBAR_HOVER = "#2c3746"
C_SIDEBAR_TEXT = "#aeb8c6"
C_SIDEBAR_TEXT_ON = "#ffffff"

C_BG = "#f4f6f9"
C_CARD = "#ffffff"
C_BORDER = "#e3e7ed"
C_TEXT = "#1a1d23"
C_SUB = "#6b7280"
C_MUTED = "#9aa2ae"

C_OK = "#12a150"
C_WARN = "#c47b00"
C_ERR = "#dc2626"
C_ACCENT = "#2f6fed"
C_ACCENT_DARK = "#1e57d0"
C_ACCENT_SOFT = "#eaf1ff"

FONT = "Microsoft YaHei UI"
MONO = "Consolas"


# ============================ 读状态（不碰网络） ============================
def read_pid():
    try:
        with open(PID_FILE, "r", encoding="utf-8") as f:
            return int((f.read() or "").strip())
    except Exception:
        return None


def pid_alive(pid):
    if not pid:
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                           capture_output=True, text=True, timeout=8,
                           encoding="utf-8", errors="replace",
                           creationflags=CREATE_NO_WINDOW)
        return str(pid) in (r.stdout or "")
    except Exception:
        return False


def read_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def read_log_tail(n=200):
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            return f.readlines()[-n:]
    except Exception:
        return []


def last_online_from_log():
    """日志里最后一条在线/离线判断"""
    for line in reversed(read_log_tail(400)):
        if "当前在线" in line or "网络已恢复" in line:
            return True, line.strip()
        if "掉线" in line or "探测失败" in line or "离线" in line:
            return False, line.strip()
    return None, ""


def run_bg(args, on_done=None):
    """后台跑一个 campus_net.py 子命令，不卡界面"""
    def worker():
        try:
            r = subprocess.run([PYEXE, SCRIPT] + args,
                               capture_output=True, text=True, timeout=120,
                               encoding="utf-8", errors="replace",
                               creationflags=CREATE_NO_WINDOW, cwd=BASE)
            out = (r.stdout or "") + (r.stderr or "")
        except Exception as e:
            out = "执行失败: %s" % e
        if on_done:
            try:
                on_done(out)
            except Exception:
                pass
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return t


def fmt_age(iso):
    """把 iso 时间转成「x 分钟前」"""
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso)
        sec = (datetime.now() - dt).total_seconds()
        if sec < 0:
            return "刚刚"
        if sec < 60:
            return "%d 秒前" % int(sec)
        if sec < 3600:
            return "%d 分钟前" % int(sec // 60)
        if sec < 86400:
            return "%d 小时前" % int(sec // 3600)
        return "%d 天前" % int(sec // 86400)
    except Exception:
        return "—"


# ============================ 小控件 ============================
def mk_button(parent, text, cmd, kind="normal", width=None):
    """
    扁平风格按钮，带鼠标悬停效果。

    注意：不用 tk 原生的 state="disabled"，因为它会强制走 disabledforeground，
    配色不受控（浅灰字压在浅底上完全看不清）。这里用 _enabled 标志位自己管，
    点击时判断标志位决定要不要执行回调。
    """
    if kind == "primary":
        bg, fg, hover = C_ACCENT, "#ffffff", C_ACCENT_DARK
        dis_bg, dis_fg = "#e6ebf3", "#7b8798"
    elif kind == "danger":
        bg, fg, hover = "#fdecec", C_ERR, "#fbdbdb"
        dis_bg, dis_fg = "#f2f4f7", "#aab2be"
    else:
        bg, fg, hover = "#eef1f5", C_TEXT, "#e2e7ee"
        dis_bg, dis_fg = "#f2f4f7", "#aab2be"

    def guarded():
        if b._enabled:
            cmd()

    b = tk.Button(parent, text=text, command=guarded,
                  font=(FONT, 9), relief="flat", bd=0,
                  padx=18, pady=8, cursor="hand2",
                  bg=bg, fg=fg,
                  activebackground=hover, activeforeground=fg,
                  highlightthickness=0)
    if width:
        b.configure(width=width)

    b._enabled = True
    b._normal_bg = bg
    b._disabled_bg = dis_bg
    b._normal_fg = fg
    b._disabled_fg = dis_fg

    def on_enter(_):
        b.configure(bg=hover if b._enabled else dis_bg)

    def on_leave(_):
        b.configure(bg=b._normal_bg if b._enabled else b._disabled_bg)

    b.bind("<Enter>", on_enter)
    b.bind("<Leave>", on_leave)
    return b


def set_btn_enabled(btn, enabled):
    """切换按钮可用状态（自己管配色，不用 tk 原生 disabled）"""
    btn._enabled = bool(enabled)
    if enabled:
        btn.configure(bg=btn._normal_bg, fg=btn._normal_fg,
                      cursor="hand2",
                      activebackground=btn._normal_bg)
    else:
        btn.configure(bg=btn._disabled_bg, fg=btn._disabled_fg,
                      cursor="arrow",
                      activebackground=btn._disabled_bg)


def mk_card(parent, accent=None):
    """白色卡片，可选顶部一条彩色强调线"""
    wrap = tk.Frame(parent, bg=C_CARD, highlightbackground=C_BORDER,
                    highlightthickness=1)
    if accent:
        tk.Frame(wrap, bg=accent, height=3).pack(fill="x", side="top")
    return wrap


# ============================ 主窗口 ============================
class App(object):
    def __init__(self, root):
        self.root = root
        self.root.title("校园网自动连接 · XTU-STUDENT")
        self.root.configure(bg=C_BG)
        self.root.geometry("880x700")
        self.root.minsize(820, 640)

        # 高 DPI 适配（Windows 缩放 125%/150% 下字不糊）
        try:
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        try:
            ico = os.path.join(BASE, "app.ico")
            if os.path.exists(ico):
                self.root.iconbitmap(ico)
        except Exception:
            pass

        self.cfg = cfgmod.load_config()
        self.page = "status"
        self._nav_buttons = {}
        self._pages = {}

        self._build()

        self.show_page("status")
        self.refresh()
        self.root.after(2000, self._tick)

    # ---------- 整体布局 ----------
    def _build(self):
        # 左侧导航
        self.sidebar = tk.Frame(self.root, bg=C_SIDEBAR, width=192)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        title = tk.Frame(self.sidebar, bg=C_SIDEBAR)
        title.pack(fill="x", padx=20, pady=(22, 6))
        tk.Label(title, text="校园网", bg=C_SIDEBAR, fg="#ffffff",
                 font=(FONT, 15, "bold"), anchor="w").pack(fill="x")
        tk.Label(title, text="XTU-STUDENT 自动连接", bg=C_SIDEBAR,
                 fg="#7c8798", font=(FONT, 8), anchor="w").pack(fill="x",
                                                               pady=(2, 0))

        tk.Frame(self.sidebar, bg="#2c3746", height=1).pack(
            fill="x", padx=18, pady=(16, 12))

        for key, label in (("status", "运行状态"),
                           ("settings", "账号设置"),
                           ("about", "关于")):
            b = tk.Label(self.sidebar, text="   " + label, bg=C_SIDEBAR,
                         fg=C_SIDEBAR_TEXT, font=(FONT, 10),
                         anchor="w", padx=14, pady=11, cursor="hand2")
            b.pack(fill="x", padx=12, pady=1)
            b.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            b.bind("<Enter>", lambda e, k=key: self._nav_hover(k, True))
            b.bind("<Leave>", lambda e, k=key: self._nav_hover(k, False))
            self._nav_buttons[key] = b

        # 底部版本信息
        foot = tk.Frame(self.sidebar, bg=C_SIDEBAR)
        foot.pack(side="bottom", fill="x", padx=20, pady=16)
        tk.Label(foot, text="v2.0 · 开源", bg=C_SIDEBAR, fg="#5d6878",
                 font=(FONT, 8), anchor="w").pack(fill="x")

        # 右侧内容区
        self.content = tk.Frame(self.root, bg=C_BG)
        self.content.pack(side="left", fill="both", expand=True)

        self._pages["status"] = self._build_status_page(self.content)
        self._pages["settings"] = self._build_settings_page(self.content)
        self._pages["about"] = self._build_about_page(self.content)

        # 底部状态条（所有页面共用）
        self.status_bar = tk.Label(self.root, text="就绪", bg="#eef1f5",
                                   fg=C_SUB, font=(FONT, 8), anchor="w",
                                   padx=16, pady=5)
        self.status_bar.pack(side="bottom", fill="x")

    def _nav_hover(self, key, entering):
        b = self._nav_buttons[key]
        if key == self.page:
            return
        b.configure(bg=C_SIDEBAR_HOVER if entering else C_SIDEBAR)

    def show_page(self, key):
        for k, b in self._nav_buttons.items():
            if k == key:
                b.configure(bg=C_ACCENT, fg=C_SIDEBAR_TEXT_ON)
            else:
                b.configure(bg=C_SIDEBAR, fg=C_SIDEBAR_TEXT)
        for k, f in self._pages.items():
            if k == key:
                f.pack(fill="both", expand=True)
            else:
                f.pack_forget()
        self.page = key
        if key == "settings":
            self._load_settings()

    # ---------- 页面 1：运行状态 ----------
    def _build_status_page(self, parent):
        page = tk.Frame(parent, bg=C_BG)

        head = tk.Frame(page, bg=C_BG)
        head.pack(fill="x", padx=26, pady=(24, 14))
        tk.Label(head, text="运行状态", bg=C_BG, fg=C_TEXT,
                 font=(FONT, 16, "bold")).pack(side="left")

        # ---- 状态卡 ----
        self.card_status = mk_card(page)
        self.card_status.pack(fill="x", padx=26, pady=(0, 14))

        # 彩色状态强调条（颜色随状态变）
        self.accent_bar = tk.Frame(self.card_status, bg=C_MUTED, height=3)
        self.accent_bar.pack(fill="x", side="top")

        row1 = tk.Frame(self.card_status, bg=C_CARD)
        row1.pack(fill="x", padx=20, pady=(16, 4))

        self.dot = tk.Canvas(row1, width=14, height=14, bg=C_CARD,
                             highlightthickness=0)
        self.dot.pack(side="left", pady=(4, 0))
        self.dot_id = self.dot.create_oval(2, 2, 12, 12, fill=C_MUTED, outline="")

        self.lbl_net = tk.Label(row1, text="检测中…", bg=C_CARD, fg=C_TEXT,
                                font=(FONT, 14, "bold"))
        self.lbl_net.pack(side="left", padx=(10, 0))

        self.lbl_daemon = tk.Label(row1, text="", bg=C_CARD, fg=C_SUB,
                                   font=(FONT, 9))
        self.lbl_daemon.pack(side="right", pady=(4, 0))

        # 账号未配置时的提醒
        self.lbl_warn = tk.Label(self.card_status, text="", bg=C_CARD,
                                 fg=C_WARN, font=(FONT, 9), anchor="w")
        self.lbl_warn.pack(fill="x", padx=20)

        # 分隔线
        tk.Frame(self.card_status, bg=C_BORDER, height=1).pack(
            fill="x", padx=20, pady=(10, 0))

        # 详细信息网格
        grid = tk.Frame(self.card_status, bg=C_CARD)
        grid.pack(fill="x", padx=20, pady=(12, 18))

        self.fields = {}
        specs = [("account", "登录账号"), ("ip", "本机 IP"),
                 ("mac", "认证 MAC"), ("keep", "上次保活"),
                 ("login", "上次重连"), ("ssid", "Wi-Fi 名称")]
        for i, (key, label) in enumerate(specs):
            r, c = divmod(i, 2)
            cell = tk.Frame(grid, bg=C_CARD)
            cell.grid(row=r, column=c, sticky="ew", padx=(0, 24), pady=5)
            tk.Label(cell, text=label, bg=C_CARD, fg=C_MUTED,
                     font=(FONT, 8), anchor="w").pack(fill="x")
            v = tk.Label(cell, text="—", bg=C_CARD, fg=C_TEXT,
                         font=(MONO, 10), anchor="w")
            v.pack(fill="x")
            self.fields[key] = v
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        # ---- 按钮区 ----
        btns = tk.Frame(page, bg=C_BG)
        btns.pack(fill="x", padx=26, pady=(0, 14))

        self.btn_start = mk_button(btns, "启动守护", self.on_start, "primary")
        self.btn_start.pack(side="left")
        self.btn_stop = mk_button(btns, "停止守护", self.on_stop, "danger")
        self.btn_stop.pack(side="left", padx=(8, 0))
        self.btn_relogin = mk_button(btns, "立即重连", self.on_relogin)
        self.btn_relogin.pack(side="left", padx=(8, 0))
        self.btn_diag = mk_button(btns, "诊断", self.on_diag)
        self.btn_diag.pack(side="left", padx=(8, 0))

        # ---- 日志卡 ----
        logcard = mk_card(page)
        logcard.pack(fill="both", expand=True, padx=26, pady=(0, 20))

        loghead = tk.Frame(logcard, bg=C_CARD)
        loghead.pack(fill="x", padx=18, pady=(12, 6))
        tk.Label(loghead, text="运行日志", bg=C_CARD, fg=C_TEXT,
                 font=(FONT, 10, "bold")).pack(side="left")
        self.chk_auto = tk.BooleanVar(value=True)
        tk.Checkbutton(loghead, text="自动滚动", variable=self.chk_auto,
                       bg=C_CARD, fg=C_SUB, activebackground=C_CARD,
                       font=(FONT, 8), selectcolor=C_CARD, bd=0,
                       highlightthickness=0, cursor="hand2").pack(side="right")

        self.log = scrolledtext.ScrolledText(
            logcard, height=10, wrap="none", bg="#fafbfc", fg="#303540",
            font=(MONO, 9), bd=0, relief="flat", insertbackground=C_TEXT,
            padx=10, pady=8)
        self.log.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.log.tag_configure("WARN", foreground=C_WARN)
        self.log.tag_configure("ERR", foreground=C_ERR)
        self.log.tag_configure("OK", foreground=C_OK)
        self.log.configure(state="disabled")

        return page

    # ---------- 页面 2：账号设置 ----------
    def _build_settings_page(self, parent):
        page = tk.Frame(parent, bg=C_BG)

        head = tk.Frame(page, bg=C_BG)
        head.pack(fill="x", padx=26, pady=(24, 4))
        tk.Label(head, text="账号设置", bg=C_BG, fg=C_TEXT,
                 font=(FONT, 16, "bold")).pack(side="left")
        tk.Label(page, text="账号密码保存在本机 config.json 里，不会写进代码，也不会提交到 Git。",
                 bg=C_BG, fg=C_SUB, font=(FONT, 9), anchor="w").pack(
            fill="x", padx=26, pady=(0, 14))

        card = mk_card(page, accent=C_ACCENT)
        card.pack(fill="x", padx=26, pady=(0, 14))

        form = tk.Frame(card, bg=C_CARD)
        form.pack(fill="x", padx=22, pady=18)
        form.columnconfigure(1, weight=1)

        self.v_account = tk.StringVar()
        self.v_password = tk.StringVar()
        self.v_ssid = tk.StringVar()
        self.v_check = tk.StringVar()
        self.v_keep = tk.StringVar()
        self.v_fail = tk.StringVar()

        self._form_row(form, 0, "学号 / 账号", self.v_account,
                       "校园网登录账号，一般是学号", required=True)

        # 密码行：带「显示」开关
        cell = tk.Frame(form, bg=C_CARD)
        cell.grid(row=1, column=1, sticky="ew", pady=6)
        self.e_password = self._entry(cell, self.v_password, show="●")
        self.e_password.pack(side="left", fill="x", expand=True)
        self.v_showpw = tk.BooleanVar(value=False)
        tk.Checkbutton(cell, text="显示", variable=self.v_showpw,
                       command=self._toggle_pw,
                       bg=C_CARD, fg=C_SUB, activebackground=C_CARD,
                       font=(FONT, 8), selectcolor=C_CARD, bd=0,
                       highlightthickness=0, cursor="hand2").pack(
            side="left", padx=(10, 0), anchor="center")
        self._label(form, 1, "密码", required=True)

        self._form_row(form, 2, "Wi-Fi 名称", self.v_ssid,
                       "宿舍区是 XTU-STUDENT，公共区是 XTU-FREE")

        tk.Frame(form, bg=C_BORDER, height=1).grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=(14, 4))

        tk.Label(form, text="高级（一般不用改）", bg=C_CARD, fg=C_MUTED,
                 font=(FONT, 8), anchor="w").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(8, 2))

        self._form_row(form, 5, "检查间隔", self.v_check,
                       "多久探测一次网络（秒），默认 60")
        self._form_row(form, 6, "保活间隔", self.v_keep,
                       "多久发一次心跳（秒），服务器要求 300 内，建议 240")
        self._form_row(form, 7, "掉线判定", self.v_fail,
                       "连续几次探测失败才重连，默认 2，避免网络抖动误判")

        # 按钮区
        bar = tk.Frame(page, bg=C_BG)
        bar.pack(fill="x", padx=26, pady=(0, 14))
        mk_button(bar, "保存设置", self.on_save, "primary").pack(side="left")
        mk_button(bar, "保存并重启守护", self.on_save_restart).pack(
            side="left", padx=(8, 0))
        mk_button(bar, "恢复默认", self.on_reset).pack(side="left", padx=(8, 0))
        mk_button(bar, "打开配置文件", self.on_open_config).pack(
            side="left", padx=(8, 0))

        self.lbl_save = tk.Label(page, text="", bg=C_BG, fg=C_OK,
                                 font=(FONT, 9), anchor="w")
        self.lbl_save.pack(fill="x", padx=26)

        note = tk.Label(
            page,
            text=("说明：改完账号密码后，守护进程需要重启才会用新配置。\n"
                  "点「保存并重启守护」一步到位，或者先「停止守护」再「启动守护」。"),
            bg=C_BG, fg=C_MUTED, font=(FONT, 8), anchor="w", justify="left")
        note.pack(fill="x", padx=26, pady=(6, 0))

        return page

    def _label(self, parent, row, text, required=False):
        cell = tk.Frame(parent, bg=C_CARD)
        cell.grid(row=row, column=0, sticky="ne", padx=(0, 18), pady=(12, 6))
        line = text + (" *" if required else "")
        tk.Label(cell, text=line, bg=C_CARD, fg=C_TEXT,
                 font=(FONT, 9), anchor="w").pack(fill="x")
        return cell

    def _form_row(self, parent, row, text, var, hint="", required=False):
        self._label(parent, row, text, required)
        cell = tk.Frame(parent, bg=C_CARD)
        cell.grid(row=row, column=1, sticky="ew", pady=6)
        e = self._entry(cell, var)
        e.pack(fill="x")
        if hint:
            tk.Label(cell, text=hint, bg=C_CARD, fg=C_MUTED,
                     font=(FONT, 8), anchor="w").pack(fill="x", pady=(3, 0))

    def _entry(self, parent, var, show=None):
        e = tk.Entry(parent, textvariable=var, font=(FONT, 10),
                     bg="#ffffff", fg=C_TEXT, relief="flat",
                     highlightthickness=1, highlightbackground=C_BORDER,
                     highlightcolor=C_ACCENT, insertbackground=C_TEXT,
                     bd=0, show=show or "")
        return e

    def _toggle_pw(self):
        self.e_password.configure(show="" if self.v_showpw.get() else "●")

    # ---------- 页面 3：关于 ----------
    def _build_about_page(self, parent):
        page = tk.Frame(parent, bg=C_BG)

        head = tk.Frame(page, bg=C_BG)
        head.pack(fill="x", padx=26, pady=(24, 14))
        tk.Label(head, text="关于", bg=C_BG, fg=C_TEXT,
                 font=(FONT, 16, "bold")).pack(side="left")

        card = mk_card(page, accent=C_ACCENT)
        card.pack(fill="x", padx=26, pady=(0, 14))
        body = tk.Frame(card, bg=C_CARD)
        body.pack(fill="x", padx=22, pady=18)

        tk.Label(body, text="湘潭大学校园网自动认证 / 保活工具",
                 bg=C_CARD, fg=C_TEXT, font=(FONT, 11, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(body,
                 text=("宿舍区 XTU-STUDENT 长时间不用会被踢下线，"
                       "重新上网要点认证页很麻烦。\n"
                       "这个工具每 60 秒检查一次网络，在线时定时发心跳保活，"
                       "掉线后自动重新认证。"),
                 bg=C_CARD, fg=C_SUB, font=(FONT, 9), anchor="w",
                 justify="left").pack(fill="x", pady=(8, 0))

        tk.Frame(body, bg=C_BORDER, height=1).pack(fill="x", pady=14)

        items = [
            ("检测方式", "每分钟请求一次公网明文地址，看是否被劫持到认证页"),
            ("保活方式", "每 240 秒请求门户心跳接口，服务端要求 300 秒内"),
            ("重连方式", "网关 queryString → 本地拼接 queryString → 流程认证 → 浏览器兜底"),
            ("内存占用", "空闲时约 1~2MB 工作集（做过专门优化）"),
            ("权限要求", "不需要管理员权限，普通用户即可运行"),
            ("配置位置", CONFIG_FILE),
        ]
        for name, desc in items:
            row = tk.Frame(body, bg=C_CARD)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=name, bg=C_CARD, fg=C_MUTED,
                     font=(FONT, 9), width=10, anchor="w").pack(side="left")
            tk.Label(row, text=desc, bg=C_CARD, fg=C_TEXT,
                     font=(FONT, 9), anchor="w",
                     justify="left").pack(side="left", fill="x", expand=True)

        tk.Frame(body, bg=C_BORDER, height=1).pack(fill="x", pady=14)

        tk.Label(body,
                 text=("已知限制：Wi-Fi 关联层（自动连上某个 SSID）需要管理员权限，"
                       "本工具不处理，交给 Windows 自己重连；\n"
                       "本工具只负责认证会话层的自动恢复。"),
                 bg=C_CARD, fg=C_MUTED, font=(FONT, 8), anchor="w",
                 justify="left").pack(fill="x")

        return page

    # ---------- 设置读写 ----------
    def _load_settings(self):
        self.cfg = cfgmod.load_config()
        self.v_account.set(self.cfg.get("account", ""))
        self.v_password.set(self.cfg.get("password", ""))
        self.v_ssid.set(self.cfg.get("ssid", ""))
        self.v_check.set(str(self.cfg.get("check_interval", 60)))
        self.v_keep.set(str(self.cfg.get("keepalive_interval", 240)))
        self.v_fail.set(str(self.cfg.get("fail_threshold", 2)))
        self.lbl_save.configure(text="")

    def _collect_settings(self):
        """把界面上的值收集成 dict，返回 (dict, 错误信息)"""
        acc = self.v_account.get().strip()
        pwd = self.v_password.get().strip()
        if not acc:
            return None, "学号不能为空"
        if not pwd:
            return None, "密码不能为空"

        def num(var, name, lo, hi):
            try:
                v = int(str(var.get()).strip())
            except Exception:
                raise ValueError("%s 要填数字" % name)
            if not (lo <= v <= hi):
                raise ValueError("%s 要在 %d~%d 之间" % (name, lo, hi))
            return v

        try:
            check = num(self.v_check, "检查间隔", 10, 3600)
            keep = num(self.v_keep, "保活间隔", 60, 3600)
            fail = num(self.v_fail, "掉线判定", 1, 20)
        except ValueError as e:
            return None, str(e)

        out = dict(self.cfg)
        out.update({
            "account": acc,
            "password": pwd,
            "ssid": self.v_ssid.get().strip() or "XTU-STUDENT",
            "check_interval": check,
            "keepalive_interval": keep,
            "fail_threshold": fail,
        })
        return out, ""

    def on_save(self, silent=False):
        data, err = self._collect_settings()
        if err:
            self.lbl_save.configure(text="✗ " + err, fg=C_ERR)
            self.status_bar.configure(text=err)
            return False
        try:
            cfgmod.save_config(data)
        except Exception as e:
            self.lbl_save.configure(text="✗ 保存失败: %s" % e, fg=C_ERR)
            return False
        self.cfg = cfgmod.load_config()
        self.lbl_save.configure(
            text="✓ 已保存到 config.json（守护进程重启后生效）", fg=C_OK)
        self.status_bar.configure(text="设置已保存")
        if not silent:
            self.refresh()
        return True

    def on_save_restart(self):
        if not self.on_save(silent=True):
            return
        self.on_stop()
        time.sleep(0.5)
        self.on_start()
        self.lbl_save.configure(text="✓ 已保存，正在重启守护进程…", fg=C_OK)

    def on_reset(self):
        if not messagebox.askyesno("恢复默认", "只恢复间隔等参数，账号密码保留。继续？"):
            return
        acc, pwd = self.v_account.get(), self.v_password.get()
        self.v_check.set("60")
        self.v_keep.set("240")
        self.v_fail.set("2")
        self.v_ssid.set("XTU-STUDENT")
        self.v_account.set(acc)
        self.v_password.set(pwd)
        self.lbl_save.configure(text="已恢复默认值，记得点保存", fg=C_SUB)

    def on_open_config(self):
        try:
            if not os.path.exists(CONFIG_FILE):
                cfgmod.ensure_config()
            os.startfile(CONFIG_FILE)
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    # ---------- 状态刷新 ----------
    def _tick(self):
        try:
            self.refresh()
        finally:
            self.root.after(2000, self._tick)

    def refresh(self):
        pid = read_pid()
        alive = pid_alive(pid)
        st = read_state()

        # 守护进程状态
        if alive:
            self.lbl_daemon.configure(text="守护进程运行中 · PID %d" % pid, fg=C_OK)
            set_btn_enabled(self.btn_start, False)
            set_btn_enabled(self.btn_stop, True)
        else:
            self.lbl_daemon.configure(text="守护进程未运行", fg=C_MUTED)
            set_btn_enabled(self.btn_start, True)
            set_btn_enabled(self.btn_stop, False)

        # 在线状态
        online, _line = last_online_from_log()
        if online is True:
            self.dot.itemconfigure(self.dot_id, fill=C_OK)
            self.accent_bar.configure(bg=C_OK)
            self.lbl_net.configure(text="已连接", fg=C_OK)
        elif online is False:
            self.dot.itemconfigure(self.dot_id, fill=C_ERR)
            self.accent_bar.configure(bg=C_ERR)
            self.lbl_net.configure(text="离线 / 重连中", fg=C_ERR)
        else:
            self.dot.itemconfigure(self.dot_id, fill=C_MUTED)
            self.accent_bar.configure(bg=C_MUTED)
            self.lbl_net.configure(text="状态未知", fg=C_SUB)

        # 账号未配置提醒
        if not cfgmod.is_configured(self.cfg):
            self.lbl_warn.configure(
                text="⚠ 还没有设置账号密码，点左侧「账号设置」填写后才能真正自动认证")
        else:
            self.lbl_warn.configure(text="")

        # 详细字段
        acc = self.cfg.get("account", "")
        self.fields["account"].configure(
            text=cfgmod.mask(acc) if acc else "（未设置）")
        self.fields["ip"].configure(text=st.get("ip") or self._guess_ip() or "—")
        self.fields["mac"].configure(text=st.get("mac") or "—")
        self.fields["keep"].configure(text=fmt_age(st.get("keepalive_ok")))
        self.fields["login"].configure(text=fmt_age(st.get("last_login")))
        self.fields["ssid"].configure(text=self.cfg.get("ssid") or "—")

        self._render_log()

    def _guess_ip(self):
        for line in reversed(read_log_tail(300)):
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
            if m:
                return m.group(1)
        return ""

    def _render_log(self):
        lines = read_log_tail(200)
        if not lines:
            lines = ["（暂无日志）\n"]
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        for line in lines:
            tag = ""
            if "[WARN]" in line or "[HINT]" in line:
                tag = "WARN"
            elif "[ERROR]" in line:
                tag = "ERR"
            elif "[OK]" in line or "✅" in line:
                tag = "OK"
            if tag:
                self.log.insert("end", line, tag)
            else:
                self.log.insert("end", line)
        self.log.configure(state="disabled")
        if self.chk_auto.get():
            self.log.see("end")

    # ---------- 按钮动作 ----------
    def _busy(self, on, msg=""):
        for b in (self.btn_start, self.btn_stop, self.btn_relogin, self.btn_diag):
            set_btn_enabled(b, not on)
        self.status_bar.configure(text=msg or ("处理中…" if on else "就绪"))

    def on_start(self):
        pid = read_pid()
        if pid_alive(pid):
            self.status_bar.configure(text="守护进程已经在运行了")
            return
        self._busy(True, "正在启动守护进程…")

        def worker():
            try:
                subprocess.run(["wscript.exe", VBS], timeout=20,
                               creationflags=CREATE_NO_WINDOW, cwd=BASE)
            except Exception:
                pass
            time.sleep(3)
            self.root.after(0, lambda: (self._busy(False), self.refresh()))
        threading.Thread(target=worker, daemon=True).start()

    def on_stop(self):
        pid = read_pid()
        if not pid_alive(pid):
            self.status_bar.configure(text="守护进程本来就没在运行")
            self.refresh()
            return
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=15,
                           creationflags=CREATE_NO_WINDOW)
            try:
                os.remove(PID_FILE)
            except Exception:
                pass
            self.status_bar.configure(text="已停止守护进程")
        except Exception as e:
            self.status_bar.configure(text="停止失败: %s" % e)
        self.refresh()

    def on_relogin(self):
        self._busy(True, "正在重新认证…（最多 1 分钟）")

        def done(_out):
            self._busy(False)
            self.status_bar.configure(text="重连完成，详见日志")
            self.refresh()
        run_bg(["--once"], done)

    def on_diag(self):
        self._busy(True, "正在诊断…")

        def done(out):
            self._busy(False)
            self._show_text("诊断结果", out)
            self.refresh()
        run_bg(["--diag"], done)

    def _show_text(self, title, content):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("660x440")
        win.configure(bg=C_BG)
        try:
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        tk.Label(win, text=title, bg=C_BG, fg=C_TEXT,
                 font=(FONT, 12, "bold"), anchor="w").pack(
            fill="x", padx=18, pady=(16, 8))
        txt = scrolledtext.ScrolledText(win, wrap="word", bg="#ffffff",
                                        fg=C_TEXT, font=(MONO, 9),
                                        bd=0, relief="flat", padx=10, pady=8)
        txt.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        txt.insert("end", content or "（无输出）")
        txt.configure(state="disabled")
        mk_button(win, "关闭", win.destroy).pack(pady=(0, 14))


def main():
    root = tk.Tk()
    app = App(root)
    # 支持 --page settings|about|status 直接打开某个页（方便调试和截图）
    for i, a in enumerate(sys.argv):
        if a == "--page" and i + 1 < len(sys.argv):
            app.show_page(sys.argv[i + 1])
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
