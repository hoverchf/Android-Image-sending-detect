"""对新视频跑检测，看 debug 输出"""
from detect import WhatsAppDetector

VIDEO = r"D:\数据业务分析\印度5G项目\WhatsApp image send\DUT 2 TC015 JIO 5G JIO\Screen_Recording_20260603_153059.mp4"
detector = WhatsAppDetector(
    "config.yaml",
    None, None,
    video_path=VIDEO,
    output_root=r"D:\TRAE_Agent\video\debug_new_video_run",
)
detector.run()
