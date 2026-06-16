# v2.9.0 发布说明 — 双平台基线

**版本号：** `2.9.0`（见 `detect.py` → `VERSION`）  
**发布日期：** 2026-06-16  
**状态：** 当前正式发布基线

---

## 概述

v2.9.0 在 v2.0 GUI/打包能力之上，完成 **MTK 与 Qualcomm 检测逻辑完全分离**，并通过各自标定参考图与批量回归验证。两平台可独立标定、独立演进，共享 `detect.py` 框架（T0、抽帧、OCR、状态机骨架）。

---

## 回归结果（校准样片）

| 平台 | 分辨率 | 样片 | T4 命中 | 日志 |
|------|--------|------|---------|------|
| **MTK** | 720×1570 | 4 路 × 多轮 | **79/79（100%）** | `calibration/results/mtk_batch_v283.log` |
| **Qualcomm** | 1080×2364 | 4 路 × 多轮 | **38/38（100%）** | `calibration/results/qual_batch_newcal.log` |

Qualcomm 相对 v2.8.3 基线（33/38）修复全部 5 轮 miss（R3×3、DUT2 R1/R7）。

---

## 架构

```
detect.py（共享框架，VERSION=2.9.0）
└── platforms/
    ├── mtk.py       → MtkPlatformEngine（固定 ROI + 多路径 T4）
    └── qualcomm.py  → QualcommPlatformEngine（气泡箭头 + 底部错位修正）

references/
├── mtk/             → profile.yaml + 模板（calibrate_mtk.py 生成）
└── qualcomm/        → profile.yaml + 模板（calibrate_qualcomm.py 生成）

config.yaml → platform_profiles 指向上述 profile
```

---

## 交付物

### 源码运行（推荐开发/批测）

| 路径 | 说明 |
|------|------|
| `detect.py` | 检测内核 v2.9.0 |
| `app.py` | GUI 入口 |
| `platforms/` | MTK / Qualcomm 平台引擎 |
| `config.yaml` | 主配置（含 `platform_profiles`） |
| `references/mtk/` | MTK 标定产物 |
| `references/qualcomm/` | Qualcomm 标定产物 |
| `calibrate_mtk.py` / `calibrate_qualcomm.py` | 红框样图标定 |
| `_run_mtk_batch.py` / `_run_qual_batch.py` | 批量回归 |
| `requirements.txt` | Python 依赖 |

### release/ 目录（GUI 分发）

| 路径 | 说明 |
|------|------|
| `release/WhatsAppImageSendDetector.exe` | 打包 exe（需 `build_exe.bat` 重新生成） |
| `release/config.yaml` | 与仓库同步的配置副本 |
| `release/references/` | mtk + qualcomm 参考图与 profile |

---

## 标定

```powershell
# MTK（红框样图放 references/mtk/）
py -3 calibrate_mtk.py --regenerate-roi

# Qualcomm（红框样图放 references/qualcomm/）
py -3 calibrate_qualcomm.py --regenerate-roi
```

输入样图：`t0_before.jpg`、`t0_after.jpg`、`t4_after.jpg`；可选 `t4_before.jpg`（气泡 ROI）。

---

## 批量回归

```powershell
py -3 _run_mtk_batch.py
py -3 _run_qual_batch.py
```

视频目录：`calibration/MTK/`、`calibration/Qual/`。

---

## 打包 exe

```powershell
build_exe.bat
```

依赖：Python 3.9+、PyInstaller、FFmpeg、Tesseract（与 v2.0 相同）。

---

## 依赖与环境

- Python 3.9+
- OpenCV、NumPy、PyYAML、pytesseract
- FFmpeg（含 ffprobe）、Tesseract OCR 5.0+

---

## 相关文档

- `docs/CHANGELOG.md` — 版本变更记录
- `references/mtk/readme.txt` / `references/qualcomm/readme.txt` — 标定说明
- `docs/MTK_calibrate_spec.md` — MTK 标定规范
