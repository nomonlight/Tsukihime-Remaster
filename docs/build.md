# 从源码构建

项目使用 [uv](https://docs.astral.sh/uv/) 管理 Python 3.12 构建环境（见 `pyproject.toml`、`.python-version` 与 `uv.lock`），配合 Ren'Py SDK 8.6.1 使用。先在仓库根目录同步环境：

```sh
uv sync
```

`uv` 会自动准备 Python 3.12 以及所需依赖（`numpy` 与原生支持 AVIF 的 `Pillow >= 11.3`，macOS 上也会自动回退 `sips`）。使用预转好 OGG 配乐的分类素材包时无需安装 FFmpeg；若直接使用老版 WAV 配乐，则需在 `PATH` 中提供 FFmpeg。Ren'Py SDK 仅在运行游戏、`lint`、实机测试和桌面打包时需要。

## 准备素材包

将分享的[多媒体素材压缩包](https://drive.proton.me/urls/F59E6TBY14#hge063jC3020)解压到仓库根目录，得到 `assets/` 目录（已在 `.gitignore` 中忽略）：

```text
assets/
├── script/          # nscript.txt、nscript.zh-CN.txt
├── images/
│   ├── remake/      # 重制版画面（.avif）
│   ├── generated/   # 补绘画面（.png）
│   └── classic/     # 保留的老版画面（按原相对路径）
├── audio/
│   ├── bgm/         # 重制版 .ogg 与老版缺轨预转 .ogg（track05 / track10）
│   ├── se/          # 老版音效（se_01.wav ~ se_16.wav）
│   └── voice/       # 定稿配音（qNNNNN.ogg）与精简索引 manifest.jsonl
├── ui/
│   ├── gui/         # Ren'Py GUI 素材与窗口图标
│   └── remake_ui/   # 仿重制版标题、菜单、系统音效与标题视频
└── shots/           # （可选）流程图缩略图（320×180 .webp 或 .png）
```

工具同样兼容原始开发工作区目录结构：可在 `config.local.toml`（参考 `config.example.toml`）的 `[paths]` 中设置 `inputs` 及其他覆盖路径。

## 构建游戏工程

```sh
uv run python tools/project.py build
```

构建器会从老版剧本重新生成场景与流程脚本，按映射表复制并对齐画面，复制配乐、音效与实际引用的配音，核对音频指令，枚举全部路线，最后生成剧情流程图。输出目录为 `build/`（含 `build/game/` 和应用图标），成功后才会替换旧构建，并自动保留已有存档及仍有对应源文件的 `.rpyc`（便于兼容旧存档）。

需要在首次构建时兼容上个版本的旧存档，可在 `config.local.toml` 中设置 `baseline_game` 指向旧版 `game/` 目录。

构建完成后，直接在 Ren'Py 启动器中打开 `build/` 即可游玩。

## 验证

命令行执行校验和自动化测试前，复制 `config.example.toml` 为 `config.local.toml` 并设置 `[paths].engine`（或直接传 `--engine <路径>`）：

- macOS：`/path/to/renpy-8.6.1-sdk/renpy.app/Contents/MacOS/renpy`
- Linux：`/path/to/renpy-8.6.1-sdk/renpy.sh`

```sh
uv run python tools/project.py lint
uv run python tools/project.py test --jobs 4
uv run python tools/project.py images
```

`test` 会以独立模拟器从中文原剧本推演出的路线作为标准答案，逐条比对 Ren'Py 引擎经过的流程块、场景、配音文件与通关标记，并测试翡翠线通关后解锁琥珀线的接力流程。可用 `--only ending:akiha_true` 仅跑单条路线。测试全程在临时沙盒与独立 `HOME` 中运行，不会写入正式存档。如需重新拍摄流程图截图，可运行 `uv run python tools/project.py shots`。

## 打包桌面应用

构建并测试通过后，运行：

```sh
uv run python tools/release/runtime.py /path/to/renpy-8.6.1-sdk --package mac
# Linux / Windows 可选：--package linux / --package win / --package pc
```

工具会在临时目录组装发行副本（自动排除 `.rpy` 源文件、存档与缓存，并附上 `projpic/` 下的应用图标），调用 Ren'Py 打包后由 `tools/release/audit_game.py` 校验压缩包完整性和编译脚本（`.rpyc`）内容，最终输出到 `dist/`。

macOS 上解压应用后可用下面命令对成品 `.app` 跑全路线回归测试（测试器会先复制应用，不污染原应用）：

```sh
uv run python tools/project.py test --app /path/to/月姬新译.app
```

## 源码审计与素材包导出

- **源码隐私审计**：`uv run python -I tools/release/source.py` 会检查 Git 工作区和暂存区所有待提交文件是否在允许的类型白名单内，且不包含本机路径、用户名、密钥等私人信息；加 `--zip` 可打包纯净源码压缩包到 `dist/`。
- **素材包导出**：维护者构建完成后，可运行 `uv run python tools/release/pack_assets.py` 按上述分类导出脱敏瘦身后的 `dist/Tsukihime-Remaster-assets.zip`，并自动对包内所有音频标签、图片元数据及 ZIP 附加字段执行隐私审计。可用 `--audit <zip>` 单独复检已有压缩包。

## 开发原则

优先在通用规则里修复一类问题。例如老版的循环音效与单次音效共用声道，读档时应根据剧情位置通用恢复循环音效状态，而不是针对单个音效或场景写特判。仅在有版本证据时对特定剧本做校正，并用原文 SHA-256 指纹校验位置。
