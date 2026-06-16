"""
WhatsApp 图片发送事件检测器
检测 T0（点击发送）和 T4（发送完成，灰色箭头出现）
"""

import cv2
import json
import numpy as np
import yaml
import csv
import copy
import subprocess
import os
import sys
import re
import threading
import tempfile
import time
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

from platforms import PLATFORM_MTK, PLATFORM_QUALCOMM, create_platform_engine

# 配置 Tesseract 路径
import pytesseract


def resolve_tool_command(env_name: str, default_path: str, fallback_command: str) -> str:
    """优先使用环境变量，其次使用默认安装路径，最后回退到 PATH 中的命令名"""
    env_value = os.environ.get(env_name)
    if env_value:
        return env_value
    if default_path and Path(default_path).exists():
        return default_path
    return fallback_command


TESSERACT_CMD = resolve_tool_command(
    'TESSERACT_CMD',
    r'C:\Program Files\Tesseract-OCR\tesseract.exe',
    'tesseract',
)
FFMPEG_CMD = resolve_tool_command('FFMPEG_CMD', '', 'ffmpeg')


def resolve_ffprobe_command() -> str:
    """解析 ffprobe 路径（优先 FFPROBE_CMD，其次与 ffmpeg 同目录）"""
    env_value = os.environ.get('FFPROBE_CMD')
    if env_value:
        return env_value
    ffmpeg_path = Path(os.environ.get('FFMPEG_CMD', FFMPEG_CMD))
    if ffmpeg_path.exists():
        probe_name = 'ffprobe.exe' if sys.platform == 'win32' else 'ffprobe'
        sibling = ffmpeg_path.with_name(probe_name)
        if sibling.exists():
            return str(sibling)
    return 'ffprobe'


FFPROBE_CMD = resolve_ffprobe_command()
pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

VERSION = "2.9.0"


@dataclass
class Event:
    round_num: int
    event_type: str  # 'T0' or 'T4'
    frame_index: int
    frame_file: str
    timestamp_str: str
    confidence: float
    details: str = ""
    # T0/T4 前后帧信息
    before_ocr: str = ""
    after_ocr: str = ""
    before_frame: int = 0
    after_frame: int = 0


def parse_time_to_seconds(time_str: str) -> float:
    """解析时间字符串为秒数，支持多种格式：
    - "HH:MM:SS" -> 秒
    - "MM:SS" -> 秒
    - "SS" -> 秒
    - 纯数字 -> 秒
    """
    time_str = time_str.strip()
    
    # 纯数字
    try:
        return float(time_str)
    except ValueError:
        pass
    
    parts = time_str.split(':')
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    elif len(parts) == 2:
        m, s = parts
        # 如果第二部分包含小数点，说明是 MM:SS.ms 格式
        # 否则是 MM:SS 格式
        return int(m) * 60 + float(s)
    elif len(parts) == 1:
        return float(parts[0])
    
    raise ValueError(f"无法解析时间: {time_str}")


def format_seconds_to_time(seconds: Optional[float]) -> str:
    """将秒数格式化为 MM:SS.ms 或 HH:MM:SS.ms"""
    if seconds is None:
        return 'N/A'
    total = max(0.0, float(seconds))
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    secs = total % 60
    if hours > 0:
        return f'{hours}:{minutes:02d}:{secs:05.2f}'
    return f'{minutes}:{secs:05.2f}'


def _parse_ffprobe_rate(rate_str: Optional[str]) -> Optional[float]:
    if not rate_str or rate_str in ('0/0', 'N/A'):
        return None
    if '/' in rate_str:
        num, den = rate_str.split('/', 1)
        den_f = float(den)
        return float(num) / den_f if den_f else None
    try:
        return float(rate_str)
    except ValueError:
        return None


def probe_video_info(video_path: str) -> dict:
    """探测视频基本信息；失败时返回 error 字段"""
    info = {
        'path': video_path,
        'duration_s': None,
        'width': None,
        'height': None,
        'fps': None,
        'codec': None,
        'file_size_mb': None,
        'error': None,
    }
    path = Path(video_path)
    if not path.exists():
        info['error'] = f'文件不存在: {video_path}'
        return info

    try:
        info['file_size_mb'] = path.stat().st_size / (1024 * 1024)
    except OSError as exc:
        info['error'] = f'无法读取文件: {exc}'
        return info

    try:
        result = subprocess.run(
            [
                FFPROBE_CMD, '-v', 'error',
                '-select_streams', 'v:0',
                '-show_entries', 'stream=width,height,codec_name,r_frame_rate,avg_frame_rate',
                '-show_entries', 'format=duration',
                '-of', 'json', str(path),
            ],
            capture_output=True, text=True, timeout=20,
        )
    except FileNotFoundError:
        info['error'] = '未找到 ffprobe，请安装 FFmpeg 并加入 PATH，或设置 FFPROBE_CMD'
        return info
    except subprocess.TimeoutExpired:
        info['error'] = 'ffprobe 探测超时'
        return info
    except Exception as exc:
        info['error'] = f'ffprobe 探测失败: {exc}'
        return info

    if result.returncode != 0:
        err = (result.stderr or result.stdout or '').strip()
        info['error'] = err or f'ffprobe 退出码 {result.returncode}'
        return info

    try:
        payload = json.loads(result.stdout or '{}')
    except json.JSONDecodeError as exc:
        info['error'] = f'ffprobe 输出解析失败: {exc}'
        return info

    streams = payload.get('streams') or []
    if streams:
        stream = streams[0]
        info['width'] = stream.get('width')
        info['height'] = stream.get('height')
        info['codec'] = stream.get('codec_name')
        info['fps'] = (
            _parse_ffprobe_rate(stream.get('avg_frame_rate'))
            or _parse_ffprobe_rate(stream.get('r_frame_rate'))
        )

    fmt = payload.get('format') or {}
    if fmt.get('duration') is not None:
        try:
            info['duration_s'] = float(fmt['duration'])
        except (TypeError, ValueError):
            pass

    if info['duration_s'] is None:
        info['error'] = info['error'] or '未能读取视频时长'
    return info


def format_video_info_text(info: dict) -> str:
    """格式化视频基本信息，供日志输出"""
    lines = ['[视频信息]']
    lines.append(f"  文件: {info.get('path', 'N/A')}")
    if info.get('error') and not info.get('width'):
        lines.append(f"  读取失败: {info['error']}")
        return '\n'.join(lines)

    w, h = info.get('width'), info.get('height')
    if w and h:
        lines.append(f"  分辨率: {w}x{h}")
    dur = info.get('duration_s')
    if dur is not None:
        lines.append(f"  总时长: {dur:.1f}s ({format_seconds_to_time(dur)})")
    fps = info.get('fps')
    if fps:
        lines.append(f"  帧率: {fps:.2f} fps")
    codec = info.get('codec')
    if codec:
        lines.append(f"  编码: {codec}")
    size_mb = info.get('file_size_mb')
    if size_mb is not None:
        lines.append(f"  文件大小: {size_mb:.1f} MB")
    if info.get('error'):
        lines.append(f"  备注: {info['error']}")
    return '\n'.join(lines)


@dataclass
class AnalysisTimeRange:
    start_seconds: float
    end_seconds: Optional[float]
    start_display: str
    end_display: str


def resolve_analysis_time_range(
    start_input: Optional[str],
    end_input: Optional[str],
    video_duration: Optional[float] = None,
) -> AnalysisTimeRange:
    """解析 start/end 输入；留空时分别表示视频开始/结束"""
    start_raw = (start_input or '').strip()
    end_raw = (end_input or '').strip()

    if start_raw:
        start_s = parse_time_to_seconds(start_raw)
    else:
        start_s = 0.0

    if end_raw:
        end_s = parse_time_to_seconds(end_raw)
    elif video_duration is not None:
        end_s = float(video_duration)
    else:
        end_s = None

    if start_s < 0:
        raise ValueError(f'开始时间不能为负数: {start_raw or start_s}')
    if end_s is not None and end_s <= start_s:
        raise ValueError(
            f'结束时间 ({format_seconds_to_time(end_s)}) 必须大于开始时间 '
            f'({format_seconds_to_time(start_s)})'
        )
    if video_duration is not None:
        if start_s > video_duration + 0.5:
            raise ValueError(
                f'开始时间 {format_seconds_to_time(start_s)} 超出视频总时长 '
                f'{format_seconds_to_time(video_duration)}'
            )
        if end_s is not None and end_s > video_duration + 0.5:
            end_s = float(video_duration)

    if start_raw:
        start_display = (
            f'{start_s:.1f}s ({format_seconds_to_time(start_s)}，输入={start_raw})'
        )
    else:
        start_display = (
            f'{start_s:.1f}s ({format_seconds_to_time(start_s)}，留空=视频开始)'
        )

    if end_raw:
        end_display = f'{end_s:.1f}s ({format_seconds_to_time(end_s)}，输入={end_raw})'
    elif end_s is not None:
        end_display = (
            f'{end_s:.1f}s ({format_seconds_to_time(end_s)}，留空=视频结束)'
        )
    else:
        end_display = '留空=视频结束（时长待探测）'

    return AnalysisTimeRange(start_s, end_s, start_display, end_display)


PLATFORM_LABELS = {
    PLATFORM_QUALCOMM: 'Qualcomm (1080×2364)',
    PLATFORM_MTK: 'MTK / VIVO (720×1570)',
}


def _read_profile_reference_frame(config_dir: Path, profile_entry: dict) -> tuple[Optional[int], Optional[int]]:
    ref = profile_entry.get('reference_frame') or {}
    width = ref.get('width')
    height = ref.get('height')
    if width and height:
        return int(width), int(height)
    profile_path = profile_entry.get('profile_path')
    if not profile_path:
        return None, None
    path = config_dir / profile_path
    if not path.exists():
        return None, None
    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    ref = data.get('reference_frame') or {}
    width = ref.get('width')
    height = ref.get('height')
    if width and height:
        return int(width), int(height)
    return None, None


def guess_platform_from_video(
    video_info: dict,
    video_path: Optional[str] = None,
    cfg: Optional[dict] = None,
    config_dir: Optional[Path] = None,
) -> str:
    """根据分辨率与路径启发式推断平台 profile。"""
    cfg = cfg or {}
    config_dir = config_dir or Path('.')
    width = video_info.get('width')
    height = video_info.get('height')

    profiles = cfg.get('platform_profiles') or {}
    for name, profile_entry in profiles.items():
        ref_w, ref_h = _read_profile_reference_frame(config_dir, profile_entry or {})
        if ref_w and ref_h and width == ref_w and height == ref_h:
            return name

    if width == 720 and height == 1570:
        return PLATFORM_MTK
    if width == 1080 and height == 2364:
        return PLATFORM_QUALCOMM

    if video_path:
        path_lower = video_path.lower().replace('\\', '/')
        if any(token in path_lower for token in ('vivo', 'mtk', 'screenrecording_')):
            return PLATFORM_MTK

    return cfg.get('platform', PLATFORM_QUALCOMM)


def load_platform_profile(
    config_dir: Path,
    cfg: dict,
    platform: str,
    base_cfg: Optional[dict] = None,
) -> dict:
    """读取并合并指定平台的 profile 配置。"""
    profiles = cfg.get('platform_profiles') or {}
    profile_entry = profiles.get(platform) or {}
    merged: dict = {}
    profile_path = profile_entry.get('profile_path')
    if profile_path:
        path = config_dir / profile_path
        if not path.exists():
            raise FileNotFoundError(f'平台 profile 不存在: {path}')
        with open(path, encoding='utf-8') as f:
            merged = yaml.safe_load(f) or {}
    merged.update({k: v for k, v in profile_entry.items() if k != 'profile_path'})
    if platform == PLATFORM_QUALCOMM:
        source = base_cfg or cfg
        for key in ('reference_frame', 'references', 't0'):
            if key not in merged and key in source:
                merged[key] = source[key]
    return merged


def parse_ffmpeg_out_time_seconds(line: str) -> Optional[float]:
    """解析 FFmpeg progress 输出中的 out_time"""
    if not line.startswith('out_time='):
        return None

    value = line.split('=', 1)[1].strip()
    parts = value.split(':')
    if len(parts) != 3:
        return None

    try:
        hours = int(parts[0])
        minutes = int(parts[1])
        seconds = float(parts[2])
        return hours * 3600 + minutes * 60 + seconds
    except ValueError:
        return None


class LazyFrameList:
    """内存友好型帧集合：帧以临时 JPEG 文件存储，按需解码，LRU 缓存最近 N 帧。
    避免将整个视频所有帧同时解码进内存（数十 GB），改为运行时峰值约 ~600 MB。"""

    _MAX_CACHE = 32

    def __init__(self, paths: list, temp_dir):
        self._paths = paths
        self._temp_dir = temp_dir   # tempfile.TemporaryDirectory 实例，None 表示无需清理
        self._cache: dict = {}
        self._cache_order: list = []

    # ---- 序列接口 --------------------------------------------------------

    def __len__(self):
        return len(self._paths)

    def __bool__(self):
        return bool(self._paths)

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def __getitem__(self, idx):
        if isinstance(idx, slice):
            return [self[i] for i in range(*idx.indices(len(self)))]
        if idx < 0:
            idx = len(self._paths) + idx
        if not (0 <= idx < len(self._paths)):
            raise IndexError(f"frame index {idx} out of range (total {len(self._paths)})")
        if idx in self._cache:
            self._cache_order.remove(idx)
            self._cache_order.append(idx)
            return self._cache[idx]
        frame = cv2.imread(self._paths[idx])
        if len(self._cache) >= self._MAX_CACHE:
            oldest = self._cache_order.pop(0)
            del self._cache[oldest]
        self._cache[idx] = frame
        self._cache_order.append(idx)
        return frame

    # ---- 清理 ------------------------------------------------------------

    def cleanup(self):
        """删除临时帧目录（检测结束后调用）"""
        self._cache.clear()
        self._cache_order.clear()
        if self._temp_dir is not None:
            try:
                self._temp_dir.cleanup()
            except Exception:
                pass
            self._temp_dir = None


class WhatsAppDetector:
    def __init__(
        self,
        config_path: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        video_path: Optional[str] = None,
        output_root: Optional[str] = None,
        platform: Optional[str] = None,
    ):
        self.config_path = Path(config_path).resolve()
        self.config_dir = self.config_path.parent
        with open(self.config_path, 'r', encoding='utf-8') as f:
            self.cfg = yaml.safe_load(f)
        self._default_cfg = copy.deepcopy(self.cfg)

        self.video_path = video_path or self.cfg['video']['path']
        self.sample_fps = self.cfg['sampling']['fps']
        self.start_time_input = start_time
        self.end_time_input = end_time

        if not Path(self.video_path).exists():
            raise FileNotFoundError(f"视频文件不存在: {self.video_path}")

        self.video_info = probe_video_info(self.video_path)
        if self.video_info.get('error') and self.video_info.get('duration_s') is None:
            print(f"[警告] 视频预读: {self.video_info['error']}")

        self.platform = platform or guess_platform_from_video(
            self.video_info, self.video_path, self.cfg, self.config_dir
        )
        self._apply_platform_profile(self.platform)

        self.time_range = resolve_analysis_time_range(
            start_time,
            end_time,
            self.video_info.get('duration_s'),
        )
        self.start_seconds = self.time_range.start_seconds
        self.end_seconds = self.time_range.end_seconds

        # 加载参考图
        self._load_references()
        video_w = self.video_info.get('width')
        video_h = self.video_info.get('height')
        if video_w and video_h:
            self._adapt_to_video_size(int(video_h), int(video_w))
        self._platform_engine = create_platform_engine(self, self.platform)
        self._print_startup_info()

        # 检测结果
        self.events: list[Event] = []

        # 状态
        self._round = 0
        self._waiting_t4 = False
        self._prev_frame = None
        self._diff_history = []
        self._last_t0_frame = -100  # 上次 T0 的帧索引，用于冷却时间
        self._t4_search_frames = 0  # T4 搜索已用帧数
        self._t4_delay_frames = int(0.5 * self.sample_fps)  # T4 检测延迟（0.5s @ 5fps = 2.5 帧，向上取整 3 帧）
        self._t4_delay_counter = 0  # T4 延迟计数器
        self._t4_current_step = 0  # T4 当前步进阶段

        # 输出目录：每次分析生成独立文件夹，便于按视频追溯结果。
        self.output_root = Path(output_root or self.cfg['output']['dir'])
        self.run_output_dir = self._create_run_output_dir()
        self.debug_dir = self.run_output_dir / 'debug'
        self.result_dir = self.run_output_dir / 'result'
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        self.result_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_path(self, path_value: str) -> str:
        """解析配置路径，支持绝对路径和相对 config.yaml 的路径"""
        path = Path(path_value)
        if path.is_absolute():
            return str(path)
        return str(self.config_dir / path)

    def _create_run_output_dir(self) -> Path:
        """按视频名和运行时间创建独立输出目录"""
        video_stem = Path(self.video_path).stem or "video"
        safe_stem = re.sub(r'[<>:"/\\|?*\s]+', '_', video_stem).strip('_') or "video"
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        return self.output_root / f"{safe_stem}_{timestamp}"

    def _apply_platform_profile(self, platform: str):
        """加载平台 profile，Qualcomm / MTK 对称处理，参数完全独立。"""
        if platform not in (PLATFORM_QUALCOMM, PLATFORM_MTK):
            raise ValueError(f'未知平台: {platform}')
        profile = load_platform_profile(
            self.config_dir, self.cfg, platform, self._default_cfg
        )
        for key in ('reference_frame', 'references', 't0', 't4', 'timestamp'):
            if key in profile:
                self.cfg[key] = profile[key]
        label = profile.get('label') or PLATFORM_LABELS.get(platform, platform)
        print(f"[平台] {label}")

    def _load_references(self):
        """加载所有参考图和模板"""
        refs = self.cfg['references']

        t0_before_path = self._resolve_path(refs['roi_t0_before'])
        t0_after_path = self._resolve_path(refs['roi_t0_after'])
        arrow_path = self._resolve_path(refs.get('gray_arrow', ''))

        self.t0_before_roi = cv2.imread(t0_before_path)
        self.t0_after_roi = cv2.imread(t0_after_path)
        if self.t0_before_roi is None:
            raise FileNotFoundError(f"无法加载：{t0_before_path}")
        if self.t0_after_roi is None:
            raise FileNotFoundError(f"无法加载：{t0_after_path}")

        # 加载箭头模板
        self.arrow_template = cv2.imread(arrow_path)
        if self.arrow_template is None:
            raise FileNotFoundError(f"无法加载箭头模板：{arrow_path}")
        else:
            print(f"  箭头模板：{self.arrow_template.shape}")

        t0_cfg = self.cfg.get('t0', {})
        self._t0_search_roi_base = (
            list(t0_cfg['search_roi']) if t0_cfg.get('search_roi') else None
        )
        self.t0_search_roi = (
            list(self._t0_search_roi_base) if self._t0_search_roi_base else None
        )
        self.t0_diff_thresh = t0_cfg.get('diff_threshold', 0.05)

        t4_cfg = self.cfg.get('t4', {})
        self.t4_ssim_thresh = t4_cfg.get('ssim_threshold', 0.10)
        self._fixed_arrow_roi_base = (
            list(t4_cfg['arrow_roi']) if t4_cfg.get('arrow_roi') else None
        )
        self._fixed_arrow_roi = (
            list(self._fixed_arrow_roi_base) if self._fixed_arrow_roi_base else None
        )
        self._arrow_match_threshold_value = float(
            t4_cfg.get('arrow_match_threshold', 0.50 if self._fixed_arrow_roi_base else 0.70)
        )

        ts_cfg = self.cfg.get('timestamp', {})
        self._ts_roi_base = list(ts_cfg['roi']) if ts_cfg.get('roi') else None
        self.ts_roi = list(self._ts_roi_base) if self._ts_roi_base else None

        ref_cfg = self.cfg.get('reference_frame', {})
        self._ref_frame_w = int(ref_cfg.get('width', 1080))
        self._ref_frame_h = int(ref_cfg.get('height', 2364))
        self._t0_before_roi_base = self.t0_before_roi.copy()
        self._t0_after_roi_base = self.t0_after_roi.copy()
        self._arrow_template_base = self.arrow_template.copy()
        self._arrow_template_bases = [
            (self._arrow_template_base.copy(), self._ref_frame_w, self._ref_frame_h),
        ]
        self._arrow_templates = [self.arrow_template.copy()]
        self._rois_adapted = False

        print(f"[参考图加载完成]")
        print(f"  平台: {PLATFORM_LABELS.get(self.platform, self.platform)}")
        print(f"  T0 before ROI: {self.t0_before_roi.shape}")
        print(f"  T0 after ROI:  {self.t0_after_roi.shape}")
        print(f"  T0 搜索区域：  {self.t0_search_roi}")
        print(f"  箭头模板数量： {len(self._arrow_template_bases)}")
        if self._fixed_arrow_roi:
            print(f"  T4 固定箭头区： {self._fixed_arrow_roi}")
        print(f"  时间戳区域：   {self.ts_roi}")

    def _print_startup_info(self):
        print(format_video_info_text(self.video_info))
        print("[分析时间范围]")
        print(f"  开始时间: {self.time_range.start_display}")
        print(f"  结束时间: {self.time_range.end_display}")
        if self.end_seconds is not None:
            span = self.end_seconds - self.start_seconds
            print(f"  分析时长: {span:.1f}s ({format_seconds_to_time(span)})")
            expected_frames = int(span * self.sample_fps)
            print(f"  预计抽帧: 约 {expected_frames} 帧 (@ {self.sample_fps} fps)")

    def _scale_roi_rect(self, rect, sx: float, sy: float) -> list[int]:
        x, y, w, h = rect
        return [
            int(round(x * sx)),
            int(round(y * sy)),
            max(1, int(round(w * sx))),
            max(1, int(round(h * sy))),
        ]

    def _scale_image(self, image, sx: float, sy: float):
        if image is None:
            return None
        h, w = image.shape[:2]
        nw = max(1, int(round(w * sx)))
        nh = max(1, int(round(h * sy)))
        if nw == w and nh == h:
            return image.copy()
        return cv2.resize(image, (nw, nh), interpolation=cv2.INTER_AREA)

    def _adapt_to_video_size(self, fh: int, fw: int):
        """按实际视频分辨率缩放 config 中的 ROI 与模板"""
        if self._rois_adapted:
            return
        ref_w, ref_h = self._ref_frame_w, self._ref_frame_h
        if fw != ref_w or fh != ref_h:
            sx, sy = fw / ref_w, fh / ref_h
            print(
                f"  视频分辨率 {fw}x{fh}，参考 {ref_w}x{ref_h}，"
                f"缩放 ROI/模板 sx={sx:.3f} sy={sy:.3f}"
            )
            if self._t0_search_roi_base:
                self.t0_search_roi = self._scale_roi_rect(self._t0_search_roi_base, sx, sy)
            if self._ts_roi_base:
                self.ts_roi = self._scale_roi_rect(self._ts_roi_base, sx, sy)
            if self._fixed_arrow_roi_base:
                self._fixed_arrow_roi = self._scale_roi_rect(self._fixed_arrow_roi_base, sx, sy)
            self.t0_before_roi = self._scale_image(self._t0_before_roi_base, sx, sy)
            self.t0_after_roi = self._scale_image(self._t0_after_roi_base, sx, sy)
            self.arrow_template = self._scale_image(self._arrow_template_base, sx, sy)
            print(f"  T0 搜索区域(缩放后): {self.t0_search_roi}")
            print(f"  时间戳区域(缩放后):   {self.ts_roi}")

        self._arrow_templates = []
        for tmpl, arrow_ref_w, arrow_ref_h in self._arrow_template_bases:
            tsx, tsy = fw / arrow_ref_w, fh / arrow_ref_h
            self._arrow_templates.append(self._scale_image(tmpl, tsx, tsy))
        if len(self._arrow_templates) > 1:
            print(f"  箭头模板(缩放后):     {len(self._arrow_templates)} 个")
        self._rois_adapted = True

    def _extract_roi(self, frame, roi):
        """从帧中安全裁剪 ROI，越界时 clamp"""
        if frame is None or roi is None:
            return None
        fh, fw = frame.shape[:2]
        x, y, w, h = [int(v) for v in roi]
        x = max(0, min(x, fw - 1))
        y = max(0, min(y, fh - 1))
        w = max(1, min(w, fw - x))
        h = max(1, min(h, fh - y))
        crop = frame[y:y + h, x:x + w]
        return crop if crop.size > 0 else None

    def _probe_video_duration(self) -> Optional[float]:
        """获取视频总时长（秒）"""
        if getattr(self, 'video_info', None) and self.video_info.get('duration_s') is not None:
            return float(self.video_info['duration_s'])
        try:
            result = subprocess.run(
                [FFMPEG_CMD, '-hide_banner', '-i', self.video_path],
                capture_output=True, timeout=15
            )
            text = result.stderr.decode('utf-8', errors='ignore')
            m = re.search(r'Duration:\s*(\d+):(\d+):(\d+\.?\d*)', text)
            if m:
                return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        except Exception:
            pass
        return None

    def extract_frames(self):
        """用 FFmpeg 抽帧到内存（不保存到磁盘）"""
        print(f"\n[阶段1] 准备抽帧 ({self.sample_fps} fps)...")

        if self.end_seconds is None:
            duration_probe = self._probe_video_duration()
            if duration_probe is not None:
                self.end_seconds = duration_probe
                self.time_range = resolve_analysis_time_range(
                    self.start_time_input,
                    self.end_time_input,
                    duration_probe,
                )
                print(f"  结束时间: {self.time_range.end_display}")

        cmd = [FFMPEG_CMD, '-hide_banner', '-nostats', '-i', self.video_path]
        clip_duration = None

        if self.end_seconds is not None:
            start = max(0.0, self.start_seconds)
            clip_duration = self.end_seconds - start
            if clip_duration <= 0:
                print("  错误: 分析时间范围无效（结束时间不大于开始时间）")
                return []
            cmd += ['-ss', f'{start:.3f}', '-t', f'{clip_duration:.3f}']
            print(
                f"  抽帧区间: {start:.1f}s ~ {self.end_seconds:.1f}s "
                f"(共 {clip_duration:.1f}s)"
            )

        cmd += [
            '-progress', 'pipe:2',
            '-vf', f'fps={self.sample_fps}',
            '-f', 'image2pipe',
            '-vcodec', 'mjpeg',
            '-'
        ]

        # 探测视频总时长用于进度显示
        total_s = clip_duration or self._probe_video_duration()
        total_label = f"{total_s:.1f}s" if total_s else "?"

        if total_s:
            expected_frames = int(total_s * self.sample_fps)
            print(f"  预计抽帧: 约 {expected_frames} 帧，请等待 FFmpeg 处理...")
        # \r 开头：GUI 会用单行覆盖；终端 \r 回到行首后续内容覆盖
        print(f"\r  抽帧进度: 0.0/{total_label}", end='', flush=True)

        if clip_duration is not None:
            timeout_seconds = max(120, int(clip_duration * 3))
        else:
            timeout_seconds = 3600
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError:
            print("  FFmpeg 未找到：请安装 FFmpeg，并将 ffmpeg 加入 PATH，或配置 FFMPEG_CMD 环境变量")
            return []

        stdout_chunks = []
        stderr_lines = []
        last_progress_time = 0.0

        def read_stdout():
            while True:
                chunk = process.stdout.read(1024 * 1024)
                if not chunk:
                    break
                stdout_chunks.append(chunk)

        def read_stderr():
            nonlocal last_progress_time
            while True:
                raw_line = process.stderr.readline()
                if not raw_line:
                    break
                line = raw_line.decode('utf-8', errors='ignore').strip()
                if line:
                    stderr_lines.append(line)

                out_time = parse_ffmpeg_out_time_seconds(line)
                if out_time is None:
                    continue

                now = time.time()
                if now - last_progress_time < 1.0:
                    continue
                last_progress_time = now

                print(f"\r  抽帧进度: {out_time:.1f}/{total_label}", end='', flush=True)

        stdout_thread = threading.Thread(target=read_stdout, daemon=True)
        stderr_thread = threading.Thread(target=read_stderr, daemon=True)
        stdout_thread.start()
        stderr_thread.start()

        try:
            return_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
            print(f"  FFmpeg 超时: 超过 {timeout_seconds}s 未完成抽帧")
            return []

        stdout_thread.join()
        stderr_thread.join()
        print()  # 进度行结束后换行

        if return_code != 0:
            error_text = '\n'.join(stderr_lines[-20:])
            print(f"  FFmpeg 返回错误码 {return_code}，输出:\n{error_text[:1000]}")
            return []

        # 将 JPEG 帧写入临时目录（避免全量解码占用数十 GB 内存）
        raw_size = sum(len(c) for c in stdout_chunks)
        print(f"  FFmpeg 输出 {raw_size // 1024} KB，写入临时帧文件...")
        temp_dir = tempfile.TemporaryDirectory(prefix='wad_frames_')
        temp_path = Path(temp_dir.name)
        buf = b''.join(stdout_chunks)
        stdout_chunks.clear()
        pos = 0
        frame_idx = 0
        while pos < len(buf):
            start = buf.find(b'\xff\xd8', pos)
            if start == -1:
                break
            end = buf.find(b'\xff\xd9', start + 2)
            if end == -1:
                break
            end += 2
            (temp_path / f"f{frame_idx:06d}.jpg").write_bytes(buf[start:end])
            frame_idx += 1
            pos = end
        del buf  # 释放原始缓冲，峰值内存至此回落

        if frame_idx == 0:
            print(f"  警告：解码出 0 帧（FFmpeg 原始输出 {raw_size} 字节）")
            if raw_size == 0:
                print(f"  可能原因：视频路径错误、格式不支持，或时间范围超出视频长度")
            temp_dir.cleanup()
            return []

        frame_paths = [str(temp_path / f"f{i:06d}.jpg") for i in range(frame_idx)]
        print(f"  抽取完成，共 {frame_idx} 帧，开始检测...")
        return LazyFrameList(frame_paths, temp_dir)

    def read_timestamp(self, frame):
        """从帧顶部中间区域读取时间戳"""
        if self.ts_roi is None:
            return None

        roi = self._extract_roi(frame, self.ts_roi)
        if roi is None:
            return None

        # 预处理：放大 + 灰度 + 二值化
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        
        # 放大 3 倍提高 OCR 准确率
        gray = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        
        # 二值化
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        
        # 反转：让字符轮廓变成黑色
        binary = cv2.bitwise_not(binary)
        
        # 查找轮廓并填充内部
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled = np.zeros_like(binary)
        cv2.drawContours(filled, contours, -1, 255, thickness=cv2.FILLED)
        
        # 现在 filled 中字符是白色实心，背景是黑色
        # 反转回白底黑字
        binary = cv2.bitwise_not(filled)

        # 保存调试图（第一次调用时）
        if not hasattr(self, '_ts_debug_saved'):
            debug_path = str(self.debug_dir / 'timestamp_debug.jpg')
            cv2.imwrite(debug_path, binary)
            self._ts_debug_saved = True

        try:
            import re
            # 尝试多种 PSM 模式
            for psm in ['6', '7', '8', '13']:
                text = pytesseract.image_to_string(
                    binary,
                    config=f'--psm {psm} -c tessedit_char_whitelist=0123456789:.APM '
                ).strip()
                
                # 调试：打印所有 OCR 输出
                if not hasattr(self, '_ocr_debug_count'):
                    self._ocr_debug_count = 0
                self._ocr_debug_count += 1
                if self._ocr_debug_count <= 30 or self._ocr_debug_count % 10 == 0:
                    print(f"    [OCR调试 #{self._ocr_debug_count}] psm={psm}, raw='{text}'")
                
                # 严格匹配格式：H:MM:SS.M AM/PM 或 HH:MM:SS.M AM/PM
                # 必须包含小时、分钟、秒、毫秒和 AM/PM
                match = re.match(r'^(\d{1,2}):(\d{2}):(\d{2})\.(\d)\s*(AM|PM)$', text, re.IGNORECASE)
                if match:
                    h, m, s, ms, ampm = int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4), match.group(5).upper()
                    if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                        result = f"{h}:{m:02d}:{s:02d}.{ms} {ampm}"
                        print(f"    [OCR] 模式 1 匹配: {result}")
                        return result
                
                # 模式 2: 丢失冒号或格式混乱，如 4:11239.2PM -> 4:11:39.2 PM 或 41:37.4PM -> 4:11:37.4 PM
                match2 = re.match(r'^(\d{1,2}):?(\d{2,5})\.(\d)\s*(AM|PM)$', text, re.IGNORECASE)
                if match2:
                    h = int(match2.group(1))
                    rest = match2.group(2)
                    ms = match2.group(3)
                    ampm = match2.group(4).upper()
                    
                    # 尝试解析 rest 为 MMSS 或 MSS
                    if len(rest) == 4:
                        m, s = int(rest[:2]), int(rest[2:])
                    elif len(rest) == 5:
                        # 如 11239 -> 11:39 (前2位分钟，后2位秒)
                        m, s = int(rest[:2]), int(rest[3:])
                    elif len(rest) == 3:
                        m, s = int(rest[0]), int(rest[1:])
                    else:
                        continue
                    
                    if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                        result = f"{h}:{m:02d}:{s:02d}.{ms} {ampm}"
                        print(f"    [OCR] 模式 2 匹配: {result}")
                        return result
                
                # 更宽松匹配：搜索任意时间格式
                match3 = re.search(r'(\d{1,2}):(\d{2}):(\d{2})\.(\d)', text)
                if match3:
                    h, m, s, ms = int(match3.group(1)), int(match3.group(2)), int(match3.group(3)), match3.group(4)
                    if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                        time_part = f"{h}:{m:02d}:{s:02d}.{ms}"
                        ampm_match = re.search(r'(AM|PM)', text, re.IGNORECASE)
                        ampm = ampm_match.group(1).upper() if ampm_match else ''
                        result = f"{time_part} {ampm}" if ampm else time_part
                        print(f"    [OCR] 模式 3 匹配: {result}")
                        return result
                
                # 模式 6: 处理 4514:286.2PM -> 4:14:28.6 PM 或 4214:28.5PM -> 4:14:28.5 PM
                # 必须在模式 4 之前运行，避免 4 位数字前缀被错误解析
                match = re.search(r'(\d{4}):(\d{2,3})\.(\d)\s*(AM|PM)', text, re.IGNORECASE)
                if match:
                    prefix = match.group(1)  # 如 "4514" 或 "4214"
                    suffix = match.group(2)  # 如 "286" 或 "28"
                    ms_digit = match.group(3)
                    ampm = match.group(4).upper()
                    
                    # 解析 prefix 为 HMM (小时 + 分钟)
                    h = int(prefix[0])
                    m = int(prefix[2:4])  # 取第 3、4 位作为分钟
                    
                    # 解析 suffix 为 SS
                    if len(suffix) == 3:
                        s = int(suffix[:2])
                        ms = suffix[2] if suffix[2] != ms_digit else ms_digit
                    else:
                        s = int(suffix)
                        ms = ms_digit
                    
                    if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                        result = f"{h}:{m:02d}:{s:02d}.{ms} {ampm}"
                        print(f"    [OCR] 模式 6 匹配: {result}")
                        return result
                
                # 最宽松匹配：只有 MM:SS.M 格式
                match4 = re.search(r'(\d{2}):(\d{2})\.(\d)', text)
                if match4:
                    m, s, ms = int(match4.group(1)), int(match4.group(2)), match4.group(3)
                    if 0 <= m <= 59 and 0 <= s <= 59:
                        time_part = f"{m:02d}:{s:02d}.{ms}"
                        ampm_match = re.search(r'(AM|PM)', text, re.IGNORECASE)
                        ampm = ampm_match.group(1).upper() if ampm_match else ''
                        result = f"{time_part} {ampm}" if ampm else time_part
                        print(f"    [OCR] 模式 4 匹配: {result}")
                        return result
                
                # 模式 5: 处理混乱文本如 4:13:586.9PM -> 4:13:50.9 PM
                # OCR 把 "50.9" 识别成了 "586.9"（0→8 误识别，多出 6）
                match = re.search(r'(\d{1,2}):(\d{2}):(\d{3})\.(\d)\s*(AM|PM)', text, re.IGNORECASE)
                if match:
                    h, m = int(match.group(1)), int(match.group(2))
                    sss = match.group(3)  # 3位数字，如 "586"
                    # 解析规则：s = 第1位 + "0", ms = 小数点后的数字
                    # 586 → s=50, ms=9
                    s = int(sss[0] + "0")
                    ms = match.group(4)
                    ampm = match.group(5).upper()
                    if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                        result = f"{h}:{m:02d}:{s:02d}.{ms} {ampm}"
                        print(f"    [OCR] 模式 5 匹配: {result}")
                        return result
                
                # 模式 6: 处理 4514:286.2PM -> 4:14:28.6 PM
                # 冒号前的数字包含小时+分钟（4位），冒号后是秒+毫秒
                match = re.search(r'(\d{4}):(\d{2,3})\.(\d)\s*(AM|PM)', text, re.IGNORECASE)
                if match:
                    prefix = match.group(1)  # 如 "4514" 或 "4214"
                    suffix = match.group(2)  # 如 "286" 或 "28"
                    ms_digit = match.group(3)
                    ampm = match.group(4).upper()
                    
                    # 解析 prefix 为 HMM (小时+分钟)
                    # 4514 -> h=4, m=14 (不是 m=51)
                    # 4214 -> h=4, m=14
                    h = int(prefix[0])
                    m = int(prefix[2:4])  # 取第 3、4 位作为分钟（跳过可能的 OCR 错误位）
                    
                    # 解析 suffix 为 SS
                    if len(suffix) == 3:
                        # 286 -> s=28, 但 ms 应该是 6（不是 suffix 后的数字）
                        s = int(suffix[:2])
                        # 如果 ms_digit 和 suffix 的最后一位相同，说明 OCR 重复了
                        # 如 286.2 -> s=28, ms=6 (suffix 的最后一位)
                        ms = suffix[2] if suffix[2] != ms_digit else ms_digit
                    else:
                        s = int(suffix)
                        ms = ms_digit
                    
                    if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                        result = f"{h}:{m:02d}:{s:02d}.{ms} {ampm}"
                        print(f"    [OCR] 模式 6 匹配: {result}")
                        return result
                
                # 极端宽松：尝试从混乱文本中提取时间信息
                # 例如 '41:324PM' -> 可能是 4:11:32.4 PM 或 4:11:39.4 PM
                # 例如 '47392PM' -> 可能是 4:73:92 PM (不合理) 或 4:11:39.2 PM
                digits_only = re.sub(r'[^0-9]', '', text)
                ampm_in_text = re.search(r'(AM|PM)', text, re.IGNORECASE)
                if len(digits_only) >= 5 and ampm_in_text:
                    ampm = ampm_in_text.group(1).upper()
                    # 假设格式是 HMMSSM (如 411394 -> 4:11:39.4)
                    if len(digits_only) == 6:
                        h = int(digits_only[0])
                        m = int(digits_only[1:3])
                        s = int(digits_only[3:5])
                        ms = int(digits_only[5])
                        # 合理性校验
                        if 1 <= h <= 12 and 0 <= m <= 59 and 0 <= s <= 59:
                            result = f"{h}:{m:02d}:{s:02d}.{ms} {ampm}"
                            print(f"    [OCR] 极端修复 (6位数字): {result}")
                            return result
                    elif len(digits_only) == 5:
                        h = int(digits_only[0])
                        m = int(digits_only[1:3])
                        s = int(digits_only[3])
                        ms = int(digits_only[4])
                        if 1 <= h <= 12 and 0 <= m <= 59:
                            result = f"{h}:{m:02d}:0{s}.{ms} {ampm}"
                            print(f"    [OCR] 极端修复 (5位数字): {result}")
                            return result
            return None
        except Exception as e:
            print(f"    [OCR] 异常: {e}")
            return None

    def parse_timestamp_to_ms(self, timestamp_str: str, reference_ms: Optional[float] = None) -> Optional[float]:
        """解析时间戳为毫秒数（用于计算 T4-T0 时长）"""
        if not timestamp_str:
            return None
        
        import re
        # 匹配 H:MM:SS.M AM/PM 或 HH:MM:SS.M AM/PM
        match = re.match(r'^(\d{1,2}):(\d{2}):(\d{2})\.(\d)\s*(AM|PM)?$', timestamp_str, re.IGNORECASE)
        if match:
            h, m, s, ms, ampm = match.groups()
            h, m, s = int(h), int(m), int(s)
            ms = int(ms) * 100  # 1 位小数 -> 毫秒

            if not (0 <= m <= 59 and 0 <= s <= 59):
                return None

            # 12 小时制转换
            if ampm:
                ampm = ampm.upper()
                if not (1 <= h <= 12):
                    return None
                if ampm == 'PM' and h != 12:
                    h += 12
                elif ampm == 'AM' and h == 12:
                    h = 0
            elif not (0 <= h <= 23):
                return None

            return h * 3600000 + m * 60000 + s * 1000 + ms

        # OCR 有时会丢失小时位，例如 14:24.8 PM，结合相邻帧时间按 MM:SS.M 修复。
        match = re.match(r'^(\d{1,2}):(\d{2})\.(\d)\s*(AM|PM)?$', timestamp_str, re.IGNORECASE)
        if match and reference_ms is not None:
            m, s, ms, _ampm = match.groups()
            m, s = int(m), int(s)
            ms = int(ms) * 100
            if 0 <= m <= 59 and 0 <= s <= 59:
                h = int(reference_ms // 3600000)
                return h * 3600000 + m * 60000 + s * 1000 + ms

        return None

    def _calculate_durations(self, t0: Event, t4: Optional[Event]):
        """计算 OCR 耗时和帧号耗时，OCR 明显异常时不输出错误值"""
        duration_f = 'N/A'
        if t4 and t4.before_frame >= 0 and t4.after_frame >= 0:
            t0_avg_frame = (t0.before_frame + t0.after_frame) / 2
            t4_avg_frame = (t4.before_frame + t4.after_frame) / 2
            frame_diff = t4_avg_frame - t0_avg_frame
            duration_f = int(frame_diff * 1000 / self.sample_fps)

        duration_t = 'N/A'
        if t4:
            t0_before_ms = self.parse_timestamp_to_ms(t0.before_ocr)
            t0_after_ms = self.parse_timestamp_to_ms(t0.after_ocr, t0_before_ms)
            if t0_before_ms is not None and t0_after_ms is not None:
                t0_avg = (t0_before_ms + t0_after_ms) / 2
                t4_before_ms = self.parse_timestamp_to_ms(t4.before_ocr, t0_avg)
                t4_after_ms = self.parse_timestamp_to_ms(t4.after_ocr, t4_before_ms or t0_avg)
                if t4_before_ms is not None and t4_after_ms is not None:
                    t4_avg = (t4_before_ms + t4_after_ms) / 2
                    candidate = int(t4_avg - t0_avg)
                    if candidate > 0:
                        if duration_f == 'N/A' or abs(candidate - duration_f) <= 3000:
                            duration_t = candidate

        return duration_t, duration_f

    def frame_index_to_time(self, frame_index: int) -> str:
        """OCR 失败时的回退：返回帧索引"""
        return f"frame_{frame_index}"

    def detect_t0(self, frame, prev_frame, frame_index, frames=None):
        """检测 T0：前后帧模板匹配检测状态转换"""
        if prev_frame is None:
            return None

        # 冷却时间：至少间隔 2 秒（10 帧 @ 5fps）
        if frame_index - self._last_t0_frame < 10:
            return None

        if self.t0_search_roi:
            roi_curr = self._extract_roi(frame, self.t0_search_roi)
            roi_prev = self._extract_roi(prev_frame, self.t0_search_roi)
            if roi_curr is None or roi_prev is None:
                return None
        else:
            fh, fw = frame.shape[:2]
            roi_curr = frame[fh*2//3:, fw//2:]
            roi_prev = prev_frame[fh*2//3:, fw//2:]

        # 前一帧匹配 before，当前帧匹配 after
        prev_before = self._template_match(roi_prev, self.t0_before_roi)
        prev_after = self._template_match(roi_prev, self.t0_after_roi)
        curr_before = self._template_match(roi_curr, self.t0_before_roi)
        curr_after = self._template_match(roi_curr, self.t0_after_roi)

        is_prev_before = prev_before > prev_after
        is_curr_after = curr_after > curr_before

        diff = cv2.absdiff(roi_curr, roi_prev)
        diff_score = np.mean(diff) / 255.0

        if is_prev_before and is_curr_after and diff_score > self.t0_diff_thresh:
            confidence = (prev_before + curr_after) / 2

            # 置信度阈值过滤（避免误检）
            if confidence < 0.5:
                return None

            # 记录前后帧的 OCR 时间和帧号
            before_ocr = self.read_timestamp(prev_frame) or "N/A"
            after_ocr = self.read_timestamp(frame) or "N/A"
            before_frame = frame_index - 1
            after_frame = frame_index

            # T0 时间取前后帧 OCR 时间的中间值
            timestamp = f"{before_ocr} ~ {after_ocr}"

            self._last_t0_frame = frame_index  # 记录 T0 帧索引

            return Event(
                round_num=self._round + 1,
                event_type='T0',
                frame_index=frame_index,
                frame_file=f'frame_{frame_index:06d}.jpg',
                timestamp_str=timestamp,
                confidence=confidence,
                details=f'diff={diff_score:.3f}, prev_before={prev_before:.3f}, curr_after={curr_after:.3f}',
                before_ocr=before_ocr,
                after_ocr=after_ocr,
                before_frame=before_frame,
                after_frame=after_frame
            )
        return None

    def _chat_search_bounds(self, fh: int) -> tuple[int, int]:
        """聊天区域垂直范围"""
        return int(fh * 0.15), int(fh * 0.90)

    def _find_new_image_region_by_diff(self, frame, prev_frame, y_start: int, y_end: int, fh: int, fw: int):
        """帧差法定位聊天区新出现/正在变化的大块区域（新发图片气泡）"""
        if prev_frame is None:
            return None
        diff = cv2.absdiff(frame, prev_frame)
        diff_g = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)
        _, thresh = cv2.threshold(diff_g, 20, 255, cv2.THRESH_BINARY)
        dilated = cv2.dilate(thresh, np.ones((30, 30), np.uint8))
        chat_mask = np.zeros((fh, fw), np.uint8)
        chat_mask[y_start:y_end, :] = 255
        dilated = cv2.bitwise_and(dilated, chat_mask)
        contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates = []
        for c in contours:
            area = cv2.contourArea(c)
            if area < fh * fw * 0.015:
                continue
            rx, ry, rw, rh = cv2.boundingRect(c)
            if ry < y_start or ry + rh > y_end:
                continue
            if 0.2 < rw / max(rh, 1) < 4.0:
                candidates.append((area, ry, (rx, ry, rw, rh)))
        if not candidates:
            return None
        # 优先面积最大且更靠下的变化区域（最新气泡）
        return max(candidates, key=lambda item: (item[0], item[1]))[2]

    def _point_in_rect(self, x: int, y: int, rect, margin: float = 0.12) -> bool:
        if rect is None:
            return True
        rx, ry, rw, rh = rect
        mx, my = int(rw * margin), int(rh * margin)
        return (rx - mx) <= x <= (rx + rw + mx) and (ry - my) <= y <= (ry + rh + my)

    def _is_solid_green_button(self, center_roi) -> bool:
        """实心绿色发送/语音键：高饱和绿且中心非白。"""
        if center_roi is None or center_roi.size == 0:
            return False
        hsv = cv2.cvtColor(center_roi, cv2.COLOR_BGR2HSV)
        green_ratio = float(np.mean((hsv[:, :, 0] >= 35) & (hsv[:, :, 0] <= 95)
                                    & (hsv[:, :, 1] >= 80) & (hsv[:, :, 2] >= 80)))
        white_ratio = float(np.mean(cv2.cvtColor(center_roi, cv2.COLOR_BGR2GRAY) > 200))
        return green_ratio > 0.45 and white_ratio < 0.25

    def _find_green_loading_spinner(self, frame, y_start: int, y_end: int, prev_frame=None, region_rect=None):
        """委托平台引擎：MTK / Qualcomm loading 圈检测逻辑独立。"""
        return self._platform_engine.find_green_loading_spinner(
            frame, y_start, y_end, prev_frame, region_rect
        )

    def _find_image_rect_from_spinner(self, frame, spinner_cx: int, spinner_cy: int,
                                      y_start: int, y_end: int, fh: int, fw: int):
        """以 loading 圈为中心，在局部区域找图片轮廓；失败则按圈心估算气泡矩形"""
        margin_x = int(fw * 0.38)
        margin_y = int(fh * 0.24)
        x1 = max(0, spinner_cx - margin_x)
        x2 = min(fw, spinner_cx + margin_x)
        y1 = max(y_start, spinner_cy - margin_y)
        y2 = min(y_end, spinner_cy + margin_y)

        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return None

        gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 25, 80)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        local_x = spinner_cx - x1
        local_y = spinner_cy - y1
        candidates = []
        for c in contours:
            area = cv2.contourArea(c)
            if area < fh * fw * 0.008:
                continue
            if cv2.pointPolygonTest(c, (float(local_x), float(local_y)), False) < 0:
                continue
            rx, ry, rw, rh = cv2.boundingRect(c)
            if 0.25 < rw / max(rh, 1) < 4.0:
                candidates.append((area, (x1 + rx, y1 + ry, rw, rh)))

        if candidates:
            rect = max(candidates, key=lambda item: item[0])[1]
            rx, ry, rw, rh = rect
            if rx >= fw * 0.25 and rh <= fh * 0.45:
                return rect
            return None

        # 圈心估算：聊天气泡图片宽约 2/3 屏宽，圈在图片中心
        est_w = min(int(fw * 0.72), fw)
        est_h = min(int(est_w * 0.85), y_end - y_start)
        ix = max(int(fw * 0.28), min(spinner_cx - est_w // 2, fw - est_w))
        iy = max(y_start, min(spinner_cy - est_h // 2, y_end - est_h))
        return (ix, iy, est_w, est_h)

    def _normalize_img_rect(self, img_rect, spinner_info, frame, prev_frame,
                            y_start: int, y_end: int, fh: int, fw: int):
        """委托平台引擎：MTK / Qualcomm 气泡矩形修正逻辑独立。"""
        return self._platform_engine.normalize_img_rect(
            img_rect, spinner_info, frame, prev_frame, y_start, y_end, fh, fw
        )

    def _find_image_rect_canny(self, frame, prev_frame, y_start: int, y_end: int, fh: int, fw: int):
        """全聊天区 Canny 找大图轮廓（兼容旧视频全屏预览场景）"""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        search_region = gray[y_start:y_end, :]
        edges = cv2.Canny(search_region, 50, 150)
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        candidates = []
        for c in contours:
            area = cv2.contourArea(c)
            if area > fh * fw * 0.05:
                x, y, w, h = cv2.boundingRect(c)
                if 0.3 < w / max(h, 1) < 3.0:
                    img_rect = (x, y_start + y, w, h)
                    ix, iy, iw, ih = img_rect
                    center_x = ix + iw // 2
                    center_y = iy + ih // 2
                    center_size = min(iw, ih) // 4
                    cx1 = max(0, center_x - center_size)
                    cx2 = min(fw, center_x + center_size)
                    cy1 = max(0, center_y - center_size)
                    cy2 = min(fh, center_y + center_size)
                    center_curr = frame[cy1:cy2, cx1:cx2]
                    center_score = 0.0
                    if prev_frame is not None:
                        center_prev = prev_frame[cy1:cy2, cx1:cx2]
                        center_diff = cv2.absdiff(center_curr, center_prev)
                        center_score = np.max(cv2.cvtColor(center_diff, cv2.COLOR_BGR2GRAY)) / 255.0
                    candidates.append((center_score, area, img_rect))

        if not candidates:
            return None, 0.0
        center_score, _, img_rect = max(candidates, key=lambda item: (item[0], item[1]))
        return img_rect, center_score

    def _spinner_motion_score(self, frame, prev_frame, cx: int, cy: int, radius: int) -> float:
        """loading 圈区域帧间变化（转圈动画）"""
        if prev_frame is None:
            return 0.0
        fh, fw = frame.shape[:2]
        pad = max(radius + 8, 20)
        x1 = max(0, cx - pad)
        x2 = min(fw, cx + pad)
        y1 = max(0, cy - pad)
        y2 = min(fh, cy + pad)
        diff = cv2.absdiff(frame[y1:y2, x1:x2], prev_frame[y1:y2, x1:x2])
        return float(np.max(cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY))) / 255.0

    def _is_message_pending(self, frame, img_rect) -> bool:
        """气泡右下角仍为时钟（发送中）；仅作辅助信号，不阻塞 T4 确认"""
        if frame is None or img_rect is None:
            return False
        ix, iy, iw, ih = img_rect
        fh, fw = frame.shape[:2]
        sx1 = ix + int(iw * 0.78)
        sy1 = iy + int(ih * 0.86)
        sx2 = min(fw, ix + iw - 4)
        sy2 = min(fh, iy + ih - 4)
        if sx2 <= sx1 or sy2 <= sy1:
            return False
        roi = frame[sy1:sy2, sx1:sx2]
        mean_gray = float(np.mean(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)))
        edge_ratio = float(np.mean(cv2.Canny(roi, 50, 150) > 0))
        return mean_gray < 95 and edge_ratio > 0.085

    def _arrow_search_bounds(self, ix: int, iy: int, iw: int, ih: int,
                             fh: int, fw: int) -> tuple[int, int, int, int]:
        return self._platform_engine.arrow_search_bounds(ix, iy, iw, ih, fh, fw)

    def _score_arrow_template(self, region, template) -> float:
        if region.size == 0 or template is None:
            return 0.0
        arrow_match_score = self._template_match(region, template)
        if arrow_match_score <= 0.70:
            return arrow_match_score
        result = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if max_val <= 0.70:
            return arrow_match_score
        th, tw = template.shape[:2]
        match_region = region[max_loc[1]:max_loc[1] + th, max_loc[0]:max_loc[0] + tw]
        if match_region.size == 0:
            return arrow_match_score
        b, g, r = cv2.mean(match_region)[:3]
        is_pink = r > 240 and r > g + 30 and r > b + 20
        is_solid_white = r > 248 and g > 248 and b > 248
        if is_pink or is_solid_white:
            return 0.0
        return arrow_match_score

    def _arrow_match_threshold(self) -> float:
        """MTK 使用 profile 阈值；Qualcomm 固定 0.70。"""
        if self.platform == PLATFORM_MTK and self._fixed_arrow_roi is not None:
            return self._arrow_match_threshold_value
        return 0.70

    def _measure_fixed_arrow_match(self, frame) -> float:
        """MTK 等平台：在标定固定 ROI 内匹配主箭头模板。"""
        if frame is None or self._fixed_arrow_roi is None or self.arrow_template is None:
            return 0.0
        region = self._extract_roi(frame, self._fixed_arrow_roi)
        if region is None:
            return 0.0
        return self._score_arrow_template(region, self.arrow_template)

    def _measure_bubble_arrow_match(self, frame, ix: int, iy: int, iw: int, ih: int,
                                    fh: int, fw: int) -> float:
        """仅在气泡相对搜索区内做箭头模板匹配。"""
        if frame is None or not self._arrow_templates:
            return 0.0
        x1, x2, y1, y2 = self._arrow_search_bounds(ix, iy, iw, ih, fh, fw)
        region = frame[y1:y2, x1:x2]
        if region.size == 0:
            return 0.0
        best = 0.0
        for template in self._arrow_templates:
            best = max(best, self._score_arrow_template(region, template))
        return best

    def _measure_arrow_match(self, frame, ix: int, iy: int, iw: int, ih: int,
                             fh: int, fw: int) -> float:
        """固定 ROI + 气泡搜索区取最高分。"""
        if frame is None or not self._arrow_templates:
            return 0.0
        fixed = self._measure_fixed_arrow_match(frame)
        bubble = self._measure_bubble_arrow_match(frame, ix, iy, iw, ih, fh, fw)
        return max(fixed, bubble)

    def _append_score_history(self, attr: str, score: float, max_len: int = 10) -> None:
        history = getattr(self, attr, [])
        history.append(score)
        if len(history) > max_len:
            history.pop(0)
        setattr(self, attr, history)

    def _is_score_sustained(self, attr: str, min_frames: int = 2,
                            min_score: Optional[float] = None) -> bool:
        history = getattr(self, attr, [])
        if len(history) < min_frames:
            return False
        threshold = min_score if min_score is not None else self._arrow_match_threshold()
        return all(score > threshold for score in history[-min_frames:])

    def _compute_t4_center_score(
        self, frame, prev_frame, ix: int, iy: int, iw: int, ih: int, fh: int, fw: int,
        prefer_image_center: bool = False,
    ) -> float:
        if (not prefer_image_center
                and hasattr(self, '_t4_spinner_pos') and self._t4_spinner_pos is not None):
            scx, scy, sr = self._t4_spinner_pos
            return self._spinner_motion_score(frame, prev_frame, scx, scy, sr)
        center_x = ix + iw // 2
        center_y = iy + ih // 2
        center_size = min(iw, ih) // 4
        center_x1 = max(0, center_x - center_size)
        center_x2 = min(fw, center_x + center_size)
        center_y1 = max(0, center_y - center_size)
        center_y2 = min(fh, center_y + center_size)
        center_curr = frame[center_y1:center_y2, center_x1:center_x2]
        center_prev = prev_frame[center_y1:center_y2, center_x1:center_x2]
        center_diff = cv2.absdiff(center_curr, center_prev)
        return float(np.max(cv2.cvtColor(center_diff, cv2.COLOR_BGR2GRAY))) / 255.0

    def _append_center_history(self, center_score: float) -> None:
        if not hasattr(self, '_center_history'):
            self._center_history = []
        self._center_history.append(center_score)
        if len(self._center_history) > 10:
            self._center_history.pop(0)

    def _reset_t4_arrow_first_seen_if_suspicious(
        self, suspicious: bool, clear_histories: bool = False,
    ) -> None:
        if not suspicious or not hasattr(self, '_t4_arrow_first_seen'):
            return
        del self._t4_arrow_first_seen
        if hasattr(self, '_t4_before_frame'):
            del self._t4_before_frame
        if hasattr(self, '_t4_after_frame'):
            del self._t4_after_frame
        if clear_histories:
            self._bubble_history = []
            self._fixed_history = []
            self._arrow_gate_history = []

    def _build_t4_event_payload(
        self, frames, arrow_match_score: float, bubble_score: float, fixed_score: float,
        center_score: float, pending: bool, log_arrow_score: float,
    ) -> dict:
        before_frame = self._t4_before_frame
        after_frame = self._t4_after_frame
        confidence = max(bubble_score, fixed_score)
        if not pending:
            confidence = min(1.0, confidence + 0.03)
        pending_note = 'sent' if not pending else 'sending'

        before_ocr = self.read_timestamp(frames[before_frame]) if (
            frames and before_frame >= 0 and before_frame < len(frames)
        ) else "N/A"
        after_ocr = self.read_timestamp(frames[after_frame]) if (
            frames and after_frame >= 0 and after_frame < len(frames)
        ) else "N/A"
        before_ocr = before_ocr or "N/A"
        after_ocr = after_ocr or "N/A"

        del self._t4_arrow_first_seen
        del self._t4_before_frame
        del self._t4_after_frame

        return {
            'event_type': 'T4',
            'frame_index': after_frame,
            'frame_file': f'frame_{after_frame:06d}.jpg',
            'timestamp_str': f"{before_ocr} ~ {after_ocr}",
            'confidence': confidence,
            'details': (
                f'img={self._t4_img_rect}, arrow_match={log_arrow_score:.3f}, '
                f'fixed={fixed_score:.3f}, center={center_score:.3f}, '
                f'status={pending_note}'
            ),
            'before_ocr': before_ocr,
            'after_ocr': after_ocr,
            'before_frame': before_frame,
            'after_frame': after_frame,
        }

    def detect_t4(self, frame, prev_frame, frame_index, frames=None):
        """
        检测 T4：跟踪图片发送的完整过程
        状态机：
          IDLE → WAIT_UI_SWITCH → WAIT_IMAGE_LOAD → WAIT_ARROW → T4
        
        流程：
          1. T0 后等待发送按钮消失（UI 切换）
          2. 等待新图片出现在对话框中（带转圈动画）
          3. 等待转圈消失 + 灰色箭头出现 = T4
        """
        if not self._waiting_t4 or prev_frame is None:
            return None

        fh, fw = frame.shape[:2]

        # 初始化状态
        if not hasattr(self, '_t4_state'):
            self._t4_state = 'WAIT_UI_SWITCH'
            self._t4_image_found = False
            self._t4_spinner_seen = False

        # === 状态 1: 等待 UI 切换（发送按钮消失）===
        if self._t4_state == 'WAIT_UI_SWITCH':
            # 用相对匹配：after 模板分数 - before 模板分数
            # 发送按钮存在时：after > before（差值 > 0）
            # 发送按钮消失后：after ≈ before（差值 ≈ 0 或 < 0）
            after_score = 0.0
            before_score = 0.0
            if self.t0_search_roi is not None:
                roi = self._extract_roi(frame, self.t0_search_roi)
                if roi is None:
                    return None
                after_score = self._template_match(roi, self.t0_after_roi)
                before_score = self._template_match(roi, self.t0_before_roi)
                diff = after_score - before_score
            else:
                diff = 0.0

            if len(self._diff_history) <= 30:
                print(f"    [T4] 帧{frame_index}: WAIT_UI_SWITCH after={after_score:.3f} before={before_score:.3f} diff={diff:.3f}")

            # T0 后已额外延迟 0.5s。部分过渡帧中原发送按钮 ROI 会叠加到聊天界面，
            # after-before 差值不再可靠，因此这里不把 UI_SWITCH 作为硬门槛。
            self._t4_state = 'WAIT_IMAGE_LOAD'
            self._t4_image_found = False
            self._t4_spinner_seen = False
            self._t4_spinner_pos = None
            self._t4_pending_gate = False
            print(f"    [T4] 帧{frame_index}: 开始检测聊天区新图片")
            return None

        # === 状态 2: 等待新图片出现在对话框中 ===
        if self._t4_state == 'WAIT_IMAGE_LOAD':
            y_start, y_end = self._chat_search_bounds(fh)
            img_rect = None
            spinner_info = None

            # 步骤 1：帧差定位新发图片区域
            change_rect = self._find_new_image_region_by_diff(
                frame, prev_frame, y_start, y_end, fh, fw
            )
            large_change = (
                change_rect is not None
                and change_rect[2] * change_rect[3] > fh * fw * 0.20
            )

            # 步骤 2a：大面积变化（相册→聊天/全屏预览）优先 Canny，避免误检相册绿色选中 badge
            if large_change:
                img_rect, center_score = self._find_image_rect_canny(
                    frame, prev_frame, y_start, y_end, fh, fw
                )
                if img_rect is not None and center_score > 0.1:
                    self._t4_spinner_seen = True
                    if len(self._diff_history) <= 30:
                        print(
                            f"    [T4] 帧{frame_index}: Canny 检测到图片(大区域变化) "
                            f"img={img_rect}, center_diff={center_score:.3f}, change={change_rect}"
                        )

            # 步骤 2b：聊天气泡场景，在变化区域内搜索绿色 loading 圈
            if img_rect is None:
                spinner_info = self._find_green_loading_spinner(
                    frame, y_start, y_end, prev_frame, region_rect=change_rect
                )
                if spinner_info is None:
                    spinner_info = self._find_green_loading_spinner(
                        frame, y_start, y_end, prev_frame, region_rect=None
                    )

                if spinner_info is not None:
                    scx, scy, sr = spinner_info
                    raw_rect = self._find_image_rect_from_spinner(
                        frame, scx, scy, y_start, y_end, fh, fw
                    )
                    if raw_rect is not None:
                        normalized = self._normalize_img_rect(
                            raw_rect, spinner_info, frame, prev_frame,
                            y_start, y_end, fh, fw
                        )
                        img_rect = normalized
                        self._t4_pending_gate = raw_rect != normalized
                    else:
                        self._t4_pending_gate = True
                    motion = self._spinner_motion_score(frame, prev_frame, scx, scy, sr)
                    self._t4_spinner_seen = True
                    self._t4_spinner_pos = spinner_info
                    if len(self._diff_history) <= 30:
                        print(
                            f"    [T4] 帧{frame_index}: 检测到绿色 loading 圈 "
                            f"center=({scx},{scy}) r={sr}, motion={motion:.3f}, change={change_rect}"
                        )

            # 步骤 3（兼容旧视频）：仍无结果时用 Canny 找大图 + 中心转圈
            if img_rect is None:
                img_rect, center_score = self._find_image_rect_canny(
                    frame, prev_frame, y_start, y_end, fh, fw
                )
                if img_rect is not None and center_score > 0.1:
                    self._t4_spinner_seen = True
                    if len(self._diff_history) <= 30:
                        print(
                            f"    [T4] 帧{frame_index}: Canny 检测到图片 "
                            f"img={img_rect}, center_diff={center_score:.3f}"
                        )

            if img_rect is None:
                load_wait = getattr(self, '_t4_load_wait_frames', 0) + 1
                self._t4_load_wait_frames = load_wait
                fallback = self._platform_engine.try_fallback_image_rect(
                    frame, prev_frame, load_wait, fh, fw,
                )
                if fallback is not None:
                    img_rect = fallback
                    self._t4_spinner_seen = True
                    if len(self._diff_history) <= 30:
                        print(
                            f"    [T4] 帧{frame_index}: fallback 定位图片 img={img_rect} "
                            f"(wait={load_wait})"
                        )
                else:
                    if len(self._diff_history) <= 30:
                        print(f"    [T4] 帧{frame_index}: WAIT_IMAGE_LOAD - 未找到 loading 圈或图片")
                    return None
            else:
                self._t4_load_wait_frames = 0

            if img_rect is None:
                return None

            if not self._t4_image_found:
                self._t4_image_found = True
                self._t4_img_rect = img_rect
                self._t4_img_found_frame = frame_index
                print(f"    [T4] 帧{frame_index}: 定位图片 img={img_rect}")

            if len(self._diff_history) <= 30:
                print(
                    f"    [T4] 帧{frame_index}: WAIT_IMAGE_LOAD img={img_rect} "
                    f"spinner_seen={self._t4_spinner_seen}"
                )

            if self._platform_engine.should_advance_to_wait_arrow(
                frame, prev_frame, frame_index, fh, fw,
            ):
                self._t4_state = 'WAIT_ARROW'
                self._t4_wait_arrow_entered = frame_index
                self._platform_engine.prepare_wait_arrow()
                reason = 'loading 圈已确认' if self._t4_spinner_seen else '图片区已稳定(无 spinner fallback)'
                print(f"    [T4] 帧{frame_index}: {reason}，等待箭头...")
            return None

        # === 状态 3: 等待灰色箭头出现（平台引擎独立实现）===
        if self._t4_state == 'WAIT_ARROW':
            payload = self._platform_engine.process_wait_arrow(
                frame, prev_frame, frame_index, frames, fh, fw
            )
            if payload is None:
                return None

            self._waiting_t4 = False
            self._diff_history = []
            self._t4_state = 'IDLE'
            self._center_history = []

            return Event(
                round_num=self._round,
                **payload,
            )
        return None

    def _is_center_stable(self, threshold=0.1, min_frames=3):
        """检查中心区域是否连续稳定（转圈已停止）"""
        if not hasattr(self, '_center_history') or len(self._center_history) < min_frames:
            return False
        # 检查最近 min_frames 帧是否都低于阈值
        recent = self._center_history[-min_frames:]
        return all(score < threshold for score in recent)

    def _save_t4_debug_frames(self, debug_dir, frames, round_num: int,
                               before_frame: int, after_frame: int):
        """T4 确认成功时保存 before/after debug 图"""
        if before_frame >= 0 and before_frame < len(frames):
            cv2.imwrite(
                str(debug_dir / f'round{round_num}_t4_before.jpg'),
                frames[before_frame],
            )
        if after_frame >= 0 and after_frame < len(frames):
            cv2.imwrite(
                str(debug_dir / f'round{round_num}_t4_after.jpg'),
                frames[after_frame],
            )

    def _template_match(self, image, template):
        """模板匹配"""
        if image is None or template is None:
            return 0.0
        if image.size == 0 or template.size == 0:
            return 0.0

        ih, iw = image.shape[:2]
        th, tw = template.shape[:2]
        if ih == 0 or iw == 0 or th == 0 or tw == 0:
            return 0.0

        tmpl = template
        if th > ih or tw > iw:
            scale = min(ih / th, iw / tw) * 0.9
            if scale <= 0:
                return 0.0
            new_w = max(1, int(tw * scale))
            new_h = max(1, int(th * scale))
            tmpl = cv2.resize(tmpl, (new_w, new_h), interpolation=cv2.INTER_AREA)

        try:
            result = cv2.matchTemplate(image, tmpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(result)
            return max_val
        except cv2.error:
            return 0.0

    def run(self):
        """运行检测 - 两阶段策略"""
        print("=" * 60)
        print(f"WhatsApp 图片发送事件检测 v{VERSION} (批量模式)")
        print("=" * 60)

        frames = self.extract_frames()
        if not frames:
            print("抽帧失败，停止检测")
            return

        try:
            self._run_detection(frames)
        finally:
            if hasattr(frames, 'cleanup'):
                frames.cleanup()

    def _run_detection(self, frames):
        """内部检测流程（由 run() 调用）"""
        debug_dir = self.debug_dir

        if len(frames) > 0 and frames[0] is not None:
            fh, fw = frames[0].shape[:2]
            self._adapt_to_video_size(fh, fw)

        # ========== 阶段 1: 扫描所有 T0 ==========
        print(f"\n[阶段 1] 扫描所有 T0 事件...")
        t0_events = []
        self._last_t0_frame = -100  # 重置冷却
        self._t0_state = 'SEARCH_BEFORE'
        self._t0_before_count = 0
        self._t0_after_count = 0
        self._t0_transition_frame = None
        self._t0_peak_before = 0.0
        self._t0_peak_after = 0.0

        for i, frame in enumerate(frames):
            prev_frame = frames[i - 1] if i > 0 else None
            t0_event = self.detect_t0(frame, prev_frame, i, frames)
            if t0_event:
                t0_events.append((t0_event.frame_index, t0_event))
                print(f"  [T0] 帧 {t0_event.frame_index} | 时间 {t0_event.timestamp_str} | 置信度 {t0_event.confidence:.3f}")

            if (i + 1) % 100 == 0:
                print(f"  进度: {i + 1}/{len(frames)} 帧")

        print(f"  共找到 {len(t0_events)} 个 T0 事件")

        if not t0_events:
            print("\n未检测到任何 T0 事件")
            self._save_results()
            return

        # ========== 阶段 2: 对每个 T0 找 T4 ==========
        print(f"\n[阶段 2] 逐个检测 T4...")

        step_sizes = self._platform_engine.t4_search_step_sizes()
        step_frames_list = [int(s * self.sample_fps) for s in step_sizes]
        total_search_s = sum(step_sizes)

        for round_idx, (t0_frame_idx, t0_event) in enumerate(t0_events):
            round_num = round_idx + 1
            t0_event.round_num = round_num
            self.events.append(t0_event)

            # 保存 T0 前后帧
            if t0_frame_idx > 0:
                cv2.imwrite(str(debug_dir / f'round{round_num}_t0_before.jpg'), frames[t0_frame_idx - 1])
            cv2.imwrite(str(debug_dir / f'round{round_num}_t0_after.jpg'), frames[t0_frame_idx])

            print(f"\n  --- 轮次 {round_num} (T0 @ 帧 {t0_frame_idx}) ---")

            if self._platform_engine.should_skip_t4_search(t0_event):
                print(f"    [T4] 跳过低置信 T0 (confidence={t0_event.confidence:.3f})")
                self.events.append(Event(
                    round_num=round_num,
                    event_type='T4',
                    frame_index=-1,
                    frame_file='N/A',
                    timestamp_str='N/A',
                    confidence=0.0,
                    details='skipped_low_t0',
                    before_ocr='N/A',
                    after_ocr='N/A',
                    before_frame=-1,
                    after_frame=-1,
                ))
                continue

            # 初始化 T4 状态机
            self._waiting_t4 = True
            self._t4_state = 'WAIT_UI_SWITCH'
            self._t4_image_found = False
            self._t4_spinner_seen = False
            self._t4_spinner_pos = None
            self._t4_pending_gate = False
            self._t4_arrow_first_seen = None
            self._diff_history = []
            self._center_history = []
            self._t4_delay_counter = 0
            self._t4_search_frames = 0
            self._t4_current_step = 0
            self._round = round_num

            t4_found = False
            search_start = t0_frame_idx + 1

            for j in range(search_start, len(frames)):
                frame = frames[j]
                prev_frame = frames[j - 1] if j > 0 else None

                # T4 延迟阶段
                if self._t4_delay_counter < self._t4_delay_frames:
                    self._t4_delay_counter += 1
                    continue

                self._t4_search_frames += 1

                # 步进窗口检查
                if self._t4_current_step < len(step_frames_list):
                    max_frames_for_step = sum(step_frames_list[:self._t4_current_step + 1])
                    if self._t4_search_frames > max_frames_for_step:
                        self._t4_current_step += 1
                        if self._t4_current_step < len(step_sizes):
                            print(f"    [T4] 步骤 {self._t4_current_step}: 继续搜索 {step_sizes[self._t4_current_step]}s")
                        else:
                            print(f"    [T4] {total_search_s}s 内未检测到，标记为失败")
                            self.events.append(Event(
                                round_num=round_num,
                                event_type='T4',
                                frame_index=-1,
                                frame_file='N/A',
                                timestamp_str='N/A',
                                confidence=0.0,
                                details='timeout',
                                before_ocr='N/A',
                                after_ocr='N/A',
                                before_frame=-1,
                                after_frame=-1
                            ))
                            break

                t4_event = self.detect_t4(frame, prev_frame, j, frames)
                if t4_event:
                    t4_event.round_num = round_num
                    self.events.append(t4_event)
                    print(f"  [T4] 轮次 {round_num} | 帧 {t4_event.frame_index} | "
                          f"时间 {t4_event.timestamp_str} | "
                          f"置信度 {t4_event.confidence:.3f}")

                    self._save_t4_debug_frames(
                        debug_dir, frames, round_num,
                        t4_event.before_frame, t4_event.after_frame,
                    )

                    t4_found = True
                    break

            if not t4_found and not any(e.event_type == 'T4' and e.round_num == round_num for e in self.events):
                print(f"    [T4] 检测范围结束前未找到，标记为失败")
                self.events.append(Event(
                    round_num=round_num,
                    event_type='T4',
                    frame_index=-1,
                    frame_file='N/A',
                    timestamp_str='N/A',
                    confidence=0.0,
                    details='end_of_range',
                    before_ocr='N/A',
                    after_ocr='N/A',
                    before_frame=-1,
                    after_frame=-1
                ))

        self._save_results()

        print(f"\n{'=' * 60}")
        print(f"检测完成！共 {len(t0_events)} 轮")
        print(f"输出目录: {self.run_output_dir}")
        print(f"关键帧保存到: {debug_dir}")
        print(f"{'=' * 60}")

    def _save_results(self):
        """保存结果"""
        result_path = str(self.result_dir / 'results.csv')
        summary_path = str(self.result_dir / 'results_summary.csv')

        try:
            with open(result_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['轮次', '事件', '帧索引', '帧文件', '时间戳', '置信度', '详情'])
                for event in self.events:
                    writer.writerow([
                        event.round_num, event.event_type, event.frame_index,
                        event.frame_file, event.timestamp_str,
                        f"{event.confidence:.3f}", event.details
                    ])

            with open(summary_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['轮次', 'T0_before(OCR)', 'T0_after(OCR)', 'T0_before(frame)', 'T0_after(frame)', 'T4_before(OCR)', 'T4_after(OCR)', 'T4_before(frame)', 'T4_after(frame)', 'duration_t(ms)', 'duration_f(ms)'])
                t0_events = [e for e in self.events if e.event_type == 'T0']
                t4_events = [e for e in self.events if e.event_type == 'T4']
                for t0 in t0_events:
                    t4 = next((e for e in t4_events if e.round_num == t0.round_num), None)
                    duration_t, duration_f = self._calculate_durations(t0, t4)
                    
                    writer.writerow([
                        t0.round_num, 
                        t0.before_ocr, t0.after_ocr,
                        t0.before_frame, t0.after_frame,
                        t4.before_ocr if t4 else 'N/A', t4.after_ocr if t4 else 'N/A',
                        t4.before_frame if t4 else 'N/A', t4.after_frame if t4 else 'N/A',
                        duration_t, duration_f
                    ])

            print(f"\n结果保存到: {result_path}")
            print(f"汇总保存到: {summary_path}")
        except PermissionError:
            # 文件被占用，使用备用文件名
            result_path = str(self.result_dir / 'results_new.csv')
            summary_path = str(self.result_dir / 'results_summary_new.csv')
            print(f"\n原文件被占用，保存到: {result_path}")
            with open(result_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['轮次', '事件', '帧索引', '帧文件', '时间戳', '置信度', '详情'])
                for event in self.events:
                    writer.writerow([
                        event.round_num, event.event_type, event.frame_index,
                        event.frame_file, event.timestamp_str,
                        f"{event.confidence:.3f}", event.details
                    ])
            with open(summary_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['轮次', 'T0_before(OCR)', 'T0_after(OCR)', 'T0_before(frame)', 'T0_after(frame)', 'T4_before(OCR)', 'T4_after(OCR)', 'T4_before(frame)', 'T4_after(frame)', 'duration_t(ms)', 'duration_f(ms)'])
                t0_events = [e for e in self.events if e.event_type == 'T0']
                t4_events = [e for e in self.events if e.event_type == 'T4']
                for t0 in t0_events:
                    t4 = next((e for e in t4_events if e.round_num == t0.round_num), None)
                    duration_t, duration_f = self._calculate_durations(t0, t4)
                    
                    writer.writerow([
                        t0.round_num, 
                        t0.before_ocr, t0.after_ocr,
                        t0.before_frame, t0.after_frame,
                        t4.before_ocr if t4 else 'N/A', t4.after_ocr if t4 else 'N/A',
                        t4.before_frame if t4 else 'N/A', t4.after_frame if t4 else 'N/A',
                        duration_t, duration_f
                    ])


def main():
    config_path = 'config.yaml'
    start_time = None
    end_time = None
    video_path = None
    output_root = None
    platform = None

    # 解析命令行参数
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == '--start' and i + 1 < len(args):
            start_time = args[i + 1]
            i += 2
        elif args[i] == '--end' and i + 1 < len(args):
            end_time = args[i + 1]
            i += 2
        elif args[i] == '--video' and i + 1 < len(args):
            video_path = args[i + 1]
            i += 2
        elif args[i] == '--output' and i + 1 < len(args):
            output_root = args[i + 1]
            i += 2
        elif args[i] == '--platform' and i + 1 < len(args):
            platform = args[i + 1]
            i += 2
        elif args[i].endswith('.yaml') or args[i].endswith('.yml'):
            config_path = args[i]
            i += 1
        else:
            i += 1

    if start_time is None and end_time is None:
        print("未指定 start/end，将检测完整视频。")
    elif start_time is None:
        print("未指定 start，将从视频开始检测。")
    elif end_time is None:
        print("未指定 end，将检测到视频结束。")

    try:
        detector = WhatsAppDetector(
            config_path,
            start_time,
            end_time,
            video_path=video_path,
            output_root=output_root,
            platform=platform,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"初始化失败: {exc}")
        sys.exit(1)

    detector.run()


if __name__ == '__main__':
    main()
