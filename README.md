# <img src="assets/csoh.png" width="32" align="center" alt="csoh icon" /> csoh

极简、轻量的 Windows 定制版 Shell + 暗色石墨风可视化目录管理器。

- **终端 Shell (`csoh`)**：启动即带精简命令向导，支持 `cd`、`open`（自动区分网址与本地路径）、`version`、`ls`、`tree`、`find`、`cat`、`mkdir`、`touch` 等常用命令。
- **可视化目录管理器 (`csoh --ui`)**：低饱和单色石墨主题，无视觉噪音；空选状态直接展示**可点击命令向导与快捷键**，选中文件自动异步预览。
- **双向同步**：在终端里输入 `ui` 会以独立进程打开可视化目录管理器并自动关闭命令行；加上 `-k`（`ui -k`）可保留终端并开启目录双向同步。

## 界面预览

| 命令向导（默认空选视图） | 文件预览（行号代码 / 图片 / PDF / 压缩包） |
|---|---|
| ![csoh 命令向导](assets/preview-guide.png) | ![csoh 文件预览](assets/preview-file.png) |

## 安装与运行

要求：Windows + Python 3.10+（使用标准库 `tkinter`，安装 `rich` 与 `pillow`；可选安装 `pymupdf` 开启 PDF 首页缩略图预览）。

```powershell
git clone https://github.com/CsOH-Lawrence/csoh.git
cd csoh
pip install -r requirements.txt

# 启动终端 Shell
python myshell.py

# 直接启动可视化目录管理器
python myshell.py --ui
```

将仓库内的 `bin\` 目录加入系统用户环境变量 `PATH` 后，即可在 `Win+R` 或任意终端中直接运行：

- `csoh` — 打开命令行版 Shell（从 `Win+R` 启动时自动避开 `System32`，默认使用 `CSOH_HOME` 或 `~/.csoh_config.json` 中的 `default_dir`，未配置则使用用户主目录）
- `csoh --ui` — 直接打开可视化目录管理器（若已构建 `dist\csoh\csoh.exe` 则优先启动独立 exe，否则使用 `pythonw` 启动）

### 构建独立 `csoh.exe`（可真正固定到 Windows 任务栏）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

产物位于 `dist\csoh\csoh.exe`（`--onedir` 模式，免解压启动，直接内嵌多尺寸 `assets\csoh.ico`；右键快捷方式固定到任务栏后显示 `csoh` 图标而非 Python）。

### 可选个人配置 `~/.csoh_config.json`

```json
{
  "default_dir": "D:\\Code",
  "mono_font": "Consolas"
}
```

默认等宽字体优先级为 `Consolas` → `Cascadia Mono` → `Cascadia Code`，也可以通过 `mono_font` 自定义切换。

## 常用命令

| 命令 | 示例 | 说明 |
|---|---|---|
| `cd` | `cd ..` / `cd ~` / `cd -` / `cd D:\path with space` / `D:` | 切换目录，支持含空格路径、返回上次目录、跨盘符 |
| `open` | `open github.com` / `open localhost:5173` / `open ./README.md` / `open .` | 自动区分网址与本地路径；域名默认 `https://`，`localhost`/IP 默认 `http://` |
| `open -w` | `open -w example.com` | 本地存在同名文件夹时强制按网页打开 |
| `ui` | `ui` / `ui D:\Projects` / `ui -k` | 打开可视化目录管理器并关闭终端（`-k` 保留终端并同步目录，别名 `gui` / `fm` / `view` / `explore`） |
| `ls` | `ls` / `ls -a` | 列出目录内容（别名 `dir` / `ll`） |
| `tree` | `tree` / `tree 3` / `tree . 2 -a` | 树状展示目录结构 |
| `find` | `find readme` / `find .py D:\Projects` | 递归搜索文件或文件夹（跳过 `.git`/`node_modules`） |
| `cat` | `cat myshell.py 80` | 预览文本文件（自动兼容 UTF-8 / UTF-16 / GB18030） |
| `version` | `version rust` / `version java node` / `version all` | 查询 `java`/`python`/`pip`/`node`/`npm`/`npx`/`pnpm`/`pwsh`/`rust`/`rustc`/`cargo`/`git` 版本 |
| `mkdir` / `touch` | `mkdir demo` / `touch notes.txt` | 新建文件夹 / 文件 |
| `pwd` / `history` / `clear` / `exit` | `history` | 当前目录 / 历史记录 / 清屏 / 退出 |

## 可视化目录管理器特性

- **性能优先**：后台线程扫描目录 + 线程安全 UI 队列、`mtime` 校验 LRU 目录缓存（后退/前进毫秒级响应）、分批流畅插入大目录、可取消后台递归搜索。
- **全格式异步预览**：
  - 图片（`png`/`jpg`/`jpeg`/`gif`/`webp`/`bmp`/`ico`/`tif`）缩略图与分辨率信息
  - PDF 首页缩略图与页数（可选 `pymupdf`）
  - 压缩包与 Office 文档（`zip`/`jar`/`whl`/`tar.*`/`docx`/`xlsx`/`pptx`）内部条目与压缩率
  - JSON 自动格式化、文本/代码带行号预览（自动识别编码）
  - 二进制文件十六进制 + ASCII 文件头预览
  - 文件夹直接子项预览 + 后台递归总大小估算
- **Quick Look 快速预览**：选中任意文件按 `Space` 弹出独立预览窗，按 `Space` 或 `Esc` 关闭。
- **自定义固定目录**：右键任意文件夹即可固定到侧边栏（保存在 `~/.csoh_pins.json`）。

## 快捷键

| 快捷键 | 功能 |
|---|---|
| `Space` | 快速预览窗口 |
| `Enter` / 双击 | 进入目录或用默认程序打开文件 |
| `Backspace` / `Alt+←` / `Alt+→` / `Alt+↑` | 上一级 / 后退 / 前进 |
| `Ctrl+K` | 聚焦底部内嵌命令栏（支持 `↑`/`↓` 历史命令） |
| `Ctrl+F` | 当前目录实时筛选，`Enter` 执行后台递归搜索，`Esc` 清空 |
| `Ctrl+L` | 编辑地址栏（可直接输入网页域名打开） |
| `Ctrl+P` | 显示/隐藏右侧面板 |
| `Ctrl+H` | 显示/隐藏点文件及系统隐藏项 |
| `F2` / `F5` / `Ctrl+Shift+N` | 重命名 / 刷新 / 新建文件夹 |

## 文件结构

```text
csoh/
├── bin/csoh.cmd       # PATH 启动入口
├── myshell.py         # 终端 REPL 入口
├── commands.py        # 无 UI 耦合的核心命令与预览数据引擎
├── explorer.py        # 极简暗色可视化目录管理器
├── icons.py           # Pillow 4x 超采样单色线性图标库
├── run.bat            # 双击启动终端版
├── run-ui.bat         # 双击启动图形版
├── requirements.txt
└── LICENSE
```

## License

[MIT](LICENSE)
