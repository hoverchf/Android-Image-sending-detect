标注样图说明（Qualcomm，1080×2364）

【输入 — 红框标注样图，需手动准备】
t0_before.jpg: 用户点击发送按钮前一帧，红框标注按钮位置
t0_after.jpg:  用户点击发送按钮后一帧，红框标注按钮位置
t4_after.jpg:  图片发送完成后，气泡左侧灰色 forward 箭头，红框标注箭头位置
t4_before.jpg: 箭头出现前参考帧，红框标注气泡位置（可选，写入 bubble_roi）

【输出 — 运行 calibrate_qualcomm.py 自动生成】
roi_t0_before.jpg: T0 发送按钮（点击前）模板
roi_t0_after.jpg:  T0 发送按钮（点击后）模板
arrow_from_t4.jpg: T4 灰色 forward 箭头模板

profile.yaml          - Qualcomm 平台参数（search_roi / arrow_roi / bubble_roi）
calibrate_report.json - 坐标与自检 matchTemplate 分数
calibrate_preview.jpg - t4_after 箭头裁剪预览（红框=标注，绿框=模板）
calibrate_preview_t4_before.jpg - t4_before 气泡框预览

标定命令:
  python calibrate_qualcomm.py --regenerate-roi
