"""csoh — 极简定制版 Shell（命令行 REPL + 一键唤起可视化目录管理器）。"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from commands import (
    SKIP_DIRS,
    CommandResult,
    ShellEngine,
    format_mtime,
    format_size,
    get_default_start_dir,
    is_hidden_entry,
)

# 确保 Windows 控制台 UTF-8 输出不乱码（pythonw 无控制台时安全跳过）
if os.name == "nt":
    for _stream in (sys.stdout, sys.stderr, sys.stdin):
        if _stream is not None and hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8")
            except Exception:
                pass

console = Console()

# 低饱和、克制的终端配色
LEVEL_STYLES = {
    "ok": "#86b89a",
    "warn": "#c9ad76",
    "error": "#cf8181",
    "accent": "bold #e4e4e7",
    "muted": "#71717a",
    "info": "#d4d4d8",
}

GUIDE_ROWS = [
    ("cd <路径|~|-|D:>", "切换目录", "ls [路径] [-a]", "目录列表"),
    ("open <域名|路径>", "打开网页/本地", "tree [路径] [深]", "树状目录"),
    ("ui [路径] [-k]", "打开 UI 并关闭终端（-k 保留）", "find <关键词>", "递归搜索"),
    ("version <工具|all>", "工具版本", "cat <文件> [行]", "文本预览"),
    ("mkdir / touch", "新建目录/文件", "help / exit", "帮助/退出"),
]

HELP_ITEMS = [
    ("cd <路径 | ~ | - | D:>", "切换目录，支持相对/绝对路径、含空格路径、跨盘符"),
    ("open [-w] <域名 | URL | 路径>", "打开网页域名或本地文件/目录（-w 强制按网页打开）"),
    ("ui [路径] [-k]  (gui/fm/view)", "打开可视化管理器并自动关闭命令行（-k 保留终端并启用目录同步）"),
    ("ls [路径] [-a]  (dir/ll)", "列出目录内容（-a 显示隐藏项）"),
    ("tree [路径] [深度] [-a]", "树状展示目录结构（默认深度 2）"),
    ("find <关键词> [路径]", "快速递归搜索文件/文件夹"),
    ("cat <文件> [行数]", "预览文本文件内容（自动识别 UTF-8 / UTF-16 / GBK）"),
    ("version <工具名 | all>", "查询 java/python/pip/node/npm/npx/pnpm/pwsh/rust/git 版本"),
    ("mkdir <名> / touch <名>", "创建新文件夹 / 新文件"),
    ("pwd / history / clear / exit", "显示路径 / 历史命令 / 清屏 / 退出"),
]


def _render_banner() -> None:
    title = Text()
    title.append("csoh", style="bold #e4e4e7")
    title.append("  ·  命令向导", style="#71717a")
    console.print(title)

    guide = Table(
        box=None,
        show_header=False,
        pad_edge=False,
        padding=(0, 2, 0, 0),
    )
    guide.add_column(style="#e4e4e7", no_wrap=True)
    guide.add_column(style="#71717a")
    guide.add_column(style="#e4e4e7", no_wrap=True)
    guide.add_column(style="#71717a")
    for c1, d1, c2, d2 in GUIDE_ROWS:
        guide.add_row(c1, d1, c2, d2)
    console.print(guide)
    console.print()


def _render_help() -> None:
    table = Table(
        box=box.SIMPLE,
        header_style="bold #a1a1aa",
        show_edge=False,
        pad_edge=False,
    )
    table.add_column("命令", style="#e4e4e7", no_wrap=True)
    table.add_column("说明", style="#71717a")
    for cmd, desc in HELP_ITEMS:
        table.add_row(cmd, desc)
    console.print(table)


def _render_ls(payload: dict) -> None:
    entries = payload["entries"]
    path = payload["path"]
    table = Table(
        title=f"[bold #e4e4e7]{escape(path)}[/bold #e4e4e7]",
        title_justify="left",
        box=box.SIMPLE,
        header_style="#71717a",
        pad_edge=False,
    )
    table.add_column("类型", width=5, style="#71717a")
    table.add_column("名称", min_width=24)
    table.add_column("大小", justify="right", width=11, style="#a1a1aa")
    table.add_column("修改时间", width=17, style="#71717a")

    for e in entries:
        is_dir = e["is_dir"]
        tag = "[#a1a1aa]DIR[/#a1a1aa]" if is_dir else "[#52525b]FILE[/#52525b]"
        if e.get("hidden"):
            name_style = "#52525b"
        elif is_dir:
            name_style = "bold #e4e4e7"
        else:
            name_style = "#d4d4d8"
        suffix = "/" if is_dir else ""
        size_str = "-" if is_dir else format_size(e["size"])
        table.add_row(tag, f"[{name_style}]{escape(e['name'])}{suffix}[/{name_style}]", size_str, format_mtime(e["mtime"]))

    console.print(table)
    dir_cnt = sum(1 for e in entries if e["is_dir"])
    file_cnt = len(entries) - dir_cnt
    total_bytes = sum(e["size"] for e in entries)
    console.print(
        f"[#71717a]共 {dir_cnt} 个文件夹 · {file_cnt} 个文件 · 当前层级 {format_size(total_bytes)}[/#71717a]"
    )


def _render_tree(payload: dict) -> None:
    root_path = Path(payload["path"])
    depth = payload["depth"]
    show_hidden = payload["show_hidden"]
    tree = Tree(f"[bold #e4e4e7]{escape(str(root_path))}[/bold #e4e4e7]", guide_style="#3f3f46")
    counter = [0]
    max_nodes = 250

    def walk(node: Tree, folder: Path, level: int) -> None:
        if level > depth or counter[0] >= max_nodes:
            return
        try:
            items = list(os.scandir(folder))
        except OSError:
            return
        filtered = [
            it for it in items
            if show_hidden or (not is_hidden_entry(it) and it.name not in SKIP_DIRS)
        ]
        filtered.sort(key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        limit = 35
        shown = filtered[:limit]
        for it in shown:
            if counter[0] >= max_nodes:
                node.add("[#71717a]... (已达显示上限)[/#71717a]")
                return
            counter[0] += 1
            is_dir = it.is_dir(follow_symlinks=False)
            if is_dir:
                branch = node.add(f"[bold #e4e4e7]{escape(it.name)}/[/bold #e4e4e7]")
                if level < depth:
                    walk(branch, Path(it.path), level + 1)
            else:
                try:
                    sz = format_size(it.stat(follow_symlinks=False).st_size)
                except OSError:
                    sz = "?"
                node.add(f"[#d4d4d8]{escape(it.name)}[/#d4d4d8] [#71717a]({sz})[/#71717a]")
        if len(filtered) > limit:
            node.add(f"[#71717a]... 还有 {len(filtered) - limit} 项[/#71717a]")

    walk(tree, root_path, 1)
    console.print(tree)


def _render_cat(payload: dict) -> None:
    p = Path(payload["path"])
    content = payload["content"]
    enc = payload["encoding"]
    console.print(f"[bold #e4e4e7]── {escape(p.name)}[/bold #e4e4e7] [#71717a]({escape(enc)})[/#71717a]")
    ext_map = {
        ".py": "python", ".cpp": "cpp", ".c": "c", ".h": "cpp", ".hpp": "cpp",
        ".js": "javascript", ".ts": "typescript", ".json": "json", ".rs": "rust",
        ".java": "java", ".html": "html", ".css": "css", ".md": "markdown",
        ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".ps1": "powershell",
        ".bat": "batch", ".sh": "bash", ".xml": "xml", ".sql": "sql",
    }
    lexer = ext_map.get(p.suffix.lower())
    if lexer and content:
        console.print(Syntax(content, lexer, theme="nord", line_numbers=True, background_color="default"))
    else:
        console.print(content, markup=False)


def _launch_ui(target_path: Path, sync_file: Optional[Path] = None) -> None:
    root_dir = Path(__file__).resolve().parent
    exe_path = root_dir / "dist" / "csoh" / "csoh.exe"
    script = root_dir / "explorer.py"
    try:
        if os.name == "nt" and exe_path.exists():
            cmd = [str(exe_path), "--cwd", str(target_path)]
        else:
            py = sys.executable
            if os.name == "nt":
                pyw = Path(sys.executable).with_name("pythonw.exe")
                if pyw.exists():
                    py = str(pyw)
            cmd = [py, str(script), "--cwd", str(target_path)]
        if sync_file is not None:
            cmd.extend(["--sync-file", str(sync_file)])
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    except OSError as exc:
        console.print(f"[#cf8181]启动可视化目录管理器失败: {exc}[/#cf8181]")


def _check_sync_file(engine: ShellEngine, sync_file: Path) -> None:
    try:
        if not sync_file.exists():
            return
        raw = sync_file.read_text(encoding="utf-8").strip()
        sync_file.unlink(missing_ok=True)
        if not raw:
            return
        new_dir = Path(raw)
        if new_dir.exists() and new_dir.is_dir() and new_dir.resolve() != engine.cwd:
            engine.set_cwd(new_dir, notify=False)
            console.print(f"[#71717a]已从可视化目录同步路径: [#e4e4e7]{escape(str(engine.cwd))}[/#e4e4e7][/#71717a]")
    except OSError:
        pass


def _render_result(res: CommandResult, sync_file: Path) -> bool:
    if res.action == "exit":
        console.print("[#71717a]再见。[/#71717a]")
        return False
    if res.action == "clear":
        os.system("cls" if os.name == "nt" else "clear")
        _render_banner()
        return True
    if res.action == "help":
        _render_help()
        return True
    if res.action == "ls" and res.payload:
        _render_ls(res.payload)
        return True
    if res.action == "tree" and res.payload:
        _render_tree(res.payload)
        return True
    if res.action == "cat" and res.payload:
        _render_cat(res.payload)
        return True
    if res.action == "open_ui" and res.payload:
        for text, level in res.lines:
            console.print(text, style=LEVEL_STYLES.get(level, "#d4d4d8"), markup=False)
        keep_shell = bool(res.payload.get("keep_shell", False))
        _launch_ui(Path(res.payload["path"]), sync_file if keep_shell else None)
        return keep_shell

    for text, level in res.lines:
        console.print(text, style=LEVEL_STYLES.get(level, "#d4d4d8"), markup=False)
    return True


def run_repl(start_dir: Optional[Path] = None) -> None:
    engine = ShellEngine(start_dir=start_dir)
    sync_fd, sync_path_str = tempfile.mkstemp(prefix="csoh_sync_", suffix=".txt")
    os.close(sync_fd)
    sync_file = Path(sync_path_str)
    sync_file.unlink(missing_ok=True)

    _render_banner()
    try:
        while True:
            _check_sync_file(engine, sync_file)
            prompt = Text()
            prompt.append(str(engine.cwd), style="#a1a1aa")
            prompt.append(" > ", style="bold #e4e4e7")
            console.print(prompt, end="")
            try:
                line = input()
            except EOFError:
                console.print()
                break
            except KeyboardInterrupt:
                console.print("\n[#71717a]（按 Ctrl+D 或输入 exit 退出）[/#71717a]")
                continue

            if not line.strip():
                continue
            res = engine.execute(line)
            if not _render_result(res, sync_file):
                break
    finally:
        sync_file.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="csoh — 极简定制版 Shell 与可视化目录管理器")
    parser.add_argument("--ui", "--gui", action="store_true", help="直接启动可视化文件资源管理器")
    parser.add_argument("--cwd", type=str, default=None, help="初始工作目录")
    args = parser.parse_args()

    if args.cwd:
        start = Path(args.cwd)
    else:
        cur = Path.cwd()
        cur_low = str(cur).rstrip("\\/").lower()
        sys32_low = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32").rstrip("\\/").lower()
        home_low = str(Path.home()).rstrip("\\/").lower()
        dist_low = str(Path(__file__).resolve().parent / "dist" / "csoh").rstrip("\\/").lower()
        use_default = os.name == "nt" and cur_low in (sys32_low, home_low, dist_low)
        start = get_default_start_dir() if use_default else cur

    if args.ui:
        from explorer import FileExplorerApp
        app = FileExplorerApp(start_dir=start)
        app.run()
    else:
        run_repl(start_dir=start)


if __name__ == "__main__":
    main()
