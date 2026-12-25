"""csoh — 极简高性能可视化目录管理器（暗色石墨主题 + 全格式异步预览 + 快速预览 + 内嵌命令向导）。"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageTk

from commands import (
    SKIP_DIRS,
    ShellEngine,
    format_mtime,
    format_size,
    get_available_drives,
    get_default_start_dir,
    is_hidden_entry,
    load_config,
    read_archive_preview,
    read_hex_preview,
    read_text_preview,
    resolve_local_path,
)
from icons import IconFactory, file_category_label

# pymupdf 按需延迟导入（仅预览 PDF 时加载，大幅加快启动速度并降低常驻内存）
_fitz_mod = None
_fitz_tried = False

# ── 极简暗色石墨色板（低饱和、克制层次、无花哨配色） ──────────────────────
BG_ROOT = "#111113"
BG_PANEL = "#151518"
BG_SURFACE = "#18181b"
BG_INPUT = "#121215"
BG_ELEVATED = "#202024"
BG_HOVER = "#28282d"
BG_SELECT = "#2a2e36"
BORDER = "#242429"
BORDER_FOCUS = "#52525b"
TEXT_PRIMARY = "#e4e4e7"
TEXT_SECONDARY = "#a1a1aa"
TEXT_MUTED = "#6d6d76"
BTN_PRIMARY_BG = "#e4e4e7"
BTN_PRIMARY_FG = "#111113"
BTN_PRIMARY_HOVER = "#ffffff"
OK_COLOR = "#86b89a"
WARN_COLOR = "#c9ad76"
ERR_COLOR = "#cf8181"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff"}
ARCHIVE_EXTS = {".zip", ".jar", ".whl", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".docx", ".xlsx", ".pptx"}
DUMMY_NODE = "__DUMMY__"
PINS_FILE = Path.home() / ".csoh_pins.json"
DIR_CACHE_LIMIT = 48
FIRST_BATCH = 140
CHUNK_SIZE = 180

# 命令向导条目：(展示命令, 说明, 点击后直接执行还是仅填入输入框)
GUIDE_COMMANDS: List[Tuple[str, str, bool]] = [
    ("cd ..", "返回上一级目录", True),
    ("open github.com", "打开网页域名（自动补 https）", False),
    ("open .", "在系统资源管理器打开当前目录", True),
    ("ls -a", "列出全部文件（含隐藏项）", True),
    ("tree 2", "树状预览目录结构", True),
    ("find ", "递归搜索文件或文件夹", False),
    ("cat ", "查看文本文件内容", False),
    ("version all", "查看常用开发工具版本", True),
    ("mkdir ", "新建文件夹", False),
    ("help", "完整命令说明", True),
]

SHORTCUT_HINTS: List[Tuple[str, str]] = [
    ("Space", "快速预览窗口"),
    ("Ctrl+K", "聚焦命令栏"),
    ("Ctrl+F", "筛选 / 回车深搜"),
    ("Ctrl+L", "编辑路径或输入网址"),
    ("Ctrl+P", "切换预览栏"),
    ("Ctrl+H", "显隐隐藏文件"),
    ("F2 / F5", "重命名 / 刷新"),
    ("Alt+←/→", "后退 / 前进"),
]


def _enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CsOH.csoh.explorer")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_dark_titlebar(window: tk.Misc) -> None:
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        val = ctypes.c_int(1)
        res = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _pick_font(candidates: Tuple[str, ...], fallback: str) -> str:
    available = set(tkfont.families())
    for name in candidates:
        if name in available:
            return name
    return fallback


def _load_pins() -> List[str]:
    try:
        if PINS_FILE.exists():
            data = json.loads(PINS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data if Path(str(x)).exists()]
    except (OSError, ValueError):
        pass
    return []


def _save_pins(pins: List[str]) -> None:
    try:
        PINS_FILE.write_text(json.dumps(pins, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _scan_directory(folder: Path, show_hidden: bool) -> Tuple[List[dict], float]:
    """在后台线程高速扫描目录并返回条目列表及目录 mtime。"""
    try:
        dir_mtime = folder.stat().st_mtime
    except OSError:
        dir_mtime = 0.0

    entries: List[dict] = []
    with os.scandir(folder) as it:
        for e in it:
            hidden = is_hidden_entry(e)
            if hidden and not show_hidden:
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False)
                st = e.stat(follow_symlinks=False)
                ext = "" if is_dir else Path(e.name).suffix.lower()
                entries.append(
                    {
                        "name": e.name,
                        "path": Path(e.path),
                        "is_dir": is_dir,
                        "type": file_category_label(ext, is_dir),
                        "ext": ext,
                        "size": 0 if is_dir else st.st_size,
                        "mtime": st.st_mtime,
                        "hidden": hidden,
                    }
                )
            except OSError:
                continue
    return entries, dir_mtime


def _render_pdf_page(path: Path, max_side: int) -> Optional[Tuple[Image.Image, int, str]]:
    """按需使用 PyMuPDF 渲染 PDF 第一页缩略图，无依赖时返回 None。"""
    global _fitz_mod, _fitz_tried
    if not _fitz_tried:
        _fitz_tried = True
        try:
            import pymupdf as mod
            _fitz_mod = mod
        except Exception:
            try:
                import fitz as mod  # type: ignore[no-redef]
                _fitz_mod = mod
            except Exception:
                _fitz_mod = None
    if _fitz_mod is None:
        return None
    doc = None
    try:
        doc = _fitz_mod.open(str(path))
        page_count = len(doc)
        if page_count == 0:
            return None
        page = doc[0]
        rect = page.rect
        scale = min(max_side / max(1.0, rect.width), max_side / max(1.0, rect.height))
        scale = max(0.25, min(2.5, scale))
        pix = page.get_pixmap(matrix=_fitz_mod.Matrix(scale, scale), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        title = (doc.metadata or {}).get("title") or ""
        return img, page_count, title
    except Exception:
        return None
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


class FileExplorerApp:
    """极简石墨暗色文件资源管理器（后台扫描、LRU 缓存、全格式异步预览、Quick Look 与内嵌命令向导）。"""

    def __init__(
        self,
        start_dir: Optional[Path] = None,
        sync_file: Optional[Path] = None,
    ) -> None:
        _enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title("csoh")
        self.root.configure(bg=BG_ROOT)
        self._hicons: List[int] = []
        self._apply_app_icon()

        self.scale = max(1.0, min(2.0, self.root.winfo_fpixels("1i") / 96.0))
        cfg = load_config()
        preferred_mono = str(cfg.get("mono_font", "")).strip()
        mono_candidates = (
            (preferred_mono, "Consolas", "Cascadia Mono", "Cascadia Code")
            if preferred_mono
            else ("Consolas", "Cascadia Mono", "Cascadia Code")
        )
        self.ui_font_name = _pick_font(("Microsoft YaHei UI", "Segoe UI", "PingFang SC"), "TkDefaultFont")
        self.mono_font_name = _pick_font(mono_candidates, "Courier New")
        self.font_ui = (self.ui_font_name, 10)
        self.font_ui_sm = (self.ui_font_name, 9)
        self.font_ui_xs = (self.ui_font_name, 8)
        self.font_ui_bold = (self.ui_font_name, 10, "bold")
        self.font_title = (self.ui_font_name, 8, "bold")
        self.font_mono = (self.mono_font_name, 9)
        self.font_mono_sm = (self.mono_font_name, 8)

        win_w = int(min(1360 * self.scale, self.root.winfo_screenwidth() * 0.88))
        win_h = int(min(840 * self.scale, self.root.winfo_screenheight() * 0.85))
        pos_x = max(20, (self.root.winfo_screenwidth() - win_w) // 2)
        pos_y = max(20, (self.root.winfo_screenheight() - win_h) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(int(880 * self.scale), int(560 * self.scale))

        self.icons = IconFactory(size=int(round(17 * self.scale)))
        self.small_icons = IconFactory(size=int(round(15 * self.scale)))
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._quicklook_win: Optional[tk.Toplevel] = None
        self._quicklook_photo: Optional[ImageTk.PhotoImage] = None

        self.sync_file = sync_file
        self.engine = ShellEngine(start_dir=start_dir, on_cwd_change=self._on_engine_cwd_change)
        self.cwd: Path = self.engine.cwd
        self.pins: List[str] = _load_pins()

        # 导航历史 & LRU 目录缓存
        self.nav_back: List[Path] = []
        self.nav_forward: List[Path] = []
        self._dir_cache: "OrderedDict[Tuple[str, bool], Tuple[float, List[dict]]]" = OrderedDict()

        # 线程安全 UI 回调队列（避免工作线程直接调用 Tk after()）
        self._ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._queue_after_id: Optional[str] = None

        # 异步任务代数（避免快速切换导致旧结果覆盖新结果）
        self._scan_gen = 0
        self._search_gen = 0
        self._preview_gen = 0
        self._size_gen = 0
        self._insert_after_id: Optional[str] = None
        self._toast_after_id: Optional[str] = None
        self._alive = True

        # 界面状态
        self.show_hidden = False
        self.show_preview = True
        self.editing_path = False
        self.drawer_visible = False
        self.sort_col = "name"
        self.sort_desc = False
        self.current_entries: List[dict] = []
        self.row_paths: Dict[str, Path] = {}
        self.tree_paths: Dict[str, Path] = {}
        self.tree_path_to_id: Dict[str, str] = {}
        self._search_mode = False
        self._cmd_hist_idx: Optional[int] = None
        self._suppress_tree_select = False
        self._cmd_placeholder_active = False

        self.filter_var = tk.StringVar()
        self.path_var = tk.StringVar(value=str(self.cwd))
        self.cmd_var = tk.StringVar()
        self.status_count_var = tk.StringVar()
        self.status_sel_var = tk.StringVar(value="")

        self._configure_styles()
        self._build_ui()
        self._bind_shortcuts()
        _apply_dark_titlebar(self.root)

        self.populate_sidebar_tree()
        self._queue_after_id = self.root.after(16, self._drain_ui_queue)
        self.navigate(self.cwd, record_history=False)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_app_icon(self) -> None:
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        assets_dir = base_dir / "assets"
        if not assets_dir.exists():
            assets_dir = Path(sys.executable).resolve().parent / "assets"
        ico_path = assets_dir / "csoh.ico"
        png_path = assets_dir / "csoh.png"
        try:
            if ico_path.exists():
                self.root.iconbitmap(default=str(ico_path))
        except tk.TclError:
            pass
        if os.name == "nt" and ico_path.exists():
            # Windows 下使用精确原生尺寸的 WM_SETICON，避免单张 256px PNG 缩放发糊
            try:
                self.root.update_idletasks()
                user32 = ctypes.windll.user32
                hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                IMAGE_ICON = 1
                LR_LOADFROMFILE = 0x0010
                WM_SETICON = 0x0080
                ICON_SMALL, ICON_BIG = 0, 1
                sm_w, sm_h = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)  # SM_CXSMICON/CYSMICON
                bg_w, bg_h = user32.GetSystemMetrics(11), user32.GetSystemMetrics(12)  # SM_CXICON/CYICON
                h_sm = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE)
                h_bg = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, bg_w, bg_h, LR_LOADFROMFILE)
                if h_sm:
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_sm)
                    self._hicons.append(h_sm)
                if h_bg:
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_bg)
                    self._hicons.append(h_bg)
            except Exception:
                pass
            return
        try:
            if png_path.exists():
                self._app_icon_photo = ImageTk.PhotoImage(Image.open(png_path))
                self.root.wm_iconphoto(True, self._app_icon_photo)
        except Exception:
            pass

    # ── 样式（无边框暗色石墨） ────────────────────────────────────────────
    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")

        row_h = int(round(30 * self.scale))
        tree_h = int(round(25 * self.scale))

        style.configure("TFrame", background=BG_ROOT)
        style.layout("Files.Treeview", [("Files.Treeview.treearea", {"sticky": "nswe"})])
        style.layout("Nav.Treeview", [("Nav.Treeview.treearea", {"sticky": "nswe"})])
        style.layout(
            "Dark.Vertical.TScrollbar",
            [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})],
        )
        style.layout(
            "Dark.Horizontal.TScrollbar",
            [("Horizontal.Scrollbar.trough", {"sticky": "we", "children": [("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})],
        )

        style.configure(
            "Files.Treeview",
            background=BG_SURFACE,
            fieldbackground=BG_SURFACE,
            foreground=TEXT_PRIMARY,
            borderwidth=0,
            bordercolor=BG_SURFACE,
            lightcolor=BG_SURFACE,
            darkcolor=BG_SURFACE,
            relief="flat",
            rowheight=row_h,
            font=self.font_ui,
        )
        style.map(
            "Files.Treeview",
            background=[("selected", BG_SELECT)],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "Files.Treeview.Heading",
            background=BG_PANEL,
            foreground=TEXT_MUTED,
            borderwidth=0,
            bordercolor=BG_PANEL,
            lightcolor=BG_PANEL,
            darkcolor=BG_PANEL,
            relief="flat",
            padding=(int(10 * self.scale), int(6 * self.scale)),
            font=self.font_ui_sm,
        )
        style.map(
            "Files.Treeview.Heading",
            background=[("active", BG_ELEVATED)],
            foreground=[("active", TEXT_PRIMARY)],
        )

        style.configure(
            "Nav.Treeview",
            background=BG_PANEL,
            fieldbackground=BG_PANEL,
            foreground=TEXT_SECONDARY,
            borderwidth=0,
            bordercolor=BG_PANEL,
            lightcolor=BG_PANEL,
            darkcolor=BG_PANEL,
            relief="flat",
            rowheight=tree_h,
            font=self.font_ui_sm,
            indent=int(14 * self.scale),
        )
        style.map(
            "Nav.Treeview",
            background=[("selected", BG_ELEVATED)],
            foreground=[("selected", TEXT_PRIMARY)],
        )

        for orient in ("Vertical", "Horizontal"):
            style.configure(
                f"Dark.{orient}.TScrollbar",
                background="#2f2f35",
                troughcolor=BG_INPUT,
                bordercolor=BG_INPUT,
                lightcolor="#2f2f35",
                darkcolor="#2f2f35",
                relief="flat",
                gripcount=0,
                borderwidth=0,
                width=max(6, int(6 * self.scale)),
            )
            style.map(f"Dark.{orient}.TScrollbar", background=[("active", "#45454e")])

    def _flat_button(
        self,
        parent: tk.Widget,
        text: str = "",
        command: Optional[Callable[[], None]] = None,
        image: Optional[ImageTk.PhotoImage] = None,
        bg: str = BG_PANEL,
        hover_bg: str = BG_HOVER,
        fg: str = TEXT_SECONDARY,
        active_fg: str = TEXT_PRIMARY,
        padx: int = 8,
        pady: int = 5,
        anchor: str = "center",
        font=None,
    ) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            image=image,
            compound="left" if (image and text) else "none",
            command=command,
            bg=bg,
            activebackground=hover_bg,
            fg=fg,
            activeforeground=active_fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            padx=int(padx * self.scale),
            pady=int(pady * self.scale),
            anchor=anchor,
            font=font or self.font_ui_sm,
        )
        btn._normal_bg = bg  # type: ignore[attr-defined]
        btn.bind("<Enter>", lambda _e, b=btn, hb=hover_bg: b.configure(bg=hb))
        btn.bind("<Leave>", lambda _e, b=btn: b.configure(bg=getattr(b, "_normal_bg", bg)))
        return btn

    # ── UI 构建 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        self._build_toolbar()
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

        self._build_statusbar()
        tk.Frame(self.root, bg=BORDER, height=1).pack(side="bottom", fill="x")

        self._build_command_bar()
        tk.Frame(self.root, bg=BORDER, height=1).pack(side="bottom", fill="x")

        self.main_pane = tk.PanedWindow(
            self.root,
            orient="horizontal",
            bg=BORDER,
            bd=0,
            sashwidth=1,
            sashrelief="flat",
            opaqueresize=True,
        )
        self.main_pane.pack(fill="both", expand=True)

        self._build_sidebar()
        self._build_filelist_panel()
        self._build_preview_panel()

        self.main_pane.add(self.sidebar_frame, minsize=int(180 * self.scale), width=int(215 * self.scale))
        self.main_pane.add(self.list_frame, minsize=int(420 * self.scale), stretch="always")
        self.main_pane.add(self.preview_frame, minsize=int(270 * self.scale), width=int(345 * self.scale))

    def _build_toolbar(self) -> None:
        bar = tk.Frame(self.root, bg=BG_PANEL, padx=int(10 * self.scale), pady=int(7 * self.scale))
        bar.pack(fill="x")

        nav = tk.Frame(bar, bg=BG_PANEL)
        nav.pack(side="left", padx=(0, int(8 * self.scale)))
        self.btn_back = self._flat_button(nav, image=self.icons.glyph("back"), command=self.go_back, padx=6, pady=5)
        self.btn_fwd = self._flat_button(nav, image=self.icons.glyph("forward"), command=self.go_forward, padx=6, pady=5)
        self.btn_up = self._flat_button(nav, image=self.icons.glyph("up"), command=self.go_up, padx=6, pady=5)
        self.btn_ref = self._flat_button(nav, image=self.icons.glyph("refresh"), command=lambda: self.refresh(force=True), padx=6, pady=5)
        for b in (self.btn_back, self.btn_fwd, self.btn_up, self.btn_ref):
            b.pack(side="left", padx=1)

        # 地址栏（面包屑 / 可编辑路径与网址）
        self.addr_container = tk.Frame(
            bar,
            bg=BG_INPUT,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=int(6 * self.scale),
            pady=int(2 * self.scale),
        )
        self.addr_container.pack(side="left", fill="x", expand=True, padx=(0, int(8 * self.scale)))
        self.addr_container.bind("<Button-1>", lambda _e: self.enter_path_edit())

        self.breadcrumb_frame = tk.Frame(self.addr_container, bg=BG_INPUT, cursor="xterm")
        self.breadcrumb_frame.pack(side="left", fill="x", expand=True)
        self.breadcrumb_frame.bind("<Button-1>", lambda _e: self.enter_path_edit())

        self.btn_edit_path = self._flat_button(
            self.addr_container,
            image=self.small_icons.glyph("edit", TEXT_MUTED),
            bg=BG_INPUT,
            hover_bg=BG_ELEVATED,
            command=self.enter_path_edit,
            padx=5,
            pady=3,
        )
        self.btn_edit_path.pack(side="right")

        self.path_entry = tk.Entry(
            self.addr_container,
            textvariable=self.path_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            font=self.font_ui_sm,
        )
        self.path_entry.bind("<Return>", self._on_path_submit)
        self.path_entry.bind("<Escape>", lambda _e: self.exit_path_edit())
        self.path_entry.bind("<FocusOut>", lambda _e: self.exit_path_edit())

        # 搜索框
        search_box = tk.Frame(
            bar,
            bg=BG_INPUT,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=int(7 * self.scale),
            pady=int(3 * self.scale),
        )
        search_box.pack(side="left", padx=(0, int(8 * self.scale)))
        tk.Label(search_box, image=self.small_icons.glyph("search", TEXT_MUTED), bg=BG_INPUT).pack(side="left", padx=(0, 5))
        self.filter_entry = tk.Entry(
            search_box,
            textvariable=self.filter_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            width=18,
            font=self.font_ui_sm,
        )
        self.filter_entry.pack(side="left")
        self.filter_var.trace_add("write", lambda *_: self._on_filter_change())
        self.filter_entry.bind("<Return>", lambda _e: self._run_recursive_search())
        self.filter_entry.bind("<Escape>", lambda _e: self._clear_filter())

        # 克制的单色工具按钮
        self.btn_hidden = self._flat_button(
            bar,
            text=" 隐藏",
            image=self.small_icons.glyph("eye", TEXT_MUTED),
            command=self.toggle_hidden,
            padx=8,
            pady=5,
            fg=TEXT_SECONDARY,
        )
        self.btn_hidden.pack(side="left", padx=1)

        self.btn_guide = self._flat_button(
            bar,
            text=" 向导",
            image=self.small_icons.glyph("guide", TEXT_SECONDARY),
            command=self.show_guide_panel,
            padx=8,
            pady=5,
            fg=TEXT_SECONDARY,
        )
        self.btn_guide.pack(side="left", padx=1)

        self.btn_preview = self._flat_button(
            bar,
            text=" 预览",
            image=self.small_icons.glyph("preview", TEXT_PRIMARY),
            command=self.toggle_preview,
            bg=BG_ELEVATED,
            hover_bg=BG_HOVER,
            padx=8,
            pady=5,
            fg=TEXT_PRIMARY,
        )
        self.btn_preview.pack(side="left", padx=1)

        self.btn_term = self._flat_button(
            bar,
            text=" 终端",
            image=self.small_icons.glyph("terminal", TEXT_SECONDARY),
            command=lambda: self.open_powershell_at(self.cwd),
            padx=8,
            pady=5,
            fg=TEXT_SECONDARY,
        )
        self.btn_term.pack(side="left", padx=(1, 0))

    def _build_sidebar(self) -> None:
        self.sidebar_frame = tk.Frame(self.main_pane, bg=BG_PANEL)
        self.sidebar_dynamic = tk.Frame(self.sidebar_frame, bg=BG_PANEL)
        self.sidebar_dynamic.pack(fill="x")
        self._rebuild_sidebar_links()

        tk.Frame(self.sidebar_frame, bg=BORDER, height=1).pack(fill="x", pady=(int(8 * self.scale), 0))
        tk.Label(
            self.sidebar_frame,
            text="目录树",
            bg=BG_PANEL,
            fg=TEXT_MUTED,
            font=self.font_title,
            anchor="w",
            padx=int(12 * self.scale),
            pady=int(7 * self.scale),
        ).pack(fill="x")

        tree_wrap = tk.Frame(self.sidebar_frame, bg=BG_PANEL)
        tree_wrap.pack(fill="both", expand=True, padx=(int(4 * self.scale), 0), pady=(0, int(6 * self.scale)))
        self.dir_tree = ttk.Treeview(tree_wrap, style="Nav.Treeview", show="tree", selectmode="browse")
        tree_vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.dir_tree.yview, style="Dark.Vertical.TScrollbar")
        self.dir_tree.configure(yscrollcommand=tree_vsb.set)
        self.dir_tree.pack(side="left", fill="both", expand=True)
        tree_vsb.pack(side="right", fill="y")

        self.dir_tree.bind("<<TreeviewOpen>>", self._on_tree_open)
        self.dir_tree.bind("<<TreeviewSelect>>", self._on_tree_select)

    def _rebuild_sidebar_links(self) -> None:
        for w in self.sidebar_dynamic.winfo_children():
            w.destroy()

        tk.Label(
            self.sidebar_dynamic,
            text="位置",
            bg=BG_PANEL,
            fg=TEXT_MUTED,
            font=self.font_title,
            anchor="w",
            padx=int(12 * self.scale),
            pady=int(8 * self.scale),
        ).pack(fill="x")

        home = Path.home()
        items: List[Tuple[str, Path, str]] = [("主目录", home, "home")]
        for label, sub, icon_name in (
            ("桌面", "Desktop", "desktop"),
            ("下载", "Downloads", "download"),
            ("文档", "Documents", "folder"),
        ):
            p = home / sub
            if p.exists():
                items.append((label, p, icon_name))

        for label, target, icon_name in items:
            ico = self.small_icons.folder() if icon_name == "folder" else self.small_icons.glyph(icon_name, TEXT_MUTED)
            btn = self._flat_button(
                self.sidebar_dynamic,
                text=f"  {label}",
                image=ico,
                command=lambda p=target: self.navigate(p),
                anchor="w",
                padx=12,
                pady=4,
                fg=TEXT_SECONDARY,
            )
            btn.pack(fill="x", padx=int(6 * self.scale), pady=1)

        # 用户自定义固定目录
        valid_pins = [p for p in self.pins if Path(p).exists()]
        if valid_pins:
            tk.Frame(self.sidebar_dynamic, bg=BORDER, height=1).pack(fill="x", pady=(int(6 * self.scale), 0))
            tk.Label(
                self.sidebar_dynamic,
                text="固定",
                bg=BG_PANEL,
                fg=TEXT_MUTED,
                font=self.font_title,
                anchor="w",
                padx=int(12 * self.scale),
                pady=int(7 * self.scale),
            ).pack(fill="x")
            for raw in valid_pins:
                p = Path(raw)
                btn = self._flat_button(
                    self.sidebar_dynamic,
                    text=f"  {p.name or raw}",
                    image=self.small_icons.glyph("pin", TEXT_MUTED),
                    command=lambda path=p: self.navigate(path),
                    anchor="w",
                    padx=12,
                    pady=4,
                    fg=TEXT_SECONDARY,
                )
                btn.pack(fill="x", padx=int(6 * self.scale), pady=1)

        # 磁盘
        tk.Frame(self.sidebar_dynamic, bg=BORDER, height=1).pack(fill="x", pady=(int(6 * self.scale), 0))
        tk.Label(
            self.sidebar_dynamic,
            text="磁盘",
            bg=BG_PANEL,
            fg=TEXT_MUTED,
            font=self.font_title,
            anchor="w",
            padx=int(12 * self.scale),
            pady=int(7 * self.scale),
        ).pack(fill="x")
        for drive in get_available_drives():
            try:
                free_gb = shutil.disk_usage(drive).free / (1024 ** 3)
                caption = f"  {drive}   {free_gb:.0f} GB 可用"
            except OSError:
                caption = f"  {drive}"
            btn = self._flat_button(
                self.sidebar_dynamic,
                text=caption,
                image=self.small_icons.glyph("drive", TEXT_MUTED),
                command=lambda p=Path(drive): self.navigate(p),
                anchor="w",
                padx=12,
                pady=4,
                fg=TEXT_SECONDARY,
            )
            btn.pack(fill="x", padx=int(6 * self.scale), pady=1)

    def _build_filelist_panel(self) -> None:
        self.list_frame = tk.Frame(self.main_pane, bg=BG_SURFACE)

        cols = ("size", "type", "mtime")
        self.file_tree = ttk.Treeview(
            self.list_frame,
            columns=cols,
            show="tree headings",
            style="Files.Treeview",
            selectmode="extended",
        )
        self.file_tree.heading("#0", text="名称 ↑", anchor="w", command=lambda: self.sort_by("name"))
        self.file_tree.heading("size", text="大小  ", anchor="e", command=lambda: self.sort_by("size"))
        self.file_tree.heading("type", text="类型", anchor="w", command=lambda: self.sort_by("type"))
        self.file_tree.heading("mtime", text="修改时间", anchor="w", command=lambda: self.sort_by("mtime"))

        self.file_tree.column("#0", width=int(275 * self.scale), minwidth=int(160 * self.scale), stretch=True, anchor="w")
        self.file_tree.column("size", width=int(92 * self.scale), minwidth=int(68 * self.scale), stretch=False, anchor="e")
        self.file_tree.column("type", width=int(96 * self.scale), minwidth=int(72 * self.scale), stretch=False, anchor="w")
        self.file_tree.column("mtime", width=int(148 * self.scale), minwidth=int(128 * self.scale), stretch=False, anchor="w")

        self.file_tree.tag_configure("hidden", foreground=TEXT_MUTED)

        vsb = ttk.Scrollbar(self.list_frame, orient="vertical", command=self.file_tree.yview, style="Dark.Vertical.TScrollbar")
        self.file_tree.configure(yscrollcommand=vsb.set)
        self.file_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # 空目录占位提示（含快捷命令提示）
        self.empty_overlay = tk.Frame(self.list_frame, bg=BG_SURFACE)
        tk.Label(self.empty_overlay, text="此目录为空", bg=BG_SURFACE, fg=TEXT_SECONDARY, font=self.font_ui_bold).pack(pady=(0, 6))
        tk.Label(
            self.empty_overlay,
            text="可在下方命令栏输入 mkdir <名称> / touch <文件名> 创建，或右键打开菜单",
            bg=BG_SURFACE,
            fg=TEXT_MUTED,
            font=self.font_ui_sm,
        ).pack()

        self.file_tree.bind("<Double-1>", lambda _e: self.open_selected())
        self.file_tree.bind("<Return>", lambda _e: self.open_selected())
        self.file_tree.bind("<BackSpace>", lambda _e: self.go_up())
        self.file_tree.bind("<space>", self._on_space_key)
        self.file_tree.bind("<<TreeviewSelect>>", self._on_file_select)
        self.file_tree.bind("<Button-3>", self._on_right_click)

        self.ctx_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            activebackground=BG_HOVER,
            activeforeground="#ffffff",
            bd=1,
            relief="flat",
            font=self.font_ui_sm,
        )

    def _build_preview_panel(self) -> None:
        self.preview_frame = tk.Frame(self.main_pane, bg=BG_PANEL)

        # 头部
        hdr = tk.Frame(self.preview_frame, bg=BG_PANEL, padx=int(14 * self.scale), pady=int(8 * self.scale))
        hdr.pack(fill="x")
        self.preview_hdr_lbl = tk.Label(hdr, text="命令向导", bg=BG_PANEL, fg=TEXT_MUTED, font=self.font_title)
        self.preview_hdr_lbl.pack(side="left")
        self.preview_meta_lbl = tk.Label(hdr, text="", bg=BG_PANEL, fg=TEXT_MUTED, font=self.font_ui_xs)
        self.preview_meta_lbl.pack(side="right")

        tk.Frame(self.preview_frame, bg=BORDER, height=1).pack(fill="x")

        # ── 模式 A：空选/向导视图（放在空白预览区，点击即可运行或填入） ──
        self.guide_panel = tk.Frame(self.preview_frame, bg=BG_PANEL, padx=int(14 * self.scale), pady=int(10 * self.scale))

        # 当前目录摘要
        self.guide_dir_lbl = tk.Label(
            self.guide_panel,
            text="",
            bg=BG_PANEL,
            fg=TEXT_PRIMARY,
            font=self.font_ui_bold,
            anchor="w",
            wraplength=int(305 * self.scale),
            justify="left",
        )
        self.guide_dir_lbl.pack(fill="x")
        self.guide_dir_stats = tk.Label(
            self.guide_panel,
            text="",
            bg=BG_PANEL,
            fg=TEXT_MUTED,
            font=self.font_ui_sm,
            anchor="w",
            justify="left",
            pady=int(3 * self.scale),
        )
        self.guide_dir_stats.pack(fill="x")

        tk.Frame(self.guide_panel, bg=BORDER, height=1).pack(fill="x", pady=int(8 * self.scale))

        tk.Label(
            self.guide_panel,
            text="常用命令（点击即执行或填入）",
            bg=BG_PANEL,
            fg=TEXT_MUTED,
            font=self.font_title,
            anchor="w",
        ).pack(fill="x", pady=(0, int(6 * self.scale)))

        for cmd_text, desc, run_now in GUIDE_COMMANDS:
            row = tk.Frame(self.guide_panel, bg=BG_PANEL, cursor="hand2", padx=int(6 * self.scale), pady=int(4 * self.scale))
            row.pack(fill="x", pady=1)
            c_lbl = tk.Label(
                row,
                text=cmd_text.strip(),
                bg=BG_PANEL,
                fg=TEXT_PRIMARY,
                font=self.font_mono_sm,
                width=16,
                anchor="w",
                cursor="hand2",
            )
            c_lbl.pack(side="left")
            d_lbl = tk.Label(
                row,
                text=desc,
                bg=BG_PANEL,
                fg=TEXT_MUTED,
                font=self.font_ui_xs,
                anchor="w",
                cursor="hand2",
            )
            d_lbl.pack(side="left", fill="x", expand=True)

            def _bind_row(w: tk.Widget, r_frame=row, cl=c_lbl, dl=d_lbl, ct=cmd_text, rn=run_now) -> None:
                w.bind("<Button-1>", lambda _e: self._apply_guide_command(ct, rn))
                w.bind("<Enter>", lambda _e: (r_frame.configure(bg=BG_ELEVATED), cl.configure(bg=BG_ELEVATED), dl.configure(bg=BG_ELEVATED, fg=TEXT_SECONDARY)))
                w.bind("<Leave>", lambda _e: (r_frame.configure(bg=BG_PANEL), cl.configure(bg=BG_PANEL), dl.configure(bg=BG_PANEL, fg=TEXT_MUTED)))

            for target_w in (row, c_lbl, d_lbl):
                _bind_row(target_w)

        tk.Frame(self.guide_panel, bg=BORDER, height=1).pack(fill="x", pady=int(10 * self.scale))

        tk.Label(
            self.guide_panel,
            text="快捷键",
            bg=BG_PANEL,
            fg=TEXT_MUTED,
            font=self.font_title,
            anchor="w",
        ).pack(fill="x", pady=(0, int(6 * self.scale)))

        sc_grid = tk.Frame(self.guide_panel, bg=BG_PANEL)
        sc_grid.pack(fill="x")
        for idx, (k_txt, v_txt) in enumerate(SHORTCUT_HINTS):
            r, c = divmod(idx, 2)
            cell = tk.Frame(sc_grid, bg=BG_PANEL)
            cell.grid(row=r, column=c, sticky="w", padx=(0, int(10 * self.scale)), pady=2)
            tk.Label(cell, text=k_txt, bg=BG_ELEVATED, fg=TEXT_SECONDARY, font=self.font_mono_sm, padx=4, pady=1).pack(side="left")
            tk.Label(cell, text=f" {v_txt}", bg=BG_PANEL, fg=TEXT_MUTED, font=self.font_ui_xs).pack(side="left")

        # ── 模式 B：文件/文件夹实时预览视图 ──────────────────────────────
        self.file_preview_panel = tk.Frame(self.preview_frame, bg=BG_PANEL)

        self.preview_title_lbl = tk.Label(
            self.file_preview_panel,
            text="",
            bg=BG_PANEL,
            fg=TEXT_PRIMARY,
            font=self.font_ui_bold,
            anchor="w",
            wraplength=int(305 * self.scale),
            justify="left",
            padx=int(14 * self.scale),
            pady=int(8 * self.scale),
        )
        self.preview_title_lbl.pack(fill="x")

        self.preview_info_lbl = tk.Label(
            self.file_preview_panel,
            text="",
            bg=BG_PANEL,
            fg=TEXT_SECONDARY,
            font=self.font_ui_sm,
            anchor="w",
            justify="left",
            padx=int(14 * self.scale),
        )
        self.preview_info_lbl.pack(fill="x")

        act_row = tk.Frame(self.file_preview_panel, bg=BG_PANEL, padx=int(14 * self.scale), pady=int(8 * self.scale))
        act_row.pack(fill="x")
        self._flat_button(
            act_row, text="打开", command=self.open_selected,
            bg=BTN_PRIMARY_BG, hover_bg=BTN_PRIMARY_HOVER, fg=BTN_PRIMARY_FG, active_fg=BTN_PRIMARY_FG,
            padx=12, pady=3,
        ).pack(side="left", padx=(0, 6))
        self._flat_button(
            act_row, text="快速预览", command=self.open_quicklook,
            bg=BG_ELEVATED, hover_bg=BG_HOVER, fg=TEXT_PRIMARY, padx=10, pady=3,
        ).pack(side="left", padx=(0, 6))
        self._flat_button(
            act_row, text="复制路径", command=self.copy_selected_path,
            bg=BG_ELEVATED, hover_bg=BG_HOVER, fg=TEXT_SECONDARY, padx=10, pady=3,
        ).pack(side="left")

        tk.Frame(self.file_preview_panel, bg=BORDER, height=1).pack(fill="x")

        self.preview_body = tk.Frame(self.file_preview_panel, bg=BG_PANEL)
        self.preview_body.pack(fill="both", expand=True, padx=int(12 * self.scale), pady=int(10 * self.scale))

        self.preview_img_lbl = tk.Label(self.preview_body, bg=BG_INPUT, highlightbackground=BORDER, highlightthickness=1)
        self.preview_text_wrap = tk.Frame(self.preview_body, bg=BG_INPUT, highlightbackground=BORDER, highlightthickness=1)
        self.preview_text = tk.Text(
            self.preview_text_wrap,
            bg=BG_INPUT,
            fg="#d4d4d8",
            relief="flat",
            bd=0,
            wrap="none",
            font=self.font_mono_sm,
            padx=int(8 * self.scale),
            pady=int(8 * self.scale),
            state="disabled",
            highlightthickness=0,
        )
        pv_vsb = ttk.Scrollbar(self.preview_text_wrap, orient="vertical", command=self.preview_text.yview, style="Dark.Vertical.TScrollbar")
        pv_hsb = ttk.Scrollbar(self.preview_text_wrap, orient="horizontal", command=self.preview_text.xview, style="Dark.Horizontal.TScrollbar")
        self.preview_text.configure(yscrollcommand=pv_vsb.set, xscrollcommand=pv_hsb.set)
        pv_vsb.pack(side="right", fill="y")
        pv_hsb.pack(side="bottom", fill="x")
        self.preview_text.pack(side="left", fill="both", expand=True)

        self.guide_panel.pack(fill="both", expand=True)

    def _build_command_bar(self) -> None:
        self.cmd_section = tk.Frame(self.root, bg=BG_PANEL)
        self.cmd_section.pack(side="bottom", fill="x")

        self.drawer_frame = tk.Frame(self.cmd_section, bg=BG_INPUT)
        drawer_hdr = tk.Frame(self.drawer_frame, bg=BG_ELEVATED, padx=int(12 * self.scale), pady=int(4 * self.scale))
        drawer_hdr.pack(fill="x")
        tk.Label(drawer_hdr, text="命令输出", bg=BG_ELEVATED, fg=TEXT_MUTED, font=self.font_ui_xs).pack(side="left")
        self._flat_button(drawer_hdr, text="收起", bg=BG_ELEVATED, hover_bg=BG_HOVER, fg=TEXT_SECONDARY, command=self.hide_drawer, padx=8, pady=2).pack(side="right")
        self._flat_button(drawer_hdr, text="清空", bg=BG_ELEVATED, hover_bg=BG_HOVER, fg=TEXT_SECONDARY, command=self.clear_drawer, padx=8, pady=2).pack(side="right", padx=4)

        out_wrap = tk.Frame(self.drawer_frame, bg=BG_INPUT)
        out_wrap.pack(fill="x")
        self.cmd_output = tk.Text(
            out_wrap,
            height=9,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            font=self.font_mono_sm,
            relief="flat",
            bd=0,
            padx=int(12 * self.scale),
            pady=int(7 * self.scale),
            state="disabled",
        )
        out_vsb = ttk.Scrollbar(out_wrap, orient="vertical", command=self.cmd_output.yview, style="Dark.Vertical.TScrollbar")
        self.cmd_output.configure(yscrollcommand=out_vsb.set)
        self.cmd_output.pack(side="left", fill="x", expand=True)
        out_vsb.pack(side="right", fill="y")
        self.cmd_output.tag_configure("ok", foreground=OK_COLOR)
        self.cmd_output.tag_configure("warn", foreground=WARN_COLOR)
        self.cmd_output.tag_configure("error", foreground=ERR_COLOR)
        self.cmd_output.tag_configure("accent", foreground=TEXT_PRIMARY)
        self.cmd_output.tag_configure("muted", foreground=TEXT_MUTED)
        self.cmd_output.tag_configure("info", foreground=TEXT_SECONDARY)

        self.cmd_input_row = tk.Frame(self.cmd_section, bg=BG_PANEL, padx=int(12 * self.scale), pady=int(7 * self.scale))
        self.cmd_input_row.pack(fill="x")
        tk.Label(
            self.cmd_input_row,
            text=">",
            bg=BG_PANEL,
            fg=TEXT_SECONDARY,
            font=(self.mono_font_name, 10, "bold"),
        ).pack(side="left", padx=(0, int(8 * self.scale)))

        self.cmd_entry = tk.Entry(
            self.cmd_input_row,
            textvariable=self.cmd_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            bd=0,
            highlightbackground=BORDER,
            highlightthickness=1,
            highlightcolor=BORDER_FOCUS,
            font=self.font_mono,
        )
        self.cmd_entry.pack(side="left", fill="x", expand=True, ipady=int(4 * self.scale), padx=(0, int(8 * self.scale)))
        self.cmd_entry.bind("<Return>", lambda _e: self.run_embedded_command())
        self.cmd_entry.bind("<Up>", lambda _e: self._cmd_history_step(-1))
        self.cmd_entry.bind("<Down>", lambda _e: self._cmd_history_step(1))
        self.cmd_entry.bind("<FocusIn>", lambda _e: self._clear_cmd_placeholder())
        self.cmd_entry.bind("<FocusOut>", lambda _e: self._restore_cmd_placeholder())
        self._restore_cmd_placeholder()

        self._flat_button(
            self.cmd_input_row,
            text="运行",
            command=self.run_embedded_command,
            bg=BTN_PRIMARY_BG,
            hover_bg=BTN_PRIMARY_HOVER,
            fg=BTN_PRIMARY_FG,
            active_fg=BTN_PRIMARY_FG,
            padx=12,
            pady=4,
        ).pack(side="left", padx=(0, 4))

        self._flat_button(
            self.cmd_input_row,
            text="输出",
            command=self.toggle_drawer,
            bg=BG_ELEVATED,
            hover_bg=BG_HOVER,
            fg=TEXT_SECONDARY,
            padx=10,
            pady=4,
        ).pack(side="left")

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self.root, bg=BG_ROOT, padx=int(12 * self.scale), pady=int(4 * self.scale))
        bar.pack(side="bottom", fill="x")

        tk.Label(bar, textvariable=self.status_count_var, bg=BG_ROOT, fg=TEXT_MUTED, font=self.font_ui_xs).pack(side="left")
        tk.Label(bar, textvariable=self.status_sel_var, bg=BG_ROOT, fg=TEXT_SECONDARY, font=self.font_ui_xs).pack(side="left", padx=(14, 0))

        if self.sync_file is not None:
            self._flat_button(
                bar,
                text="同步到终端",
                command=lambda: self._sync_to_terminal(show_toast=True),
                bg=BG_ELEVATED,
                hover_bg=BG_HOVER,
                fg=TEXT_PRIMARY,
                padx=10,
                pady=2,
                font=self.font_ui_xs,
            ).pack(side="right", padx=(8, 0))

        self.toast_lbl = tk.Label(bar, text="", bg=BG_ROOT, fg=TEXT_SECONDARY, font=self.font_ui_xs)
        self.toast_lbl.pack(side="right", padx=(0, 8))

    # ── 命令栏占位提示 ─────────────────────────────────────────────────────
    _CMD_PLACEHOLDER = "输入 cd / open / ls / tree / find / version / help（Ctrl+K 聚焦）"

    def _restore_cmd_placeholder(self) -> None:
        if not self.cmd_var.get().strip():
            self._cmd_placeholder_active = True
            self.cmd_entry.configure(fg=TEXT_MUTED)
            self.cmd_var.set(self._CMD_PLACEHOLDER)

    def _clear_cmd_placeholder(self) -> None:
        if self._cmd_placeholder_active:
            self._cmd_placeholder_active = False
            self.cmd_var.set("")
            self.cmd_entry.configure(fg=TEXT_PRIMARY)

    def _apply_guide_command(self, cmd_text: str, run_now: bool) -> None:
        self._clear_cmd_placeholder()
        self.cmd_var.set(cmd_text)
        self.cmd_entry.focus_set()
        self.cmd_entry.icursor("end")
        if run_now:
            self.run_embedded_command()

    # ── 快捷键 ─────────────────────────────────────────────────────────────
    def _bind_shortcuts(self) -> None:
        self.root.bind("<F5>", lambda _e: self.refresh(force=True))
        self.root.bind("<F2>", lambda _e: self.rename_selected())
        self.root.bind("<Control-l>", lambda _e: self.enter_path_edit())
        self.root.bind("<Control-f>", lambda _e: (self.filter_entry.focus_set(), self.filter_entry.select_range(0, "end")))
        self.root.bind("<Control-k>", lambda _e: self.cmd_entry.focus_set())
        self.root.bind("<Control-p>", lambda _e: self.toggle_preview())
        self.root.bind("<Control-h>", lambda _e: self.toggle_hidden())
        self.root.bind("<Control-Shift-N>", lambda _e: self.create_folder_dialog())
        self.root.bind("<Alt-Left>", lambda _e: self.go_back())
        self.root.bind("<Alt-Right>", lambda _e: self.go_forward())
        self.root.bind("<Alt-Up>", lambda _e: self.go_up())

    def _on_space_key(self, _event=None):
        self.open_quicklook()
        return "break"

    # ── 侧边目录树（懒加载） ───────────────────────────────────────────────
    def populate_sidebar_tree(self) -> None:
        self.dir_tree.delete(*self.dir_tree.get_children())
        self.tree_paths.clear()
        self.tree_path_to_id.clear()
        for drive in get_available_drives():
            p = Path(drive)
            node = self.dir_tree.insert("", "end", text=f" {drive}", image=self.small_icons.glyph("drive", TEXT_MUTED), open=False)
            self.tree_paths[node] = p
            self.tree_path_to_id[str(p).lower()] = node
            self.dir_tree.insert(node, "end", text="加载中...", values=(DUMMY_NODE,))

    def _populate_tree_children(self, node: str, folder: Path) -> None:
        children = self.dir_tree.get_children(node)
        if len(children) == 1 and self.dir_tree.item(children[0], "text") == "加载中...":
            self.dir_tree.delete(children[0])
        elif children:
            return
        try:
            subdirs = []
            with os.scandir(folder) as it:
                for e in it:
                    if not self.show_hidden and is_hidden_entry(e):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            subdirs.append(Path(e.path))
                    except OSError:
                        continue
            subdirs.sort(key=lambda p: p.name.lower())
        except OSError:
            return
        for sub in subdirs[:180]:
            child = self.dir_tree.insert(node, "end", text=f" {sub.name}", image=self.small_icons.folder(), open=False)
            self.tree_paths[child] = sub
            self.tree_path_to_id[str(sub).lower()] = child
            self.dir_tree.insert(child, "end", text="加载中...", values=(DUMMY_NODE,))

    def _on_tree_open(self, _event=None) -> None:
        sel = self.dir_tree.focus()
        if sel and sel in self.tree_paths:
            self._populate_tree_children(sel, self.tree_paths[sel])

    def _on_tree_select(self, _event=None) -> None:
        if self._suppress_tree_select:
            return
        sel = self.dir_tree.selection()
        if not sel:
            return
        p = self.tree_paths.get(sel[0])
        if p and p != self.cwd and p.exists():
            self.navigate(p)

    def _highlight_in_tree(self, target: Path) -> None:
        parts = target.parts
        if not parts:
            return
        acc = Path(parts[0])
        node = self.tree_path_to_id.get(str(acc).lower())
        if not node:
            return
        for part in parts[1:]:
            self._populate_tree_children(node, acc)
            self.dir_tree.item(node, open=True)
            acc = acc / part
            nxt = self.tree_path_to_id.get(str(acc).lower())
            if not nxt:
                break
            node = nxt
        self._suppress_tree_select = True
        try:
            self.dir_tree.selection_set(node)
            self.dir_tree.see(node)
        finally:
            self._suppress_tree_select = False

    # ── 地址栏 ─────────────────────────────────────────────────────────────
    def _rebuild_breadcrumbs(self, path: Path) -> None:
        for w in self.breadcrumb_frame.winfo_children():
            w.destroy()
        parts = path.parts
        acc = Path()
        for idx, part in enumerate(parts):
            acc = Path(part) if idx == 0 else acc / part
            label = part.rstrip("\\/") if idx == 0 else part
            is_last = idx == len(parts) - 1
            chip = tk.Label(
                self.breadcrumb_frame,
                text=label,
                bg=BG_ELEVATED if is_last else BG_INPUT,
                fg=TEXT_PRIMARY if is_last else TEXT_SECONDARY,
                font=self.font_ui_sm if not is_last else (self.ui_font_name, 9, "bold"),
                padx=int(6 * self.scale),
                pady=int(2 * self.scale),
                cursor="hand2",
            )
            chip.pack(side="left", padx=1)
            chip.bind("<Button-1>", lambda _e, p=acc: self.navigate(p))
            chip.bind("<Enter>", lambda _e, c=chip: c.configure(bg=BG_HOVER, fg="#ffffff"))
            chip.bind("<Leave>", lambda _e, c=chip, last=is_last: c.configure(bg=BG_ELEVATED if last else BG_INPUT, fg=TEXT_PRIMARY if last else TEXT_SECONDARY))
            if not is_last:
                sep = tk.Label(self.breadcrumb_frame, text="/", bg=BG_INPUT, fg=TEXT_MUTED, font=self.font_ui_xs, padx=2)
                sep.pack(side="left")
                sep.bind("<Button-1>", lambda _e: self.enter_path_edit())

    def enter_path_edit(self) -> None:
        if self.editing_path:
            self.path_entry.focus_set()
            self.path_entry.select_range(0, "end")
            return
        self.editing_path = True
        self.path_var.set(str(self.cwd))
        self.breadcrumb_frame.pack_forget()
        self.btn_edit_path.pack_forget()
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=int(2 * self.scale))
        self.addr_container.configure(highlightbackground=BORDER_FOCUS)
        self.path_entry.focus_set()
        self.path_entry.select_range(0, "end")

    def exit_path_edit(self) -> None:
        if not self.editing_path:
            return
        self.editing_path = False
        self.path_entry.pack_forget()
        self.breadcrumb_frame.pack(side="left", fill="x", expand=True)
        self.btn_edit_path.pack(side="right")
        self.addr_container.configure(highlightbackground=BORDER)

    def _on_path_submit(self, _event=None) -> None:
        raw = self.path_var.get().strip()
        self.exit_path_edit()
        if not raw:
            return
        candidate = resolve_local_path(raw, self.cwd)
        if candidate.exists() and candidate.is_dir():
            self.navigate(candidate)
        else:
            res = self.engine.execute(f"open {raw}")
            self._show_command_result(res, echo=f"open {raw}")

    # ── 高性能导航、LRU 缓存与后台扫描 ────────────────────────────────────
    def navigate(self, target: Path, record_history: bool = True) -> None:
        try:
            resolved = target.resolve()
        except OSError:
            resolved = target
        if not resolved.exists() or not resolved.is_dir():
            self._toast(f"无法访问目录: {resolved}", error=True)
            return

        if record_history and resolved != self.cwd:
            self.nav_back.append(self.cwd)
            self.nav_forward.clear()

        self.cwd = resolved
        self.engine.set_cwd(resolved, notify=False)
        self._search_mode = False
        self.path_var.set(str(self.cwd))
        self._rebuild_breadcrumbs(self.cwd)
        self.root.title(f"{self.cwd.name or self.cwd} — csoh")

        if self.filter_var.get():
            self.filter_var.set("")
        self.refresh(force=False)
        self._highlight_in_tree(self.cwd)
        self._update_nav_buttons()

    def _update_nav_buttons(self) -> None:
        self.btn_back.configure(image=self.icons.glyph("back", TEXT_PRIMARY if self.nav_back else "#3d3d45"))
        self.btn_fwd.configure(image=self.icons.glyph("forward", TEXT_PRIMARY if self.nav_forward else "#3d3d45"))
        has_parent = self.cwd.parent != self.cwd
        self.btn_up.configure(image=self.icons.glyph("up", TEXT_PRIMARY if has_parent else "#3d3d45"))

    def refresh(self, force: bool = False) -> None:
        self._search_mode = False
        self._search_gen += 1
        self._scan_gen += 1
        gen = self._scan_gen
        target = self.cwd
        show_hidden = self.show_hidden
        cache_key = (str(target).lower(), show_hidden)

        # 命中 mtime 一致的 LRU 缓存 -> 毫秒级瞬切
        if not force and cache_key in self._dir_cache:
            cached_mtime, cached_entries = self._dir_cache[cache_key]
            try:
                cur_mtime = target.stat().st_mtime
            except OSError:
                cur_mtime = -1.0
            if cur_mtime == cached_mtime:
                self._dir_cache.move_to_end(cache_key)
                self.current_entries = cached_entries
                self._render_entries()
                self._show_guide_view(target, cached_entries)
                return

        # 未命中缓存：后台线程扫描，绝不卡住 UI
        self.status_count_var.set("扫描中...")

        def worker() -> None:
            t0 = time.perf_counter()
            try:
                entries, mtime = _scan_directory(target, show_hidden)
                err = None
            except PermissionError:
                entries, mtime, err = [], 0.0, "无权限读取此目录"
            except OSError as exc:
                entries, mtime, err = [], 0.0, str(exc)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if not self._alive:
                return
            self._post_ui(lambda: self._on_scan_done(gen, cache_key, target, entries, mtime, err, elapsed_ms))

        threading.Thread(target=worker, daemon=True).start()

    def _drain_ui_queue(self) -> None:
        if not self._alive:
            return
        try:
            for _ in range(32):
                cb = self._ui_queue.get_nowait()
                cb()
        except queue.Empty:
            pass
        if self._alive:
            self._queue_after_id = self.root.after(16, self._drain_ui_queue)

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if self._alive:
            self._ui_queue.put(fn)

    def _on_scan_done(
        self,
        gen: int,
        cache_key: Tuple[str, bool],
        target: Path,
        entries: List[dict],
        mtime: float,
        err: Optional[str],
        elapsed_ms: float,
    ) -> None:
        if not self._alive or gen != self._scan_gen:
            return
        if err:
            self._toast(err, error=True)
            self.status_count_var.set(err)
            return

        self._dir_cache[cache_key] = (mtime, entries)
        self._dir_cache.move_to_end(cache_key)
        while len(self._dir_cache) > DIR_CACHE_LIMIT:
            self._dir_cache.popitem(last=False)

        self.current_entries = entries
        self._render_entries(elapsed_ms=elapsed_ms)
        self._show_guide_view(target, entries)

    def _render_entries(self, custom_items: Optional[List[dict]] = None, elapsed_ms: Optional[float] = None) -> None:
        if self._insert_after_id:
            self.root.after_cancel(self._insert_after_id)
            self._insert_after_id = None

        source = custom_items if custom_items is not None else self.current_entries
        keyword = self.filter_var.get().strip().lower()
        filtered = [e for e in source if keyword in e["name"].lower()] if (keyword and custom_items is None) else list(source)

        key_map = {
            "name": lambda e: e["name"].lower(),
            "type": lambda e: e["type"].lower(),
            "size": lambda e: e["size"],
            "mtime": lambda e: e["mtime"],
        }
        filtered.sort(key=key_map.get(self.sort_col, key_map["name"]), reverse=self.sort_desc)
        filtered.sort(key=lambda e: not e["is_dir"])

        arrow = " ↓" if self.sort_desc else " ↑"
        labels = {"name": "名称", "size": "大小", "type": "类型", "mtime": "修改时间"}
        self.file_tree.heading("#0", text=labels["name"] + (arrow if self.sort_col == "name" else ""))
        for col in ("size", "type", "mtime"):
            pad = "  " if col == "size" else ""
            self.file_tree.heading(col, text=labels[col] + (arrow if self.sort_col == col else "") + pad)

        self.file_tree.delete(*self.file_tree.get_children())
        self.row_paths.clear()

        if not filtered:
            self.empty_overlay.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty_overlay.place_forget()

        def insert_slice(start: int, size: int) -> None:
            end = min(len(filtered), start + size)
            for idx in range(start, end):
                e = filtered[idx]
                icon = self.icons.for_extension(e["ext"], e["is_dir"])
                sz_text = "" if e["is_dir"] else f"{format_size(e['size'])}  "
                display_name = e.get("display_name", e["name"])
                tags = ("hidden",) if e.get("hidden") else ()
                iid = self.file_tree.insert(
                    "",
                    "end",
                    text=f"  {display_name}",
                    image=icon,
                    values=(sz_text, e["type"], format_mtime(e["mtime"])),
                    tags=tags,
                )
                self.row_paths[iid] = e["path"]
            if end < len(filtered) and self._alive:
                self._insert_after_id = self.root.after(1, lambda: insert_slice(end, CHUNK_SIZE))
            else:
                self._insert_after_id = None

        insert_slice(0, FIRST_BATCH)

        dir_cnt = sum(1 for e in filtered if e["is_dir"])
        file_cnt = len(filtered) - dir_cnt
        total_bytes = sum(e["size"] for e in filtered)
        prefix = "搜索：" if self._search_mode else ""
        timing = f" · {elapsed_ms:.0f} ms" if elapsed_ms is not None and elapsed_ms >= 2 else ""
        self.status_count_var.set(f"{prefix}{len(filtered)} 项（{dir_cnt} 文件夹 · {file_cnt} 文件 · {format_size(total_bytes)}）{timing}")
        self.status_sel_var.set("")

    def sort_by(self, col: str) -> None:
        if self.sort_col == col:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_col = col
            self.sort_desc = False
        self._render_entries()

    def _on_filter_change(self) -> None:
        if not self._search_mode:
            self._render_entries()

    def _clear_filter(self) -> None:
        self._search_gen += 1
        self.filter_var.set("")
        if self._search_mode:
            self.refresh(force=False)

    def _run_recursive_search(self) -> None:
        kw = self.filter_var.get().strip()
        if not kw:
            self.refresh(force=False)
            return
        self._search_gen += 1
        gen = self._search_gen
        root = self.cwd
        kw_low = kw.lower()
        self.status_count_var.set(f"正在搜索 '{kw}' ...")

        def worker() -> None:
            t0 = time.perf_counter()
            found: List[dict] = []
            limit = 300
            for dirpath, dirnames, filenames in os.walk(root):
                if gen != self._search_gen or not self._alive:
                    return
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                for d in dirnames:
                    if kw_low in d.lower():
                        p = Path(dirpath) / d
                        try:
                            st = p.stat()
                            found.append(
                                {
                                    "name": d,
                                    "display_name": str(p.relative_to(root)),
                                    "path": p,
                                    "is_dir": True,
                                    "type": "文件夹",
                                    "ext": "",
                                    "size": 0,
                                    "mtime": st.st_mtime,
                                    "hidden": d.startswith("."),
                                }
                            )
                        except OSError:
                            pass
                        if len(found) >= limit:
                            break
                if len(found) >= limit:
                    break
                for fn in filenames:
                    if kw_low in fn.lower():
                        p = Path(dirpath) / fn
                        try:
                            st = p.stat()
                            ext = p.suffix.lower()
                            found.append(
                                {
                                    "name": fn,
                                    "display_name": str(p.relative_to(root)),
                                    "path": p,
                                    "is_dir": False,
                                    "type": file_category_label(ext, False),
                                    "ext": ext,
                                    "size": st.st_size,
                                    "mtime": st.st_mtime,
                                    "hidden": fn.startswith("."),
                                }
                            )
                        except OSError:
                            pass
                        if len(found) >= limit:
                            break
                if len(found) >= limit:
                    break
            elapsed = (time.perf_counter() - t0) * 1000.0
            if self._alive and gen == self._search_gen:
                self._post_ui(lambda: self._on_search_done(gen, kw, found, elapsed, limit))

        threading.Thread(target=worker, daemon=True).start()

    def _on_search_done(self, gen: int, kw: str, found: List[dict], elapsed: float, limit: int) -> None:
        if not self._alive or gen != self._search_gen:
            return
        self._search_mode = True
        self._render_entries(found, elapsed_ms=elapsed)
        suffix = f"（上限 {limit}）" if len(found) >= limit else ""
        self._toast(f"递归搜索 '{kw}' 命中 {len(found)} 项{suffix}")

    # ── 导航与视图控制 ─────────────────────────────────────────────────────
    def go_back(self) -> None:
        if self.nav_back:
            self.nav_forward.append(self.cwd)
            self.navigate(self.nav_back.pop(), record_history=False)

    def go_forward(self) -> None:
        if self.nav_forward:
            self.nav_back.append(self.cwd)
            self.navigate(self.nav_forward.pop(), record_history=False)

    def go_up(self) -> None:
        if self.cwd.parent != self.cwd:
            self.navigate(self.cwd.parent)

    def toggle_hidden(self) -> None:
        self.show_hidden = not self.show_hidden
        if self.show_hidden:
            self.btn_hidden.configure(bg=BG_ELEVATED, fg=TEXT_PRIMARY, image=self.small_icons.glyph("eye", TEXT_PRIMARY))
            self.btn_hidden._normal_bg = BG_ELEVATED  # type: ignore[attr-defined]
        else:
            self.btn_hidden.configure(bg=BG_PANEL, fg=TEXT_SECONDARY, image=self.small_icons.glyph("eye", TEXT_MUTED))
            self.btn_hidden._normal_bg = BG_PANEL  # type: ignore[attr-defined]
        self.refresh(force=False)
        self._toast("已显示隐藏文件" if self.show_hidden else "已隐藏点文件和系统隐藏项")

    def toggle_preview(self) -> None:
        self.show_preview = not self.show_preview
        if self.show_preview:
            self.main_pane.add(self.preview_frame, minsize=int(270 * self.scale), width=int(345 * self.scale))
            self.btn_preview.configure(bg=BG_ELEVATED, fg=TEXT_PRIMARY, image=self.small_icons.glyph("preview", TEXT_PRIMARY))
            self.btn_preview._normal_bg = BG_ELEVATED  # type: ignore[attr-defined]
        else:
            self.main_pane.forget(self.preview_frame)
            self.btn_preview.configure(bg=BG_PANEL, fg=TEXT_SECONDARY, image=self.small_icons.glyph("preview", TEXT_MUTED))
            self.btn_preview._normal_bg = BG_PANEL  # type: ignore[attr-defined]

    def show_guide_panel(self) -> None:
        if not self.show_preview:
            self.toggle_preview()
        self.file_tree.selection_remove(self.file_tree.selection())
        self._show_guide_view(self.cwd, self.current_entries)

    # ── 选择、命令向导视图与异步全格式预览 ────────────────────────────────
    def _selected_paths(self) -> List[Path]:
        return [self.row_paths[i] for i in self.file_tree.selection() if i in self.row_paths]

    def _on_file_select(self, _event=None) -> None:
        paths = self._selected_paths()
        if not paths:
            self.status_sel_var.set("")
            if self.show_preview:
                self._show_guide_view(self.cwd, self.current_entries)
            return
        if len(paths) > 1:
            total = 0
            for p in paths:
                try:
                    if p.is_file():
                        total += p.stat().st_size
                except OSError:
                    pass
            self.status_sel_var.set(f"已选 {len(paths)} 项 ({format_size(total)})")
            return
        p = paths[0]
        try:
            st = p.stat()
            self.status_sel_var.set(f"已选: {p.name}" if p.is_dir() else f"已选: {p.name} ({format_size(st.st_size)})")
        except OSError:
            self.status_sel_var.set(f"已选: {p.name}")

        if self.show_preview:
            self._update_preview(p)

    def _show_guide_view(self, folder: Path, entries: List[dict]) -> None:
        self._preview_gen += 1
        self._size_gen += 1
        self.file_preview_panel.pack_forget()
        self.guide_panel.pack(fill="both", expand=True)
        self.preview_hdr_lbl.configure(text="命令向导")
        self.preview_meta_lbl.configure(text="当前目录")
        dir_cnt = sum(1 for e in entries if e["is_dir"])
        file_cnt = len(entries) - dir_cnt
        total_sz = sum(e["size"] for e in entries)
        self.guide_dir_lbl.configure(text=folder.name or str(folder))
        self.guide_dir_stats.configure(
            text=f"{folder}\n{dir_cnt} 文件夹 · {file_cnt} 文件 · 当前层 {format_size(total_sz)}"
        )

    def _clear_preview_body(self) -> None:
        self.preview_img_lbl.pack_forget()
        self.preview_text_wrap.pack_forget()
        self._preview_photo = None

    def _update_preview(self, path: Path) -> None:
        self._preview_gen += 1
        self._size_gen += 1
        gen = self._preview_gen
        size_gen = self._size_gen

        self.guide_panel.pack_forget()
        self.file_preview_panel.pack(fill="both", expand=True)
        self._clear_preview_body()
        self.preview_hdr_lbl.configure(text="预览")
        self.preview_title_lbl.configure(text=path.name)
        self.preview_meta_lbl.configure(text="加载中...")
        self.preview_info_lbl.configure(text="")

        if path.is_dir():
            self._load_dir_preview_async(path, gen, size_gen)
            return

        def worker() -> None:
            result = self._build_file_preview_data(path, max_img_side=int(300 * self.scale), max_lines=180)
            if self._alive and gen == self._preview_gen:
                self._post_ui(lambda: self._apply_file_preview_data(gen, result))

        threading.Thread(target=worker, daemon=True).start()

    def _load_dir_preview_async(self, path: Path, gen: int, size_gen: int) -> None:
        try:
            st = path.stat()
            children = list(os.scandir(path))
            dirs = sum(1 for c in children if c.is_dir(follow_symlinks=False))
            files = len(children) - dirs
            sample = [
                c.name + ("/" if c.is_dir(follow_symlinks=False) else "")
                for c in sorted(children, key=lambda x: (not x.is_dir(follow_symlinks=False), x.name.lower()))[:35]
            ]
            if len(children) > 35:
                sample.append(f"... 还有 {len(children) - 35} 项")
            self.preview_meta_lbl.configure(text="文件夹")
            self.preview_info_lbl.configure(
                text=f"类型：文件夹 · 修改：{format_mtime(st.st_mtime)}\n直接子项：{dirs} 文件夹 · {files} 文件\n总大小：计算中..."
            )
            self._set_preview_text("\n".join(sample) if sample else "(空文件夹)")
        except PermissionError:
            self.preview_meta_lbl.configure(text="无权限")
            self.preview_info_lbl.configure(text="无权限访问该文件夹")
            return
        except OSError as exc:
            self.preview_info_lbl.configure(text=str(exc))
            return

        # 后台计算递归总大小（限流防卡顿）
        def size_worker() -> None:
            total = 0
            count_files = 0
            capped = False
            deadline = time.monotonic() + 2.0
            try:
                for dirpath, dirnames, filenames in os.walk(path):
                    if size_gen != self._size_gen or not self._alive:
                        return
                    if time.monotonic() > deadline or count_files > 40000:
                        capped = True
                        break
                    for fn in filenames:
                        try:
                            total += os.path.getsize(os.path.join(dirpath, fn))
                            count_files += 1
                        except OSError:
                            pass
            except OSError:
                return
            prefix = "超过 " if capped else ""
            txt = f"类型：文件夹 · 修改：{format_mtime(st.st_mtime)}\n直接子项：{dirs} 文件夹 · {files} 文件\n总大小：{prefix}{format_size(total)}（{count_files} 文件）"
            if self._alive and gen == self._preview_gen and size_gen == self._size_gen:
                self._post_ui(lambda: self.preview_info_lbl.configure(text=txt))

        threading.Thread(target=size_worker, daemon=True).start()

    def _build_file_preview_data(self, path: Path, max_img_side: int, max_lines: int) -> dict:
        try:
            st = path.stat()
        except OSError as exc:
            return {"mode": "text", "meta": "不可读", "info": str(exc), "text": ""}

        ext = path.suffix.lower()
        cat = file_category_label(ext, False)
        base_info = f"类型：{cat} · 大小：{format_size(st.st_size)}\n修改：{format_mtime(st.st_mtime)}"

        # 1. 图片缩略图
        if ext in IMAGE_EXTS:
            try:
                with Image.open(path) as im:
                    w, h = im.size
                    mode = im.mode
                    thumb = im.copy()
                    thumb.thumbnail((max_img_side, max_img_side), Image.LANCZOS)
                return {
                    "mode": "image",
                    "meta": f"{w}×{h}",
                    "info": f"{base_info}\n分辨率：{w} × {h} ({mode})",
                    "image": thumb,
                }
            except Exception:
                pass

        # 2. PDF 首页缩略图（PyMuPDF）
        if ext == ".pdf":
            rendered = _render_pdf_page(path, max_side=max_img_side)
            if rendered is not None:
                img, pages, title = rendered
                extra = f"\n页数：{pages} 页" + (f" · {title[:24]}" if title else "")
                return {
                    "mode": "image",
                    "meta": f"{pages} 页",
                    "info": base_info + extra,
                    "image": img,
                }

        # 3. 压缩包 / Office 归档目录预览
        if ext in ARCHIVE_EXTS:
            arch = read_archive_preview(path)
            if arch is not None:
                body, arch_meta = arch
                return {
                    "mode": "text",
                    "meta": arch_meta.split(" · ")[0],
                    "info": f"{base_info}\n内容：{arch_meta}",
                    "text": body,
                }

        # 4. 文本 / 代码 / JSON 格式化预览
        content, enc = read_text_preview(path, max_lines=max_lines, max_bytes=65536)
        if content is not None:
            line_cnt = len(content.splitlines()) if content else 0
            return {
                "mode": "text",
                "meta": f"{format_size(st.st_size)} · {enc}",
                "info": f"{base_info}\n编码：{enc} · 预览 {line_cnt} 行",
                "text": content if content else "(空文件)",
                "numbered": True,
            }

        # 5. 二进制文件头十六进制预览
        hex_text = read_hex_preview(path, max_bytes=192)
        return {
            "mode": "text",
            "meta": "二进制",
            "info": f"{base_info}\n格式：二进制文件头（Hex / ASCII）",
            "text": hex_text,
        }

    def _apply_file_preview_data(self, gen: int, data: dict) -> None:
        if not self._alive or gen != self._preview_gen:
            return
        self._clear_preview_body()
        self.preview_meta_lbl.configure(text=data.get("meta", ""))
        self.preview_info_lbl.configure(text=data.get("info", ""))
        if data["mode"] == "image":
            self._preview_photo = ImageTk.PhotoImage(data["image"])
            self.preview_img_lbl.configure(image=self._preview_photo)
            self.preview_img_lbl.pack(anchor="n", pady=int(4 * self.scale))
        else:
            txt = data.get("text", "")
            if data.get("numbered") and txt and txt != "(空文件)":
                lines = txt.splitlines()
                pad = max(2, len(str(len(lines))))
                txt = "\n".join(f"{i:>{pad}}  {ln}" for i, ln in enumerate(lines, 1))
            self._set_preview_text(txt)

    def _set_preview_text(self, text: str) -> None:
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", text)
        self.preview_text.configure(state="disabled")
        self.preview_text_wrap.pack(fill="both", expand=True)

    # ── Space 快速预览窗口（Quick Look） ───────────────────────────────────
    def open_quicklook(self) -> None:
        if self._quicklook_win and self._quicklook_win.winfo_exists():
            self._close_quicklook()
            return
        paths = self._selected_paths()
        if not paths:
            return
        target = paths[0]
        if target.is_dir():
            self.navigate(target)
            return

        win = tk.Toplevel(self.root)
        self._quicklook_win = win
        win.title(f"快速预览 — {target.name}")
        win.configure(bg=BG_ROOT)
        qw = int(min(920 * self.scale, self.root.winfo_screenwidth() * 0.78))
        qh = int(min(680 * self.scale, self.root.winfo_screenheight() * 0.78))
        qx = (self.root.winfo_screenwidth() - qw) // 2
        qy = (self.root.winfo_screenheight() - qh) // 2
        win.geometry(f"{qw}x{qh}+{qx}+{qy}")
        win.transient(self.root)
        _apply_dark_titlebar(win)

        hdr = tk.Frame(win, bg=BG_PANEL, padx=int(14 * self.scale), pady=int(8 * self.scale))
        hdr.pack(fill="x")
        tk.Label(hdr, text=target.name, bg=BG_PANEL, fg=TEXT_PRIMARY, font=self.font_ui_bold).pack(side="left")
        meta_lbl = tk.Label(hdr, text="加载中...", bg=BG_PANEL, fg=TEXT_MUTED, font=self.font_ui_xs)
        meta_lbl.pack(side="right", padx=(0, 10))
        self._flat_button(hdr, text="关闭 (Esc)", command=self._close_quicklook, bg=BG_ELEVATED, hover_bg=BG_HOVER, fg=TEXT_SECONDARY, padx=8, pady=2).pack(side="right")

        tk.Frame(win, bg=BORDER, height=1).pack(fill="x")
        body = tk.Frame(win, bg=BG_INPUT)
        body.pack(fill="both", expand=True, padx=int(10 * self.scale), pady=int(10 * self.scale))

        win.bind("<Escape>", lambda _e: self._close_quicklook())
        win.bind("<space>", lambda _e: self._close_quicklook())
        win.protocol("WM_DELETE_WINDOW", self._close_quicklook)
        win.focus_set()

        def worker() -> None:
            data = self._build_file_preview_data(target, max_img_side=int(min(qw, qh) - 60), max_lines=500)
            if not self._alive or self._quicklook_win is not win:
                return
            self._post_ui(lambda: self._fill_quicklook(win, body, meta_lbl, data))

        threading.Thread(target=worker, daemon=True).start()

    def _fill_quicklook(self, win: tk.Toplevel, body: tk.Frame, meta_lbl: tk.Label, data: dict) -> None:
        if not win.winfo_exists():
            return
        meta_lbl.configure(text=data.get("meta", ""))
        if data["mode"] == "image":
            self._quicklook_photo = ImageTk.PhotoImage(data["image"])
            tk.Label(body, image=self._quicklook_photo, bg=BG_INPUT).pack(expand=True)
        else:
            txt_w = tk.Text(body, bg=BG_INPUT, fg=TEXT_PRIMARY, font=self.font_mono, relief="flat", bd=0, wrap="none", padx=10, pady=8)
            vsb = ttk.Scrollbar(body, orient="vertical", command=txt_w.yview, style="Dark.Vertical.TScrollbar")
            hsb = ttk.Scrollbar(body, orient="horizontal", command=txt_w.xview, style="Dark.Horizontal.TScrollbar")
            txt_w.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
            vsb.pack(side="right", fill="y")
            hsb.pack(side="bottom", fill="x")
            txt_w.pack(side="left", fill="both", expand=True)
            txt = data.get("text", "")
            if data.get("numbered") and txt and txt != "(空文件)":
                lines = txt.splitlines()
                pad = max(2, len(str(len(lines))))
                txt = "\n".join(f"{i:>{pad}}  {ln}" for i, ln in enumerate(lines, 1))
            txt_w.insert("1.0", txt)
            txt_w.configure(state="disabled")

    def _close_quicklook(self) -> None:
        if self._quicklook_win and self._quicklook_win.winfo_exists():
            self._quicklook_win.destroy()
        self._quicklook_win = None
        self._quicklook_photo = None

    # ── 文件操作与右键菜单 ─────────────────────────────────────────────────
    def open_selected(self) -> None:
        paths = self._selected_paths()
        if not paths:
            return
        p = paths[0]
        if p.is_dir():
            self.navigate(p)
        else:
            try:
                if os.name == "nt":
                    os.startfile(str(p))  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["xdg-open", str(p)])
                self._toast(f"已打开: {p.name}")
            except OSError as exc:
                self._toast(f"打开失败: {exc}", error=True)

    def reveal_in_windows_explorer(self, path: Path) -> None:
        if os.name == "nt":
            if path.is_file():
                subprocess.Popen(["explorer.exe", f"/select,{path}"])
            else:
                subprocess.Popen(["explorer.exe", str(path)])

    def open_powershell_at(self, folder: Path) -> None:
        target = folder if folder.is_dir() else folder.parent
        pwsh = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        try:
            subprocess.Popen(
                [pwsh, "-NoExit", "-Command", f"Set-Location -LiteralPath '{target}'"],
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0,
            )
            self._toast(f"已在 {target.name or target} 打开终端")
        except OSError as exc:
            self._toast(f"启动终端失败: {exc}", error=True)

    def toggle_pin(self, folder: Path) -> None:
        s = str(folder.resolve())
        if s in self.pins:
            self.pins.remove(s)
            self._toast(f"已取消固定: {folder.name}")
        else:
            self.pins.append(s)
            self._toast(f"已固定到侧边栏: {folder.name}")
        _save_pins(self.pins)
        self._rebuild_sidebar_links()

    def copy_text(self, text: str, label: str = "已复制") -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._toast(f"{label}: {text if len(text) < 42 else '...' + text[-39:]}")

    def copy_selected_path(self) -> None:
        paths = self._selected_paths()
        self.copy_text(str(paths[0] if paths else self.cwd), "已复制路径")

    def create_folder_dialog(self) -> None:
        name = simpledialog.askstring("新建文件夹", "请输入文件夹名称：", parent=self.root)
        if not name or not name.strip():
            return
        res = self.engine.execute(f"mkdir {name.strip()}")
        self._toast(res.lines[0][0], error=not res.ok)
        if res.ok:
            self.refresh(force=True)

    def create_file_dialog(self) -> None:
        name = simpledialog.askstring("新建文件", "请输入文件名：", parent=self.root)
        if not name or not name.strip():
            return
        res = self.engine.execute(f"touch {name.strip()}")
        self._toast(res.lines[0][0], error=not res.ok)
        if res.ok:
            self.refresh(force=True)

    def rename_selected(self) -> None:
        paths = self._selected_paths()
        if not paths:
            return
        target = paths[0]
        new_name = simpledialog.askstring("重命名", f"将 “{target.name}” 重命名为：", initialvalue=target.name, parent=self.root)
        if not new_name or not new_name.strip() or new_name.strip() == target.name:
            return
        dest = target.parent / new_name.strip()
        if dest.exists():
            messagebox.showwarning("无法重命名", f"目标名称已存在：{dest.name}", parent=self.root)
            return
        try:
            target.rename(dest)
            self._toast(f"已重命名为: {dest.name}")
            self.refresh(force=True)
        except OSError as exc:
            messagebox.showerror("重命名失败", str(exc), parent=self.root)

    def _on_right_click(self, event) -> None:
        iid = self.file_tree.identify_row(event.y)
        self.ctx_menu.delete(0, "end")
        if iid:
            if iid not in self.file_tree.selection():
                self.file_tree.selection_set(iid)
            target = self.row_paths.get(iid, self.cwd)
            if target.is_dir():
                self.ctx_menu.add_command(label="进入文件夹", command=lambda p=target: self.navigate(p))
                pin_lbl = "取消固定" if str(target.resolve()) in self.pins else "固定到快捷访问"
                self.ctx_menu.add_command(label=pin_lbl, command=lambda p=target: self.toggle_pin(p))
                self.ctx_menu.add_command(label="在系统资源管理器中打开", command=lambda p=target: self.reveal_in_windows_explorer(p))
                self.ctx_menu.add_command(label="在此处打开终端", command=lambda p=target: self.open_powershell_at(p))
            else:
                self.ctx_menu.add_command(label="打开", command=self.open_selected)
                self.ctx_menu.add_command(label="快速预览 (Space)", command=self.open_quicklook)
                self.ctx_menu.add_command(label="在系统资源管理器中定位", command=lambda p=target: self.reveal_in_windows_explorer(p))
                self.ctx_menu.add_command(label="在父目录打开终端", command=lambda p=target: self.open_powershell_at(p))
            self.ctx_menu.add_separator()
            self.ctx_menu.add_command(label="复制完整路径", command=lambda p=target: self.copy_text(str(p), "已复制路径"))
            self.ctx_menu.add_command(label="复制名称", command=lambda p=target: self.copy_text(p.name, "已复制名称"))
            self.ctx_menu.add_command(label="重命名 (F2)", command=self.rename_selected)
            self.ctx_menu.add_separator()
            self.ctx_menu.add_command(label="新建文件夹", command=self.create_folder_dialog)
            self.ctx_menu.add_command(label="新建文件", command=self.create_file_dialog)
        else:
            pin_lbl = "取消固定当前目录" if str(self.cwd.resolve()) in self.pins else "固定当前目录到侧边栏"
            self.ctx_menu.add_command(label="新建文件夹", command=self.create_folder_dialog)
            self.ctx_menu.add_command(label="新建文件", command=self.create_file_dialog)
            self.ctx_menu.add_command(label=pin_lbl, command=lambda: self.toggle_pin(self.cwd))
            self.ctx_menu.add_separator()
            self.ctx_menu.add_command(label="查看命令向导", command=self.show_guide_panel)
            self.ctx_menu.add_command(label="刷新 (F5)", command=lambda: self.refresh(force=True))
            self.ctx_menu.add_command(label="在系统资源管理器中打开", command=lambda: self.reveal_in_windows_explorer(self.cwd))
            self.ctx_menu.add_command(label="在此处打开终端", command=lambda: self.open_powershell_at(self.cwd))
            self.ctx_menu.add_command(label="复制当前目录路径", command=lambda: self.copy_text(str(self.cwd), "已复制路径"))
        self.ctx_menu.tk_popup(event.x_root, event.y_root)

    # ── 内嵌命令栏 ─────────────────────────────────────────────────────────
    def _on_engine_cwd_change(self, new_dir: Path) -> None:
        self.navigate(new_dir, record_history=True)

    def _cmd_history_step(self, delta: int) -> None:
        self._clear_cmd_placeholder()
        hist = self.engine.history
        if not hist:
            return
        if self._cmd_hist_idx is None:
            self._cmd_hist_idx = len(hist)
        self._cmd_hist_idx = max(0, min(len(hist), self._cmd_hist_idx + delta))
        if self._cmd_hist_idx == len(hist):
            self.cmd_var.set("")
        else:
            self.cmd_var.set(hist[self._cmd_hist_idx])
            self.cmd_entry.icursor("end")

    def run_embedded_command(self) -> None:
        if self._cmd_placeholder_active:
            return
        line = self.cmd_var.get().strip()
        if not line:
            return
        self.cmd_var.set("")
        self._cmd_hist_idx = None
        res = self.engine.execute(line)
        self._show_command_result(res, echo=line)

    def _show_command_result(self, res, echo: str = "") -> None:
        if res.action == "exit":
            self._on_close()
            return
        if res.action == "clear":
            self.clear_drawer()
            return
        if res.action == "help":
            self.show_guide_panel()
            self.show_drawer()
            self._append_output(f"> {echo}\n", "accent")
            self._append_output(
                "  cd <路径 | ~ | - | D:>        切换目录（支持含空格路径）\n"
                "  open [-w] <域名 | URL | 路径>  打开网页或本地文件/文件夹\n"
                "  version <工具名 | all>         查看版本 (java/python/pip/node/npm/npx/pnpm/pwsh/rust/git)\n"
                "  ls [路径] [-a]                 列出目录内容\n"
                "  tree [路径] [深度]             树状展示目录\n"
                "  find <关键词> [路径]           递归搜索文件\n"
                "  cat <文件> [行数]              预览文本文件\n"
                "  mkdir <名> / touch <名>        新建文件夹 / 文件\n"
                "  pwd / history / clear / exit   其他常用命令\n",
                "info",
            )
            return
        if res.action == "open_ui" and res.payload:
            self.navigate(Path(res.payload["path"]))
            return

        if echo.lower().startswith(("mkdir ", "touch ")) and res.ok:
            self.refresh(force=True)

        if len(res.lines) == 1 and res.ok and echo.lower().startswith(("cd ", "open ", "mkdir ", "touch ")):
            self._toast(res.lines[0][0])
            return

        self.show_drawer()
        if echo:
            self._append_output(f"{self.cwd} > {echo}\n", "accent")
        for text, level in res.lines:
            self._append_output(text + "\n", level)

    def _append_output(self, text: str, tag: str = "info") -> None:
        self.cmd_output.configure(state="normal")
        self.cmd_output.insert("end", text, tag)
        self.cmd_output.see("end")
        self.cmd_output.configure(state="disabled")

    def show_drawer(self) -> None:
        if not self.drawer_visible:
            self.drawer_visible = True
            self.drawer_frame.pack(fill="x", before=self.cmd_input_row)

    def hide_drawer(self) -> None:
        if self.drawer_visible:
            self.drawer_visible = False
            self.drawer_frame.pack_forget()

    def toggle_drawer(self) -> None:
        self.hide_drawer() if self.drawer_visible else self.show_drawer()

    def clear_drawer(self) -> None:
        self.cmd_output.configure(state="normal")
        self.cmd_output.delete("1.0", "end")
        self.cmd_output.configure(state="disabled")

    # ── Toast 与终端双向同步 ───────────────────────────────────────────────
    def _toast(self, msg: str, error: bool = False) -> None:
        if self._toast_after_id:
            self.root.after_cancel(self._toast_after_id)
        self.toast_lbl.configure(text=msg, fg=ERR_COLOR if error else TEXT_SECONDARY)
        self._toast_after_id = self.root.after(3500, lambda: self.toast_lbl.configure(text=""))

    def _sync_to_terminal(self, show_toast: bool = False) -> None:
        if self.sync_file is None:
            return
        try:
            self.sync_file.write_text(str(self.cwd), encoding="utf-8")
            if show_toast:
                self._toast("已同步目录到终端")
        except OSError:
            pass

    def _on_close(self) -> None:
        self._alive = False
        if self._queue_after_id:
            try:
                self.root.after_cancel(self._queue_after_id)
            except tk.TclError:
                pass
            self._queue_after_id = None
        if self._insert_after_id:
            try:
                self.root.after_cancel(self._insert_after_id)
            except tk.TclError:
                pass
            self._insert_after_id = None
        self._scan_gen += 1
        self._search_gen += 1
        self._preview_gen += 1
        self._size_gen += 1
        self._close_quicklook()
        self._sync_to_terminal(show_toast=False)
        if os.name == "nt":
            for h in self._hicons:
                try:
                    ctypes.windll.user32.DestroyIcon(h)
                except Exception:
                    pass
            self._hicons.clear()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="csoh 可视化目录管理器")
    parser.add_argument("--cwd", type=str, default=None, help="初始目录")
    parser.add_argument("--sync-file", type=str, default=None, help="与终端 Shell 双向同步目录的临时文件路径")
    args = parser.parse_args()

    if args.cwd:
        start = Path(args.cwd)
    else:
        cur = Path.cwd()
        sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        is_sys32 = os.name == "nt" and str(cur).rstrip("\\/").lower() == str(sys32).rstrip("\\/").lower()
        start = get_default_start_dir() if is_sys32 else cur
    sync = Path(args.sync_file) if args.sync_file else None
    app = FileExplorerApp(start_dir=start, sync_file=sync)
    app.run()


if __name__ == "__main__":
    main()
