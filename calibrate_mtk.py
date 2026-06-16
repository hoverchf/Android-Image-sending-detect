"""从 references/mtk 红框标注样图生成 MTK 平台 profile 与箭头模板。

用法:
    python calibrate_mtk.py
    python calibrate_mtk.py --mtk-dir references/mtk --regenerate-roi
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
import yaml

DEFAULT_MTK_DIR = Path(__file__).resolve().parent / "references" / "mtk"
QUALCOMM_CONFIG = Path(__file__).resolve().parent / "config.yaml"


def _find_colored_boxes(
    image: np.ndarray,
    lower: tuple[int, int, int],
    upper: tuple[int, int, int],
) -> list[tuple[int, int, int, int]]:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, lower, upper)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int, int]] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = w * h
        if area >= 500 and w >= 20 and h >= 20:
            boxes.append((x, y, w, h, area))
    boxes.sort(key=lambda item: item[4], reverse=True)
    return [item[:4] for item in boxes]


def detect_blue_boxes(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    """检测标注用蓝色矩形框，返回 (x, y, w, h) 列表，按面积降序。"""
    return _find_colored_boxes(image, (90, 80, 80), (130, 255, 255))


def detect_red_boxes(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    """检测高通样图上的红色标注框。"""
    lower1 = np.array([0, 80, 80])
    upper1 = np.array([10, 255, 255])
    lower2 = np.array([170, 80, 80])
    upper2 = np.array([180, 255, 255])
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, lower1, upper1) | cv2.inRange(hsv, lower2, upper2)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int, int]] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = w * h
        if area >= 500 and w >= 20 and h >= 20:
            boxes.append((x, y, w, h, area))
    boxes.sort(key=lambda item: item[4], reverse=True)
    return [item[:4] for item in boxes]


def _inner_mean_bgr(frame: np.ndarray, box: tuple[int, int, int, int], inset: int = 4) -> tuple[float, float, float]:
    fh, fw = frame.shape[:2]
    x, y, w, h = inset_box(*box, inset, fw, fh)
    patch = frame[y:y + h, x:x + w]
    if patch.size == 0:
        return 0.0, 0.0, 0.0
    mean = cv2.mean(patch)[:3]
    return float(mean[0]), float(mean[1]), float(mean[2])


def pick_t0_box(boxes: list[tuple[int, int, int, int]], fw: int, fh: int) -> tuple[int, int, int, int]:
    """发送按钮在右下角，排除聊天区误检蓝块。"""
    candidates = [
        box for box in boxes
        if box[0] + box[2] > fw * 0.72 and box[1] + box[3] > fh * 0.82
    ]
    if not candidates:
        candidates = boxes
    return max(candidates, key=lambda item: item[2] * item[3])


def pick_t4_bubble_box(
    boxes: list[tuple[int, int, int, int]], fw: int, fh: int,
) -> tuple[int, int, int, int]:
    """t4_before 红框标注聊天气泡区域。"""
    candidates = [
        box for box in boxes
        if fh * 0.30 < box[1] < fh * 0.88 and box[2] * box[3] > fw * fh * 0.01
    ]
    if not candidates:
        candidates = boxes
    return max(candidates, key=lambda item: item[2] * item[3])


def pick_t4_arrow_box(
    frame: np.ndarray,
    boxes: list[tuple[int, int, int, int]],
    fh: int,
) -> tuple[int, int, int, int]:
    """forward 箭头在聊天气泡左侧；排除蓝色衣物等大蓝块误检。"""
    candidates: list[tuple[tuple[int, int, int, int], float]] = []
    for box in boxes:
        x, y, w, h = box
        if y < fh * 0.40 or y + h > fh * 0.92:
            continue
        b, g, r = _inner_mean_bgr(frame, box)
        # 箭头为灰底白 icon，蓝色衣物 B 明显高于 R/G
        if b > r + 18 and b > g + 12:
            continue
        gray_score = 255.0 - abs(r - g) - abs(g - b) * 0.5
        y_score = (y / max(fh, 1)) * 40.0
        candidates.append((box, gray_score + y_score + min(w, h)))

    if not candidates:
        raise ValueError("未找到合理的 T4 箭头红框（请检查 t4_after.jpg 标注）")
    return max(candidates, key=lambda item: item[1])[0]


def inset_box(x: int, y: int, w: int, h: int, inset: int, fw: int, fh: int) -> tuple[int, int, int, int]:
    """去掉标注框描边，向内收缩。"""
    x2 = min(fw, x + w)
    y2 = min(fh, y + h)
    x = min(max(0, x + inset), fw - 1)
    y = min(max(0, y + inset), fh - 1)
    x2 = max(x + 1, min(fw, x2 - inset))
    y2 = max(y + 1, min(fh, y2 - inset))
    return x, y, x2 - x, y2 - y


def expand_search_roi(box: tuple[int, int, int, int], fw: int, fh: int,
                      ref_search: list[int], ref_box: tuple[int, int, int, int]) -> list[int]:
    """按高通标定中 search_roi 相对蓝框的边距比例，推算 MTK search_roi。"""
    bx, by, bw, bh = box
    rx, ry, rw, rh = ref_box
    ref_cfg = [906, 2090, 180, 172]
    if ref_search and len(ref_search) == 4:
        ref_cfg = ref_search
    sx, sy, sw, sh = ref_cfg
    left = max(0, bx - (sx - rx))
    top = max(0, by - (sy - ry))
    right = min(fw, bx + bw + ((sx + sw) - (rx + rw)))
    bottom = min(fh, by + bh + ((sy + sh) - (ry + rh)))
    return [left, top, right - left, bottom - top]


def _is_annotation_bleed_pixel(b: int, g: int, r: int) -> bool:
    """标注红框抗锯齿渗色：高 R、R 明显高于 G/B（HSV 饱和红检测会漏掉）。"""
    if r < 165:
        return False
    if r - g >= 6 and r - b >= 6:
        return True
    if r > 200 and r - g >= 4 and r - b >= 4:
        return True
    return False


def _annotation_bleed_mask(patch: np.ndarray) -> np.ndarray:
    """标注红框及渗色：需明显 R 偏高（避免误伤暖色背景）。"""
    b, g, r = cv2.split(patch)
    ri, gi, bi = r.astype(np.int16), g.astype(np.int16), b.astype(np.int16)
    hsv_mask = _red_mask_bgr(patch) > 0
    # 抗锯齿红框渗色典型值如 (224,231,246)：R-G≈15
    bgr_mask = (ri - gi >= 10) & (ri - bi >= 10) & (r >= 200)
    bgr_mask |= (ri - gi >= 8) & (ri - bi >= 8) & (r >= 230)
    return hsv_mask | bgr_mask


def _edge_bleed_ratio(band: np.ndarray) -> float:
    if band.size == 0:
        return 0.0
    return float(np.mean(_annotation_bleed_mask(band)))


def strip_red_top_bottom(crop: np.ndarray, max_passes: int = 16, edge_ratio_thresh: float = 0.01) -> np.ndarray:
    """仅去掉上下边的标注红框（不裁左右列，避免圆形图标左侧被误裁）。"""
    if crop is None or crop.size == 0:
        return crop
    img = crop
    for _ in range(max_passes):
        h, w = img.shape[:2]
        if h <= 12:
            break
        trimmed = False
        if _edge_bleed_ratio(img[0:1, :, :]) > edge_ratio_thresh:
            img = img[1:, :, :]
            trimmed = True
        h, w = img.shape[:2]
        if _edge_bleed_ratio(img[h - 1:h, :, :]) > edge_ratio_thresh:
            img = img[:h - 1, :, :]
            trimmed = True
        if not trimmed:
            break

    for _ in range(6):
        h, w = img.shape[:2]
        if h <= 12:
            break
        trimmed = False

        def _warm_row(band: np.ndarray) -> bool:
            pixels = band.reshape(-1, 3)
            mr = float(pixels[:, 2].mean())
            mg = float(pixels[:, 1].mean())
            mb = float(pixels[:, 0].mean())
            return mr > 224 and (mr - mg) >= 2.5 and (mr - mb) >= 2.5

        if _warm_row(img[0:1, :, :]):
            img = img[1:, :, :]
            trimmed = True
        h, w = img.shape[:2]
        if _warm_row(img[h - 1:h, :, :]):
            img = img[:h - 1, :, :]
            trimmed = True
        if not trimmed:
            break
    return img


def strip_red_annotation_border(crop: np.ndarray, max_passes: int = 24) -> np.ndarray:
    """裁切后逐行/逐列去掉标注红框及抗锯齿渗色（仅依据渗色像素，避免过度裁剪）。"""
    if crop is None or crop.size == 0:
        return crop
    img = crop
    edge_ratio_thresh = 0.01

    for _ in range(max_passes):
        h, w = img.shape[:2]
        if h <= 10 or w <= 10:
            break
        trimmed = False

        if _edge_bleed_ratio(img[0:1, :, :]) > edge_ratio_thresh:
            img = img[1:, :, :]
            trimmed = True

        h, w = img.shape[:2]
        if h <= 10 or w <= 10:
            break
        if _edge_bleed_ratio(img[h - 1:h, :, :]) > edge_ratio_thresh:
            img = img[:h - 1, :, :]
            trimmed = True

        h, w = img.shape[:2]
        if h <= 10 or w <= 10:
            break
        if _edge_bleed_ratio(img[:, 0:1, :]) > edge_ratio_thresh:
            img = img[:, 1:, :]
            trimmed = True

        h, w = img.shape[:2]
        if h <= 10 or w <= 10:
            break
        if _edge_bleed_ratio(img[:, w - 1:w, :]) > edge_ratio_thresh:
            img = img[:, :w - 1, :]
            trimmed = True

        if not trimmed:
            break

    # 最外圈暖色渗色：R 略高于 G/B（标注抗锯齿最后一层）
    for _ in range(8):
        h, w = img.shape[:2]
        if h <= 12 or w <= 12:
            break
        trimmed = False

        def _warm_edge(band: np.ndarray) -> bool:
            pixels = band.reshape(-1, 3)
            mr = float(pixels[:, 2].mean())
            mg = float(pixels[:, 1].mean())
            mb = float(pixels[:, 0].mean())
            return mr > 224 and (mr - mg) >= 2.5 and (mr - mb) >= 2.5

        if _warm_edge(img[0:1, :, :]):
            img = img[1:, :, :]
            trimmed = True
        h, w = img.shape[:2]
        if _warm_edge(img[h - 1:h, :, :]):
            img = img[:h - 1, :, :]
            trimmed = True
        h, w = img.shape[:2]
        if _warm_edge(img[:, 0:1, :]):
            img = img[:, 1:, :]
            trimmed = True
        h, w = img.shape[:2]
        if _warm_edge(img[:, w - 1:w, :]):
            img = img[:, :w - 1, :]
            trimmed = True
        if not trimmed:
            break
    return img


def _red_mask_bgr(patch: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    lower1 = np.array([0, 80, 80])
    upper1 = np.array([10, 255, 255])
    lower2 = np.array([170, 80, 80])
    upper2 = np.array([180, 255, 255])
    return cv2.inRange(hsv, lower1, upper1) | cv2.inRange(hsv, lower2, upper2)


def _content_mask_without_annotation(patch: np.ndarray) -> np.ndarray:
    """箭头/icon 区域：排除标注红框及抗锯齿渗色。"""
    red = _red_mask_bgr(patch) > 0
    bleed = _annotation_bleed_mask(patch)
    warm = (
        (patch[:, :, 2].astype(np.int16) - patch[:, :, 1].astype(np.int16) >= 6)
        & (patch[:, :, 2].astype(np.int16) - patch[:, :, 0].astype(np.int16) >= 6)
        & (patch[:, :, 2] >= 200)
    )
    bad = red | bleed | warm
    return ~bad


def crop_arrow_template(
    frame: np.ndarray,
    box: tuple[int, int, int, int],
    border_inset: int = 2,
) -> np.ndarray:
    """从 t4_after 红框标注裁剪箭头模板，去掉红框及渗色。"""
    fh, fw = frame.shape[:2]
    x, y, w, h = inset_box(*box, border_inset, fw, fh)
    patch = frame[y:y + h, x:x + w].copy()
    if patch.size == 0:
        raise ValueError("箭头裁剪区域为空")

    content_bool = _content_mask_without_annotation(patch)
    coords = cv2.findNonZero(content_bool.astype(np.uint8))
    if coords is None:
        return neutralize_bleed_border(strip_red_annotation_border(patch), border=2)
    cx, cy, cw, ch = cv2.boundingRect(coords)

    crop = patch[cy:cy + ch, cx:cx + cw].copy()
    crop = strip_red_top_bottom(crop, max_passes=12)
    crop = neutralize_bleed_border(crop, border=3)
    # 左右仅在有明显整列渗色时裁 1 列
    for _ in range(2):
        h, w = crop.shape[:2]
        if w <= 24:
            break
        trimmed = False
        if _edge_bleed_ratio(crop[:, 0:1, :]) > 0.15:
            crop = crop[:, 1:, :]
            trimmed = True
        h, w = crop.shape[:2]
        if _edge_bleed_ratio(crop[:, w - 1:w, :]) > 0.15:
            crop = crop[:, :w - 1, :]
            trimmed = True
        if not trimmed:
            break
    return crop


def neutralize_bleed_border(crop: np.ndarray, border: int = 2) -> np.ndarray:
    """保留模板尺寸：将外圈渗色像素替换为内侧邻居颜色。"""
    if crop is None or crop.size == 0:
        return crop
    out = crop.copy()
    h, w = out.shape[:2]
    if h < 5 or w < 5:
        return out

    def _needs_fix(b: int, g: int, r: int) -> bool:
        if _is_annotation_bleed_pixel(b, g, r):
            return True
        return r > 218 and (r - g) >= 2 and (r - b) >= 2

    for _ in range(border):
        y1, y2 = _, h - 1 - _
        x1, x2 = _, w - 1 - _
        for x in range(w):
            for y in (y1, y2):
                b, g, r = (int(v) for v in out[y, x])
                if _needs_fix(b, g, r):
                    sy = min(max(y + (1 if y == y1 else -1), 1), h - 2)
                    sx = min(max(x, 1), w - 2)
                    out[y, x] = out[sy, sx]
        for y in range(y1 + 1, y2):
            for x in (x1, x2):
                b, g, r = (int(v) for v in out[y, x])
                if _needs_fix(b, g, r):
                    sx = min(max(x + (1 if x == x1 else -1), 1), w - 2)
                    sy = min(max(y, 1), h - 2)
                    out[y, x] = out[sy, sx]
    return out


def crop_roi(
    frame: np.ndarray,
    box: tuple[int, int, int, int],
    inset: int = 3,
    strip_red: bool = True,
    neutralize_border: bool = False,
) -> np.ndarray:
    fh, fw = frame.shape[:2]
    x, y, w, h = inset_box(*box, inset, fw, fh)
    crop = frame[y:y + h, x:x + w].copy()
    if strip_red:
        crop = strip_red_annotation_border(crop)
    if neutralize_border:
        crop = neutralize_bleed_border(crop, border=2)
    return crop


def self_match_score(
    frame: np.ndarray,
    template: np.ndarray,
    box: tuple[int, int, int, int],
    margin: int = 12,
) -> float:
    fh, fw = frame.shape[:2]
    x, y, w, h = box
    x1 = max(0, x - margin)
    y1 = max(0, y - margin)
    x2 = min(fw, x + w + margin)
    y2 = min(fh, y + h + margin)
    region = frame[y1:y2, x1:x2]
    th, tw = template.shape[:2]
    if region.shape[0] < th or region.shape[1] < tw:
        return 0.0
    result = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
    return float(result.max())


def load_qualcomm_search_roi() -> list[int]:
    if not QUALCOMM_CONFIG.exists():
        return [906, 2090, 180, 172]
    with open(QUALCOMM_CONFIG, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    return list(cfg.get("t0", {}).get("search_roi") or [906, 2090, 180, 172])


def calibrate(mtk_dir: Path, regenerate_roi: bool = False, border_inset: int = 3) -> dict:
    mtk_dir = mtk_dir.resolve()
    annotated = {
        "t0_before": mtk_dir / "t0_before.jpg",
        "t0_after": mtk_dir / "t0_after.jpg",
        "t4_after": mtk_dir / "t4_after.jpg",
    }
    t4_before_path = mtk_dir / "t4_before.jpg"
    for key, path in annotated.items():
        if not path.exists():
            raise FileNotFoundError(f"缺少标注样图: {path}")

    frames: dict[str, np.ndarray] = {}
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

    qualcomm_ref = cv2.imread(str(Path(__file__).resolve().parent / "references" / "T0_before.jpg"))
    if qualcomm_ref is None:
        qualcomm_ref = cv2.imread(str(Path(__file__).resolve().parent / "references" / "t0_before.jpg"))
    if qualcomm_ref is not None:
        q_fw = qualcomm_ref.shape[1]
        q_fh = qualcomm_ref.shape[0]
        red_boxes = detect_red_boxes(qualcomm_ref)
        ref_qual_box = pick_t0_box(red_boxes, q_fw, q_fh)
    else:
        ref_qual_box = (906, 2090, 181, 173)

    roi_before_path = mtk_dir / "roi_t0_before.jpg"
    roi_after_path = mtk_dir / "roi_t0_after.jpg"
    arrow_path = mtk_dir / "arrow_from_t4.jpg"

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

    search_roi = expand_search_roi(
        boxes["t0_before"], fw, fh, load_qualcomm_search_roi(), ref_qual_box
    )

    roi_before = cv2.imread(str(roi_before_path))
    roi_after = cv2.imread(str(roi_after_path))
    arrow_tpl = cv2.imread(str(arrow_path))

    report = {
        "platform": "mtk",
        "source_dir": str(mtk_dir),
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
        "platform": "mtk",
        "label": "MTK / VIVO Y51 (721x1564)",
        "reference_frame": report["reference_frame"],
        "references": {
            "roi_t0_before": "references/mtk/roi_t0_before.jpg",
            "roi_t0_after": "references/mtk/roi_t0_after.jpg",
            "gray_arrow": "references/mtk/arrow_from_t4.jpg",
        },
        "t0": {
            "search_roi": search_roi,
            "template_threshold": 0.6,
            "diff_threshold": 0.05,
        },
        "t4": {
            "arrow_roi": list(boxes["t4_after"]),
            "arrow_match_threshold": 0.50,
        },
        "notes": [
            "由 calibrate_mtk.py 从红框标注样图自动生成",
            "t4_before.jpg 红框为气泡参考，写入 bubble_roi",
        ],
    }
    if "t4_before" in boxes:
        profile["t4"]["bubble_roi"] = list(boxes["t4_before"])
    profile_path = mtk_dir / "profile.yaml"
    with open(profile_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(profile, f, allow_unicode=True, sort_keys=False)

    preview_path = mtk_dir / "calibrate_preview.jpg"
    preview = frames["t4_after"].copy()
    ax, ay, aw, ah = boxes["t4_after"]
    cv2.rectangle(preview, (ax, ay), (ax + aw, ay + ah), (0, 0, 255), 2)
    ah_tpl, aw_tpl = arrow_crop.shape[:2]
    # 在 t4_after 上反查模板左上角（与 self_match 区域一致）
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
        bubble_preview_path = mtk_dir / "calibrate_preview_t4_before.jpg"
        bubble_preview = frames["t4_before"].copy()
        bx, by, bw, bh = boxes["t4_before"]
        cv2.rectangle(bubble_preview, (bx, by), (bx + bw, by + bh), (0, 0, 255), 2)
        cv2.imwrite(str(bubble_preview_path), bubble_preview)
        report["outputs"]["calibrate_preview_t4_before"] = str(bubble_preview_path)

    report_path = mtk_dir / "calibrate_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    return report


def main():
    parser = argparse.ArgumentParser(description="MTK 平台参考图标定")
    parser.add_argument("--mtk-dir", type=Path, default=DEFAULT_MTK_DIR)
    parser.add_argument("--regenerate-roi", action="store_true", help="强制从红框重裁 T0 ROI")
    parser.add_argument("--border-inset", type=int, default=3, help="红框向内收缩像素")
    args = parser.parse_args()

    report = calibrate(args.mtk_dir, regenerate_roi=args.regenerate_roi, border_inset=args.border_inset)
    print("[MTK 标定完成]")
    print(f"  参考帧: {report['reference_frame']['width']}x{report['reference_frame']['height']}")
    print(f"  T0 search_roi: {report['t0_search_roi']}")
    print(f"  模板尺寸: {report['template_sizes']}")
    print("  自检 matchTemplate 分数:")
    for key, score in report["validation"].items():
        print(f"    {key}: {score:.3f}")
    print(f"  输出: {args.mtk_dir / 'profile.yaml'}")


if __name__ == "__main__":
    main()
