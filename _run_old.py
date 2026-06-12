"""对老视频跑检测"""
from detect import WhatsAppDetector

VIDEO = r"D:/数据业务分析/印度5G项目/WhatsApp image send/DUT 1 TC016 JIO 4G/Screen_Recording_20260603_160325.mp4"
detector = WhatsAppDetector(
    "config.yaml",
    None, None,
    video_path=VIDEO,
    output_root=r"D:\TRAE_Agent\video\debug_old_video_run",
)
detector.run()
