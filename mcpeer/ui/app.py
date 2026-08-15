# -*- coding: utf-8 -*-
"""MCPeer 图形界面：深色主题，四个标签页（联机 / 开服 / 设置 / 关于）。

所有控件更新都在主线程完成：后台线程的事件先进入队列，
主线程每 100ms 轮询一次并更新界面。
"""

import os
import queue
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import util
from ..version import VERSION_STR

BG = "#141821"
BG2 = "#1c2330"
BG3 = "#232c3d"
FG = "#e8ecf3"
FG_DIM = "#8b96ab"
ACCENT = "#3ddc84"
WARN = "#f5a623"
ERROR = "#ff5f56"

LOG_TAGS = {"info": FG, "ok": ACCENT, "warn": WARN, "error": ERROR, "dim": FG_DIM}


class App:
    def __init__(self, controller):
        self.c = controller
        self.events = queue.Queue()
        self.c.set_sink(self.events.put)
        self.room_active = False
        self.server_running = False
        self._server_log_lines = 0
        self._engine_log_lines = 0

        self.root = tk.Tk()
        self.root.title(f"{VERSION_STR} — 我的世界跨省联机工具")
        self.root.geometry("1000x720")
        self.root.minsize(880, 620)
        self.root.configure(bg=BG)
        self._try_icon()
        self._styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll)

    # ---------------- 基础 ----------------
    def _try_icon(self):
        candidates = []
        if getattr(sys, "frozen", False):
            candidates.append(os.path.join(os.path.dirname(sys.executable), "icon.ico"))
        candidates.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                       "assets", "icon.ico"))
        for path in candidates:
            if os.path.isfile(path):
                try:
                    self.root.iconbitmap(default=path)
                except tk.TclError:
                    pass
                return

    def _styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG,
                        fieldbackground=BG2, bordercolor=BG3,
                        focuscolor=ACCENT, selectbackground=ACCENT,
                        selectforeground="#0b0f14", insertcolor=FG)
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=BG2, foreground=FG_DIM,
                        padding=(16, 8), font=("Microsoft YaHei UI", 10))
        style.map("TNotebook.Tab",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "#0b0f14")])
        style.configure("TButton", background=BG3, foreground=FG, padding=(12, 6))
        style.map("TButton",
                  background=[("active", "#2b3648"), ("pressed", "#1a2130")])
        style.configure("Accent.TButton", background=ACCENT, foreground="#0b0f14",
                        font=("Microsoft YaHei UI", 10, "bold"))
        style.map("Accent.TButton",
                  background=[("active", "#5ceca0"), ("pressed", "#2bb46a")])
        style.configure("Danger.TButton", background="#5a2a2a", foreground=FG)
        style.map("Danger.TButton", background=[("active", "#7a3a3a")])
        style.configure("TEntry", fieldbackground=BG2, foreground=FG, padding=4)
        style.configure("TCombobox", fieldbackground=BG2, foreground=FG, arrowcolor=FG)
        style.configure("TSpinbox", fieldbackground=BG2, foreground=FG, arrowcolor=FG)
        style.configure("TCheckbutton", background=BG, foreground=FG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Dim.TLabel", background=BG, foreground=FG_DIM)
        style.configure("Title.TLabel", background=BG, foreground=FG,
                        font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("Code.TLabel", background=BG2, foreground=ACCENT,
                        font=("Consolas", 20, "bold"), padding=(10, 4))
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=BG2)
        style.configure("TLabelframe", background=BG, foreground=FG_DIM)
        style.configure("TLabelframe.Label", background=BG, foreground=FG_DIM)

    # ---------------- 构建界面 ----------------
    def _build_ui(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=6)
        self._tab_connect(nb)
        self._tab_server(nb)
        self._tab_settings(nb)
        self._tab_about(nb)

    # ============ 联机标签页 ============
    def _tab_connect(self, nb):
        tab = ttk.Frame(nb)
        nb.add(tab, text="  联机  ")
        top = ttk.Frame(tab)
        top.pack(fill="both", expand=True, padx=10, pady=8)

        # ---- 房主卡片 ----
        host_card = ttk.Frame(top, style="Card.TFrame")
        host_card.pack(side="left", fill="both", expand=True, padx=(0, 6))
        ttk.Label(host_card, text="🏠 房主 —— 创建房间", style="Title.TLabel").pack(anchor="w", padx=12, pady=(12, 4))
        ttk.Label(host_card, text="先启动服务端（见“开服”页），再创建房间分享给朋友。",
                  style="Dim.TLabel").pack(anchor="w", padx=12)
        row = ttk.Frame(host_card, style="Card.TFrame")
        row.pack(anchor="w", padx=12, pady=8)
        ttk.Label(row, text="服务端端口:", style="Card.TLabel").pack(side="left")
        self.var_server_port = tk.StringVar(value=str(self.c.config.server_port))
        ttk.Entry(row, textvariable=self.var_server_port, width=8).pack(side="left", padx=6)
        self.btn_create = ttk.Button(row, text="创建房间", style="Accent.TButton",
                                     command=self._on_create_room)
        self.btn_create.pack(side="left", padx=8)
        ttk.Label(host_card, text="房间码（告诉你的朋友）:", style="Dim.TLabel").pack(anchor="w", padx=12, pady=(14, 2))
        code_row = ttk.Frame(host_card, style="Card.TFrame")
        code_row.pack(anchor="w", padx=12)
        self.lbl_code = ttk.Label(code_row, text="——————", style="Code.TLabel")
        self.lbl_code.pack(side="left")
        self.btn_copy_code = ttk.Button(code_row, text="复制", command=self._copy_code)
        self.btn_copy_code.pack(side="left", padx=8)
        self.btn_copy_code.state(["disabled"])
        self.lbl_peers = ttk.Label(host_card, text="在线玩家: 0", style="Dim.TLabel")
        self.lbl_peers.pack(anchor="w", padx=12, pady=6)

        # ---- 玩家卡片 ----
        player_card = ttk.Frame(top, style="Card.TFrame")
        player_card.pack(side="left", fill="both", expand=True, padx=(6, 0))
        ttk.Label(player_card, text="🎮 玩家 —— 加入房间", style="Title.TLabel").pack(anchor="w", padx=12, pady=(12, 4))
        ttk.Label(player_card, text="输入房主的房间码，即可在本地获得一个虚拟地址。",
                  style="Dim.TLabel").pack(anchor="w", padx=12)
        row = ttk.Frame(player_card, style="Card.TFrame")
        row.pack(anchor="w", padx=12, pady=8)
        ttk.Label(row, text="房间码:").pack(side="left")
        self.var_join_code = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_join_code, width=10,
                  font=("Consolas", 12)).pack(side="left", padx=6)
        self.btn_join = ttk.Button(row, text="加入房间", style="Accent.TButton",
                                   command=self._on_join_room)
        self.btn_join.pack(side="left", padx=8)
        ttk.Label(player_card, text="游戏内连接地址（加入成功后显示）:", style="Dim.TLabel").pack(anchor="w", padx=12, pady=(14, 2))
        addr_row = ttk.Frame(player_card, style="Card.TFrame")
        addr_row.pack(anchor="w", padx=12)
        self.lbl_addr = ttk.Label(addr_row, text="——", style="Code.TLabel")
        self.lbl_addr.pack(side="left")
        self.btn_copy_addr = ttk.Button(addr_row, text="复制", command=self._copy_addr)
        self.btn_copy_addr.pack(side="left", padx=8)
        self.btn_copy_addr.state(["disabled"])

        # ---- 底部状态 ----
        bottom = ttk.Frame(tab)
        bottom.pack(fill="x", padx=10, pady=(0, 8))
        stat_row = ttk.Frame(bottom)
        stat_row.pack(fill="x")
        self.lbl_status = ttk.Label(stat_row, text="状态: 未连接", style="Dim.TLabel")
        self.lbl_status.pack(side="left")
        self.btn_leave = ttk.Button(stat_row, text="断开连接", style="Danger.TButton",
                                    command=self._on_leave)
        self.btn_leave.pack(side="right")
        self.btn_leave.state(["disabled"])
        # 隧道日志
        log_frame = ttk.Frame(bottom)
        log_frame.pack(fill="both", expand=True, pady=(6, 0))
        self.engine_log = self._make_log(log_frame, height=10)

    # ============ 开服标签页 ============
    def _tab_server(self, nb):
        tab = ttk.Frame(nb)
        nb.add(tab, text="  开服  ")
        top = ttk.Frame(tab)
        top.pack(fill="x", padx=12, pady=10)

        r1 = ttk.Frame(top)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="游戏版本:").pack(side="left")
        self.var_version = tk.StringVar()
        self.cmb_version = ttk.Combobox(r1, textvariable=self.var_version, width=24,
                                        state="readonly")
        self.cmb_version.pack(side="left", padx=6)
        ttk.Button(r1, text="刷新版本列表", command=self._on_refresh_versions).pack(side="left", padx=4)
        self.lbl_version_state = ttk.Label(r1, text="", style="Dim.TLabel")
        self.lbl_version_state.pack(side="left", padx=8)

        r2 = ttk.Frame(top)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="内存 (MB):").pack(side="left")
        self.var_ram = tk.StringVar(value=str(self.c.config.ram_mb))
        ttk.Spinbox(r2, from_=512, to=16384, increment=512, width=8,
                    textvariable=self.var_ram).pack(side="left", padx=6)
        ttk.Label(r2, text="下载源:").pack(side="left", padx=(16, 2))
        self.var_source = tk.StringVar(value="official")
        self.cmb_source = ttk.Combobox(r2, textvariable=self.var_source, width=14,
                                       state="readonly",
                                       values=["official", "bmclapi"])
        self.cmb_source.pack(side="left", padx=6)
        ttk.Label(r2, text="(official=官方, bmclapi=国内镜像)", style="Dim.TLabel").pack(side="left")

        r3 = ttk.Frame(top)
        r3.pack(fill="x", pady=4)
        self.var_eula = tk.BooleanVar(value=bool(self.c.config.eula_consent))
        ttk.Checkbutton(r3, text="我已阅读并同意 Minecraft 最终用户许可协议（EULA），将自动写入 eula.txt",
                        variable=self.var_eula).pack(side="left")

        r4 = ttk.Frame(top)
        r4.pack(fill="x", pady=6)
        self.btn_start = ttk.Button(r4, text="🚀 一键开服（下载并启动）", style="Accent.TButton",
                                    command=self._on_start_server)
        self.btn_start.pack(side="left", padx=(0, 8))
        self.btn_stop = ttk.Button(r4, text="停止", command=self._on_stop_server)
        self.btn_stop.pack(side="left", padx=4)
        self.btn_restart = ttk.Button(r4, text="重启", command=self._on_restart_server)
        self.btn_restart.pack(side="left", padx=4)
        self.btn_open_dir = ttk.Button(r4, text="打开服务端目录", command=self._on_open_server_dir)
        self.btn_open_dir.pack(side="left", padx=8)
        self.lbl_server_state = ttk.Label(r4, text="未运行", style="Dim.TLabel")
        self.lbl_server_state.pack(side="left", padx=8)
        self.btn_stop.state(["disabled"])
        self.btn_restart.state(["disabled"])

        # 日志
        log_frame = ttk.Frame(tab)
        log_frame.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        head = ttk.Frame(log_frame)
        head.pack(fill="x")
        ttk.Label(head, text="服务端日志", style="Dim.TLabel").pack(side="left")
        ttk.Button(head, text="清空", command=self._clear_server_log).pack(side="right")
        self.server_log = self._make_log(log_frame, height=18)

    # ============ 设置标签页 ============
    def _tab_settings(self, nb):
        tab = ttk.Frame(nb)
        nb.add(tab, text="  设置  ")
        pad = {"padx": 12, "pady": 4}

        # ---- 基础 ----
        base = ttk.LabelFrame(tab, text="基础")
        base.pack(fill="x", padx=12, pady=8)
        r = ttk.Frame(base)
        r.pack(fill="x", **pad)
        ttk.Label(r, text="服务端目录:").pack(side="left")
        self.var_mc_dir = tk.StringVar(value=self.c.config.mc_dir)
        ttk.Entry(r, textvariable=self.var_mc_dir).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(r, text="浏览…", command=lambda: self._browse(self.var_mc_dir, is_dir=True)).pack(side="left")
        r = ttk.Frame(base)
        r.pack(fill="x", **pad)
        ttk.Label(r, text="Java 路径:").pack(side="left")
        self.var_java = tk.StringVar(value=self.c.config.java_path)
        ttk.Entry(r, textvariable=self.var_java).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(r, text="浏览…", command=lambda: self._browse(self.var_java)).pack(side="left")
        ttk.Button(r, text="自动检测", command=self._on_detect_java).pack(side="left", padx=4)
        self.lbl_java = ttk.Label(r, text="", style="Dim.TLabel")
        self.lbl_java.pack(side="left", padx=6)
        r = ttk.Frame(base)
        r.pack(fill="x", **pad)
        ttk.Label(r, text="自定义服务端 jar（可选）:").pack(side="left")
        self.var_custom_jar = tk.StringVar(value=self.c.config.custom_jar)
        ttk.Entry(r, textvariable=self.var_custom_jar).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(r, text="浏览…", command=lambda: self._browse(self.var_custom_jar)).pack(side="left")
        r = ttk.Frame(base)
        r.pack(fill="x", **pad)
        ttk.Label(r, text="玩家本地监听端口:").pack(side="left")
        self.var_listen_port = tk.StringVar(value=str(self.c.config.listen_port))
        ttk.Entry(r, textvariable=self.var_listen_port, width=10).pack(side="left", padx=6)
        ttk.Label(r, text="（游戏内连接 127.0.0.1:该端口）", style="Dim.TLabel").pack(side="left")

        # ---- 信令节点 ----
        sig = ttk.LabelFrame(tab, text="信令节点（节点发现与协商，公共节点免部署）")
        sig.pack(fill="both", expand=True, padx=12, pady=8)
        top_sig = ttk.Frame(sig)
        top_sig.pack(fill="both", expand=True, padx=8, pady=4)
        self.lst_sig = tk.Listbox(top_sig, bg=BG2, fg=FG, selectbackground=ACCENT,
                                  selectforeground="#0b0f14", height=5, borderwidth=0)
        self.lst_sig.pack(side="left", fill="both", expand=True)
        sig_scroll = ttk.Scrollbar(top_sig, command=self.lst_sig.yview)
        sig_scroll.pack(side="left", fill="y")
        self.lst_sig.configure(yscrollcommand=sig_scroll.set)
        sig_edit = ttk.Frame(sig)
        sig_edit.pack(fill="x", padx=8, pady=(0, 6))
        self.var_sig_name = tk.StringVar(value="新节点")
        self.var_sig_type = tk.StringVar(value="mqtt")
        self.var_sig_url = tk.StringVar(value="tcp://broker.emqx.io:1883")
        ttk.Entry(sig_edit, textvariable=self.var_sig_name, width=16).pack(side="left", padx=2)
        ttk.Combobox(sig_edit, textvariable=self.var_sig_type, width=7, state="readonly",
                     values=["mqtt", "ws"]).pack(side="left", padx=2)
        ttk.Entry(sig_edit, textvariable=self.var_sig_url, width=34).pack(side="left", padx=2)
        ttk.Button(sig_edit, text="添加", command=self._on_add_sig).pack(side="left", padx=2)
        ttk.Button(sig_edit, text="删除选中", command=self._on_del_sig).pack(side="left", padx=2)

        # ---- 中继节点 ----
        rel = ttk.LabelFrame(tab, text="中继节点（打洞失败时转发流量）")
        rel.pack(fill="both", expand=True, padx=12, pady=8)
        top_rel = ttk.Frame(rel)
        top_rel.pack(fill="both", expand=True, padx=8, pady=4)
        self.lst_relay = tk.Listbox(top_rel, bg=BG2, fg=FG, selectbackground=ACCENT,
                                    selectforeground="#0b0f14", height=4, borderwidth=0)
        self.lst_relay.pack(side="left", fill="both", expand=True)
        rel_scroll = ttk.Scrollbar(top_rel, command=self.lst_relay.yview)
        rel_scroll.pack(side="left", fill="y")
        self.lst_relay.configure(yscrollcommand=rel_scroll.set)
        rel_edit = ttk.Frame(rel)
        rel_edit.pack(fill="x", padx=8, pady=(0, 6))
        self.var_relay_name = tk.StringVar(value="新中继")
        self.var_relay_host = tk.StringVar(value="127.0.0.1")
        self.var_relay_port = tk.StringVar(value="12001")
        ttk.Entry(rel_edit, textvariable=self.var_relay_name, width=16).pack(side="left", padx=2)
        ttk.Entry(rel_edit, textvariable=self.var_relay_host, width=16).pack(side="left", padx=2)
        ttk.Entry(rel_edit, textvariable=self.var_relay_port, width=8).pack(side="left", padx=2)
        ttk.Button(rel_edit, text="添加", command=self._on_add_relay).pack(side="left", padx=2)
        ttk.Button(rel_edit, text="删除选中", command=self._on_del_relay).pack(side="left", padx=2)

        foot = ttk.Frame(tab)
        foot.pack(fill="x", padx=12, pady=8)
        self.btn_save = ttk.Button(foot, text="保存设置", style="Accent.TButton",
                                   command=self._on_save_settings)
        self.btn_save.pack(side="left")
        self.lbl_settings = ttk.Label(foot, text="", style="Dim.TLabel")
        self.lbl_settings.pack(side="left", padx=10)

        self._reload_node_lists()

    # ============ 关于标签页 ============
    def _tab_about(self, nb):
        tab = ttk.Frame(nb)
        nb.add(tab, text="  关于  ")
        about = (
            f"{VERSION_STR}\n\n"
            "我的世界 Java 版跨省/跨区联机工具（完全免费、免登录、开箱即用）。\n\n"
            "核心特性：\n"
            "  · P2P 打洞（UDP 打洞 + TCP 同时打开），打洞失败自动降级到公共中继节点\n"
            "  · 信令：公共 MQTT 代理（免部署）或自建 WebSocket 信令服务器\n"
            "  · 一键开服：自动下载官方 server.jar 并启动，实时日志\n"
            "  · 免登录、零配置、单文件 exe（< 50MB）\n"
            "  · 纯 Python 标准库实现，跨平台（Windows / macOS / Linux）\n\n"
            "使用流程：\n"
            "  房主：开服 → 创建房间 → 把房间码发给朋友\n"
            "  玩家：输入房间码加入 → 游戏里连接显示的本地地址\n\n"
            "技术参考：EasyTier / MinecraftConnectTool / e4mc(e4all) / MCTier\n"
            "协议与部署文档见项目 docs/ 目录。\n\n"
            "MIT License"
        )
        txt = tk.Text(tab, bg=BG, fg=FG_DIM, borderwidth=0, wrap="word",
                      font=("Microsoft YaHei UI", 10), padx=14, pady=10)
        txt.insert("1.0", about)
        txt.configure(state="disabled")
        txt.pack(fill="both", expand=True, padx=12, pady=12)

    # ---------------- 控件辅助 ----------------
    def _make_log(self, parent, height):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        txt = tk.Text(frame, bg=BG2, fg=FG, insertbackground=FG, height=height,
                      borderwidth=0, wrap="word", font=("Consolas", 9),
                      state="disabled", padx=8, pady=6)
        scroll = ttk.Scrollbar(frame, command=txt.yview)
        txt.configure(yscrollcommand=scroll.set)
        txt.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for tag, color in LOG_TAGS.items():
            txt.tag_configure(tag, foreground=color)
        return txt

    def _append_log(self, txt, line, level="info", counter_attr=None, max_lines=3000):
        tag = {"warning": "warn", "error": "error", "ok": "ok", "dim": "dim"}.get(level, "info")
        txt.configure(state="normal")
        txt.insert("end", line + "\n", tag)
        if counter_attr is not None:
            setattr(self, counter_attr, getattr(self, counter_attr, 0) + 1)
            if getattr(self, counter_attr) > max_lines:
                txt.delete("1.0", "2.0")
                setattr(self, counter_attr, getattr(self, counter_attr) - 1)
        txt.see("end")
        txt.configure(state="disabled")

    def _browse(self, var, is_dir=False):
        if is_dir:
            path = filedialog.askdirectory()
        else:
            path = filedialog.askopenfilename(filetypes=[("Java 可执行文件", "*.exe"),
                                                         ("jar 文件", "*.jar"),
                                                         ("所有文件", "*.*")])
        if path:
            var.set(path)

    def _copy_text(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()

    def _copy_code(self):
        if self.lbl_code.cget("text") not in ("——————",):
            self._copy_text(self.lbl_code.cget("text"))

    def _copy_addr(self):
        if self.lbl_addr.cget("text") != "——":
            self._copy_text(self.lbl_addr.cget("text"))

    # ---------------- 事件（按钮） ----------------
    def _on_create_room(self):
        port = self.var_server_port.get().strip()
        try:
            port = int(port)
        except ValueError:
            messagebox.showerror("错误", "服务端端口必须是数字")
            return
        self.c.config.server_port = port
        self._set_room_active(True)
        self._engine_log_line("正在创建房间…", "info")
        self.c.create_room()

    def _on_join_room(self):
        code = self.var_join_code.get().strip().upper()
        if not code:
            messagebox.showerror("错误", "请输入房间码")
            return
        self._set_room_active(True)
        self._engine_log_line(f"正在加入房间 {code} …", "info")
        self.c.join_room(code)

    def _on_leave(self):
        self._engine_log_line("正在断开…", "info")
        self.c.leave_room()
        self._set_room_active(False)
        self.lbl_status.configure(text="状态: 未连接")

    def _set_room_active(self, active):
        self.room_active = active
        self.btn_create.state(["disabled"] if active else ["!disabled"])
        self.btn_join.state(["disabled"] if active else ["!disabled"])
        self.btn_leave.state(["!disabled"] if active else ["disabled"])

    def _engine_log_line(self, line, level="info"):
        self._append_log(self.engine_log, line, level, "_engine_log_lines")

    # ---------------- 开服事件 ----------------
    def _on_refresh_versions(self):
        self.lbl_version_state.configure(text="加载中…")
        self.c.fetch_versions()

    def _on_start_server(self):
        version = self.var_version.get().strip()
        if not version:
            messagebox.showerror("错误", "请先选择游戏版本（或设置自定义 jar 后刷新）")
            return
        try:
            ram = int(self.var_ram.get())
        except ValueError:
            messagebox.showerror("错误", "内存必须是数字")
            return
        self.c.config.ram_mb = ram
        self.c.config.download_source = self.var_source.get()
        self.c.config.eula_consent = bool(self.var_eula.get())
        self._append_log(self.server_log, f"—— 开始启动 {version} ——", "dim", "_server_log_lines")
        self.c.start_server(version, ram, bool(self.var_eula.get()))

    def _on_stop_server(self):
        self.c.stop_server()

    def _on_restart_server(self):
        self.c.restart_server()

    def _on_open_server_dir(self):
        d = self.c.config.mc_dir_resolved
        os.makedirs(d, exist_ok=True)
        if os.name == "nt":
            os.startfile(d)  # noqa
        else:
            import subprocess
            subprocess.Popen(["xdg-open", d])

    def _clear_server_log(self):
        self.server_log.configure(state="normal")
        self.server_log.delete("1.0", "end")
        self.server_log.configure(state="disabled")
        self._server_log_lines = 0

    # ---------------- 设置事件 ----------------
    def _reload_node_lists(self):
        self.lst_sig.delete(0, "end")
        for n in self.c.config.signaling_nodes:
            self.lst_sig.insert("end", f"{n.get('name','?')}  [{n.get('type')}]  {n.get('url')}")
        self.lst_relay.delete(0, "end")
        for n in self.c.config.relay_nodes:
            self.lst_relay.insert("end", f"{n.get('name','?')}  {n.get('host')}:{n.get('port')}")

    def _on_add_sig(self):
        nodes = list(self.c.config.signaling_nodes)
        nodes.append({"name": self.var_sig_name.get().strip() or "节点",
                      "type": self.var_sig_type.get(),
                      "url": self.var_sig_url.get().strip()})
        self.c.config.signaling_nodes = nodes
        self._reload_node_lists()

    def _on_del_sig(self):
        sel = self.lst_sig.curselection()
        if not sel:
            return
        nodes = list(self.c.config.signaling_nodes)
        nodes.pop(sel[0])
        self.c.config.signaling_nodes = nodes
        self._reload_node_lists()

    def _on_add_relay(self):
        nodes = list(self.c.config.relay_nodes)
        nodes.append({"name": self.var_relay_name.get().strip() or "中继",
                      "host": self.var_relay_host.get().strip(),
                      "port": int(self.var_relay_port.get() or 12001)})
        self.c.config.relay_nodes = nodes
        self._reload_node_lists()

    def _on_del_relay(self):
        sel = self.lst_relay.curselection()
        if not sel:
            return
        nodes = list(self.c.config.relay_nodes)
        nodes.pop(sel[0])
        self.c.config.relay_nodes = nodes
        self._reload_node_lists()

    def _on_detect_java(self):
        res = self.c.detect_java()
        if res["path"]:
            self.var_java.set(res["path"])
            ver = res["major"]
            self.lbl_java.configure(
                text=f"Java {ver} {'✓ 可用' if res['ok'] else '✗ 版本过低'}",
                foreground=ACCENT if res["ok"] else WARN)
        else:
            self.lbl_java.configure(text="未找到 Java", foreground=ERROR)

    def _on_save_settings(self):
        try:
            listen_port = int(self.var_listen_port.get())
        except ValueError:
            messagebox.showerror("错误", "监听端口必须是数字")
            return
        self.c.save_settings({
            "mc_dir": self.var_mc_dir.get().strip(),
            "java_path": self.var_java.get().strip(),
            "custom_jar": self.var_custom_jar.get().strip(),
            "listen_port": listen_port,
        })
        self.lbl_settings.configure(text="已保存 ✓", foreground=ACCENT)

    # ---------------- 事件轮询 ----------------
    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                self._handle_event(ev)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _handle_event(self, ev):
        t = ev.get("type")
        if t == "server-log":
            level = ev.get("level", "info")
            self._append_log(self.server_log, ev.get("line", ""), level, "_server_log_lines")
        elif t == "server-status":
            self.server_running = bool(ev.get("running"))
            ver = ev.get("version") or ""
            if self.server_running:
                self.lbl_server_state.configure(text=f"运行中（{ver}）", foreground=ACCENT)
                self.btn_start.state(["disabled"])
                self.btn_stop.state(["!disabled"])
                self.btn_restart.state(["!disabled"])
            else:
                self.lbl_server_state.configure(text="未运行", foreground=FG_DIM)
                self.btn_start.state(["!disabled"])
                self.btn_stop.state(["disabled"])
                self.btn_restart.state(["disabled"])
        elif t == "versions":
            lst = ev.get("list", [])
            self.cmb_version.configure(values=[v["id"] for v in lst])
            last = self.c.config.last_version
            if last in [v["id"] for v in lst]:
                self.var_version.set(last)
            elif lst:
                self.var_version.set(lst[0]["id"])
            self.lbl_version_state.configure(text=f"共 {len(lst)} 个版本", foreground=ACCENT)
        elif t == "versions-error":
            self.lbl_version_state.configure(text=f"获取版本失败: {ev.get('message','')}", foreground=ERROR)
        elif t == "room":
            self.lbl_code.configure(text=ev.get("code", ""))
            self.btn_copy_code.state(["!disabled"])
            self._engine_log_line(f"房间已创建，房间码: {ev.get('code')}", "ok")
        elif t == "state":
            self.lbl_status.configure(text=f"状态: {ev.get('detail', ev.get('state',''))}")
        elif t == "mode":
            mode = ev.get("mode")
            self.lbl_status.configure(
                text=f"模式: {'P2P 直连' if mode == 'p2p' else '中继转发'}"
                     + (f"（延迟 {self._last_rtt}ms）" if getattr(self, "_last_rtt", None) else ""),
                foreground=ACCENT if mode == "p2p" else WARN)
        elif t == "rtt":
            self._last_rtt = ev.get("ms")
            self.lbl_status.configure(
                text=f"{self.lbl_status.cget('text').split('（')[0]}（延迟 {self._last_rtt}ms）")
        elif t == "peers":
            self.lbl_peers.configure(text=f"在线玩家: {ev.get('count', 0)}")
        elif t == "local-address":
            host = ev.get("host", "127.0.0.1")
            port = ev.get("port")
            addr = f"{host}:{port}"
            self.lbl_addr.configure(text=addr)
            self.btn_copy_addr.state(["!disabled"])
            self._engine_log_line(f"加入成功！游戏内连接: {addr}", "ok")
        elif t == "streams":
            pass
        elif t == "engine-log" or t == "log":
            self._engine_log_line(ev.get("message", ""), ev.get("level", "info"))
        elif t == "error":
            self.lbl_status.configure(text=f"错误: {ev.get('message','')}", foreground=ERROR)
            self._engine_log_line(f"错误: {ev.get('message','')}", "error")
        elif t == "disconnected":
            self._set_room_active(False)
            self.lbl_code.configure(text="——————")
            self.lbl_addr.configure(text="——")
            self.btn_copy_code.state(["disabled"])
            self.btn_copy_addr.state(["disabled"])
            self.lbl_status.configure(text="状态: 未连接", foreground=FG_DIM)
            self.lbl_peers.configure(text="在线玩家: 0")
            self._engine_log_line(f"已断开: {ev.get('reason','')}", "dim")

    # ---------------- 关闭 ----------------
    def _on_close(self):
        busy = self.room_active or self.server_running
        if busy:
            if not messagebox.askyesno("确认退出",
                                       "服务端或房间仍在运行，确定要退出吗？"):
                return
        try:
            self.c.shutdown()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()
