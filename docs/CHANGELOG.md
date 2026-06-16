# 版本变更记录

本文档记录 WhatsApp 图片发送耗时检测器各版本的发布日期与主要变更。当前代码版本号见 `detect.py` 中的 `VERSION`。

---

## v2.9.0（双平台基线）— 2026-06-16

**状态：** 当前正式发布基线

### 概述

MTK 与 Qualcomm 检测逻辑完全分离；两平台各自标定 reference 与 profile，批量回归 **MTK 79/79、Qualcomm 38/38**。

### 新增

- **`platforms/mtk.py` / `platforms/qualcomm.py`**：独立 T4 引擎，由 `detect.py` 委托调用
- **`references/mtk/`、`references/qualcomm/`**：分平台 profile、模板与标定报告
- **`calibrate_mtk.py` / `calibrate_qualcomm.py`**：红框样图 → ROI/箭头模板/profile（与 MTK 同流程）
- **`_run_mtk_batch.py` / `_run_qual_batch.py`**：分平台批量回归
- **`config.yaml` → `platform_profiles`**：按分辨率自动选择平台 profile

### MTK（`platforms/mtk.py`）

- 固定箭头 ROI + upload 遮罩感知
- 多路径 T4 确认（Path A–I）、phantom flatline 抑制
- 20s T4 搜索窗口
- 校准样片 **79/79**

### Qualcomm（`platforms/qualcomm.py`）

- 气泡区箭头匹配 + 转圈稳定；底部错位 `img_rect` 修正
- 固定 ROI + bubble 双通道；jump 确认；20s 搜索
- 新标定参考图（`calibrate_qualcomm.py`）
- 校准样片 **38/38**（较 v2.8.3 的 33/38 提升）

### 文档

- `docs/RELEASE_v2.9.0.md` — 本版本发布说明

---

## v2.0（里程碑）— 2026-06-12

**Git 标签：** `v2.0`  
**状态：** 当前正式发布版本

### 概述

在 v1.0 检测内核基础上，完成 GUI 打包、多视频兼容、T4 检测稳健性增强与运维友好性改进。老标定视频（1080×2364）回归 **T0 10/10、T4 10/10**；新视频 **T0 9/9、T4 8/9**（第 3 轮 img 定位问题待后续优化）。

### 新增

- **GUI 入口** `app.py`：视频选择、起止时间、输出目录、运行日志
- **Windows 打包** `build_exe.bat`：PyInstaller 一键生成 `WhatsAppImageSendDetector.exe`
- **独立输出目录**：`<输出根目录>/<视频名>_<运行时间>/debug|result`
- **视频预读**：选择视频后输出分辨率、时长、帧率、编码、文件大小
- **时间范围解析**：start/end 留空时明确打印「留空=视频开始/结束」及秒数
- **分辨率自适应**：按 `reference_frame`（1080×2364）自动缩放 ROI 与模板，修复 720p 等分辨率下 T0 崩溃
- **回归脚本** `_run_old.py`、`_run_new.py`

### T4 检测改进

- 大面积帧差优先 **Canny** 定位图片，避免相册绿色 badge 误检
- **suspicious 门控**：loading 仍在时的高分箭头误检过滤
- **img_rect 归一化** + spinner 轮廓校验，不可信时回退 Canny
- **pending（时钟图标）改为辅助置信度**，不再阻塞 T4 确认
- T4 **before/after 固定为箭头出现的相邻两帧**；确认仍要求箭头 + loading 稳定
- 箭头模板更换为 `references/arrow_from_t4.jpg`

### 修复

- 修复低分辨率视频 `cv2.resize` 断言失败（空 ROI）
- 修复第 10 轮 T4 timeout（pending 硬门控 + 帧选取过晚）
- T4 未检出时不输出 debug 图（仅成功时保存 `round*_t4_*.jpg`）
- 起止时间校验：结束 > 开始、不超出视频时长

### 文档

- `docs/architecture_v1.0.md` — 架构说明
- `docs/概要设计.md` — 模块详细设计
- `docs/RELEASE_v2.0.md` — 本版本发布说明
- `docs/CHANGELOG.md` — 本文档

### 依赖

- Python 3.9+
- OpenCV、NumPy、PyYAML、pytesseract、PyInstaller
- 外部：FFmpeg（含 ffprobe）、Tesseract OCR

---

## v2.0（开发基线）— 2026-06-11

**状态：** 已合并入 2026-06-12 里程碑，无独立标签

### 概述

相对 v1.0 的首轮 v2.0 迭代（架构文档中记录的基线），主要在单脚本 `detect.py` 上扩展批量多轮检测能力。

### 主要变更

- 批量模式：单次扫描全视频内所有 T0，再逐轮检测 T4
- 步进式 T4 搜索窗口：3s → 2s → 3s → 2s（合计 10s）
- 两阶段 CSV 输出：`results.csv` + `results_summary.csv`
- 耗时双通道：`duration_t`（OCR 时间戳差）与 `duration_f`（帧序号差）
- 概要设计与架构文档初稿

---

## v1.0 — 2026-06-11

**Git 标签：** `v1.0`  
**提交：** `a229cfc`

### 概述

首个可运行版本，命令行检测内核，完成 T0/T4 基础链路与 OCR 时间戳读取。

### 功能

- **T0**：发送按钮 before/after 模板匹配 + 帧差，检测点击发送瞬间
- **T4 状态机**：`WAIT_UI_SWITCH` → `WAIT_IMAGE_LOAD` → `WAIT_ARROW`
  - 轮廓/Canny 动态定位新发图片
  - 绿色 loading 圈检测与中心稳定性判断
  - 灰色箭头模板匹配（`gray_arrow_template.jpg`）
- **OCR**：顶部时间戳多模式解析、空心字填充预处理
- **输出**：`results_summary.csv`（T0/T4 前后帧 OCR 与帧号）

### 交付物

- `detect.py`、`config.yaml`、`references/` 参考图与 ROI 模板
- `requirements.txt`

---

## 版本号对照

| 版本 | 标签 | 最后更新日期 | 入口 |
|------|------|--------------|------|
| **v2.9.0** | — | **2026-06-16** | **双平台 CLI/GUI；MTK 79/79、Qual 38/38** |
| v2.0 | `v2.0` | 2026-06-12 | GUI `app.py` / `release/WhatsAppImageSendDetector.exe` |
| v1.0 | `v1.0` | 2026-06-11 | CLI `detect.py` |
