"""定制版 Shell 核心命令引擎（终端 Shell 与可视化目录管理器共用）。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import webbrowser
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

HISTORY_FILE = Path.home() / ".custom_shell_history.json"
CONFIG_FILE = Path.home() / ".csoh_config.json"
MAX_HISTORY = 200


def load_config() -> dict:
    """读取可选的用户配置文件 ~/.csoh_config.json（default_dir / mono_font）。"""
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def get_default_start_dir() -> Path:
    """当从 System32 等默认目录启动时，优先使用 CSOH_HOME / 配置中的 default_dir。"""
    env_home = os.environ.get("CSOH_HOME", "").strip()
    if env_home:
        p = Path(env_home).expanduser()
        if p.exists() and p.is_dir():
            return p
    cfg_dir = str(load_config().get("default_dir", "")).strip()
    if cfg_dir:
        p = Path(cfg_dir).expanduser()
        if p.exists() and p.is_dir():
            return p
    return Path.home()

# 保留并扩展自原 C++ 原型中的工具版本命令（含原代码中的 pwoershell 别名）
VERSION_COMMANDS: Dict[str, List[Tuple[str, List[str]]]] = {
    "java": [("java", ["java", "--version"])],
    "python": [("python", ["python", "--version"])],
    "pip": [("pip", ["pip", "--version"])],
    "npm": [("npm", ["npm", "-v"])],
    "pnpm": [("pnpm", ["pnpm", "-v"])],
    "node": [("node", ["node", "--version"])],
    "npx": [("npx", ["npx", "-v"])],
    "pwsh": [("pwsh", ["pwsh", "--version"])],
    "powershell": [("pwsh", ["pwsh", "--version"])],
    "pwoershell": [("pwsh", ["pwsh", "--version"])],
    "rustc": [("rustc", ["rustc", "--version"])],
    "cargo": [("cargo", ["cargo", "--version"])],
    "rust": [
        ("rustc", ["rustc", "--version"]),
        ("cargo", ["cargo", "--version"]),
    ],
    "git": [("git", ["git", "--version"])],
}

# 用于避免把不存在的本地文件（如 test.py / notes.txt）误判成网页域名
LOCAL_FILE_EXTENSIONS = {
    "py", "pyw", "cpp", "cc", "cxx", "c", "h", "hpp", "hxx", "cs", "go", "rs",
    "java", "kt", "kts", "js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx",
    "php", "rb", "lua", "swift", "sql", "r", "m",
    "html", "htm", "css", "scss", "sass", "less", "svg", "xml",
    "json", "jsonc", "yaml", "yml", "toml", "ini", "cfg", "conf", "env",
    "md", "markdown", "txt", "log", "csv", "tsv", "srt", "ass", "lrc",
    "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "rtf",
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "tif", "tiff", "psd",
    "mp3", "wav", "flac", "aac", "ogg", "m4a", "midi", "mid",
    "mp4", "mkv", "avi", "mov", "wmv", "flv", "webm",
    "zip", "7z", "rar", "tar", "gz", "bz2", "xz", "jar", "war",
    "exe", "msi", "bat", "cmd", "ps1", "sh", "dll", "sys", "lib", "so",
    "bin", "dat", "db", "sqlite", "sqlite3", "pkl", "npy", "pt", "onnx",
    "nbt", "litematic", "schem", "mcmeta", "gradle", "properties",
}

SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    ".gradle", ".cache", "$RECYCLE.BIN", "System Volume Information",
}

_URL_SCHEME_RE = re.compile(
    r"^(?:[a-zA-Z][a-zA-Z0-9+.-]{1,}://|(?:mailto|tel|about|chrome|edge|ms-settings):)",
    re.IGNORECASE,
)
_DRIVE_PATH_RE = re.compile(r"^[a-zA-Z]:([\\/]|$)")
_IPV4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?:[/?#].*)?$")
_LOCALHOST_RE = re.compile(r"^localhost(?::\d{1,5})?(?:[/?#].*)?$", re.IGNORECASE)
_DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"([a-zA-Z]{2,24})(?::\d{1,5})?(?:([/?#].*))?$"
)


def format_size(num_bytes: int) -> str:
    """将字节数格式化为易读大小。"""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    value = float(num_bytes)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if value < 100 else f"{value:.0f} {unit}"
    return f"{num_bytes} B"


def format_mtime(ts: float) -> str:
    """将时间戳格式化为 YYYY-MM-DD HH:MM。"""
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "-"


def is_hidden_entry(entry: os.DirEntry) -> bool:
    """判断文件或目录在 Windows 上是否为隐藏项或点文件。"""
    if entry.name.startswith("."):
        return True
    try:
        st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & 0x2)  # FILE_ATTRIBUTE_HIDDEN
    except OSError:
        return False


def is_hidden_path(path: Path) -> bool:
    if path.name.startswith("."):
        return True
    try:
        st = path.stat()
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & 0x2)
    except OSError:
        return False


def get_available_drives() -> List[str]:
    """返回 Windows 上当前可用的盘符根目录列表。"""
    drives: List[str] = []
    if os.name == "nt":
        for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = f"{ch}:\\"
            if os.path.exists(root):
                drives.append(root)
    else:
        drives.append("/")
    return drives


def tokenize_windows(line: str) -> List[str]:
    """保留 Windows 反斜杠并支持引号包裹的简单分词器。"""
    tokens: List[str] = []
    buf: List[str] = []
    quote: Optional[str] = None
    in_token = False

    for ch in line:
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                buf.append(ch)
            in_token = True
        elif ch in ('"', "'"):
            quote = ch
            in_token = True
        elif ch.isspace():
            if in_token:
                tokens.append("".join(buf))
                buf.clear()
                in_token = False
        else:
            buf.append(ch)
            in_token = True

    if in_token:
        tokens.append("".join(buf))
    return tokens


def strip_wrapping_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return text[1:-1]
    return text


def run_tool_command(argv: List[str]) -> Tuple[int, str]:
    """安全运行外部工具命令（支持 Windows 上的 .cmd/.bat/.ps1）。"""
    exe = shutil.which(argv[0])
    if exe is None:
        return 127, f"未在 PATH 中找到命令: {argv[0]}"

    lower = exe.lower()
    if lower.endswith((".cmd", ".bat")):
        cmd = ["cmd.exe", "/c", exe, *argv[1:]]
    elif lower.endswith(".ps1"):
        ps = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *argv[1:]]
    else:
        cmd = [exe, *argv[1:]]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        return 124, f"执行超时: {' '.join(argv)}"
    except OSError as exc:
        return 1, f"执行失败 ({argv[0]}): {exc}"

    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()


def resolve_local_path(raw: str, cwd: Path) -> Path:
    """将用户输入的相对/绝对/波浪号路径解析为规范 Path。"""
    expanded = os.path.expandvars(os.path.expanduser(raw))
    p = Path(expanded)
    if not p.is_absolute():
        p = cwd / p
    # 如果只写了 "D:" 这样的盘符，Windows 下补齐到根目录或当前盘符
    if os.name == "nt" and re.fullmatch(r"[a-zA-Z]:", expanded):
        p = Path(expanded + "\\")
    try:
        return p.resolve(strict=False)
    except OSError:
        return p


def classify_open_target(target: str, cwd: Path, force_web: bool = False) -> Tuple[str, str, Optional[str]]:
    """
    判定 open 目标是网页 URL 还是本地路径。
    返回: (kind, resolved_value, hint_or_error)
      kind: 'url' | 'local' | 'error'
    """
    raw = target.strip()
    if not raw:
        return "error", "", "请提供要打开的网址或本地路径。"

    # 1. 显式 URL 协议（排除单字母盘符如 C:\ / D:/）
    if _URL_SCHEME_RE.match(raw):
        return "url", raw, None

    # 2. 强制按网页打开（open -w ...）
    if force_web:
        if _LOCALHOST_RE.match(raw) or _IPV4_RE.match(raw):
            return "url", f"http://{raw}", None
        return "url", f"https://{raw}", None

    # 3. 明确是本地路径形式
    looks_explicit_local = (
        bool(_DRIVE_PATH_RE.match(raw))
        or raw.startswith(("\\\\", "./", ".\\", "../", "..\\", "~"))
        or raw in (".", "..")
        or "\\" in raw
    )
    if looks_explicit_local:
        resolved = resolve_local_path(raw, cwd)
        if resolved.exists():
            return "local", str(resolved), None
        return "error", str(resolved), f"本地路径不存在: {resolved}"

    # 4. 检查本地是否存在同名文件/目录（例如本地文件夹恰好叫 oj.sesedu.cn）
    candidate = resolve_local_path(raw, cwd)
    domain_match = _DOMAIN_RE.match(raw)
    if candidate.exists():
        hint = None
        if domain_match and domain_match.group(1).lower() not in LOCAL_FILE_EXTENSIONS:
            hint = f"检测到本地同名项目已优先打开；如需按网址打开请使用 open -w {raw} 或 open https://{raw}"
        return "local", str(candidate), hint

    # 5. localhost / IP 地址 -> http://
    if _LOCALHOST_RE.match(raw) or _IPV4_RE.match(raw):
        return "url", f"http://{raw}", None

    # 6. 域名（避免把不存在的 .py/.cpp/.txt 等误判成网页）
    if domain_match:
        tld = domain_match.group(1).lower()
        has_url_suffix = bool(domain_match.group(2)) or (":" in raw)
        if has_url_suffix or tld not in LOCAL_FILE_EXTENSIONS:
            return "url", f"https://{raw}", None
        return "error", str(candidate), f"本地文件不存在: {candidate}"

    return "error", str(candidate), f"本地路径不存在，且不像有效网址: {raw}"


def read_text_preview(path: Path, max_lines: int = 200, max_bytes: int = 65536) -> Tuple[Optional[str], str]:
    """尝试读取文本文件预览，自动兼容 UTF-8 / UTF-16 / GBK。返回 (content, encoding_or_reason)。"""
    try:
        with path.open("rb") as fh:
            data = fh.read(max_bytes)
    except OSError as exc:
        return None, f"无法读取: {exc}"

    if not data:
        return "", "empty"

    # 简单二进制检测（UTF-16 BOM 除外）
    if not data.startswith((b"\xff\xfe", b"\xfe\xff")) and b"\x00" in data[:4096]:
        return None, "binary"

    text = None
    used_enc = "utf-8"
    has_utf8_bom = data.startswith(b"\xef\xbb\xbf")
    candidates = ("utf-8-sig",) if has_utf8_bom else ("utf-8", "utf-16", "gb18030")
    for enc in candidates:
        try:
            text = data.decode(enc)
            used_enc = enc
            break
        except UnicodeDecodeError:
            continue

    if text is None:
        return None, "binary"

    # JSON 小文件自动格式化，阅读更清晰
    if path.suffix.lower() == ".json" and len(data) < max_bytes:
        try:
            parsed = json.loads(text)
            text = json.dumps(parsed, ensure_ascii=False, indent=2)
        except ValueError:
            pass

    lines = text.splitlines()
    truncated = len(lines) > max_lines
    if truncated:
        lines = lines[:max_lines]
    result = "\n".join(lines)
    if truncated or len(data) == max_bytes:
        result += "\n... (内容已截断预览)"
    return result, used_enc


def read_archive_preview(path: Path, max_entries: int = 120) -> Optional[Tuple[str, str]]:
    """读取 zip / jar / whl / tar.* 压缩包目录预览。返回 (text, summary_meta)。"""
    low = path.name.lower()
    try:
        if low.endswith((".zip", ".jar", ".whl", ".docx", ".xlsx", ".pptx")):
            with zipfile.ZipFile(path, "r") as zf:
                infos = zf.infolist()
                total_uncomp = sum(i.file_size for i in infos)
                total_comp = sum(i.compress_size for i in infos)
                ratio = f"{(1 - total_comp / total_uncomp) * 100:.0f}% 压缩率" if total_uncomp > 0 else "0%"
                lines = [
                    f"{i.filename}  ({format_size(i.file_size)})" if not i.is_dir() else f"{i.filename}"
                    for i in infos[:max_entries]
                ]
                if len(infos) > max_entries:
                    lines.append(f"... 还有 {len(infos) - max_entries} 项")
                meta = f"{len(infos)} 项 · 解压 {format_size(total_uncomp)} · {ratio}"
                return "\n".join(lines) if lines else "(空压缩包)", meta
        if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
            with tarfile.open(path, "r:*") as tf:
                members = tf.getmembers()
                total_uncomp = sum(m.size for m in members)
                lines = [
                    f"{m.name}/" if m.isdir() else f"{m.name}  ({format_size(m.size)})"
                    for m in members[:max_entries]
                ]
                if len(members) > max_entries:
                    lines.append(f"... 还有 {len(members) - max_entries} 项")
                meta = f"{len(members)} 项 · 总计 {format_size(total_uncomp)}"
                return "\n".join(lines) if lines else "(空归档)", meta
    except Exception:
        return None
    return None


def read_hex_preview(path: Path, max_bytes: int = 192) -> str:
    """为二进制文件生成简洁的十六进制 + ASCII 文件头预览。"""
    try:
        with path.open("rb") as fh:
            data = fh.read(max_bytes)
    except OSError as exc:
        return f"无法读取: {exc}"
    if not data:
        return "(空文件)"
    lines = []
    for off in range(0, len(data), 16):
        chunk = data[off : off + 16]
        hex_part = " ".join(f"{b:02X}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{off:04X}  {hex_part:<47}  {ascii_part}")
    return "\n".join(lines)


def load_history() -> List[str]:
    try:
        if HISTORY_FILE.exists():
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data[-MAX_HISTORY:]]
    except (OSError, ValueError):
        pass
    return []


def save_history(history: List[str]) -> None:
    try:
        HISTORY_FILE.write_text(
            json.dumps(history[-MAX_HISTORY:], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


@dataclass
class CommandResult:
    """命令执行结果，便于终端与 GUI 分别优雅呈现。"""
    ok: bool = True
    action: str = "print"  # print | exit | clear | open_ui | ls | tree | cat | help
    lines: List[Tuple[str, str]] = field(default_factory=list)  # (text, level: info|ok|warn|error|muted|accent)
    payload: Optional[dict] = None

    def add(self, text: str, level: str = "info") -> "CommandResult":
        self.lines.append((text, level))
        return self


class ShellEngine:
    """无 UI 耦合的定制 Shell 引擎，可同时驱动终端 REPL 和 GUI 内嵌命令栏。"""

    def __init__(
        self,
        start_dir: Optional[Path] = None,
        on_cwd_change: Optional[Callable[[Path], None]] = None,
    ) -> None:
        initial = start_dir or Path.cwd()
        try:
            self.cwd = initial.resolve()
        except OSError:
            self.cwd = Path.cwd()
        self.prev_dir: Optional[Path] = None
        self.on_cwd_change = on_cwd_change
        self.history: List[str] = load_history()

    def set_cwd(self, new_dir: Path, notify: bool = True) -> None:
        resolved = new_dir.resolve()
        if resolved != self.cwd:
            self.prev_dir = self.cwd
            self.cwd = resolved
            try:
                os.chdir(self.cwd)
            except OSError:
                pass
            if notify and self.on_cwd_change:
                self.on_cwd_change(self.cwd)

    def _record_history(self, line: str) -> None:
        if not line:
            return
        if not self.history or self.history[-1] != line:
            self.history.append(line)
            if len(self.history) > MAX_HISTORY:
                self.history = self.history[-MAX_HISTORY:]
            save_history(self.history)

    def execute(self, raw_line: str) -> CommandResult:
        line = raw_line.strip()
        if not line:
            return CommandResult()

        self._record_history(line)
        tokens = tokenize_windows(line)
        if not tokens:
            return CommandResult()

        cmd = tokens[0].lower()
        rest_raw = line[len(tokens[0]):].strip()

        # 允许像 Windows cmd 一样直接输入盘符（如 D: 或 C:）
        if os.name == "nt" and re.fullmatch(r"[a-zA-Z]:", line):
            return self._cmd_cd(line + "\\")

        if cmd in ("exit", "quit"):
            return CommandResult(action="exit").add("再见！", "muted")

        if cmd in ("clear", "cls"):
            return CommandResult(action="clear")

        if cmd in ("help", "?"):
            return CommandResult(action="help")

        if cmd == "pwd":
            return CommandResult().add(str(self.cwd), "accent")

        if cmd == "cd":
            return self._cmd_cd(rest_raw)

        if cmd == "open":
            return self._cmd_open(rest_raw, tokens[1:])

        if cmd == "version":
            return self._cmd_version(tokens[1:])

        if cmd in ("ls", "dir", "ll"):
            return self._cmd_ls(tokens[1:])

        if cmd == "tree":
            return self._cmd_tree(tokens[1:])

        if cmd in ("cat", "type", "head"):
            return self._cmd_cat(rest_raw, tokens[1:])

        if cmd == "find":
            return self._cmd_find(tokens[1:])

        if cmd == "mkdir":
            return self._cmd_mkdir(rest_raw)

        if cmd == "touch":
            return self._cmd_touch(rest_raw)

        if cmd == "history":
            return self._cmd_history()

        if cmd in ("ui", "gui", "fm", "view", "explore", "explorer"):
            keep_shell = False
            parts = tokens[1:]
            path_tokens: List[str] = []
            for tok in parts:
                if tok in ("-k", "--keep"):
                    keep_shell = True
                else:
                    path_tokens.append(tok)
            target_dir = self.cwd
            if path_tokens:
                raw_path = strip_wrapping_quotes(" ".join(path_tokens))
                p = resolve_local_path(raw_path, self.cwd)
                if p.exists() and p.is_dir():
                    target_dir = p
                elif p.exists() and p.is_file():
                    target_dir = p.parent
                else:
                    return CommandResult(ok=False).add(f"目录不存在: {p}", "error")
            return CommandResult(
                action="open_ui",
                payload={"path": str(target_dir), "keep_shell": keep_shell},
            ).add(f"正在打开可视化目录管理器: {target_dir}", "accent")

        res = CommandResult(ok=False)
        res.add(f"未知命令: {tokens[0]}（输入 help 查看可用命令）", "warn")
        return res

    def _cmd_cd(self, rest_raw: str) -> CommandResult:
        if not rest_raw:
            return CommandResult().add(str(self.cwd), "accent")

        target_str = strip_wrapping_quotes(rest_raw)
        if target_str == "-":
            if self.prev_dir and self.prev_dir.exists():
                self.set_cwd(self.prev_dir)
                return CommandResult().add(str(self.cwd), "ok")
            return CommandResult(ok=False).add("没有可返回的上一目录。", "warn")

        target = resolve_local_path(target_str, self.cwd)
        if not target.exists():
            return CommandResult(ok=False).add(f"目录不存在: {target}", "error")
        if not target.is_dir():
            return CommandResult(ok=False).add(
                f"目标不是文件夹: {target}（可用 open 打开它，或用 cd 进入其父目录）",
                "error",
            )

        try:
            # 验证可读性再切换
            self.set_cwd(target)
        except OSError as exc:
            return CommandResult(ok=False).add(f"切换目录失败: {exc}", "error")

        return CommandResult().add(str(self.cwd), "ok")

    def _cmd_open(self, rest_raw: str, args: List[str]) -> CommandResult:
        if not rest_raw:
            res = CommandResult(ok=False)
            res.add("用法: open [-w] <网页域名 | URL | 本地相对或绝对路径>", "warn")
            res.add("示例: open github.com | open localhost:5173 | open . | open ./README.md | open -w oj.sesedu.cn", "muted")
            return res

        force_web = False
        target = rest_raw
        if args and args[0] in ("-w", "--web"):
            force_web = True
            after = rest_raw[len(args[0]):].strip()
            target = strip_wrapping_quotes(after)
        else:
            # 优先保留含空格的未加引号路径；若加了引号则去除外层引号
            target = strip_wrapping_quotes(rest_raw)

        kind, value, note = classify_open_target(target, self.cwd, force_web=force_web)
        if kind == "error":
            return CommandResult(ok=False).add(note or f"无法打开: {target}", "error")

        try:
            if kind == "url":
                webbrowser.open(value)
                res = CommandResult().add(f"已打开网址: {value}", "ok")
            else:
                if os.name == "nt":
                    os.startfile(value)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(Path(value).as_uri())
                kind_label = "目录" if Path(value).is_dir() else "文件"
                res = CommandResult().add(f"已打开本地{kind_label}: {value}", "ok")
            if note:
                res.add(f"提示: {note}", "muted")
            return res
        except OSError as exc:
            return CommandResult(ok=False).add(f"打开失败: {exc}", "error")

    def _cmd_version(self, args: List[str]) -> CommandResult:
        if not args:
            supported = ", ".join(["java", "python", "pip", "node", "npm", "npx", "pnpm", "pwsh", "rust", "rustc", "cargo", "git", "all"])
            res = CommandResult(ok=False)
            res.add("用法: version <工具名> [工具名2 ...]", "warn")
            res.add(f"支持: {supported}", "muted")
            return res

        targets: List[str] = []
        # 兼容原 C++ 原型支持连续写法：version java version node 或 version java node
        for tok in args:
            low = tok.lower()
            if low == "version":
                continue
            targets.append(low)

        if not targets:
            return CommandResult(ok=False).add("请指定要查询版本的工具名。", "warn")

        if "all" in targets:
            targets = ["java", "python", "pip", "node", "npm", "npx", "pnpm", "pwsh", "rustc", "cargo", "git"]

        res = CommandResult()
        for target in targets:
            spec = VERSION_COMMANDS.get(target)
            if spec is None:
                res.ok = False
                res.add(f"未识别的工具: [{target}]", "warn")
                continue

            for label, argv in spec:
                code, out = run_tool_command(argv)
                # 若 pwsh 不存在则优雅回退到 Windows PowerShell
                if code == 127 and argv[0] == "pwsh":
                    code, out = run_tool_command(
                        ["powershell", "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"]
                    )
                    label = "powershell"
                if code == 0:
                    first_line = out.splitlines()[0] if out else "(无输出)"
                    res.add(f"{label:<10} {first_line}", "ok")
                else:
                    res.ok = False
                    res.add(f"{label:<10} {out or f'退出码 {code}'}", "error")
        return res

    def _cmd_ls(self, args: List[str]) -> CommandResult:
        show_hidden = False
        path_parts: List[str] = []
        for a in args:
            if a in ("-a", "--all"):
                show_hidden = True
            else:
                path_parts.append(a)

        target = self.cwd if not path_parts else resolve_local_path(" ".join(path_parts), self.cwd)
        if not target.exists():
            return CommandResult(ok=False).add(f"路径不存在: {target}", "error")
        if not target.is_dir():
            st = target.stat()
            return CommandResult(
                action="ls",
                payload={
                    "path": str(target),
                    "entries": [
                        {
                            "name": target.name,
                            "is_dir": False,
                            "size": st.st_size,
                            "mtime": st.st_mtime,
                            "ext": target.suffix.lower(),
                        }
                    ],
                },
            )

        entries = []
        try:
            with os.scandir(target) as it:
                for entry in it:
                    hidden = is_hidden_entry(entry)
                    if hidden and not show_hidden:
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        st = entry.stat(follow_symlinks=False)
                        entries.append(
                            {
                                "name": entry.name,
                                "is_dir": is_dir,
                                "size": 0 if is_dir else st.st_size,
                                "mtime": st.st_mtime,
                                "ext": "" if is_dir else Path(entry.name).suffix.lower(),
                                "hidden": hidden,
                            }
                        )
                    except OSError:
                        continue
        except PermissionError:
            return CommandResult(ok=False).add(f"无权访问目录: {target}", "error")

        entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
        res = CommandResult(action="ls", payload={"path": str(target), "entries": entries})
        # 同时填充纯文本 lines 供 GUI 抽屉展示
        dir_count = sum(1 for e in entries if e["is_dir"])
        file_count = len(entries) - dir_count
        total_bytes = sum(e["size"] for e in entries)
        res.add(f"目录: {target}", "accent")
        for e in entries[:120]:
            mark = "DIR " if e["is_dir"] else "    "
            sz = "-" if e["is_dir"] else format_size(e["size"])
            res.add(f"{mark} {e['name']:<32} {sz:>10}  {format_mtime(e['mtime'])}", "info")
        if len(entries) > 120:
            res.add(f"... 仅显示前 120 项，共 {len(entries)} 项（可用 ui 打开图形管理器查看全部）", "muted")
        res.add(f"共 {dir_count} 个文件夹 · {file_count} 个文件 · 当前层级 {format_size(total_bytes)}", "muted")
        return res

    def _cmd_tree(self, args: List[str]) -> CommandResult:
        show_hidden = False
        depth = 2
        path_arg: Optional[str] = None
        for a in args:
            if a in ("-a", "--all"):
                show_hidden = True
            elif a.isdigit():
                depth = max(1, min(5, int(a)))
            else:
                path_arg = a if path_arg is None else f"{path_arg} {a}"

        target = self.cwd if not path_arg else resolve_local_path(path_arg, self.cwd)
        if not target.exists() or not target.is_dir():
            return CommandResult(ok=False).add(f"目录不存在: {target}", "error")

        res = CommandResult(
            action="tree",
            payload={"path": str(target), "depth": depth, "show_hidden": show_hidden},
        )
        # 文本版树状图（供 GUI 命令抽屉使用）
        lines = [str(target)]

        def walk(folder: Path, prefix: str, level: int) -> None:
            if level > depth:
                return
            try:
                items = list(os.scandir(folder))
            except OSError:
                return
            filtered = []
            for it in items:
                if not show_hidden and (is_hidden_entry(it) or it.name in SKIP_DIRS):
                    continue
                filtered.append(it)
            filtered.sort(key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
            limit = 40
            shown = filtered[:limit]
            for idx, it in enumerate(shown):
                is_last = idx == len(shown) - 1 and len(filtered) <= limit
                branch = "└── " if is_last else "├── "
                is_dir = it.is_dir(follow_symlinks=False)
                lines.append(f"{prefix}{branch}{it.name}{'/' if is_dir else ''}")
                if is_dir and level < depth and len(lines) < 250:
                    walk(Path(it.path), prefix + ("    " if is_last else "│   "), level + 1)
            if len(filtered) > limit:
                lines.append(f"{prefix}└── ... 还有 {len(filtered) - limit} 项")

        walk(target, "", 1)
        for ln in lines:
            res.add(ln, "info")
        return res

    def _cmd_cat(self, rest_raw: str, args: List[str]) -> CommandResult:
        if not args:
            return CommandResult(ok=False).add("用法: cat <文件路径> [最大行数]", "warn")

        max_lines = 80
        file_part = rest_raw
        if len(args) >= 2 and args[-1].isdigit():
            max_lines = max(1, min(500, int(args[-1])))
            file_part = rest_raw.rsplit(args[-1], 1)[0].strip()

        target = resolve_local_path(strip_wrapping_quotes(file_part), self.cwd)
        if not target.exists():
            return CommandResult(ok=False).add(f"文件不存在: {target}", "error")
        if target.is_dir():
            return CommandResult(ok=False).add(f"目标是文件夹，请用 ls 或 tree: {target}", "warn")

        content, enc = read_text_preview(target, max_lines=max_lines)
        if content is None:
            return CommandResult(ok=False).add(
                f"无法按文本预览 ({enc}): {target.name}（可用 open 打开）",
                "warn",
            )
        res = CommandResult(
            action="cat",
            payload={"path": str(target), "content": content, "encoding": enc},
        )
        res.add(f"--- {target.name} ({enc}) ---", "accent")
        res.add(content, "info")
        return res

    def _cmd_find(self, args: List[str]) -> CommandResult:
        if not args:
            return CommandResult(ok=False).add("用法: find <关键词> [起始目录]", "warn")
        keyword = args[0].lower()
        root = self.cwd if len(args) < 2 else resolve_local_path(" ".join(args[1:]), self.cwd)
        if not root.exists() or not root.is_dir():
            return CommandResult(ok=False).add(f"搜索目录不存在: {root}", "error")

        matches: List[Tuple[bool, str, int]] = []
        limit = 100
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for d in dirnames:
                if keyword in d.lower():
                    full = Path(dirpath) / d
                    try:
                        rel = str(full.relative_to(root))
                    except ValueError:
                        rel = str(full)
                    matches.append((True, rel, 0))
                    if len(matches) >= limit:
                        break
            if len(matches) >= limit:
                break
            for fn in filenames:
                if keyword in fn.lower():
                    full = Path(dirpath) / fn
                    try:
                        rel = str(full.relative_to(root))
                    except ValueError:
                        rel = str(full)
                    try:
                        sz = full.stat().st_size
                    except OSError:
                        sz = 0
                    matches.append((False, rel, sz))
                    if len(matches) >= limit:
                        break
            if len(matches) >= limit:
                break

        res = CommandResult()
        if not matches:
            res.add(f"在 {root} 中未找到包含 '{args[0]}' 的文件或文件夹。", "muted")
            return res

        res.add(f"搜索 '{args[0]}' 命中 {len(matches)} 项" + ("（已达上限 100）" if len(matches) >= limit else ""), "accent")
        for is_dir, rel, sz in matches:
            tag = "[DIR]" if is_dir else f"{format_size(sz):>9}"
            res.add(f"{tag:>9}  {rel}", "info")
        return res

    def _cmd_mkdir(self, rest_raw: str) -> CommandResult:
        if not rest_raw:
            return CommandResult(ok=False).add("用法: mkdir <文件夹名>", "warn")
        target = resolve_local_path(strip_wrapping_quotes(rest_raw), self.cwd)
        try:
            target.mkdir(parents=True, exist_ok=False)
            return CommandResult().add(f"已创建文件夹: {target}", "ok")
        except FileExistsError:
            return CommandResult(ok=False).add(f"已存在: {target}", "warn")
        except OSError as exc:
            return CommandResult(ok=False).add(f"创建失败: {exc}", "error")

    def _cmd_touch(self, rest_raw: str) -> CommandResult:
        if not rest_raw:
            return CommandResult(ok=False).add("用法: touch <文件名>", "warn")
        target = resolve_local_path(strip_wrapping_quotes(rest_raw), self.cwd)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_text("", encoding="utf-8")
                return CommandResult().add(f"已创建文件: {target}", "ok")
            os.utime(target, None)
            return CommandResult().add(f"已更新修改时间: {target}", "ok")
        except OSError as exc:
            return CommandResult(ok=False).add(f"创建失败: {exc}", "error")

    def _cmd_history(self) -> CommandResult:
        if not self.history:
            return CommandResult().add("暂无历史命令。", "muted")
        res = CommandResult()
        for idx, cmd_text in enumerate(self.history[-30:], start=max(1, len(self.history) - 29)):
            res.add(f"{idx:>3}  {cmd_text}", "info")
        return res
