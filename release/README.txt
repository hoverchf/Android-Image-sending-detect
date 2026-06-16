WhatsApp 图片发送耗时检测器 v2.9.0
发布日期：2026-06-16

【运行】
  双击 WhatsAppImageSendDetector.exe
  或源码：py -3 app.py

【环境要求】
  - Windows 10/11 64 位
  - Python 3.9+（源码运行）
  - FFmpeg（含 ffprobe）加入 PATH，或设置 FFMPEG_CMD / FFPROBE_CMD
  - Tesseract OCR 5.0+ 加入 PATH，或设置 TESSERACT_CMD

【双平台】
  - Qualcomm 1080×2364 → references/qualcomm/profile.yaml
  - MTK / VIVO 720×1570   → references/mtk/profile.yaml
  GUI 可选手动指定平台，否则按视频分辨率自动推断。

【回归基线】
  MTK:      79/79 T4（calibration/MTK）
  Qualcomm: 38/38 T4（calibration/Qual）

【说明文档】
  docs/RELEASE_v2.9.0.md
  docs/CHANGELOG.md

【本目录文件】
  WhatsAppImageSendDetector.exe  主程序（build_exe.bat 生成）
  config.yaml                    配置（含 platform_profiles）
  references/
    mtk/                         MTK 模板与 profile
    qualcomm/                    Qualcomm 模板与 profile

【重新打包】
  在仓库根目录执行 build_exe.bat
