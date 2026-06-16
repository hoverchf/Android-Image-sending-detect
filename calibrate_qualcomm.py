"""从 references/qualcomm 红框标注样图生成 Qualcomm 平台 profile 与箭头模板。

用法:
    python calibrate_qualcomm.py
    python calibrate_qualcomm.py --qual-dir references/qualcomm --regenerate-roi
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import yaml

from calibrate_mtk import (
    crop_arrow_template,
    crop_roi,
    detect_red_boxes,
    expand_search_roi,
    inset_box,
    load_qualcomm_search_roi,
    pick_t0_box,
    pick_t4_arrow_box,
    pick_t4_bubble_box,
    self_match_score,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_QUAL_DIR = ROOT / "references" / "qualcomm"

# 历史高通标定参考（1087×2364），用于推算 search_roi 边距
HIST_REF_FRAME_W = 1087
HIST_REF_T0_BOX = (906, 2090, 181, 173)


def _scale_box_x(box: tuple[int, int, int, int], fw: int) -> tuple[int, int, int, int]:
    sx = fw / HIST_REF_FRAME_W
    x, y, w, h = box
    return int(round(x * sx)), y, max(1, int(round(w * sx))), h


def write_readme(qual_dir: Path) -> None:
    readme = qual_dir / "readme.txt"
    readme.write_text(
        """标注样图说明（Qualcomm，1080×2364）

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
""",
        encoding="utf-8",
    )


def calibrate(qual_dir: Path, regenerate_roi: bool = False, border_inset: int = 3) -> dict:
    qual_dir = qual_dir.resolve()
    annotated = {
        "t0_before": qual_dir / "t0_before.jpg",
        "t0_after": qual_dir / "t0_after.jpg",
        "t4_after": qual_dir / "t4_after.jpg",
    }
    t4_before_path = qual_dir / "t4_before.jpg"
    for key, path in annotated.items():
        if not path.exists():
            raise FileNotFoundError(f"缺少标注样图: {path}")

    frames: dict[str, cv2.Mat] = {}
    boxes: dict[str, tuple[int, int, int, int]] = {}
    for key, path in annotated.items():
        image = cv2.imread(str(path))
        if image is None:
            raise FileNotFoundError(f"无法读取: {path}")
        frames[key] = image

    ref_frame = frames["t0_before"]
    fh, fw = ref_frame.shape[:2]

    boxes["t0_before"] = pick_t0_box(detect_red_boxes(frames["t0_before"]), fw, fh)
    boxes["t0_after"] = pick_t0_box(detect_red_boxes(frames["t0_after"]), fw, fh)
    boxes["t4_after"] = pick_t4_arrow_box(
        frames["t4_after"], detect_red_boxes(frames["t4_after"]), fh
    )
    if t4_before_path.exists():
        t4_before = cv2.imread(str(t4_before_path))
        if t4_before is None:
            raise FileNotFoundError(f"无法读取: {t4_before_path}")
        frames["t4_before"] = t4_before
        boxes["t4_before"] = pick_t4_bubble_box(
            detect_red_boxes(t4_before), fw, fh
        )

    ref_qual_box = _scale_box_x(HIST_REF_T0_BOX, fw)
    search_roi = expand_search_roi(
        boxes["t0_before"], fw, fh, load_qualcomm_search_roi(), ref_qual_box
    )

    roi_before_path = qual_dir / "roi_t0_before.jpg"
    roi_after_path = qual_dir / "roi_t0_after.jpg"
    arrow_path = qual_dir / "arrow_from_t4.jpg"
    qual_dir.mkdir(parents=True, exist_ok=True)

    if regenerate_roi or not roi_before_path.exists():
        cv2.imwrite(str(roi_before_path), crop_roi(
            frames["t0_before"], boxes["t0_before"], border_inset, strip_red=True
        ))
    if regenerate_roi or not roi_after_path.exists():
        cv2.imwrite(str(roi_after_path), crop_roi(
            frames["t0_after"], boxes["t0_after"], border_inset, strip_red=True
        ))

    arrow_crop = crop_arrow_template(
        frames["t4_after"],
        boxes["t4_after"],
        border_inset=max(border_inset, 2),
    )
    cv2.imwrite(str(arrow_path), arrow_crop)

    roi_before = cv2.imread(str(roi_before_path))
    roi_after = cv2.imread(str(roi_after_path))
    arrow_tpl = cv2.imread(str(arrow_path))

    report = {
        "platform": "qualcomm",
        "source_dir": str(qual_dir),
        "reference_frame": {"width": fw, "height": fh},
        "annotations": {k: list(v) for k, v in boxes.items()},
        "outputs": {
            "roi_t0_before": str(roi_before_path),
            "roi_t0_after": str(roi_after_path),
            "arrow_from_t4": str(arrow_path),
        },
        "template_sizes": {
            "roi_t0_before": list(roi_before.shape[1::-1]) if roi_before is not None else None,
            "roi_t0_after": list(roi_after.shape[1::-1]) if roi_after is not None else None,
            "arrow_from_t4": list(arrow_tpl.shape[1::-1]) if arrow_tpl is not None else None,
        },
        "t0_search_roi": search_roi,
        "validation": {
            "t0_before_self_match": self_match_score(frames["t0_before"], roi_before, boxes["t0_before"]),
            "t0_after_self_match": self_match_score(frames["t0_after"], roi_after, boxes["t0_after"]),
            "t4_arrow_self_match": self_match_score(frames["t4_after"], arrow_tpl, boxes["t4_after"]),
        },
    }

    profile = {
        "platform": "qualcomm",
        "label": f"Qualcomm ({fw}×{fh})",
        "reference_frame": report["reference_frame"],
        "references": {
            "roi_t0_before": "references/qualcomm/roi_t0_before.jpg",
            "roi_t0_after": "references/qualcomm/roi_t0_after.jpg",
            "gray_arrow": "references/qualcomm/arrow_from_t4.jpg",
        },
        "t0": {
            "search_roi": search_roi,
            "template_threshold": 0.6,
            "diff_threshold": 0.05,
        },
        "t4": {
            "arrow_roi": list(boxes["t4_after"]),
            "arrow_match_threshold": 0.55,
            "ssim_threshold": 0.10,
            "confirm_frames": 3,
        },
        "timestamp": {
            "roi": [320, 105, 400, 70],
            "format": "HH:MM:SS:MS",
        },
        "notes": [
            "由 calibrate_qualcomm.py 从红框标注样图自动生成",
            "T4 检测逻辑见 platforms/qualcomm.py（气泡区箭头 + 转圈稳定）",
            "t4_before.jpg 红框为气泡参考，写入 bubble_roi",
        ],
    }
    if "t4_before" in boxes:
        profile["t4"]["bubble_roi"] = list(boxes["t4_before"])

    profile_path = qual_dir / "profile.yaml"
    with open(profile_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(profile, f, allow_unicode=True, sort_keys=False)

    preview_path = qual_dir / "calibrate_preview.jpg"
    preview = frames["t4_after"].copy()
    ax, ay, aw, ah = boxes["t4_after"]
    cv2.rectangle(preview, (ax, ay), (ax + aw, ay + ah), (0, 0, 255), 2)
    ah_tpl, aw_tpl = arrow_crop.shape[:2]
    margin = 12
    x1 = max(0, ax - margin)
    y1 = max(0, ay - margin)
    region = frames["t4_after"][y1:min(fh, ay + ah + margin), x1:min(fw, ax + aw + margin)]
    match_res = cv2.matchTemplate(region, arrow_crop, cv2.TM_CCOEFF_NORMED)
    _, _, _, max_loc = cv2.minMaxLoc(match_res)
    tx, ty = x1 + max_loc[0], y1 + max_loc[1]
    cv2.rectangle(preview, (tx, ty), (tx + aw_tpl, ty + ah_tpl), (0, 255, 0), 2)
    cv2.imwrite(str(preview_path), preview)
    report["outputs"]["calibrate_preview"] = str(preview_path)

    if "t4_before" in frames and "t4_before" in boxes:
        bubble_preview_path = qual_dir / "calibrate_preview_t4_before.jpg"
        bubble_preview = frames["t4_before"].copy()
        bx, by, bw, bh = boxes["t4_before"]
        cv2.rectangle(bubble_preview, (bx, by), (bx + bw, by + bh), (0, 0, 255), 2)
        cv2.imwrite(str(bubble_preview_path), bubble_preview)
        report["outputs"]["calibrate_preview_t4_before"] = str(bubble_preview_path)

    report_path = qual_dir / "calibrate_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    write_readme(qual_dir)
    return report


def main():
    parser = argparse.ArgumentParser(description="Qualcomm 平台参考图标定")
    parser.add_argument("--qual-dir", type=Path, default=DEFAULT_QUAL_DIR)
    parser.add_argument("--regenerate-roi", action="store_true", help="强制从红框重裁 T0 ROI")
    parser.add_argument("--border-inset", type=int, default=3, help="红框向内收缩像素")
    args = parser.parse_args()

    report = calibrate(args.qual_dir, regenerate_roi=args.regenerate_roi, border_inset=args.border_inset)
    print("[Qualcomm 标定完成]")
    print(f"  参考帧: {report['reference_frame']['width']}x{report['reference_frame']['height']}")
    print(f"  T0 search_roi: {report['t0_search_roi']}")
    print(f"  模板尺寸: {report['template_sizes']}")
    print("  自检 matchTemplate 分数:")
    for key, score in report["validation"].items():
        print(f"    {key}: {score:.3f}")
    print(f"  输出: {args.qual_dir / 'profile.yaml'}")


if __name__ == "__main__":
    main()
