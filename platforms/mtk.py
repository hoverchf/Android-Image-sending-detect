"""MTK / VIVO (720×1570) 平台 T4 检测逻辑 — 与 Qualcomm 完全独立，可单独标定。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import cv2
import numpy as np

if TYPE_CHECKING:
    from detect import WhatsAppDetector


class MtkPlatformEngine:
    """MTK：固定箭头 ROI + upload 遮罩感知 + 多路径 T4 确认。"""

    UPLOAD_OVERLAY_GRAY = 155.0
    T4_SEARCH_STEPS = [6, 4, 6, 4]  # 20s @ sample_fps
    T0_MIN_CONFIDENCE = 0.52

    def __init__(self, detector: 'WhatsAppDetector'):
        self.det = detector

    def t4_search_step_sizes(self) -> list[int]:
        return list(self.T4_SEARCH_STEPS)

    def should_advance_to_wait_arrow(
        self, frame, prev_frame, frame_index: int, fh: int, fw: int,
    ) -> bool:
        det = self.det
        if getattr(det, '_t4_spinner_seen', False):
            return True
        if not getattr(det, '_t4_image_found', False) or frame is None:
            return False
        found_at = getattr(det, '_t4_img_found_frame', frame_index)
        if frame_index - found_at < 4:
            return False

        fixed_score = det._measure_fixed_arrow_match(frame)
        if fixed_score >= 0.52:
            return True

        img_rect = getattr(det, '_t4_img_rect', None)
        if img_rect is None or self.is_image_upload_overlay(frame, img_rect):
            return False
        ix, iy, iw, ih = img_rect
        bubble_score = det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        if bubble_score >= 0.42:
            return True

        if frame_index - found_at >= 8:
            resolved = self.resolve_img_rect(frame, fh, fw)
            if resolved is not None and not self.is_image_upload_overlay(frame, resolved):
                det._t4_img_rect = resolved
                bubble_score = det._measure_bubble_arrow_match(
                    frame, *resolved, fh, fw,
                )
                if bubble_score >= 0.38 or fixed_score >= 0.45:
                    return True
        return False

    def arrow_match_threshold(self) -> float:
        return float(getattr(self.det, '_arrow_match_threshold_value', 0.50))

    def find_green_loading_spinner(
        self, frame, y_start: int, y_end: int, prev_frame=None, region_rect=None,
    ):
        """loading 圈：放宽白心过滤，适配 COM LK6 高白心取消钮。"""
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
            param1=40, param2=14, minRadius=20, maxRadius=75,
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
                if cy_abs > fh * 0.76:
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
                if self.det._is_solid_green_button(center_roi):
                    continue
                if white_ratio < 0.04 and motion < 0.10:
                    continue

                y_norm = (cy_abs - y_start) / max(y_end - y_start, 1)
                if y_norm < 0.30:
                    continue

                radius_bonus = 1.0 if 30 <= radius <= 60 else 0.3
                score = (
                    (cy_abs / max(y_end, 1)) * 4.0
                    + motion * 2.5
                    + min(white_ratio, 0.90) * 1.5
                    + radius_bonus
                )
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
        ix, iy, iw, ih = img_rect
        misaligned = False
        too_wide = iw > int(fw * 0.65) or ih > int(fh * 0.32)
        oversized = (
            iy < fh * 0.25
            or (iy < fh * 0.35 and ih > fh * 0.35)
            or iw > int(fw * 0.78)
            or too_wide
        )
        if spinner_info is not None:
            _, scy, _ = spinner_info
            oversized = oversized or iy < fh * 0.25 or iy < scy - ih * 0.55
            misaligned = scy > iy + int(ih * 0.55) or scy < iy + int(ih * 0.12)
        if not oversized and not misaligned:
            return img_rect

        canny_rect, score = self.det._find_image_rect_canny(
            frame, prev_frame, y_start, y_end, fh, fw
        )
        if canny_rect is not None and score > 0.1:
            cy = canny_rect[1] + canny_rect[3] // 2
            if spinner_info is None or cy >= spinner_info[1] - 100:
                return canny_rect

        if spinner_info is not None:
            scx, scy, _ = spinner_info
            est_w = min(int(fw * 0.55), fw)
            est_h = min(int(est_w * 0.85), int(fh * 0.22))
            eix = max(0, min(scx - est_w // 2, fw - est_w))
            eiy = max(y_start, min(scy - int(est_h * 0.42), y_end - est_h))
            return (eix, eiy, est_w, est_h)
        return img_rect

    def arrow_search_bounds(
        self, ix: int, iy: int, iw: int, ih: int, fh: int, fw: int,
    ) -> tuple[int, int, int, int]:
        x_start = max(0, ix - int(iw * 0.45))
        x_end = max(x_start + 20, ix - int(iw * 0.02))
        if ix < fw * 0.22:
            x_end = max(x_end, min(fw, ix + int(iw * 0.15)))
        y_start = max(0, iy - int(ih * 0.20))
        y_end = min(fh, iy + int(ih * 0.95))
        return x_start, x_end, y_start, y_end

    def should_skip_t4_search(self, t0_event) -> bool:
        return False

    def try_fallback_image_rect(
        self, frame, prev_frame, wait_frames: int, fh: int, fw: int,
    ):
        """长时间找不到 spinner 时，用 fixed ROI / 锚点气泡区 fallback。"""
        if frame is None or wait_frames < 10:
            return None
        fixed = self.det._measure_fixed_arrow_match(frame)
        anchor = self.rect_from_fixed_arrow_anchor(fh, fw)
        if anchor is None:
            return None
        if fixed >= 0.30:
            return anchor
        if wait_frames >= 18:
            bubble = self.det._measure_bubble_arrow_match(frame, *anchor, fh, fw)
            if bubble >= 0.35 and not self.is_image_upload_overlay(frame, anchor):
                return anchor
        return None

    def is_image_upload_overlay(self, frame, img_rect) -> bool:
        if frame is None or img_rect is None:
            return False
        ix, iy, iw, ih = img_rect
        cx = ix + iw // 2
        cy = iy + ih // 2
        cs = max(min(iw, ih) // 4, 24)
        y1 = max(0, cy - cs)
        y2 = min(frame.shape[0], cy + cs)
        x1 = max(0, cx - cs)
        x2 = min(frame.shape[1], cx + cs)
        center = frame[y1:y2, x1:x2]
        if center.size == 0:
            return False
        gray = cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)
        mean_gray = float(np.mean(gray))
        std_gray = float(np.std(gray))
        # 已发送图片有纹理；纯 upload 遮罩中心均匀且偏暗
        if std_gray > 16:
            return False
        edge = frame[max(0, iy):min(frame.shape[0], iy + max(ih // 6, 8)),
                     max(0, ix):min(frame.shape[1], ix + max(iw // 6, 8))]
        if edge.size > 0:
            edge_std = float(np.std(cv2.cvtColor(edge, cv2.COLOR_BGR2GRAY)))
            if edge_std > 20:
                return False
        return mean_gray < self.UPLOAD_OVERLAY_GRAY

    def is_upload_overlay_blocking(
        self, frame, img_rect, frame_index: int,
    ) -> bool:
        """仅在上传遮罩明显且仍在 WAIT_ARROW 早期才阻断。"""
        if not self.is_image_upload_overlay(frame, img_rect):
            return False
        entered_at = getattr(self.det, '_t4_wait_arrow_entered', frame_index)
        if frame_index - entered_at > 12:
            return False
        ix, iy, iw, ih = img_rect or (0, 0, 0, 0)
        cx = ix + iw // 2
        cy = iy + ih // 2
        cs = max(min(iw, ih) // 4, 24)
        patch = frame[
            max(0, cy - cs):min(frame.shape[0], cy + cs),
            max(0, cx - cs):min(frame.shape[1], cx + cs),
        ]
        if patch.size == 0:
            return True
        return float(np.mean(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY))) < 130

    def _bubble_flatline_band(self, hist: list[float]) -> Optional[str]:
        """检测 bubble 分数长期平稳的占位区间：low≈0.42 或 high≈0.57。"""
        if len(hist) < 10:
            return None
        recent = hist[-10:]
        spread = max(recent) - min(recent)
        if spread >= 0.025:
            return None
        if all(0.38 <= score <= 0.50 for score in recent):
            return 'low'
        if all(0.52 <= score <= 0.60 for score in recent):
            return 'high'
        return None

    def is_phantom_loading_flatline(self) -> bool:
        return self._bubble_flatline_band(
            getattr(self.det, '_bubble_history', []),
        ) is not None

    def bubble_flatline_dropped(self, bubble_score: float) -> bool:
        """high/low flatline 后 bubble 明显回落 → 可能进入真实箭头阶段。"""
        if getattr(self.det, '_t4_saw_high_flatline', False):
            if bubble_score < 0.48:
                return True
        hist = getattr(self.det, '_bubble_history', [])
        if len(hist) < 2:
            return False
        band = self._bubble_flatline_band(hist[:-1])
        if band is None:
            return False
        prev = hist[-2]
        return bubble_score < prev - 0.12 and bubble_score < 0.48

    def _track_flatline_flags(self, fixed_score: float) -> None:
        band = self._bubble_flatline_band(getattr(self.det, '_bubble_history', []))
        if band == 'high' and fixed_score < 0.12:
            self.det._t4_saw_high_flatline = True

    def _maybe_unstick_phantom_loading(self, frame, fh: int, fw: int, fixed_score: float) -> None:
        band = self._bubble_flatline_band(getattr(self.det, '_bubble_history', []))
        if band is None:
            return
        if band == 'low' and fixed_score > 0.15:
            return
        if band == 'high' and fixed_score > 0.20:
            return
        resolved = self.resolve_img_rect(frame, fh, fw)
        if resolved is None:
            return
        prev = getattr(self.det, '_t4_img_rect', None)
        if resolved == prev:
            return
        if len(getattr(self.det, '_diff_history', [])) <= 30:
            print(f"    [T4] phantom loading 重定位 img_rect {prev} -> {resolved}")
        self.det._t4_img_rect = resolved
        self.det._fixed_history = []
        self.det._center_history = []
        if hasattr(self.det, '_t4_arrow_first_seen'):
            del self.det._t4_arrow_first_seen

    def is_mtk_loading_template_phase(self, fixed_score: float, bubble_score: float) -> bool:
        """loading 占位模板：fixed 窄带 + bubble 低/中（不含真实箭头双高分）。"""
        if 0.50 <= fixed_score <= 0.56 and bubble_score < 0.42:
            return True
        if 0.50 <= fixed_score <= 0.56 and 0.38 <= bubble_score <= 0.50:
            return True
        return False

    def suspicious_blocks_confirm(
        self, suspicious: bool, fixed_score: float, bubble_score: float,
    ) -> bool:
        """强双通道匹配且 center 稳定时，不因 spinner 残留判 suspicious。"""
        if not suspicious:
            return False
        det = self.det
        if (fixed_score > 0.78 and bubble_score > 0.72
                and det._is_score_sustained('_fixed_history', min_score=0.78, min_frames=2)
                and det._is_center_stable(threshold=0.15, min_frames=2)):
            return False
        return True

    def path_a_bubble_threshold(self, fixed_score: float) -> float:
        if fixed_score < 0.15:
            return 0.35
        return 0.45

    def rect_from_fixed_arrow_anchor(self, fh: int, fw: int) -> Optional[tuple]:
        fixed_roi = self.det._fixed_arrow_roi
        if fixed_roi is None:
            return None
        ax, ay, aw, _ = fixed_roi
        est_w = min(int(fw * 0.55), fw)
        est_h = min(int(est_w * 0.85), int(fh * 0.22))
        eix = max(0, min(ax + aw - int(est_w * 0.08), fw - est_w))
        eiy = max(int(fh * 0.45), min(ay - int(est_h * 0.30), fh - est_h - int(fh * 0.08)))
        return (eix, eiy, est_w, est_h)

    def resolve_img_rect(self, frame, fh: int, fw: int) -> Optional[tuple]:
        fixed_roi = self.det._fixed_arrow_roi
        if frame is None or fixed_roi is None:
            return None
        ax, ay, _, _ = fixed_roi
        est_w = min(int(fw * 0.55), fw)
        est_h = min(int(est_w * 0.85), int(fh * 0.22))
        best = None
        best_score = -1.0
        for dy in range(-160, 60, 8):
            for dx in range(-80, 140, 20):
                eix = max(0, min(ax + dx, fw - est_w))
                eiy = max(
                    int(fh * 0.45),
                    min(ay + dy - int(est_h * 0.35), fh - est_h - int(fh * 0.08)),
                )
                rect = (eix, eiy, est_w, est_h)
                bubble = self.det._measure_bubble_arrow_match(frame, *rect, fh, fw)
                score = bubble
                if not self.is_image_upload_overlay(frame, rect):
                    score += 1.0
                if score > best_score:
                    best_score = score
                    best = rect
        if best is not None and best_score > 0.45:
            return best
        return self.rect_from_fixed_arrow_anchor(fh, fw)

    def maybe_refresh_img_rect(self, frame, prev_frame, fh: int, fw: int) -> None:
        det = self.det
        if getattr(det, '_t4_img_rect_locked', False) or frame is None:
            return
        img_rect = getattr(det, '_t4_img_rect', None)
        if img_rect is None:
            return
        resolved = self.resolve_img_rect(frame, fh, fw)
        if resolved is None and getattr(det, '_t4_spinner_pos', None) is not None:
            spinner = det._t4_spinner_pos
            y_start, y_end = det._chat_search_bounds(fh)
            raw_rect = det._find_image_rect_from_spinner(
                frame, spinner[0], spinner[1], y_start, y_end, fh, fw
            )
            if raw_rect is not None:
                resolved = self.normalize_img_rect(
                    raw_rect, spinner, frame, prev_frame, y_start, y_end, fh, fw
                )
        if resolved is None:
            det._t4_img_rect_locked = True
            return
        if resolved != img_rect and len(getattr(det, '_diff_history', [])) <= 30:
            print(f"    [T4] 修正 img_rect {img_rect} -> {resolved}")
        det._t4_img_rect = resolved
        det._t4_img_rect_locked = True

    def maybe_refine_img_rect_after_upload(
        self, frame, fh: int, fw: int, fixed_score: float, bubble_score: float,
    ) -> bool:
        det = self.det
        if (det._fixed_arrow_roi is None or frame is None
                or getattr(det, '_t4_post_upload_refined', False)):
            return False
        if not getattr(det, '_t4_saw_loading_template', False):
            return False
        if fixed_score >= 0.40:
            return False
        resolved = self.resolve_img_rect(frame, fh, fw)
        if resolved is None:
            return False
        prev = getattr(det, '_t4_img_rect', None)
        if resolved != prev and len(getattr(det, '_diff_history', [])) <= 30:
            print(f"    [T4] 上传完成，重定位 img_rect {prev} -> {resolved}")
        det._t4_img_rect = resolved
        det._t4_post_upload_refined = True
        det._bubble_history = []
        det._fixed_history = []
        if hasattr(det, '_t4_arrow_first_seen'):
            del det._t4_arrow_first_seen
        return True

    def is_suspicious_early_arrow(
        self, frame, prev_frame, fh: int, fw: int,
        center_score: float, arrow_match_score: float,
    ) -> bool:
        if arrow_match_score <= self.arrow_match_threshold():
            return False
        img_rect = getattr(self.det, '_t4_img_rect', None)
        fixed = self.det._measure_fixed_arrow_match(frame)
        ix, iy, iw, ih = img_rect or (0, 0, 0, 0)
        bubble = self.det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        if self.is_mtk_loading_template_phase(fixed, bubble):
            return True
        if (fixed > 0.78 and bubble > 0.72
                and self.det._is_score_sustained('_fixed_history', min_score=0.78, min_frames=2)
                and self.det._is_center_stable(threshold=0.15, min_frames=2)):
            return False
        if arrow_match_score <= 0.75:
            return False
        if center_score > 0.08:
            return False
        spinner_pos = getattr(self.det, '_t4_spinner_pos', None)
        if spinner_pos is None:
            return False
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

    def ready_to_confirm(
        self, frame, suspicious: bool, bubble_score: float, fixed_score: float,
        frame_index: int = 0,
    ) -> bool:
        det = self.det
        if self.suspicious_blocks_confirm(suspicious, fixed_score, bubble_score):
            return False
        if det._t4_arrow_first_seen is None:
            return False
        img_rect = getattr(det, '_t4_img_rect', None)
        if self.is_upload_overlay_blocking(frame, img_rect, frame_index):
            return False
        if self.is_mtk_loading_template_phase(fixed_score, bubble_score):
            return False
        if not det._is_center_stable(threshold=0.15, min_frames=2):
            return False

        threshold = self.arrow_match_threshold()
        path_a_min = self.path_a_bubble_threshold(fixed_score)
        path_a_bubble_min = max(path_a_min, 0.45)

        if (getattr(det, '_t4_post_upload_refined', False)
                and bubble_score > path_a_bubble_min
                and fixed_score < 0.55
                and fixed_score > 0.06
                and det._is_score_sustained('_bubble_history', min_score=path_a_bubble_min)):
            return True
        if (fixed_score > 0.72 and bubble_score < 0.75
                and det._is_score_sustained('_fixed_history', min_score=0.72)):
            return True
        if (fixed_score > max(threshold, 0.55) and bubble_score < 0.52
                and det._is_score_sustained('_fixed_history', min_score=max(threshold, 0.55))):
            return True
        if (fixed_score > 0.82
                and det._is_score_sustained('_fixed_history', min_score=0.82, min_frames=2)):
            return True
        # Path F: 双通道强匹配（VIVO COM 真实箭头，center 已稳定）
        if (fixed_score > 0.78 and bubble_score > 0.72
                and det._is_score_sustained('_fixed_history', min_score=0.78, min_frames=2)):
            return True
        # Path E: fixed ROI 中等匹配 + bubble 低/中（Cloud img_rect 偏移）
        if (fixed_score > 0.30 and bubble_score < 0.50
                and det._is_score_sustained('_fixed_history', min_score=0.28, min_frames=2)):
            return True
        # Path H: fixed+bubble 同步中等（NO_Cloud img_rect 偏移）
        if (fixed_score > 0.30 and 0.48 <= bubble_score <= 0.62
                and det._is_score_sustained('_fixed_history', min_score=0.28, min_frames=2)):
            return True
        # Path G: bubble 强匹配、fixed 低（img_rect 偏移，箭头只在 bubble 区可见）
        if (bubble_score > 0.76 and fixed_score < 0.50
                and det._is_score_sustained('_bubble_history', min_score=0.74, min_frames=2)):
            if det._t4_arrow_first_seen is None:
                det._t4_arrow_first_seen = frame_index
                det._t4_before_frame = frame_index - 1
                det._t4_after_frame = frame_index
            return True
        # Path I: Cloud high-flatline 过渡后 bubble 独自稳定（fixed ROI 完全偏移）
        if (getattr(det, '_t4_saw_high_flatline', False)
                and 0.45 <= bubble_score <= 0.55 and fixed_score < 0.15
                and det._is_score_sustained('_bubble_history', min_score=0.45, min_frames=3)):
            return True
        return False

    def prepare_wait_arrow(self) -> None:
        det = self.det
        det._bubble_history = []
        det._fixed_history = []
        det._arrow_gate_history = []
        det._center_history = []
        det._t4_img_rect_locked = False
        det._t4_post_upload_refined = False
        det._t4_saw_loading_template = False
        det._t4_seen_peak_fixed = 0.0
        det._t4_saw_high_flatline = False

    def _prefer_image_center_score(
        self, fixed_score: float, bubble_score: float,
    ) -> bool:
        recent_fixed = max(getattr(self.det, '_fixed_history', [0])[-4:] or [0])
        return fixed_score > 0.45 or bubble_score > 0.48 or recent_fixed > 0.55

    def ready_to_confirm_peak_fixed(
        self, frame, suspicious: bool, bubble_score: float, fixed_score: float,
        frame_index: int,
    ) -> bool:
        """fixed 在 first_seen 帧已达强匹配时，不等待 spinner center 稳定。"""
        det = self.det
        first_seen = getattr(det, '_t4_arrow_first_seen', None)
        peak = float(getattr(det, '_t4_seen_peak_fixed', 0.0))
        if first_seen is None or peak < 0.65:
            return False
        if frame_index - first_seen > 8:
            return False
        if self.suspicious_blocks_confirm(suspicious, fixed_score, bubble_score):
            return False
        if self.is_upload_overlay_blocking(
            frame, getattr(det, '_t4_img_rect', None), frame_index,
        ):
            return False
        if self.is_mtk_loading_template_phase(fixed_score, bubble_score):
            return False
        if peak > 0.76 and fixed_score < 0.50:
            return True
        return bubble_score < 0.78 or fixed_score > 0.40

    def process_wait_arrow(
        self, frame, prev_frame, frame_index, frames, fh: int, fw: int,
    ) -> Optional[dict]:
        det = self.det
        self.maybe_refresh_img_rect(frame, prev_frame, fh, fw)
        ix, iy, iw, ih = det._t4_img_rect

        fixed_arrow_score = det._measure_fixed_arrow_match(frame)
        bubble_arrow_score = det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        self._maybe_unstick_phantom_loading(frame, fh, fw, fixed_arrow_score)
        ix, iy, iw, ih = det._t4_img_rect
        fixed_arrow_score = det._measure_fixed_arrow_match(frame)
        bubble_arrow_score = det._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        det._append_score_history('_bubble_history', bubble_arrow_score)
        det._append_score_history('_fixed_history', fixed_arrow_score)
        self._track_flatline_flags(fixed_arrow_score)

        refined = self.maybe_refine_img_rect_after_upload(
            frame, fh, fw, fixed_arrow_score, bubble_arrow_score
        )
        if refined:
            ix, iy, iw, ih = det._t4_img_rect
            bubble_arrow_score = det._measure_bubble_arrow_match(
                frame, ix, iy, iw, ih, fh, fw
            )
            fixed_arrow_score = det._measure_fixed_arrow_match(frame)
            det._append_score_history('_bubble_history', bubble_arrow_score)
            det._append_score_history('_fixed_history', fixed_arrow_score)

        arrow_match_score = max(fixed_arrow_score, bubble_arrow_score)
        det._append_score_history('_arrow_gate_history', arrow_match_score)

        prev_arrow_score = det._measure_bubble_arrow_match(
            prev_frame, ix, iy, iw, ih, fh, fw
        ) if prev_frame is not None else 0.0
        if prev_frame is not None:
            prev_arrow_score = max(prev_arrow_score, det._measure_fixed_arrow_match(prev_frame))

        upload_overlay = self.is_upload_overlay_blocking(
            frame, det._t4_img_rect, frame_index,
        )
        threshold = self.arrow_match_threshold()
        path_a_min = self.path_a_bubble_threshold(fixed_arrow_score)
        center_stable = det._is_center_stable(threshold=0.15, min_frames=2)
        flatline_band = self._bubble_flatline_band(getattr(det, '_bubble_history', []))
        phantom = (
            flatline_band == 'low' and fixed_arrow_score < 0.15
        ) or (
            flatline_band == 'high' and fixed_arrow_score < 0.12
        )
        flatline_drop = self.bubble_flatline_dropped(bubble_arrow_score)
        arrow_rising = (
            (getattr(det, '_t4_post_upload_refined', False)
             and bubble_arrow_score > path_a_min and fixed_arrow_score < 0.55
             and fixed_arrow_score > 0.06)
            or (fixed_arrow_score > 0.82)
            or (fixed_arrow_score > 0.72 and bubble_arrow_score < 0.75)
            or (fixed_arrow_score > max(threshold, 0.55) and bubble_arrow_score < 0.52)
            or (fixed_arrow_score > 0.24 and bubble_arrow_score < 0.50 and center_stable)
            or (fixed_arrow_score > 0.48 and bubble_arrow_score < 0.52 and center_stable)
            or (fixed_arrow_score > 0.30 and 0.48 <= bubble_arrow_score <= 0.62 and center_stable)
            or (fixed_arrow_score > 0.33 and 0.33 <= bubble_arrow_score < 0.50 and center_stable)
            or (bubble_arrow_score > 0.76 and fixed_arrow_score < 0.50 and center_stable)
            or (flatline_drop and fixed_arrow_score > 0.05)
            or (fixed_arrow_score > 0.78 and bubble_arrow_score > 0.72 and center_stable)
        )
        if phantom and not getattr(det, '_t4_post_upload_refined', False) and not flatline_drop:
            arrow_rising = False
        if self.is_mtk_loading_template_phase(fixed_arrow_score, bubble_arrow_score):
            det._t4_saw_loading_template = True
            if not getattr(det, '_t4_post_upload_refined', False):
                arrow_rising = False

        center_score = det._compute_t4_center_score(
            frame, prev_frame, ix, iy, iw, ih, fh, fw,
            prefer_image_center=self._prefer_image_center_score(
                fixed_arrow_score, bubble_arrow_score,
            ),
        )
        det._append_center_history(center_score)
        pending = det._is_message_pending(frame, det._t4_img_rect)

        suspicious = self.is_suspicious_early_arrow(
            frame, prev_frame, fh, fw, center_score, arrow_match_score
        )
        det._reset_t4_arrow_first_seen_if_suspicious(suspicious, clear_histories=True)

        if not hasattr(det, '_t4_arrow_first_seen'):
            det._t4_arrow_first_seen = None
        block_suspicious = self.suspicious_blocks_confirm(
            suspicious, fixed_arrow_score, bubble_arrow_score,
        )
        if (arrow_rising
                and det._t4_arrow_first_seen is None
                and not block_suspicious
                and not upload_overlay):
            det._t4_arrow_first_seen = frame_index
            det._t4_before_frame = frame_index - 1
            det._t4_after_frame = frame_index
            det._t4_seen_peak_fixed = max(fixed_arrow_score, bubble_arrow_score)
            print(
                f"    [T4] 帧{frame_index}: 箭头首次出现 "
                f"(before={frame_index-1}, after={frame_index}, "
                f"prev_arrow={prev_arrow_score:.3f})"
            )

        if len(det._diff_history) <= 30:
            print(
                f"    [T4] 帧{frame_index}: arrow_match={arrow_match_score:.3f}, "
                f"bubble={bubble_arrow_score:.3f}, fixed={fixed_arrow_score:.3f}, "
                f"prev_arrow={prev_arrow_score:.3f}, center={center_score:.3f}, "
                f"center_stable={det._is_center_stable()}, suspicious={suspicious}, "
                f"pending={pending}, upload_overlay={upload_overlay}"
            )

        if self.ready_to_confirm(
            frame, suspicious, bubble_arrow_score, fixed_arrow_score, frame_index,
        ):
            return det._build_t4_event_payload(
                frames, arrow_match_score, bubble_arrow_score, fixed_arrow_score,
                center_score, pending, arrow_match_score,
            )
        if self.ready_to_confirm_peak_fixed(
            frame, suspicious, bubble_arrow_score, fixed_arrow_score, frame_index,
        ):
            peak = float(getattr(det, '_t4_seen_peak_fixed', arrow_match_score))
            return det._build_t4_event_payload(
                frames, peak, bubble_arrow_score, fixed_arrow_score,
                center_score, pending, peak,
            )
        return None
