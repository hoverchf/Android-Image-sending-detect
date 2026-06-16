"""平台差异化检测引擎：MTK 与 Qualcomm 逻辑完全独立。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from platforms.mtk import MtkPlatformEngine
from platforms.qualcomm import QualcommPlatformEngine

if TYPE_CHECKING:
    from detect import WhatsAppDetector

PLATFORM_QUALCOMM = 'qualcomm'
PLATFORM_MTK = 'mtk'


def create_platform_engine(detector: 'WhatsAppDetector', platform: str):
    if platform == PLATFORM_MTK:
        return MtkPlatformEngine(detector)
    if platform == PLATFORM_QUALCOMM:
        return QualcommPlatformEngine(detector)
    raise ValueError(f'未知平台: {platform}')
