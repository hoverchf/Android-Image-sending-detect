"""Qualcomm (1080×2364) 平台 T4 检测逻辑 — 与 MTK 完全独立，可单独标定。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import cv2
import numpy as np

if TYPE_CHECKING:
    from detect import WhatsAppDetector


class QualcommPlatformEngine:
    """Qualcomm v2.9 保守版：气泡区箭头 + 转圈稳定；修正底部错位 img_rect。"""

    ARROW_MATCH_THRESHOLD = 0.70
    SUSPICIOUS_ARROW_MIN = 0.75
    T4_SEARCH_STEPS = [6, 4, 6, 4]

    def __init__(self, detector: 'WhatsAppDetector'):
        self.det = detector

    def t4_search_step_sizes(self) -> list[int]:
        return list(self.T4_SEARCH_STEPS)

    def arrow_match_threshold(self) -> float:
        return self.ARROW_MATCH_THRESHOLD

    def should_skip_t4_search(self, t0_event) -> bool:
        return False

    def estimate_bubble_rect_from_spinner(
        self, spinner_info, y_start: int, y_end: int, fh: int, fw: int,
    ) -> Optional[tuple]:
        if spinner_info is None:
            return None
        scx, scy, _ = spinner_info
        est_w = min(int(fw * 0.64), fw)
        est_h = min(int(est_w * 0.72), int(fh * 0.39))
        eix = max(0, min(scx - int(est_w * 0.35), fw - est_w))
        eiy = max(y_start, min(scy - int(est_h * 0.88), y_end - est_h))
        return (eix, eiy, est_w, est_h)

    def img_rect_is_bottom_misaligned(
        self, img_rect, spinner_info, fh: int, fw: int,
    ) -> bool:
        if img_rect is None or spinner_info is None:
            return False
        ix, iy, iw, ih = img_rect
        _, scy, _ = spinner_info
        if iy > fh * 0.54:
            return True
        if iw > int(fw * 0.66) and ih < int(fh * 0.28):
            return True
        if scy > iy + int(ih * 0.62):
            return True
        return False

    def try_fallback_image_rect(
        self, frame, prev_frame, wait_frames: int, fh: int, fw: int,
    ):
        if frame is None or wait_frames < 14:
            return None
        spinner = getattr(self.det, '_t4_spinner_pos', None)
        y_start, y_end = self.det._chat_search_bounds(fh)
        rect = self.estimate_bubble_rect_from_spinner(spinner, y_start, y_end, fh, fw)
        if rect is None:
            return None
        bubble = self.det._measure_bubble_arrow_match(frame, *rect, fh, fw)
        if bubble >= 0.30:
            return rect
        return None

    def _realign_img_rect_from_spinner(self, fh: int, fw: int) -> None:
        spinner = getattr(self.det, '_t4_spinner_pos', None)
        img_rect = getattr(self.det, '_t4_img_rect', None)
        if spinner is None or img_rect is None:
            return
        if not self.img_rect_is_bottom_misaligned(img_rect, spinner, fh, fw):
            _, scy, _ = spinner
            iy, ih = img_rect[1], img_rect[3]
            if abs((iy + ih // 2) - scy) <= int(fh * 0.15):
                return
        y_start, y_end = self.det._chat_search_bounds(fh)
        estimated = self.estimate_bubble_rect_from_spinner(
            spinner, y_start, y_end, fh, fw,
        )
        if estimated is None or estimated == img_rect:
            return
        if len(getattr(self.det, '_diff_history', [])) <= 30:
            print(f"    [T4] spinner 对齐 img_rect {img_rect} -> {estimated}")
        self.det._t4_img_rect = estimated

    def should_advance_to_wait_arrow(
        self, frame, prev_frame, frame_index: int, fh: int, fw: int,
    ) -> bool:
        if not getattr(self.det, '_t4_image_found', False) or frame is None:
            return False
        if getattr(self.det, '_t4_spinner_seen', False):
            self._realign_img_rect_from_spinner(fh, fw)
            return True
        img_rect = getattr(self.det, '_t4_img_rect', None)
        if img_rect is None:
            return False
        ix, iy, iw, ih = img_rect
        bubble = self.det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        return bubble >= 0.38

    def find_green_loading_spinner(
        self, frame, y_start: int, y_end: int, prev_frame=None, region_rect=None,
    ):
        """loading 圈：白心比例须在 0.06~0.35。"""
        roi = frame[y_start:y_end, :]
        if roi.size == 0:
            return None

        fh, fw = frame.shape[:2]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (35, 18, 70), (95, 255, 255))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
        blur = cv2.GaussianBlur(mask, (9, 9), 2)

        circles = cv2.HoughCircles(
            blur, cv2.HOUGH_GRADIENT, dp=1.2, minDist=60,
            param1=40, param2=15, minRadius=20, maxRadius=75,
        )

        best = None
        best_score = -1.0
        if circles is not None:
            for x, y, r in circles[0]:
                cx, cy_abs, radius = int(x), int(y) + y_start, int(r)
                if radius < 28 or radius > 75:
                    continue
                if cy_abs < y_start + (y_end - y_start) * 0.15:
                    continue
                if cx < int(fw * 0.22) or cx > int(fw * 0.72):
                    continue
                if cy_abs > fh * 0.83:
                    continue
                if cx > int(fw * 0.78) and cy_abs > fh * 0.75:
                    continue
                if not self.det._point_in_rect(cx, cy_abs, region_rect):
                    continue

                motion = self.det._spinner_motion_score(frame, prev_frame, cx, cy_abs, radius)

                cr = max(radius // 2, 8)
                cy1, cy2 = max(0, cy_abs - cr), min(fh, cy_abs + cr)
                cx1, cx2 = max(0, cx - cr), min(fw, cx + cr)
                center_roi = frame[cy1:cy2, cx1:cx2]
                white_ratio = 0.0
                if center_roi.size > 0:
                    white_ratio = float(np.mean(cv2.cvtColor(center_roi, cv2.COLOR_BGR2GRAY) > 200))
                if white_ratio < 0.06 or white_ratio > 0.35:
                    continue

                y_norm = (cy_abs - y_start) / max(y_end - y_start, 1)
                if y_norm < 0.30:
                    continue

                radius_bonus = 1.0 if 30 <= radius <= 60 else 0.3
                score = (cy_abs / max(y_end, 1)) * 3.0 + motion * 2.0 + white_ratio * 2.0 + radius_bonus
                if score > best_score:
                    best_score = score
                    best = (cx, cy_abs, radius)

        return best

    def normalize_img_rect(
        self, img_rect, spinner_info, frame, prev_frame,
        y_start: int, y_end: int, fh: int, fw: int,
    ):
        if img_rect is None:
            return img_rect
        if self.img_rect_is_bottom_misaligned(img_rect, spinner_info, fh, fw):
            estimated = self.estimate_bubble_rect_from_spinner(
                spinner_info, y_start, y_end, fh, fw
            )
            if estimated is not None:
                return estimated
        ix, iy, iw, ih = img_rect
        if spinner_info is not None:
            _, scy, _ = spinner_info
            oversized = iy < fh * 0.25 or iy < scy - ih * 0.55
        else:
            oversized = iy < fh * 0.25 and ih > fh * 0.35
        if not oversized:
            return img_rect

        canny_rect, score = self.det._find_image_rect_canny(
            frame, prev_frame, y_start, y_end, fh, fw
        )
        if canny_rect is not None and score > 0.1:
            cy = canny_rect[1] + canny_rect[3] // 2
            if spinner_info is None or cy >= spinner_info[1] - 100:
                return canny_rect

        if spinner_info is not None:
            estimated = self.estimate_bubble_rect_from_spinner(
                spinner_info, y_start, y_end, fh, fw
            )
            if estimated is not None:
                return estimated
        return img_rect

    def arrow_search_bounds(
        self, ix: int, iy: int, iw: int, ih: int, fh: int, fw: int,
    ) -> tuple[int, int, int, int]:
        """气泡左缘 + 上沿（forward 箭头常略高于气泡顶）。"""
        x_start = max(0, ix - int(iw * 0.45))
        x_end = max(x_start + 20, ix - int(iw * 0.02))
        if ix < fw * 0.22:
            x_end = max(x_end, min(fw, ix + int(iw * 0.15)))
        y_start = max(0, iy - int(ih * 0.20))
        y_end = min(fh, iy + int(ih * 0.95))
        return x_start, x_end, y_start, y_end

    def suspicious_blocks_confirm(
        self, suspicious: bool, arrow_match_score: float,
    ) -> bool:
        if not suspicious:
            return False
        det = self.det
        if (arrow_match_score > 0.78
                and det._is_score_sustained('_arrow_gate_history', min_score=0.78, min_frames=2)
                and det._is_center_stable(threshold=0.12, min_frames=2)):
            return False
        return True

    def is_suspicious_early_arrow(
        self, frame, prev_frame, fh: int, fw: int,
        center_score: float, arrow_match_score: float,
    ) -> bool:
        if arrow_match_score <= self.ARROW_MATCH_THRESHOLD:
            return False
        if (arrow_match_score > 0.78
                and self.det._is_score_sustained('_arrow_gate_history', min_score=0.78, min_frames=2)
                and self.det._is_center_stable(threshold=0.12, min_frames=2)):
            return False
        if arrow_match_score <= self.SUSPICIOUS_ARROW_MIN:
            return False
        if center_score > 0.05:
            return False
        spinner_pos = getattr(self.det, '_t4_spinner_pos', None)
        if spinner_pos is None:
            return False
        img_rect = getattr(self.det, '_t4_img_rect', None)
        if img_rect is not None and img_rect[1] > fh * 0.40:
            return False
        y_start, y_end = self.det._chat_search_bounds(fh)
        scx, scy, sr = spinner_pos
        pad = max(sr + 12, 28)
        rx = max(0, scx - pad)
        ry = max(y_start, scy - pad)
        rw = min(fw - rx, pad * 2)
        rh = min(y_end - ry, pad * 2)
        return self.find_green_loading_spinner(
            frame, y_start, y_end, prev_frame, region_rect=(rx, ry, rw, rh)
        ) is not None

    def prepare_wait_arrow(self) -> None:
        det = self.det
        det._center_history = []
        det._arrow_gate_history = []
        det._qual_low_score_frames = 0

    def _maybe_realign_bottom_rect(self, frame, fh: int, fw: int, arrow_score: float) -> None:
        img_rect = getattr(self.det, '_t4_img_rect', None)
        spinner = getattr(self.det, '_t4_spinner_pos', None)
        if img_rect is None or not self.img_rect_is_bottom_misaligned(img_rect, spinner, fh, fw):
            self.det._qual_low_score_frames = 0
            return
        if arrow_score > 0.55:
            return
        count = getattr(self.det, '_qual_low_score_frames', 0) + 1
        self.det._qual_low_score_frames = count
        if count != 6:
            return
        y_start, y_end = self.det._chat_search_bounds(fh)
        estimated = self.estimate_bubble_rect_from_spinner(spinner, y_start, y_end, fh, fw)
        if estimated is None or estimated == img_rect:
            return
        if len(getattr(self.det, '_diff_history', [])) <= 30:
            print(f"    [T4] 底部错位重定位 img_rect {img_rect} -> {estimated}")
        self.det._t4_img_rect = estimated
        self.det._center_history = []
        if hasattr(self.det, '_t4_arrow_first_seen'):
            del self.det._t4_arrow_first_seen

    def process_wait_arrow(
        self, frame, prev_frame, frame_index, frames, fh: int, fw: int,
    ) -> Optional[dict]:
        det = self.det
        ix, iy, iw, ih = det._t4_img_rect

        bubble_arrow_score = det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        fixed_score = det._measure_fixed_arrow_match(frame)
        arrow_match_score = max(bubble_arrow_score, fixed_score)
        det._append_score_history('_arrow_gate_history', arrow_match_score)
        self._maybe_realign_bottom_rect(frame, fh, fw, arrow_match_score)
        ix, iy, iw, ih = det._t4_img_rect
        bubble_arrow_score = det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        fixed_score = det._measure_fixed_arrow_match(frame)
        arrow_match_score = max(bubble_arrow_score, fixed_score)

        prev_bubble = (
            det._measure_bubble_arrow_match(prev_frame, ix, iy, iw, ih, fh, fw)
            if prev_frame is not None else 0.0
        )
        prev_fixed = det._measure_fixed_arrow_match(prev_frame) if prev_frame is not None else 0.0
        prev_arrow_score = max(prev_bubble, prev_fixed)

        center_score = det._compute_t4_center_score(
            frame, prev_frame, ix, iy, iw, ih, fh, fw,
            prefer_image_center=(fixed_score > 0.45 or bubble_arrow_score > 0.45),
        )
        det._append_center_history(center_score)
        pending = det._is_message_pending(frame, det._t4_img_rect)

        suspicious = self.is_suspicious_early_arrow(
            frame, prev_frame, fh, fw, center_score, arrow_match_score
        )
        det._reset_t4_arrow_first_seen_if_suspicious(suspicious, clear_histories=False)

        threshold = self.ARROW_MATCH_THRESHOLD
        block_suspicious = self.suspicious_blocks_confirm(suspicious, arrow_match_score)
        arrow_rising = (
            arrow_match_score > threshold
            or (arrow_match_score > 0.82 and prev_arrow_score < 0.45)
            or (fixed_score > 0.75 and bubble_arrow_score > 0.65)
        )

        if not hasattr(det, '_t4_arrow_first_seen'):
            det._t4_arrow_first_seen = None
        if (arrow_rising
                and det._t4_arrow_first_seen is None
                and not block_suspicious):
            det._t4_arrow_first_seen = frame_index
            det._t4_before_frame = frame_index - 1
            det._t4_after_frame = frame_index
            print(
                f"    [T4] 帧{frame_index}: 箭头首次出现 "
                f"(before={frame_index-1}, after={frame_index}, "
                f"prev_arrow={prev_arrow_score:.3f})"
            )

        if len(det._diff_history) <= 30:
            print(
                f"    [T4] 帧{frame_index}: arrow_match={arrow_match_score:.3f}, "
                f"bubble={bubble_arrow_score:.3f}, fixed={fixed_score:.3f}, "
                f"prev_arrow={prev_arrow_score:.3f}, center={center_score:.3f}, "
                f"center_stable={det._is_center_stable()}, suspicious={suspicious}, "
                f"pending={pending}"
            )

        if block_suspicious or det._t4_arrow_first_seen is None:
            return None
        if not det._is_center_stable():
            return None
        if arrow_match_score <= threshold:
            return None
        if not det._is_score_sustained('_arrow_gate_history', min_score=threshold, min_frames=2):
            return None
        return det._build_t4_event_payload(
            frames, arrow_match_score, bubble_arrow_score, fixed_score,
            center_score, pending, arrow_match_score,
        )
