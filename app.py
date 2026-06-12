import contextlib
import io
import queue
import sys
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from detect import (
    VERSION,
    WhatsAppDetector,
    format_video_info_text,
    probe_video_info,
    resolve_analysis_time_range,
)


def get_app_dir() -> Path:
    """返回 exe 所在目录；源码运行时返回 app.py 所在目录"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_path(name: str) -> Path:
    """返回打包资源路径；PyInstaller onefile 下资源位于 _MEIPASS"""
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir:
        return Path(bundle_dir) / name
    return Path(__file__).with_name(name)


APP_DIR = get_app_dir()
CONFIG_PATH = get_resource_path("config.yaml")


class QueueWriter(io.TextIOBase):
    def __init__(self, log_queue: queue.Queue):
        self.log_queue = log_queue

    def write(self, text):
        if text:
            self.log_queue.put(text)
        return len(text)

    def flush(self):
        return None


class WhatsAppDetectorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"WhatsApp 图片发送耗时检测器 v{VERSION}")
        self.root.geometry("860x620")

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.worker: threading.Thread | None = None
        self._progress_mark_active = False  # 是否存在进度行覆盖标记
        self._logged_video_path: str | None = None

        self.default_dir = APP_DIR
        default_video = self._find_default_video(self.default_dir)
        default_output = str(self.default_dir)

        self.video_var = tk.StringVar(value=default_video)
        self.output_var = tk.StringVar(value=default_output)
        self.start_var = tk.StringVar()
        self.end_var = tk.StringVar()

        self._build_ui()
        self._poll_logs()

    def _find_default_video(self, directory: Path) -> str:
        video_patterns = ("*.mp4", "*.mov", "*.mkv", "*.avi")
        videos = []
        for pattern in video_patterns:
            videos.extend(directory.glob(pattern))
        return str(videos[0]) if len(videos) == 1 else ""

    def _build_ui(self):
        # ---- 菜单栏 ----
        menubar = tk.Menu(self.root)
        menubar.add_command(label="帮助 / About", command=self._show_about)
        self.root.config(menu=menubar)

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        title = ttk.Label(main, text="WhatsApp 图片发送耗时检测器", font=("Microsoft YaHei UI", 16, "bold"))
        title.pack(anchor=tk.W)

        hint = ttk.Label(
            main,
            text=(
                "请选择待分析视频，输入检测起止时间。start/end 可留空，表示从视频开始检测到视频结束。"
                "时间格式支持 HH:MM:SS、MM:SS 或纯秒数，例如 08:10、09:35、490。"
                "视频选择和输出目录默认使用程序所在目录。"
            ),
            wraplength=820,
        )
        hint.pack(anchor=tk.W, pady=(6, 14))

        form = ttk.Frame(main)
        form.pack(fill=tk.X)
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="视频文件:").grid(row=0, column=0, sticky=tk.W, pady=5)
        ttk.Entry(form, textvariable=self.video_var).grid(row=0, column=1, sticky=tk.EW, padx=8)
        ttk.Button(form, text="选择视频", command=self._choose_video).grid(row=0, column=2, sticky=tk.E)

        ttk.Label(form, text="开始时间 start:").grid(row=1, column=0, sticky=tk.W, pady=5)
        ttk.Entry(form, textvariable=self.start_var, width=24).grid(row=1, column=1, sticky=tk.W, padx=8)
        ttk.Label(form, text="可留空，示例: 08:10").grid(row=1, column=1, sticky=tk.E, padx=8)

        ttk.Label(form, text="结束时间 end:").grid(row=2, column=0, sticky=tk.W, pady=5)
        ttk.Entry(form, textvariable=self.end_var, width=24).grid(row=2, column=1, sticky=tk.W, padx=8)
        ttk.Label(form, text="可留空，示例: 09:35").grid(row=2, column=1, sticky=tk.E, padx=8)

        ttk.Label(form, text="输出目录:").grid(row=3, column=0, sticky=tk.W, pady=5)
        ttk.Entry(form, textvariable=self.output_var).grid(row=3, column=1, sticky=tk.EW, padx=8)
        ttk.Button(form, text="选择目录", command=self._choose_output).grid(row=3, column=2, sticky=tk.E)

        actions = ttk.Frame(main)
        actions.pack(fill=tk.X, pady=(12, 8))
        self.run_button = ttk.Button(actions, text="开始分析", command=self._start_detection)
        self.run_button.pack(side=tk.LEFT)
        ttk.Button(actions, text="清空日志", command=self._clear_log).pack(side=tk.LEFT, padx=8)

        output_note = ttk.Label(
            main,
            text="输出结构: <输出目录>/<视频名>_<运行时间>/debug 存放 T0/T4 前后帧，result 存放 CSV 结果。",
        )
        output_note.pack(anchor=tk.W, pady=(0, 8))

        log_frame = ttk.LabelFrame(main, text="运行日志")
        log_frame.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(log_frame, wrap=tk.WORD, height=20)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.configure(yscrollcommand=scroll.set)

    def _choose_video(self):
        path = filedialog.askopenfilename(
            title="选择视频文件",
            initialdir=str(self.default_dir),
            filetypes=[("Video Files", "*.mp4 *.mov *.mkv *.avi"), ("All Files", "*.*")],
        )
        if path:
            self.video_var.set(path)
            self._log_video_info(path)

    def _log_video_info(self, video_path: str):
        """选择视频后预读并输出基本信息"""
        self._logged_video_path = video_path
        info = probe_video_info(video_path)
        self._append_log("\n=== 视频信息 ===\n")
        self._append_log(format_video_info_text(info) + "\n")

    def _choose_output(self):
        path = filedialog.askdirectory(title="选择输出目录", initialdir=str(self.default_dir))
        if path:
            self.output_var.set(path)

    def _validate_inputs(self):
        video = self.video_var.get().strip()
        start = self.start_var.get().strip()
        end = self.end_var.get().strip()
        output = self.output_var.get().strip()

        if not video:
            messagebox.showerror("缺少视频", "请选择待分析视频文件。")
            return None
        if not Path(video).exists():
            messagebox.showerror("视频不存在", f"视频文件不存在:\n{video}")
            return None
        if not output:
            messagebox.showerror("缺少输出目录", "请选择输出目录。")
            return None

        info = probe_video_info(video)
        try:
            resolve_analysis_time_range(start or None, end or None, info.get('duration_s'))
        except ValueError as exc:
            messagebox.showerror("时间范围无效", str(exc))
            return None

        return video, start or None, end or None, output, info

    def _start_detection(self):
        values = self._validate_inputs()
        if values is None:
            return
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("正在运行", "当前已有检测任务在运行。")
            return

        video, start, end, output, info = values
        time_range = resolve_analysis_time_range(start, end, info.get('duration_s'))

        self.run_button.configure(state=tk.DISABLED)
        self._append_log("\n=== 开始分析 ===\n")
        self._append_log(f"视频: {video}\n")
        if self._logged_video_path != video:
            self._append_log(format_video_info_text(info) + "\n")
        self._append_log("[分析时间范围]\n")
        self._append_log(f"  开始时间: {time_range.start_display}\n")
        self._append_log(f"  结束时间: {time_range.end_display}\n")
        if time_range.end_seconds is not None:
            span = time_range.end_seconds - time_range.start_seconds
            self._append_log(
                f"  分析时长: {span:.1f}s ({span / 60:.1f} 分钟)\n"
            )
        self._append_log(f"输出根目录: {output}\n")

        self.worker = threading.Thread(
            target=self._run_detection,
            args=(video, start, end, output),
            daemon=True,
        )
        self.worker.start()

    def _run_detection(self, video, start, end, output):
        writer = QueueWriter(self.log_queue)
        try:
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                detector = WhatsAppDetector(
                    str(CONFIG_PATH),
                    start,
                    end,
                    video_path=video,
                    output_root=output,
                )
                detector.run()
                print(f"\n分析完成，输出目录: {detector.run_output_dir}")
        except Exception:
            self.log_queue.put("\n[错误]\n")
            self.log_queue.put(traceback.format_exc())
        finally:
            self.log_queue.put("\n=== 任务结束 ===\n")
            self.log_queue.put("__DONE__")

    def _poll_logs(self):
        while True:
            try:
                msg = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if msg == "__DONE__":
                self.run_button.configure(state=tk.NORMAL)
            else:
                self._append_log(msg)
        self.root.after(100, self._poll_logs)

    def _append_log(self, text):
        if text.startswith('\r'):
            # 进度行：覆盖上一条进度内容，实现单行刷新
            text = text[1:]  # 去掉 \r
            if self._progress_mark_active:
                # 删除上次进度文本（从标记处到末尾内容，不含隐式末尾换行）
                self.log_text.delete("progress_start", "end-1c")
            else:
                # 首次进度：在当前末尾设置标记（left gravity = 插入内容后标记留在左侧）
                self.log_text.mark_set("progress_start", "end-1c")
                self.log_text.mark_gravity("progress_start", "left")
                self._progress_mark_active = True
            if text:
                self.log_text.insert("progress_start", text)
        else:
            # 普通输出：追加，并重置进度标记（进度行已固化为历史记录）
            self._progress_mark_active = False
            self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)

    def _clear_log(self):
        self.log_text.delete("1.0", tk.END)
        self._progress_mark_active = False

    def _show_about(self):
        win = tk.Toplevel(self.root)
        win.title("关于 / About")
        win.resizable(False, False)
        win.grab_set()  # 模态

        outer = ttk.Frame(win, padding=24)
        outer.pack(fill=tk.BOTH, expand=True)

        # 标题
        ttk.Label(
            outer,
            text="WhatsApp 图片发送耗时检测器",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(anchor=tk.W)
        ttk.Label(outer, text=f"Version {VERSION}", foreground="#555").pack(anchor=tk.W, pady=(2, 14))

        ttk.Separator(outer, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(0, 14))

        # 作者信息
        info_frame = ttk.LabelFrame(outer, text="作者信息", padding=10)
        info_frame.pack(fill=tk.X, pady=(0, 12))
        rows = [
            ("作者",    "Howard（成厚发）"),
            ("邮箱",    "houfa.cheng@transsion.com"),
            ("电话",    "15021382005"),
        ]
        for label, value in rows:
            row = ttk.Frame(info_frame)
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=f"{label}：", width=6, anchor=tk.E).pack(side=tk.LEFT)
            ttk.Label(row, text=value, foreground="#1a1a8c").pack(side=tk.LEFT)

        # 运行环境 & 依赖
        env_frame = ttk.LabelFrame(outer, text="运行环境 & 依赖", padding=10)
        env_frame.pack(fill=tk.X, pady=(0, 12))
        env_items = [
            ("操作系统",  "Windows 10 / 11（64 位）"),
            ("内存要求",  "建议 4 GB 以上；全视频分析峰值内存约 500 MB"),
            ("磁盘空间",  "临时帧文件约 400 MB / 小时视频，分析完成后自动清理"),
            ("Tesseract-OCR", "5.0 以上；安装后加入 PATH 或设置环境变量 TESSERACT_CMD"),
            ("FFmpeg",   "4.0 以上；安装后加入 PATH 或设置环境变量 FFMPEG_CMD"),
        ]
        for label, value in env_items:
            row = ttk.Frame(env_frame)
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=f"{label}：", width=16, anchor=tk.E).pack(side=tk.LEFT)
            ttk.Label(row, text=value, wraplength=380, justify=tk.LEFT).pack(side=tk.LEFT, padx=(4, 0))

        # 环境变量说明
        env_var_frame = ttk.LabelFrame(outer, text="环境变量配置示例（如未加入 PATH）", padding=10)
        env_var_frame.pack(fill=tk.X, pady=(0, 14))
        example = (
            "TESSERACT_CMD=C:\\Program Files\\Tesseract-OCR\\tesseract.exe\n"
            "FFMPEG_CMD=C:\\ffmpeg\\bin\\ffmpeg.exe"
        )
        code_text = tk.Text(
            env_var_frame, height=2, wrap=tk.NONE,
            background="#f5f5f5", relief=tk.FLAT,
            font=("Courier New", 9),
        )
        code_text.insert("1.0", example)
        code_text.configure(state=tk.DISABLED)
        code_text.pack(fill=tk.X)

        ttk.Button(outer, text="关闭", command=win.destroy).pack(anchor=tk.E)

        # 居中显示
        win.update_idletasks()
        pw, ph = self.root.winfo_x(), self.root.winfo_y()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        ww, wh = win.winfo_width(), win.winfo_height()
        win.geometry(f"+{pw + (rw - ww) // 2}+{ph + (rh - wh) // 2}")


def main():
    root = tk.Tk()
    app = WhatsAppDetectorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
