"""仅跑 calibration/Qual 目录下的视频，汇总 T4 命中率。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import yaml

from detect import PLATFORM_LABELS, PLATFORM_QUALCOMM, WhatsAppDetector, probe_video_info
from _run_calibration_batch import CALIB_DIR, OUTPUT_ROOT, summarize_run

ROOT = Path(__file__).resolve().parent


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").open(encoding="utf-8"))
    video_dir = CALIB_DIR / "Qual"
    videos = sorted(video_dir.glob("*.mp4"))
    if not videos:
        print(f"未找到视频: {video_dir}")
        sys.exit(1)

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    print(f"Qualcomm 批量跑测: {len(videos)} 条视频\n")

    total_t0 = total_t4 = 0
    for idx, video_path in enumerate(videos, 1):
        info = probe_video_info(str(video_path))
        run_output = OUTPUT_ROOT / "Qual" / f"{video_path.stem}_{tag}"
        print("=" * 60)
        print(f"[{idx}/{len(videos)}] {video_path.name}")
        print(f"  分辨率: {info.get('width')}x{info.get('height')}")

        detector = WhatsAppDetector(
            str(ROOT / "config.yaml"),
            None,
            None,
            video_path=str(video_path),
            output_root=str(run_output),
            platform=PLATFORM_QUALCOMM,
        )
        detector.run()
        stats = summarize_run(detector)
        t0_n, t4_n = stats["t0_count"], stats["t4_count"]
        total_t0 += t0_n
        total_t4 += t4_n
        miss = [r["round"] for r in stats["rounds"] if not r["t4_ok"]]
        print(f"  结果: T0 {t0_n} / T4 {t4_n} (timeout {stats['t4_timeout_count']})"
              f" miss R{miss}")
        print(f"  详情: {detector.run_output_dir}")

    print("\n" + "=" * 60)
    print(f"Qualcomm 合计: T4 {total_t4}/{total_t0} ({100 * total_t4 / max(total_t0, 1):.1f}%)")


if __name__ == "__main__":
    main()
