# ReelsMaker Pro

[English](README.md) · [Русский](README.ru.md) · [Українська](README.uk.md) · **简体中文**

批量制作 Reels、TikTok 和 Shorts 视频：9:16 竖屏画面、滤镜、自动字幕、叠加图片和音乐。运行于 Windows，无需联网，免费。

**[下载 Windows 安装程序](https://github.com/Magerko/ReelsMaker-Pro/releases/latest)** —— 文件名为 `ReelsMakerPro-…-setup.exe`。支持 Windows 10/11 64 位。无需管理员权限；已内置 ffmpeg 和语音识别。

## 功能

- **批量处理** —— 一次处理整个视频和 GIF 列表。某个文件出错不会中断整批任务；结束时会给出报告：成功多少个，其余文件出了什么问题。
- **Reels/TikTok 格式 1080x1920** —— 黑边、以模糊的视频副本作背景，或与循环播放的填充视频分屏显示。
- **跟随人脸**（可选）—— 不再完整缩放整个画面，而是让 9:16 窗口跟随说话人的脸移动；没有人脸时保持居中。
- **裁剪黑边** —— 自动检测并去除源视频的黑边。
- **28 种滤镜** —— 调色、VHS、暗角、噪点、镜头畸变等，也可以为每个文件随机选择滤镜。
- **字幕** —— 来自 SRT 文件，或由 Whisper（faster-whisper）离线识别。字幕样式编辑器带实时预览：字体、字号、颜色、描边、阴影、位置和预设。可选高亮当前正在说的词。识别语言：自动、英语、俄语、乌克兰语、中文、德语、法语、西班牙语、意大利语。
- **使用显卡识别语音** —— NVIDIA 显卡可用时使用显卡，否则使用处理器。
- **叠加图片** —— 在视频上叠加 PNG、JPG 或 GIF：水印、标志、边框。
- **音频** —— 音量、静音、背景音乐。
- **变换** —— 缩放、变速、镜像；可设固定值，也可为每个文件在范围内随机取值。
- **去重处理** —— 裁掉开头和结尾、在 ±3% 范围内变速、轻微变调、自定义压缩质量。
- **硬件编码** —— NVIDIA NVENC、Intel Quick Sync、AMD AMF（H.264 和 H.265）；程序会检测哪些编码器真正可用。
- **界面语言**：英语、俄语、乌克兰语和简体中文；深色和浅色主题。

## 使用方法

1. **添加视频** —— 把文件或文件夹拖到列表中，或点击“添加视频”。
2. **设置** —— 选择一个场景，或在“主要”、“变换”和“音频”选项卡中设置。“刷新预览”会按当前设置渲染一帧画面。
3. **处理** —— 点击“开始处理”并选择输出文件夹。“停止”会立即中断整批任务。

输入：MP4、MOV、AVI、MKV、FLV、WMV、GIF。输出：保持原始画面尺寸或 1080x1920 的 MP4。

### 注意事项

- **中文字幕。** Arial 和大多数拉丁字体不包含汉字。请在字幕样式编辑器中选择支持中日韩字符的字体，例如 Microsoft YaHei（微软雅黑）；界面为中文时默认就是它。
- **Whisper 模型**在首次使用时从 Hugging Face 下载：从约 75 MB（`tiny`）到约 3 GB（`large`）。
- **用显卡识别语音**需要 NVIDIA 显卡并安装 CUDA 12 和 cuDNN 9 库。没有这些库时会自动使用处理器，无需任何设置。在“设置 → 语音识别”中可以固定使用处理器。运行 `python check_gpu.py` 可以查看是否会使用显卡，以及不能使用的原因。
- **日志**位于 `%APPDATA%\ReelsMakerPro\app.log`，设置保存在同一目录的 `settings.json` 中。

## 从源代码运行

需要：Windows 10/11、Python 3.12（3.10 及以上应该也可以）、带 libass 的 ffmpeg；变调功能需要 rubberband。

```bash
git clone https://github.com/Magerko/ReelsMaker-Pro.git
cd ReelsMaker-Pro
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File tools\fetch_ffmpeg.ps1 -Destination ffmpeg\bin
python main.py
```

`tools\fetch_ffmpeg.ps1` 会下载与安装程序相同的 ffmpeg 版本（gyan.dev full build 8.1.1）并校验 SHA-256。已在 `PATH` 中的 ffmpeg 也可以使用。

### 依赖

| 软件包 | 用途 |
|---|---|
| PyQt5 5.15 | 界面 |
| qtawesome | 图标 |
| faster-whisper 1.2 | 语音识别（CTranslate2，不需要 PyTorch） |
| ffmpeg | 所有视频和音频处理；已包含在安装程序中 |

### 测试

```bash
pip install -r requirements-dev.txt
ruff check .
python -m pytest
```

### 构建安装程序

安装程序由 GitHub Actions 根据 `v*` 标签构建（`.github/workflows/release.yml`），并附加到草稿版本中。手动构建：运行 `tools\fetch_ffmpeg.ps1`（下载到 `vendor\`），然后在不含西里尔字母的路径中运行 `pyinstaller ReelsMakerPro.spec` 和 `pyinstaller transcriber.spec`，把 `dist\transcriber` 移到 `dist\ReelsMakerPro\` 中，再运行 `ISCC.exe /DAppVersion=1.1.0 installer.iss`（Inno Setup 6）。

## 项目结构

```
ReelsMaker-Pro/
├── main.py                 # 程序入口
├── ui/                     # 主窗口、字幕样式编辑器
├── workers/                # 后台批量处理、报告
├── utils/                  # ffmpeg 滤镜图、字幕、语音识别、翻译
├── resources/              # 样式、图标、填充视频、i18n 词典
├── tests/                  # pytest
├── tools/                  # 下载 ffmpeg、生成样式
├── ReelsMakerPro.spec      # PyInstaller：主程序
├── transcriber.spec        # PyInstaller：语音识别进程
└── installer.iss           # Inno Setup
```

## 反馈

- **发现问题或有想法？** 请[提交 issue](https://github.com/Magerko/ReelsMaker-Pro/issues)。报告问题时请写明操作步骤，并附上 `%APPDATA%\ReelsMakerPro\app.log`。
- **Telegram：** [@magerdev1](https://t.me/magerdev1) —— 新程序和更新发布在这里。
- **支持开发：** [DonatePay](https://donatepay.eu/don/34347) · [以格里夫纳支付](https://donatello.to/magerdev1)

## 许可证

MIT，见 [LICENSE](LICENSE)。安装程序包含 ffmpeg，ffmpeg 以 GPL 许可证发布；其许可证会以 `FFMPEG-LICENSE.txt` 安装。人脸检测模型为 OpenCV Zoo 的 YuNet（MIT，`resources/models/YUNET-LICENSE.txt`）。
