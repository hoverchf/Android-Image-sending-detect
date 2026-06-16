"""批量跑 calibration/MTK 与 calibration/Qual 目录下的视频，汇总 T0/T4 结果。"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

import yaml

from detect import (
    PLATFORM_LABELS,
    PLATFORM_MTK,
    PLATFORM_QUALCOMM,
    WhatsAppDetector,
    guess_platform_from_video,
    probe_video_info,
)

ROOT = Path(__file__).resolve().parent
CALIB_DIR = ROOT / "calibration"
OUTPUT_ROOT = CALIB_DIR / "results"


def iter_videos(folder: str, platform: str) -> list[tuple[Path, str]]:
    video_dir = CALIB_DIR / folder
    if not video_dir.is_dir():
        return []
    items: list[tuple[Path, str]] = []
    for path in sorted(video_dir.glob("*.mp4")):
        items.append((path, platform))
    return items


def is_valid_t4(event) -> bool:
    """有效 T4：有真实帧索引，且非 timeout 占位事件。"""
    return event.frame_index >= 0 and event.details != "timeout"


def summarize_run(detector: WhatsAppDetector) -> dict:
    t0 = [e for e in detector.events if e.event_type == "T0"]
    t4 = [e for e in detector.events if e.event_type == "T4"]
    t4_valid = [e for e in t4 if is_valid_t4(e)]
    t4_by_round = {e.round_num: e for e in t4}
    rows = []
    for t0_event in t0:
        t4_event = t4_by_round.get(t0_event.round_num)
        rows.append(
            {
                "round": t0_event.round_num,
                "t0_frame": t0_event.frame_index,
                "t0_conf": f"{t0_event.confidence:.3f}",
                "t4_frame": t4_event.frame_index if t4_event else -1,
                "t4_conf": f"{t4_event.confidence:.3f}" if t4_event else "",
                "t4_ok": t4_event is not None and is_valid_t4(t4_event),
            }
        )
    return {
        "t0_count": len(t0),
        "t4_count": len(t4_valid),
        "t4_timeout_count": len(t4) - len(t4_valid),
        "rounds": rows,
    }


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").open(encoding="utf-8"))
    jobs: list[tuple[Path, str]] = []
    jobs.extend(iter_videos("MTK", PLATFORM_MTK))
    jobs.extend(iter_videos("Qual", PLATFORM_QUALCOMM))

    if not jobs:
        print(f"未找到视频: {CALIB_DIR}/MTK 或 {CALIB_DIR}/Qual")
        sys.exit(1)

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    batch_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    summary_path = OUTPUT_ROOT / f"batch_summary_{batch_tag}.csv"

    print(f"批量标定跑测: {len(jobs)} 条视频")
    print(f"输出目录: {OUTPUT_ROOT}\n")

    summary_rows: list[dict] = []

    for idx, (video_path, platform) in enumerate(jobs, start=1):
        info = probe_video_info(str(video_path))
        guessed = guess_platform_from_video(info, str(video_path), cfg, ROOT)
        folder = "MTK" if platform == PLATFORM_MTK else "Qual"
        run_output = OUTPUT_ROOT / folder / video_path.stem

        print("=" * 60)
        print(f"[{idx}/{len(jobs)}] {video_path.name}")
        print(f"  平台: {PLATFORM_LABELS.get(platform, platform)}")
        print(f"  分辨率: {info.get('width')}x{info.get('height')}, "
              f"时长: {info.get('duration_s', 0):.0f}s")
        if guessed != platform:
            print(f"  [警告] 自动推断为 {guessed}，仍按目录使用 {platform}")

        try:
            detector = WhatsAppDetector(
                str(ROOT / "config.yaml"),
                None,
                None,
                video_path=str(video_path),
                output_root=str(run_output),
                platform=platform,
            )
            detector.run()
            stats = summarize_run(detector)
            print(f"  结果: T0 {stats['t0_count']} / T4 {stats['t4_count']}"
                  f" (timeout {stats['t4_timeout_count']})")
            print(f"  详情: {detector.run_output_dir}")
        except Exception as exc:
            print(f"  [失败] {exc}")
            summary_rows.append(
                {
                    "folder": folder,
                    "video": video_path.name,
                    "platform": platform,
                    "resolution": f"{info.get('width')}x{info.get('height')}",
                    "duration_s": info.get("duration_s"),
                    "t0_count": "",
                    "t4_count": "",
                    "t4_rate": "",
                    "status": f"ERROR: {exc}",
                    "output_dir": "",
                }
            )
            continue

        t0_n = stats["t0_count"]
        t4_n = stats["t4_count"]
        rate = f"{t4_n}/{t0_n}" if t0_n else "0/0"
        summary_rows.append(
            {
                "folder": folder,
                "video": video_path.name,
                "platform": platform,
                "resolution": f"{info.get('width')}x{info.get('height')}",
                "duration_s": f"{info.get('duration_s', 0):.1f}",
                "t0_count": t0_n,
                "t4_count": t4_n,
                "t4_rate": rate,
                "status": "OK" if t4_n == t0_n and t0_n > 0 else "PARTIAL",
                "output_dir": str(detector.run_output_dir),
            }
        )

    with summary_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "folder", "video", "platform", "resolution", "duration_s",
                "t0_count", "t4_count", "t4_rate", "status", "output_dir",
            ],
        )
        writer.writeheader()
        writer.writerows(summary_rows)

    print("\n" + "=" * 60)
    print(f"批量完成，汇总: {summary_path}")
    for row in summary_rows:
        print(f"  {row['video']}: T0={row['t0_count']} T4={row['t4_count']} ({row['status']})")


if __name__ == "__main__":
    main()
