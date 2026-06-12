# WhatsApp 图片发送耗时检测器 — v2.0 发布说明

| 项目 | 内容 |
|------|------|
| **版本** | v2.0（里程碑） |
| **发布日期** | 2026-06-12 |
| **作者** | Howard（成厚发） |
| **Git 标签** | `v2.0` |

---

## 1. 产品简介

本工具用于分析 WhatsApp 屏幕录制视频，自动检测：

- **T0**：用户点击发送图片的瞬间
- **T4**：图片发送完成（灰色 forward 箭头出现且 loading 动画停止）

并计算每轮 **T0 → T4** 耗时，输出 CSV 与关键帧 debug 图。

---

## 2. 安装与运行

### 2.1 发布包（推荐）

1. 解压或复制 `release/WhatsAppImageSendDetector.exe` 到任意目录
2. 同目录需包含（打包已内嵌，单独分发 exe 即可）：
   - `config.yaml`
   - `references/` 文件夹
3. 安装 **FFmpeg**（含 ffprobe）和 **Tesseract OCR**，并加入 PATH  
   或通过环境变量指定：
   - `FFMPEG_CMD`、`FFPROBE_CMD`
   - `TESSERACT_CMD`
4. 双击 exe 或运行 `WhatsAppImageSendDetector.exe`

### 2.2 源码运行

```bat
py -3.9 -m pip install -r requirements.txt
py -3.9 app.py
```

### 2.3 自行打包

```bat
build_exe.bat
```

生成物：`dist/WhatsAppImageSendDetector.exe`

---

## 3. 使用说明

1. **选择视频**：支持 mp4 / mov / mkv / avi；选择后日志会显示视频分辨率、时长、帧率等
2. **开始时间 / 结束时间**：可留空  
   - 留空 start → 从视频开头  
   - 留空 end → 到视频结尾  
   - 格式：`HH:MM:SS`、`MM:SS` 或纯秒数（如 `490`）
3. **输出目录**：每次分析生成独立子目录  
   `\<输出目录>\<视频名>_<时间戳>\debug|result`
4. 点击 **开始分析**，查看日志与 `result/results_summary.csv`

---

## 4. v2.0 相对 v1.0 的主要变化

| 类别 | v1.0 | v2.0 |
|------|------|------|
| 界面 | 命令行 | Tkinter GUI + exe |
| 检测模式 | 单段/早期逻辑 | 全片批量多轮 T0→T4 |
| 视频兼容 | 固定 1080p ROI | 自动按分辨率缩放 ROI/模板 |
| T4 箭头模板 | `gray_arrow_template.jpg` | `arrow_from_t4.jpg` |
| pending 时钟 | — | 辅助置信度，不阻塞 T4 |
| 时间范围 | 基础 | 留空语义明确 + 校验 |
| 文档 | 无 | 架构 / 概要设计 / 变更记录 |

详细条目见 [CHANGELOG.md](./CHANGELOG.md)。

---

## 5. 已知限制

- T4 搜索窗口单轮最长 **10 秒**（步进 3+2+3+2s），极慢发送可能 timeout
- 新测试视频第 3 轮存在 spinner 误定位，T4 仍可能失败（待后续版本）
- OCR 依赖录屏顶部系统时间戳，遮挡或格式异常时 `duration_t` 可能为 N/A
- 参考 ROI 按 WhatsApp 印版 UI 标定，大改版 UI 需重新标定 `config.yaml` / `references/`

---

## 6. 输出文件

| 路径 | 说明 |
|------|------|
| `result/results.csv` | 全部 T0/T4 事件明细 |
| `result/results_summary.csv` | 按轮次汇总与耗时 |
| `debug/round{N}_t0_before.jpg` 等 | T0/T4 关键帧（T4 仅成功时） |

---

## 7. 回归验证（开发用）

```bat
py -3.9 _run_old.py   REM 老视频 10 轮
py -3.9 _run_new.py   REM 新视频 9 轮
```

---

## 8. 版本历史摘要

| 版本 | 日期 | 说明 |
|------|------|------|
| **v2.0** | **2026-06-12** | **本发布：GUI、分辨率适配、T4 稳健性、打包发布** |
| v2.0 开发基线 | 2026-06-11 | 批量多轮检测、双 CSV、架构文档 |
| v1.0 | 2026-06-11 | 初始 T0/T4/OCR 检测内核 |

完整记录：[CHANGELOG.md](./CHANGELOG.md)

---

## 9. 联系

- 邮箱：houfa.cheng@transsion.com  
- 电话：15021382005
