# WhatsApp 图片发送耗时检测器架构文档 v2.0

## 版本信息

| 项目 | 内容 |
|------|------|
| 版本 | v2.0 |
| 日期 | 2026-06-11 |
| 状态 | 当前基线版本 |
| 基线能力 | 已能识别完整视频中的全部图片发送事件，并输出 T0/T4 耗时 |

## 1. 文档目标

本工程用于分析 WhatsApp 发送图片的录屏视频，自动识别两个关键事件：

- **T0**：用户点击图片发送按钮，发送流程开始。
- **T4**：图片发送完成，聊天气泡左侧出现灰色箭头，发送流程结束。

系统输出每轮图片发送的 `T4 - T0` 耗时，支持两种计算口径：

- `duration_t(ms)`：基于录屏顶部系统时间 OCR。
- `duration_f(ms)`：基于抽帧帧号和采样 FPS，作为 OCR 失败时的回退。

本文档重点说明：模块划分、接口定义、逻辑模型、代码模型、部署模型。各模块内部详细设计见 `docs/概要设计.md`。

v2.0 作为后续演进基线，已验证 `08:10~09:35` 区间内两轮图片发送均可正确识别：

| 轮次 | T0 | T4 | duration_t(ms) | duration_f(ms) |
|------|----|----|----------------|----------------|
| 1 | `4:11:37.4 PM ~ 4:11:37.7 PM` | `4:11:39.2 PM ~ 4:11:39.4 PM` | 1750 | 1800 |
| 2 | `4:12:56.4 PM ~ 4:12:56.6 PM` | `4:12:58.3 PM ~ 4:12:58.5 PM` | 1900 | 1800 |

---

## 2. 模块划分

系统是一个离线视频分析脚本，核心入口为 `detect.py`。整体分为 6 个模块。

| 模块 | 主要代码 | 职责 |
|------|----------|------|
| 交互模块 | `main()`、`app.py`、`parse_time_to_seconds()` | 支持命令行和 GUI，确定视频、时间范围、输出目录 |
| 配置模块 | `config.yaml`、`_load_references()` | 加载视频路径、ROI、模板图片、输出目录 |
| 抽帧模块 | `extract_frames()` | 调用 FFmpeg，从视频指定时间段抽帧到内存 |
| 检测模块 | `detect_t0()`、`detect_t4()` | 识别 T0/T4 事件，是系统核心逻辑 |
| OCR 模块 | `read_timestamp()`、`parse_timestamp_to_ms()` | 读取关键帧顶部时间戳，并转换为毫秒 |
| 输出模块 | `_save_results()`、`Event` | 保存事件明细、汇总耗时和关键帧调试图 |

模块依赖关系：

```text
CLI / GUI
  -> 配置模块
  -> 抽帧模块
  -> 检测模块
       -> T0 检测
       -> T4 检测
       -> OCR 模块
  -> 输出模块
```

---

## 3. 接口定义

### 3.1 GUI 接口

桌面版入口为 `app.py`，打包后入口为 `dist/WhatsAppImageSendDetector.exe`。

界面能力：

| 控件 | 说明 |
|------|------|
| 视频文件 | 选择待分析视频，替代原来固定 `video.path` |
| start | 输入检测开始时间，格式同命令行 |
| end | 输入检测结束时间，格式同命令行 |
| 输出目录 | 选择分析结果输出根目录 |
| 运行日志 | 显示抽帧、T0/T4 检测、OCR 和输出目录信息 |

每次分析都会创建独立目录：

```text
<输出目录>/<视频名>_<运行时间>/
├── debug/
│   ├── round1_t0_before.jpg
│   ├── round1_t0_after.jpg
│   ├── round1_t4_before.jpg
│   └── round1_t4_after.jpg
├── result/
│   ├── results.csv
│   └── results_summary.csv
└── frames/
```

### 3.2 命令行接口

基础运行：

```powershell
py detect.py --start 08:12 --end 08:22
```

指定视频和输出目录：

```powershell
py detect.py --video D:\videos\demo.mp4 --start 08:12 --end 08:22 --output D:\TRAE_Agent\video\output
```

指定配置文件：

```powershell
py detect.py config.yaml --start 08:12 --end 08:22
```

参数说明：

| 参数 | 必填 | 说明 |
|------|------|------|
| `config.yaml` | 否 | 配置文件路径，不传时默认使用当前目录下的 `config.yaml` |
| `--start` | 是 | 检测起始时间，相对视频开始位置 |
| `--end` | 是 | 检测结束时间，相对视频开始位置 |
| `--video` | 否 | 指定待分析视频；不传时使用 `config.yaml` 中的 `video.path` |
| `--output` | 否 | 指定输出根目录；不传时使用 `config.yaml` 中的 `output.dir` |

时间格式支持：

| 格式 | 示例 | 含义 |
|------|------|------|
| `HH:MM:SS` | `00:08:12` | 第 8 分 12 秒 |
| `MM:SS` | `08:12` | 第 8 分 12 秒 |
| `SS` | `492` | 第 492 秒 |
| 小数秒 | `492.5` | 第 492.5 秒 |

### 3.3 配置接口

配置文件为 `config.yaml`，关键字段如下：

```yaml
video:
  path: D:/TRAE_Agent/video/Screen_Recording_20260603_160325.mp4
  fps: 23.8

sampling:
  fps: 5

references:
  roi_t0_before: D:/TRAE_Agent/video/references/roi_t0_before.jpg
  roi_t0_after: D:/TRAE_Agent/video/references/roi_t0_after.jpg
  gray_arrow: D:/TRAE_Agent/video/references/arrow_from_t4.jpg

t0:
  search_roi: [906, 2090, 180, 172]
  diff_threshold: 0.05

timestamp:
  roi: [320, 105, 400, 70]

output:
  dir: D:/TRAE_Agent/video/output
  frames_dir: D:/TRAE_Agent/video/output/frames
```

字段说明：

| 字段 | 说明 |
|------|------|
| `video.path` | 待分析录屏视频 |
| `sampling.fps` | 抽帧 FPS，默认 5 fps，即 200ms 一帧 |
| `references.roi_t0_before` | 发送按钮未点击态模板 |
| `references.roi_t0_after` | 发送按钮点击态模板 |
| `references.gray_arrow` | 发送完成后灰色箭头模板 |
| `t0.search_roi` | 发送按钮所在区域 |
| `t0.diff_threshold` | T0 前后帧 ROI 差异阈值 |
| `timestamp.roi` | 录屏顶部时间戳区域 |
| `output.dir` | 输出 CSV 和调试图目录 |

### 3.4 内部数据接口

核心事件结构为 `Event`：

```python
@dataclass
class Event:
    round_num: int
    event_type: str
    frame_index: int
    frame_file: str
    timestamp_str: str
    confidence: float
    details: str = ""
    before_ocr: str = ""
    after_ocr: str = ""
    before_frame: int = 0
    after_frame: int = 0
```

字段说明：

| 字段 | 说明 |
|------|------|
| `round_num` | 第几轮图片发送 |
| `event_type` | `T0` 或 `T4` |
| `frame_index` | 事件 after 帧索引，T4 超时时为 -1 |
| `timestamp_str` | `before_ocr ~ after_ocr` |
| `confidence` | 模板匹配或箭头匹配置信度 |
| `details` | 调试信息，如 diff、箭头分数、图片区域 |
| `before_frame/after_frame` | 事件发生前后相邻帧 |
| `before_ocr/after_ocr` | 前后帧 OCR 时间 |

### 3.5 输出接口

输出文件：

| 文件 | 说明 |
|------|------|
| `<run>/result/results.csv` | T0/T4 原始事件明细 |
| `<run>/result/results_summary.csv` | 按轮次聚合的耗时结果 |
| `<run>/debug/roundN_t0_before.jpg` | 第 N 轮 T0 前一帧 |
| `<run>/debug/roundN_t0_after.jpg` | 第 N 轮 T0 后一帧 |
| `<run>/debug/roundN_t4_before.jpg` | 第 N 轮 T4 前一帧 |
| `<run>/debug/roundN_t4_after.jpg` | 第 N 轮 T4 后一帧 |
| `<run>/debug/timestamp_debug.jpg` | OCR 预处理后的时间戳图 |

`results_summary.csv` 关键字段：

| 字段 | 说明 |
|------|------|
| `T0_before(OCR)` / `T0_after(OCR)` | T0 前后帧 OCR 时间 |
| `T4_before(OCR)` / `T4_after(OCR)` | T4 前后帧 OCR 时间 |
| `duration_t(ms)` | 基于 OCR 时间的耗时 |
| `duration_f(ms)` | 基于帧索引的耗时 |

---

## 4. 逻辑模型

### 4.1 主流程

```text
用户输入视频时间范围
  -> 加载 config.yaml
  -> 加载 T0/T4 参考模板
  -> FFmpeg 抽帧到内存
  -> 阶段 1：扫描所有 T0
  -> 阶段 2：逐个 T0 向后搜索 T4
  -> 读取 T0/T4 前后帧 OCR 时间
  -> 计算 duration_t / duration_f
  -> 写 results.csv / results_summary.csv
```

### 4.2 T0 检测逻辑

T0 识别的是“发送按钮从未点击态变为点击态”的跨帧变化。

输入：

- 当前帧 `frame[i]`
- 前一帧 `frame[i-1]`
- 发送按钮 ROI：`t0.search_roi`
- before 模板：`roi_t0_before.jpg`
- after 模板：`roi_t0_after.jpg`

算法：

```text
prev_before = match(frame[i-1].roi, roi_t0_before)
prev_after  = match(frame[i-1].roi, roi_t0_after)
curr_before = match(frame[i].roi,   roi_t0_before)
curr_after  = match(frame[i].roi,   roi_t0_after)

is_prev_before = prev_before > prev_after
is_curr_after  = curr_after  > curr_before
diff_score = mean(abs(frame[i].roi - frame[i-1].roi)) / 255
confidence = (prev_before + curr_after) / 2

T0 detected if:
  is_prev_before
  and is_curr_after
  and diff_score > t0.diff_threshold
  and confidence >= 0.5
  and 距离上次 T0 至少 10 帧
```

输出：

```text
T0_before = frame_index - 1
T0_after  = frame_index
T0_time   = avg(T0_before_ocr, T0_after_ocr)
```

设计要点：

- 用 before/after 相对模板匹配确认按钮状态切换。
- 用帧间差分排除静态相似帧。
- 用 2 秒冷却时间避免一次点击重复计数。

### 4.3 T4 检测逻辑

T4 识别的是“图片发送完成”。完成标志包括：图片已进入聊天区、中心转圈出现过、灰色箭头出现、中心转圈停止。

T4 状态机：

```text
WAIT_UI_SWITCH
  -> WAIT_IMAGE_LOAD
  -> WAIT_ARROW
  -> T4
```

#### WAIT_UI_SWITCH

T0 后已经延迟 0.5s。该状态会读取发送按钮 ROI 的相对匹配分数作为调试信息，但不再把 `after-before < 0.05` 作为硬门槛；部分过渡帧中按钮 ROI 会叠加到聊天界面，差值不可靠，因此检测会继续进入聊天区图片定位。

```text
after_score  = match(current_roi, roi_t0_after)
before_score = match(current_roi, roi_t0_before)
button_diff  = after_score - before_score

state = WAIT_IMAGE_LOAD
```

#### WAIT_IMAGE_LOAD

定位新发送图片，并确认图片中心出现过转圈动画。

```text
search_region = gray[int(height*0.15) : int(height*0.90), :]
edges = Canny(search_region, 50, 150)
contours = findContours(edges)

candidate image if:
  contour_area > frame_height * frame_width * 0.05
  and 0.3 < bounding_width / bounding_height < 3.0

center_score = max(gray(abs(center_curr - center_prev))) / 255
choose image candidate by:
  max(center_score, contour_area)

spinner_seen if:
  center_score > 0.1
```

#### WAIT_ARROW

在图片左侧动态区域搜索灰色箭头，同时判断中心转圈是否稳定消失。

箭头搜索区域：

```text
arrow_x_start = image_x - image_width * 0.40
arrow_x_end   = image_x - image_width * 0.02
arrow_y_start = image_y - image_height * 0.10
arrow_y_end   = image_y + image_height * 1.10
```

箭头判定：

```text
arrow_match_score = match(arrow_search_region, arrow_from_t4)

arrow_first_seen if:
  arrow_match_score > 0.8
  and 匹配区域颜色接近灰色
  and 不是粉色按钮
  and 不是白色背景
```

中心稳定判定：

```text
center_stable if:
  最近 3 帧 center_score 都 < 0.1
```

最终 T4 判定：

```text
T4 detected if:
  arrow_first_seen exists
  and arrow_match_score > 0.8
  and center_stable
```

输出：

```text
T4_before = arrow_first_seen_frame - 1
T4_after  = arrow_first_seen_frame
T4_time   = avg(T4_before_ocr, T4_after_ocr)
```

### 4.4 OCR 逻辑

OCR 用于读取关键帧顶部系统时间，不参与 T0/T4 视觉判定。

调用时机：

| 事件 | OCR 帧 |
|------|--------|
| T0 | T0 前后帧 |
| T4 | T4 前后帧 |

处理流程：

```text
裁剪 timestamp.roi
  -> 灰度化
  -> 3 倍放大
  -> Otsu 二值化
  -> 反转
  -> 查找字符轮廓
  -> 填充空心字符
  -> 反转为白底黑字
  -> Tesseract OCR
  -> 正则解析和修复
```

Tesseract 参数：

```text
PSM: 6, 7, 8, 13
whitelist: 0123456789:.APM + space
```

正则修复支持：

| 模式 | 解决问题 |
|------|----------|
| 标准格式 | `4:11:39.2 PM` |
| 冒号丢失 | `4:11239.2PM` |
| 噪声文本 | 文本中搜索完整时间 |
| 小时缺失 | `11:39.2 PM` |
| 秒/毫秒粘连 | `4:13:586.9PM` |
| 数字粘连 | `4514:286.2PM` |
| 极端修复 | `411392PM` |

OCR 成功后输出格式：

```text
H:MM:SS.M AM/PM
```

OCR 失败时：

- `before_ocr/after_ocr` 写 `N/A`。
- `duration_t(ms)` 写 `N/A`。
- 仍可使用 `duration_f(ms)`。

### 4.5 耗时计算

基于 OCR：

```text
duration_t = avg(T4_before_ms, T4_after_ms)
           - avg(T0_before_ms, T0_after_ms)
```

基于帧号：

```text
duration_f = (
  avg(T4_before_frame, T4_after_frame)
  - avg(T0_before_frame, T0_after_frame)
) * 1000 / sampling.fps
```

默认 `sampling.fps = 5`，所以帧时间粒度约为 200ms。

---

## 5. 代码模型

### 5.1 文件结构

```text
D:\TRAE_Agent\video\
├── detect.py
├── app.py
├── build_exe.bat
├── config.yaml
├── requirements.txt
├── docs/
│   └── architecture_v1.0.md
├── references/
│   ├── roi_t0_before.jpg
│   ├── roi_t0_after.jpg
│   ├── arrow_from_t4.jpg
│   └── readme.txt
└── output/
    └── <视频名>_<运行时间>/
        ├── debug/
        ├── result/
        └── frames/
```

### 5.2 核心类和函数

```text
Event
  -> 事件数据结构

WhatsAppDetector
  -> __init__()
  -> _load_references()
  -> extract_frames()
  -> detect_t0()
  -> detect_t4()
  -> read_timestamp()
  -> parse_timestamp_to_ms()
  -> _template_match()
  -> _is_center_stable()
  -> run()
  -> _save_results()

main()
  -> CLI 入口

app.py
  -> Tkinter GUI 入口
  -> 调用 WhatsAppDetector
```

函数职责：

| 函数 | 职责 |
|------|------|
| `parse_time_to_seconds()` | 将 `HH:MM:SS`、`MM:SS`、秒数转换为秒 |
| `WhatsAppDetector.__init__()` | 加载配置，初始化状态 |
| `_load_references()` | 加载 T0 before/after 模板和灰色箭头模板 |
| `extract_frames()` | 调用 FFmpeg 抽取指定时间段帧 |
| `detect_t0()` | 识别发送按钮点击事件 |
| `detect_t4()` | 通过状态机识别发送完成事件 |
| `read_timestamp()` | OCR 读取顶部系统时间 |
| `parse_timestamp_to_ms()` | 将 OCR 时间转换为毫秒 |
| `_template_match()` | OpenCV 模板匹配工具函数 |
| `_is_center_stable()` | 判断图片中心转圈是否停止 |
| `run()` | 编排两阶段检测流程 |
| `_save_results()` | 写 CSV 结果 |

### 5.3 运行时状态

T0 状态：

| 状态变量 | 说明 |
|----------|------|
| `_last_t0_frame` | 上一次 T0 帧号，用于冷却过滤 |
| `_round` | 当前检测轮次 |

T4 状态：

| 状态变量 | 说明 |
|----------|------|
| `_waiting_t4` | 当前是否正在等待 T4 |
| `_t4_state` | T4 状态机当前状态 |
| `_t4_img_rect` | 当前轮图片矩形区域 |
| `_t4_spinner_seen` | 是否看到过中心转圈 |
| `_t4_arrow_first_seen` | 灰色箭头首次出现帧 |
| `_center_history` | 图片中心差分历史 |
| `_t4_search_frames` | T4 搜索已用帧数 |
| `_t4_current_step` | 当前步进搜索阶段 |

### 5.4 主要代码流程

```text
run()
  frames = extract_frames()

  # 阶段 1：扫描所有 T0
  for frame in frames:
    t0 = detect_t0(frame, prev_frame)
    if t0:
      t0_events.append(t0)

  # 阶段 2：逐个 T0 搜索 T4
  for t0 in t0_events:
    初始化 T4 状态机
    for frame after t0:
      t4 = detect_t4(frame, prev_frame)
      if t4:
        保存 T4
        break
      if 搜索超过 10s:
        写 timeout
        break

  _save_results()
```

---

## 6. 部署模型

### 6.1 运行环境

```text
Windows 10/11
  -> Python 3.10+
  -> FFmpeg
  -> Tesseract-OCR
  -> Python packages
       -> opencv-python
       -> numpy
       -> pyyaml
       -> pytesseract
       -> pyinstaller
```

### 6.2 外部依赖

| 依赖 | 用途 | 要求 |
|------|------|------|
| Python | 运行检测脚本 | 3.10+ |
| FFmpeg | 视频抽帧 | 命令 `ffmpeg` 可在 PATH 中执行 |
| Tesseract-OCR | OCR 识别 | 默认路径 `C:\Program Files\Tesseract-OCR\tesseract.exe` |
| OpenCV | 图像处理 | `opencv-python` |
| NumPy | 数组运算 | `numpy` |
| PyYAML | 配置解析 | `pyyaml` |
| pytesseract | Python 调用 OCR | `pytesseract` |

安装 Python 依赖：

```powershell
pip install -r requirements.txt
```

生成 exe：

```powershell
.\build_exe.bat
```

输出：

```text
dist\WhatsAppImageSendDetector.exe
```

### 6.3 部署目录

```text
D:\TRAE_Agent\video\
  detect.py
  config.yaml
  requirements.txt
  references\
  output\
```

模板文件必须存在：

```text
references/roi_t0_before.jpg
references/roi_t0_after.jpg
references/arrow_from_t4.jpg
```

输出目录不存在时程序会自动创建。

### 6.4 运行边界

| 项目 | 当前设计 |
|------|----------|
| 执行方式 | 本地单进程、单线程、离线分析 |
| 输入 | 本地 MP4 录屏 |
| 输出 | 本地 CSV 和 JPG 调试图 |
| 网络 | 不依赖网络 |
| 并发 | 当前不并行处理多个视频 |
| 精度 | 默认 5 fps，帧粒度约 200ms |

### 6.5 换设备校准

换设备、分辨率、WhatsApp 版本或主题后，通常需要重新校准：

| 校准项 | 文件/配置 |
|--------|-----------|
| 视频路径 | `video.path` |
| 发送按钮 ROI | `t0.search_roi` |
| T0 before 模板 | `references/roi_t0_before.jpg` |
| T0 after 模板 | `references/roi_t0_after.jpg` |
| 灰色箭头模板 | `references/arrow_from_t4.jpg` |
| 时间戳 ROI | `timestamp.roi` |

---

## 7. 关键约束

1. T0/T4 都是跨帧事件，时间取前后帧中点。
2. OCR 只用于耗时计算，不影响视觉事件是否成立。
3. `duration_t(ms)` 优先参考；OCR 失败时使用 `duration_f(ms)`。
4. 默认 5 fps 下，单次结果不建议解读 100ms 以内差异。
5. 模板和 ROI 依赖录屏设备与 WhatsApp UI，换环境必须复核。

---

## 8. 后续演进

| 方向 | 目标 |
|------|------|
| 二次精抽 | T0/T4 粗定位后提高局部 FPS，提升时间精度 |
| 自动 ROI 校准 | 降低换设备后的人工配置成本 |
| OCR 平滑校验 | 过滤连续帧时间跳变和明显误识别 |
| 批量报告 | 生成均值、P50、P90、失败率等统计指标 |
| 回归样例 | 固化标注视频片段，防止算法改动引入退化 |

---

## 9. 版本历史

| 版本 | 日期 | 说明 |
|------|------|------|
| v2.0 | 2026-06-12 | 里程碑发布：GUI/exe、分辨率自适应、T4 稳健性增强、视频预读与时间范围校验。详见 `docs/RELEASE_v2.0.md`、`docs/CHANGELOG.md`。 |
| v2.0 开发基线 | 2026-06-11 | 批量多轮检测、步进 T4 搜索、双 CSV 输出、架构/概要设计文档。 |
| v1.0 | 2026-06-11 | 初始检测版本，完成 T0/T4/OCR 基础能力。Git 标签 `v1.0`。 |
