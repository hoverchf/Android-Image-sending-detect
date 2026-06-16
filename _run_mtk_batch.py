"""仅跑 calibration/MTK 目录下的视频，汇总 T4 命中率。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import yaml

from detect import PLATFORM_LABELS, PLATFORM_MTK, WhatsAppDetector, probe_video_info
from _run_calibration_batch import CALIB_DIR, OUTPUT_ROOT, is_valid_t4, summarize_run

ROOT = Path(__file__).resolve().parent


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").open(encoding="utf-8"))
    video_dir = CALIB_DIR / "MTK"
    videos = sorted(video_dir.glob("*.mp4"))
    if not videos:
        print(f"未找到视频: {video_dir}")
        sys.exit(1)

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    print(f"MTK 批量跑测: {len(videos)} 条视频 (v2.7)\n")

    total_t0 = total_t4 = 0
    for idx, video_path in enumerate(videos, 1):
        info = probe_video_info(str(video_path))
        run_output = OUTPUT_ROOT / "MTK" / f"{video_path.stem}_{tag}"
        print("=" * 60)
        print(f"[{idx}/{len(videos)}] {video_path.name}")
        print(f"  分辨率: {info.get('width')}x{info.get('height')}")

        detector = WhatsAppDetector(
            str(ROOT / "config.yaml"),
            None,
            None,
            video_path=str(video_path),
            output_root=str(run_output),
            platform=PLATFORM_MTK,
        )
        detector.run()
        stats = summarize_run(detector)
        t0_n, t4_n = stats["t0_count"], stats["t4_count"]
        total_t0 += t0_n
        total_t4 += t4_n
        print(f"  结果: T0 {t0_n} / T4 {t4_n} (timeout {stats['t4_timeout_count']})")
        print(f"  详情: {detector.run_output_dir}")

    print("\n" + "=" * 60)
    print(f"MTK 合计: T4 {total_t4}/{total_t0} ({100*total_t4/max(total_t0,1):.1f}%)")


if __name__ == "__main__":
    main()
