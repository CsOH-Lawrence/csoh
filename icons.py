"""极简线性单色图标库（Pillow 4x 超采样，适配暗色石墨主题）。"""

from __future__ import annotations

from typing import Dict, Tuple

from PIL import Image, ImageDraw, ImageTk

EXT_KIND: Dict[str, str] = {
    # 代码
    ".py": "code", ".pyw": "code", ".cpp": "code", ".cc": "code", ".cxx": "code",
    ".c": "code", ".h": "code", ".hpp": "code", ".rs": "code", ".java": "code",
    ".kt": "code", ".js": "code", ".mjs": "code", ".cjs": "code", ".jsx": "code",
    ".ts": "code", ".tsx": "code", ".go": "code", ".cs": "code", ".php": "code",
    ".lua": "code", ".sql": "code", ".swift": "code", ".rb": "code",
    # 配置 / 数据 / 网页
    ".html": "data", ".htm": "data", ".css": "data", ".scss": "data",
    ".json": "data", ".jsonc": "data", ".yaml": "data", ".yml": "data",
    ".toml": "data", ".xml": "data", ".csv": "data", ".ini": "data",
    ".cfg": "data", ".env": "data",
    # 文档
    ".md": "doc", ".markdown": "doc", ".txt": "doc", ".log": "doc",
    ".pdf": "pdf", ".doc": "doc", ".docx": "doc", ".xls": "doc",
    ".xlsx": "doc", ".ppt": "doc", ".pptx": "doc", ".srt": "doc",
    # 媒体
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".webp": "image", ".bmp": "image", ".svg": "image", ".ico": "image",
    ".tif": "image", ".tiff": "image",
    ".mp3": "audio", ".wav": "audio", ".flac": "audio", ".m4a": "audio", ".ogg": "audio",
    ".mp4": "video", ".mkv": "video", ".avi": "video", ".mov": "video", ".webm": "video",
    # 压缩 / 可执行
    ".zip": "archive", ".7z": "archive", ".rar": "archive", ".tar": "archive",
    ".gz": "archive", ".bz2": "archive", ".xz": "archive", ".tgz": "archive",
    ".jar": "archive", ".whl": "archive",
    ".exe": "exec", ".msi": "exec", ".bat": "exec", ".cmd": "exec",
    ".ps1": "exec", ".sh": "exec",
}


def file_category_label(ext: str, is_dir: bool) -> str:
    if is_dir:
        return "文件夹"
    low = ext.lower()
    mapping = {
        ".py": "Python", ".pyw": "Python",
        ".cpp": "C++", ".cc": "C++", ".cxx": "C++", ".c": "C",
        ".h": "头文件", ".hpp": "头文件",
        ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
        ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".jsx": "JSX",
        ".ts": "TypeScript", ".tsx": "TSX", ".go": "Go", ".cs": "C#",
        ".html": "HTML", ".htm": "HTML", ".css": "CSS", ".scss": "SCSS",
        ".json": "JSON", ".yaml": "YAML", ".yml": "YAML", ".toml": "TOML",
        ".xml": "XML", ".csv": "CSV", ".sql": "SQL",
        ".md": "Markdown", ".txt": "文本", ".log": "日志",
        ".pdf": "PDF", ".doc": "Word", ".docx": "Word",
        ".xls": "Excel", ".xlsx": "Excel", ".ppt": "PPT", ".pptx": "PPT",
        ".zip": "压缩包", ".7z": "压缩包", ".rar": "压缩包",
        ".tar": "归档", ".gz": "归档", ".tgz": "归档", ".bz2": "归档", ".xz": "归档",
        ".jar": "JAR", ".whl": "Wheel",
        ".exe": "程序", ".msi": "安装包",
        ".bat": "批处理", ".cmd": "脚本", ".ps1": "PowerShell", ".sh": "Shell",
    }
    if low in mapping:
        return mapping[low]
    if low in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".tif", ".tiff"):
        return f"{low[1:].upper()} 图片"
    if low in (".mp3", ".wav", ".flac", ".m4a", ".ogg"):
        return f"{low[1:].upper()} 音频"
    if low in (".mp4", ".mkv", ".avi", ".mov", ".webm"):
        return f"{low[1:].upper()} 视频"
    return f"{low[1:].upper()} 文件" if low else "文件"


class IconFactory:
    """低饱和单色极简图标工厂（高 DPI 抗锯齿缓存）。"""

    def __init__(self, size: int = 16) -> None:
        self.size = size
        self._ss = 4
        self._cache: Dict[str, ImageTk.PhotoImage] = {}

    def _new(self) -> Tuple[Image.Image, ImageDraw.ImageDraw, int]:
        s = self.size * self._ss
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        return img, ImageDraw.Draw(img), s

    def _finish(self, key: str, img: Image.Image) -> ImageTk.PhotoImage:
        photo = ImageTk.PhotoImage(img.resize((self.size, self.size), Image.LANCZOS))
        self._cache[key] = photo
        return photo

    def folder(self, fill: str = "#b0b4be", outline: str = "#c5c9d3", key: str = "folder") -> ImageTk.PhotoImage:
        if key in self._cache:
            return self._cache[key]
        img, d, s = self._new()
        r = max(2, s // 11)
        d.rounded_rectangle([s * 0.08, s * 0.18, s * 0.44, s * 0.42], radius=r, fill=fill)
        d.rounded_rectangle([s * 0.08, s * 0.29, s * 0.92, s * 0.84], radius=r, fill=fill)
        # 极浅顶部高光区分层次
        d.line([(s * 0.13, s * 0.34), (s * 0.87, s * 0.34)], fill=outline, width=max(1, s // 28))
        return self._finish(key, img)

    def _doc_outline(self, stroke: str) -> Tuple[Image.Image, ImageDraw.ImageDraw, int, int]:
        img, d, s = self._new()
        w = max(2, s // 22)
        fold = s * 0.22
        pts = [
            (s * 0.20, s * 0.10),
            (s * 0.80 - fold, s * 0.10),
            (s * 0.80, s * 0.10 + fold),
            (s * 0.80, s * 0.90),
            (s * 0.20, s * 0.90),
        ]
        d.polygon(pts, outline=stroke, width=w)
        d.line(
            [(s * 0.80 - fold, s * 0.10), (s * 0.80 - fold, s * 0.10 + fold), (s * 0.80, s * 0.10 + fold)],
            fill=stroke,
            width=w,
        )
        return img, d, s, w

    def for_extension(self, ext: str, is_dir: bool = False) -> ImageTk.PhotoImage:
        if is_dir:
            return self.folder()
        kind = EXT_KIND.get(ext.lower(), "generic")
        key = f"kind:{kind}"
        if key in self._cache:
            return self._cache[key]

        stroke = "#8e939e"
        inner = "#747985"
        if kind == "image":
            img, d, s = self._new()
            w = max(2, s // 22)
            d.rounded_rectangle([s * 0.12, s * 0.16, s * 0.88, s * 0.84], radius=max(2, s // 11), outline=stroke, width=w)
            d.ellipse([s * 0.27, s * 0.30, s * 0.42, s * 0.45], fill=stroke)
            d.line([(s * 0.20, s * 0.74), (s * 0.46, s * 0.50), (s * 0.62, s * 0.65), (s * 0.72, s * 0.56), (s * 0.81, s * 0.72)], fill=stroke, width=w)
        elif kind == "video":
            img, d, s = self._new()
            w = max(2, s // 22)
            d.rounded_rectangle([s * 0.10, s * 0.20, s * 0.90, s * 0.80], radius=max(2, s // 11), outline=stroke, width=w)
            d.polygon([(s * 0.42, s * 0.36), (s * 0.42, s * 0.64), (s * 0.66, s * 0.50)], fill=stroke)
        elif kind == "audio":
            img, d, s = self._new()
            w = max(2, s // 18)
            d.ellipse([s * 0.20, s * 0.60, s * 0.44, s * 0.82], outline=stroke, width=w)
            d.ellipse([s * 0.56, s * 0.52, s * 0.80, s * 0.74], outline=stroke, width=w)
            d.line([(s * 0.42, s * 0.70), (s * 0.42, s * 0.24), (s * 0.78, s * 0.18), (s * 0.78, s * 0.62)], fill=stroke, width=w)
        elif kind == "archive":
            img, d, s = self._new()
            w = max(2, s // 22)
            d.rounded_rectangle([s * 0.14, s * 0.18, s * 0.86, s * 0.84], radius=max(2, s // 11), outline=stroke, width=w)
            d.line([(s * 0.50, s * 0.20), (s * 0.50, s * 0.82)], fill=inner, width=max(1, s // 24))
            for y in (0.34, 0.48, 0.62):
                d.line([(s * 0.40, s * y), (s * 0.60, s * y)], fill=stroke, width=w)
        elif kind == "exec":
            img, d, s = self._new()
            w = max(2, s // 20)
            d.rounded_rectangle([s * 0.10, s * 0.18, s * 0.90, s * 0.82], radius=max(2, s // 11), outline=stroke, width=w)
            d.line([(s * 0.27, s * 0.39), (s * 0.43, s * 0.51), (s * 0.27, s * 0.63)], fill="#b4b8c2", width=w)
            d.line([(s * 0.50, s * 0.63), (s * 0.71, s * 0.63)], fill="#b4b8c2", width=w)
        else:
            img, d, s, w = self._doc_outline(stroke)
            if kind == "code":
                d.line([(s * 0.40, s * 0.46), (s * 0.31, s * 0.57), (s * 0.40, s * 0.68)], fill="#b4b8c2", width=w)
                d.line([(s * 0.60, s * 0.46), (s * 0.69, s * 0.57), (s * 0.60, s * 0.68)], fill="#b4b8c2", width=w)
            elif kind == "data":
                for y, x2 in ((0.44, 0.66), (0.58, 0.56), (0.72, 0.66)):
                    d.line([(s * 0.33, s * y), (s * x2, s * y)], fill=inner, width=w)
            elif kind == "pdf":
                d.rounded_rectangle([s * 0.28, s * 0.44, s * 0.72, s * 0.72], radius=max(1, s // 18), outline="#b4b8c2", width=max(1, s // 26))
                d.line([(s * 0.35, s * 0.58), (s * 0.65, s * 0.58)], fill="#b4b8c2", width=max(1, s // 26))
            elif kind == "doc":
                for y, x2 in ((0.44, 0.68), (0.58, 0.68), (0.72, 0.52)):
                    d.line([(s * 0.32, s * y), (s * x2, s * y)], fill=inner, width=w)
        return self._finish(key, img)

    def glyph(self, name: str, color: str = "#9a9ea8") -> ImageTk.PhotoImage:
        key = f"glyph:{name}:{color}"
        if key in self._cache:
            return self._cache[key]
        img, d, s = self._new()
        w = max(2, s // 15)
        if name == "back":
            d.line([(s * 0.62, s * 0.22), (s * 0.34, s * 0.50), (s * 0.62, s * 0.78)], fill=color, width=w)
        elif name == "forward":
            d.line([(s * 0.38, s * 0.22), (s * 0.66, s * 0.50), (s * 0.38, s * 0.78)], fill=color, width=w)
        elif name == "up":
            d.line([(s * 0.50, s * 0.78), (s * 0.50, s * 0.24)], fill=color, width=w)
            d.line([(s * 0.28, s * 0.44), (s * 0.50, s * 0.22), (s * 0.72, s * 0.44)], fill=color, width=w)
        elif name == "refresh":
            d.arc([s * 0.18, s * 0.18, s * 0.82, s * 0.82], start=35, end=310, fill=color, width=w)
            d.polygon([(s * 0.78, s * 0.18), (s * 0.84, s * 0.43), (s * 0.58, s * 0.37)], fill=color)
        elif name == "home":
            d.line([(s * 0.16, s * 0.48), (s * 0.50, s * 0.18), (s * 0.84, s * 0.48)], fill=color, width=w)
            d.line([(s * 0.26, s * 0.44), (s * 0.26, s * 0.82), (s * 0.74, s * 0.82), (s * 0.74, s * 0.44)], fill=color, width=w)
        elif name == "desktop":
            d.rounded_rectangle([s * 0.14, s * 0.20, s * 0.86, s * 0.68], radius=max(1, s // 14), outline=color, width=w)
            d.line([(s * 0.50, s * 0.68), (s * 0.50, s * 0.82)], fill=color, width=w)
            d.line([(s * 0.32, s * 0.82), (s * 0.68, s * 0.82)], fill=color, width=w)
        elif name == "download":
            d.line([(s * 0.50, s * 0.18), (s * 0.50, s * 0.64)], fill=color, width=w)
            d.line([(s * 0.28, s * 0.44), (s * 0.50, s * 0.66), (s * 0.72, s * 0.44)], fill=color, width=w)
            d.line([(s * 0.20, s * 0.80), (s * 0.80, s * 0.80)], fill=color, width=w)
        elif name == "drive":
            d.rounded_rectangle([s * 0.14, s * 0.28, s * 0.86, s * 0.74], radius=max(1, s // 10), outline=color, width=w)
            d.line([(s * 0.16, s * 0.55), (s * 0.84, s * 0.55)], fill=color, width=max(1, s // 24))
            d.ellipse([s * 0.66, s * 0.61, s * 0.75, s * 0.68], fill=color)
        elif name == "pin":
            d.ellipse([s * 0.32, s * 0.18, s * 0.68, s * 0.54], outline=color, width=w)
            d.line([(s * 0.50, s * 0.54), (s * 0.50, s * 0.84)], fill=color, width=w)
        elif name == "terminal":
            d.rounded_rectangle([s * 0.10, s * 0.18, s * 0.90, s * 0.82], radius=max(1, s // 11), outline=color, width=w)
            d.line([(s * 0.28, s * 0.38), (s * 0.44, s * 0.50), (s * 0.28, s * 0.62)], fill=color, width=w)
            d.line([(s * 0.50, s * 0.62), (s * 0.72, s * 0.62)], fill=color, width=w)
        elif name == "search":
            d.ellipse([s * 0.16, s * 0.16, s * 0.66, s * 0.66], outline=color, width=w)
            d.line([(s * 0.60, s * 0.60), (s * 0.84, s * 0.84)], fill=color, width=w)
        elif name == "preview":
            d.rounded_rectangle([s * 0.12, s * 0.18, s * 0.88, s * 0.82], radius=max(1, s // 12), outline=color, width=w)
            d.line([(s * 0.58, s * 0.18), (s * 0.58, s * 0.82)], fill=color, width=w)
        elif name == "edit":
            d.line([(s * 0.24, s * 0.76), (s * 0.76, s * 0.24)], fill=color, width=w)
            d.polygon([(s * 0.18, s * 0.82), (s * 0.21, s * 0.66), (s * 0.34, s * 0.79)], fill=color)
        elif name == "eye":
            d.arc([s * 0.12, s * 0.26, s * 0.88, s * 0.74], start=0, end=180, fill=color, width=w)
            d.arc([s * 0.12, s * 0.26, s * 0.88, s * 0.74], start=180, end=360, fill=color, width=w)
            d.ellipse([s * 0.41, s * 0.41, s * 0.59, s * 0.59], fill=color)
        elif name == "guide":
            d.rounded_rectangle([s * 0.18, s * 0.14, s * 0.82, s * 0.86], radius=max(1, s // 12), outline=color, width=w)
            for y in (0.34, 0.50, 0.66):
                d.line([(s * 0.31, s * y), (s * 0.69, s * y)], fill=color, width=max(1, s // 22))
        else:
            d.rounded_rectangle([s * 0.20, s * 0.20, s * 0.80, s * 0.80], radius=max(1, s // 12), outline=color, width=w)
        return self._finish(key, img)
