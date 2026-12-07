"""Video preview with a seek bar for placing chapter markers."""
import queue
import subprocess
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from dvd import SUBPROCESS_OPTIONS

SIZE = (640, 360)
FPS = 12
FRAME_BYTES = SIZE[0] * SIZE[1] * 3


class FrameStream:
    def __init__(self, path, position, playing):
        self.frames = queue.Queue(maxsize=2)
        self.stop = Event()
        self.done = Event()
        self.error = ""
        self.process = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{position:.3f}",
             "-i", path, "-map", "0:V:0", "-an", "-vf",
             "scale=w='2*trunc(min(640,360*dar)/2)':h='2*trunc(min(360,640/dar)/2)',setsar=1,"
             "pad=640:360:(ow-iw)/2:(oh-ih)/2,fps=12",
             *([] if playing else ["-frames:v", "1"]),
             "-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **SUBPROCESS_OPTIONS,
        )
        Thread(target=self.read, daemon=True).start()

    def read(self):
        with self.process.stdout as source:
            while not self.stop.is_set():
                data = source.read(FRAME_BYTES)
                if len(data) != FRAME_BYTES:
                    break
                while not self.stop.is_set():
                    try:
                        self.frames.put(data, timeout=0.1)
                        break
                    except queue.Full:
                        continue
        if self.process.wait() and not self.stop.is_set():
            self.error = "映像をプレビューできませんでした。"
        self.done.set()

    def close(self):
        self.stop.set()
        if self.process.poll() is None:
            self.process.terminate()


class ChapterPreview:
    def __init__(self, parent, path, duration, on_chapter, *, has_audio=False):
        self.path, self.duration, self.on_chapter = path, duration, on_chapter
        self.has_audio = has_audio
        self.audio = None
        self.play_started = None
        self.play_position = 0.0
        self.position = 0.0
        self.displayed = None
        self.next_position = 0.0
        self.playing = False
        self.stream = None
        self.timer = None
        self.dragging = False
        self.window = tk.Toplevel(parent)
        self.window.title("動画を見ながら章を追加")
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.grab_set()
        self.canvas = tk.Canvas(self.window, width=SIZE[0], height=SIZE[1],
                                bg="black", highlightthickness=0)
        self.canvas.pack()
        self.frame = self.canvas.create_image(0, 0, anchor="nw")
        controls = ttk.Frame(self.window, padding=12)
        controls.pack(fill="x")
        self.time = ttk.Label(controls)
        self.time.pack(anchor="w")
        self.seek = ttk.Scale(controls, from_=0, to=max(0, duration - 1 / FPS),
                              command=self.seek_changed)
        self.seek.pack(fill="x", pady=6)
        self.seek.bind("<ButtonPress-1>", self.begin_seek)
        self.seek.bind("<ButtonRelease-1>", self.finish_seek)
        self.play_button = ttk.Button(controls, text="再生", command=self.toggle)
        self.play_button.pack(side="left")
        ttk.Button(controls, text="この位置を章に追加", command=self.mark).pack(side="left", padx=8)
        ttk.Button(controls, text="閉じる", command=self.close).pack(side="right")
        self.marker_status = ttk.Label(self.window, padding=(12, 0, 12, 10))
        self.marker_status.pack(anchor="w")
        self.update_time(0)
        self.start()

    def update_time(self, position):
        minutes, seconds = divmod(position, 60)
        self.time.configure(text=f"{int(minutes)}:{seconds:06.3f} / {self.duration:.1f} 秒")

    def stop(self):
        if self.timer is not None:
            self.window.after_cancel(self.timer)
            self.timer = None
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        if self.audio is not None:
            if self.audio.poll() is None:
                self.audio.terminate()
            Thread(target=self.audio.wait, daemon=True).start()
            self.audio = None
        self.play_started = None
        self.playing = False
        self.play_button.configure(text="再生")

    def start(self, playing=False):
        self.stop()
        try:
            self.stream = FrameStream(self.path, self.position, playing)
        except OSError as error:
            self.marker_status.configure(text=str(error))
            return
        self.next_position = self.position
        self.playing = playing
        self.play_button.configure(text="一時停止" if playing else "再生")
        self.tick()

    def begin_playback(self):
        self.play_started = monotonic()
        self.play_position = self.position
        if self.has_audio:
            try:
                self.audio = subprocess.Popen(
                    ["ffplay", "-hide_banner", "-loglevel", "error", "-nodisp", "-autoexit",
                     "-vn", "-ss", f"{self.position:.3f}", self.path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, **SUBPROCESS_OPTIONS,
                )
            except OSError:
                self.marker_status.configure(text="音声プレーヤーを起動できませんでした。")

    def tick(self):
        self.timer = None
        try:
            data = self.stream.frames.get_nowait()
        except queue.Empty:
            if self.stream.done.is_set():
                if self.stream.error:
                    self.marker_status.configure(text=self.stream.error)
                self.stop()
            else:
                self.timer = self.window.after(20, self.tick)
            return
        self.photo = ImageTk.PhotoImage(Image.frombytes("RGB", SIZE, data), master=self.window)
        self.canvas.itemconfigure(self.frame, image=self.photo)
        self.position = min(self.next_position, self.duration)
        self.displayed = self.position
        self.seek.set(self.position)
        self.update_time(self.position)
        self.next_position += 1 / FPS
        if self.playing:
            if self.play_started is None:
                self.begin_playback()
            if self.audio is not None and self.audio.poll() not in (None, 0):
                self.marker_status.configure(text="音声を出力できませんでした。")
                self.audio = None
            elapsed = monotonic() - self.play_started
            wait = self.next_position - self.play_position - elapsed
            self.timer = self.window.after(max(1, round(wait * 1000)), self.tick)

    def toggle(self):
        if self.playing:
            self.stop()
        else:
            if self.position >= self.duration - 2 / FPS:
                self.position = 0
            self.start(playing=True)

    def begin_seek(self, _event):
        self.dragging = True
        self.stop()

    def seek_changed(self, value):
        if self.dragging:
            self.update_time(float(value))

    def finish_seek(self, _event):
        self.dragging = False
        self.position = self.seek.get()
        self.displayed = None
        self.start()

    def mark(self):
        self.stop()
        if self.displayed is None:
            self.marker_status.configure(text="映像が表示されてから章を追加してください。")
            return
        try:
            name = self.on_chapter(round(self.displayed, 3), self.window)
        except ValueError as error:
            messagebox.showinfo("章を追加", str(error), parent=self.window)
            return
        if name:
            self.marker_status.configure(text=f"追加しました：{name}")

    def close(self):
        self.stop()
        self.window.destroy()
