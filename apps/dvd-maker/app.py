"""Desktop interface for creating an ISO with dvd.py."""
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk


from PIL import Image, ImageDraw, ImageTk

from dvd import (SUBPROCESS_OPTIONS, chapter_seconds, chapters_for, menu_image,
                 page_buttons, project_menus)
from preview import ChapterPreview

UPLOAD_FOLDER = Path("/workspace/dvd-input")
PROJECT_TYPES = [("DVDプロジェクト", "*.dvdproject"), ("すべて", "*")]


# Icon paths use a 24 × 24 coordinate grid.
ICON_PATHS = {
    "open": (((3, 18), (3, 6), (9, 6), (11, 9), (21, 9), (19, 18), (3, 18)),
             ((3, 18), (7, 11), (20, 11))),
    "save": (((4, 4), (17, 4), (20, 7), (20, 20), (4, 20), (4, 4)),
             ((8, 4), (8, 9), (16, 9), (16, 4)),
             ((8, 20), (8, 13), (16, 13), (16, 20))),
    "save_as": (((3, 4), (15, 4), (18, 7), (18, 10)), ((3, 4), (3, 20), (11, 20)),
                ((7, 4), (7, 9), (14, 9), (14, 4)),
                ((11, 18), (17, 12), (21, 16), (15, 22), (11, 22), (11, 18))),
    "video": (((13, 5), (3, 5), (3, 19), (13, 19)),
              ((7, 9), (11, 12), (7, 15), (7, 9)), ((18, 8), (18, 16)), ((14, 12), (22, 12))),
    "film": (((3, 5), (21, 5), (21, 19), (3, 19), (3, 5)),
             ((9, 8), (15, 12), (9, 16), (9, 8))),
    "chapter": (((5, 21), (5, 4), (16, 4), (16, 10), (5, 10)),
                ((17, 12), (17, 20)), ((13, 16), (21, 16))),
    "delete": (((4, 6), (20, 6)), ((9, 6), (9, 3), (15, 3), (15, 6)),
               ((6, 6), (7, 21), (17, 21), (18, 6)), ((10, 10), (10, 17)), ((14, 10), (14, 17))),
    "edit": (((4, 16), (16, 4), (20, 8), (8, 20), (4, 20), (4, 16)), ((14, 6), (18, 10))),
    "up": (((12, 20), (12, 4)), ((5, 11), (12, 4), (19, 11))),
    "down": (((12, 4), (12, 20)), ((5, 13), (12, 20), (19, 13))),
    "image": (((3, 5), (21, 5), (21, 19), (3, 19), (3, 5)),
              ((4, 17), (9, 12), (13, 16), (17, 11), (21, 15)), ((8, 9), (8, 10))),
    "menu": (((3, 4), (21, 4), (21, 20), (3, 20), (3, 4)),
             ((5, 8), (19, 8)), ((6, 12), (10, 12)), ((14, 12), (18, 12)),
             ((6, 16), (10, 16)), ((14, 16), (18, 16))),
    "iso": (),
}


def make_icon(name, color):
    scale = 3
    canvas = Image.new("RGBA", (72, 72))
    draw = ImageDraw.Draw(canvas)
    for path in ICON_PATHS[name]:
        draw.line([(x * scale, y * scale) for x, y in path], fill=color, width=5, joint="curve")
    if name == "iso":
        draw.ellipse((9, 9, 63, 63), outline=color, width=5)
        draw.ellipse((29, 29, 43, 43), outline=color, width=5)
        draw.line((45, 26, 54, 17), fill=color, width=5)
    return canvas.resize((24, 24), Image.Resampling.LANCZOS)


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self.timer = None
        self.window = None
        for event in ("<Enter>", "<FocusIn>"):
            widget.bind(event, self.schedule, add="+")
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Destroy>"):
            widget.bind(event, self.hide, add="+")

    def schedule(self, _event):
        self.hide()
        self.timer = self.widget.after(450, self.show)

    def show(self):
        self.timer = None
        window = tk.Toplevel(self.widget)
        self.window = window
        window.withdraw()
        window.overrideredirect(True)
        ttk.Label(window, text=self.text, padding=(8, 4), relief="solid", borderwidth=1).pack()
        window.update_idletasks()
        x = min(self.widget.winfo_rootx(),
                window.winfo_screenwidth() - window.winfo_reqwidth() - 6)
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        if y + window.winfo_reqheight() > window.winfo_screenheight():
            y = self.widget.winfo_rooty() - window.winfo_reqheight() - 5
        window.geometry(f"+{max(0, x)}+{max(0, y)}")
        window.deiconify()

    def hide(self, _event=None):
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class DVDApp:
    def __init__(self, root, initial_videos=()):
        self.root = root
        self.videos = []
        self.background = ""
        self.events = queue.Queue()
        self.project_path = None
        self.saved_state = self.project_data()

        root.title("メニュー付きDVDメーカー")
        root.geometry("760x560")
        root.minsize(590, 430)
        frame = ttk.Frame(root, padding=18)
        frame.pack(fill="both", expand=True)
        files = ttk.Frame(frame)
        files.pack(fill="x", pady=(0, 8))
        self.icon_button(files, "open", "プロジェクトを開く", self.open_project).pack(side="left")
        self.icon_button(files, "save", "プロジェクトを保存", self.save_project).pack(side="left", padx=6)
        self.icon_button(files, "save_as", "名前を付けて保存", lambda: self.save_project(save_as=True)).pack(side="left")
        top = ttk.Frame(frame)
        top.pack(fill="x")
        self.icon_button(top, "video", "動画を追加", self.add_videos).pack(side="left")
        self.icon_button(top, "film", "映像で章を指定", self.preview_chapters).pack(side="left", padx=6)
        self.icon_button(top, "chapter", "章を追加", self.add_chapter).pack(side="left", padx=(0, 6))
        self.icon_button(top, "delete", "選択項目を削除", self.remove).pack(side="left")

        self.tree = ttk.Treeview(frame, columns=("time",), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="動画と章")
        self.tree.heading("time", text="開始時刻")
        self.tree.column("time", width=115, stretch=False)
        self.tree.pack(fill="both", expand=True, pady=12)
        self.tree.bind("<Double-1>", self.edit_row)
        editing = ttk.Frame(frame)
        editing.pack(fill="x", pady=(0, 8))
        self.icon_button(editing, "edit", "選択項目を編集", self.edit_entry).pack(side="left")
        self.icon_button(editing, "up", "動画を上へ", lambda: self.move_video(-1)).pack(side="left", padx=6)
        self.icon_button(editing, "down", "動画を下へ", lambda: self.move_video(1)).pack(side="left")

        row = ttk.Frame(frame)
        row.pack(fill="x")
        self.icon_button(row, "image", "背景画像を選択", self.choose_background).pack(side="left")
        self.background_label = ttk.Label(row, text="標準の背景")
        self.background_label.pack(side="left", padx=8)
        self.generate = self.icon_button(row, "iso", "ISOを作成", self.start)
        self.generate.pack(side="right")
        self.menu_preview = self.icon_button(row, "menu", "メニューを確認", self.start_menu_preview)
        self.menu_preview.pack(side="right", padx=(0, 6))
        self.status = ttk.Label(frame, text="動画の先頭はメニューに自動で追加されます。")
        self.status.pack(fill="x", pady=(10, 0))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        self.import_videos(initial_videos)

    def icon_button(self, parent, icon, label, command):
        color = "#176795" if icon == "iso" else "#273e51"
        image = ImageTk.PhotoImage(make_icon(icon, color), master=self.root)
        disabled = ImageTk.PhotoImage(make_icon(icon, "#8996a0"), master=self.root)
        button = ttk.Button(parent, text=label, image=(image, "disabled", disabled),
                            compound="none", padding=(8, 4), command=command, takefocus=True)
        button.icons = (image, disabled)
        button.tooltip = Tooltip(button, label)
        return button

    def project_data(self):
        return json.dumps({"videos": self.videos, "background": self.background}, ensure_ascii=False)

    def confirm_discard(self):
        if self.project_data() == self.saved_state:
            return True
        save = messagebox.askyesnocancel("未保存の変更", "編集中のプロジェクトを保存しますか？",
                                         parent=self.root)
        return save is False or (save is True and self.save_project())

    def save_project(self, save_as=False):
        path = self.project_path
        if path is None or save_as:
            chosen = filedialog.asksaveasfilename(
                parent=self.root, title="プロジェクトを保存", defaultextension=".dvdproject",
                initialfile=path.name if path else "chapter-dvd.dvdproject", filetypes=PROJECT_TYPES,
            )
            if not chosen:
                return False
            path = Path(chosen)

        data = json.loads(self.project_data())
        if self.background:
            data["background"] = self.portable_path(self.background, path.parent)
        for video in data["videos"]:
            video["file"] = self.portable_path(video["file"], path.parent)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                             dir=path.parent, prefix=".dvdproject-") as stream:
                temporary = Path(stream.name)
                json.dump({"version": 1, **data}, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temporary, path)
        except OSError as error:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            messagebox.showerror("プロジェクトを保存できませんでした", str(error), parent=self.root)
            return False
        self.project_path = path
        self.saved_state = self.project_data()
        self.root.title(f"メニュー付きDVDメーカー — {path.name}")
        self.status.configure(text=f"保存しました：{path}")
        return True

    @staticmethod
    def portable_path(value, folder):
        path = Path(value).resolve()
        return str(path.relative_to(folder)) if path.is_relative_to(folder) else str(path)

    def open_project(self):
        chosen = filedialog.askopenfilename(parent=self.root, title="プロジェクトを開く",
                                            filetypes=PROJECT_TYPES)
        if not chosen or not self.confirm_discard():
            return False
        path = Path(chosen)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or data.get("version", 1) != 1:
                raise ValueError("対応していないプロジェクト形式です。")
            if not isinstance(data["videos"], list) or not isinstance(data.get("background", ""), str):
                raise ValueError("プロジェクトの内容が正しくありません。")
            for video in data["videos"]:
                if (not isinstance(video["file"], str) or not video["file"]
                        or not isinstance(video["name"], str)
                        or not isinstance(video.get("chapters", []), list)):
                    raise ValueError("動画の設定が正しくありません。")
                video.setdefault("chapters", [])
                for chapter in video["chapters"]:
                    if not isinstance(chapter["name"], str):
                        raise ValueError("章名が正しくありません。")
                    chapter_seconds(chapter["time"])
        except (ValueError, OSError, KeyError, TypeError) as error:
            messagebox.showerror("プロジェクトを開けませんでした", str(error), parent=self.root)
            return False

        def locate(value):
            source = (path.parent / value).resolve()
            if source.is_file():
                return str(source), False
            messagebox.showinfo("素材の場所を指定", f"見つからないファイルを選び直してください。\n{source}",
                                parent=self.root)
            replacement = filedialog.askopenfilename(parent=self.root, title=f"素材を選択 · {source.name}")
            return replacement, True

        relocated = False
        for video in data["videos"]:
            video["file"], replaced = locate(video["file"])
            if not video["file"]:
                return False
            relocated |= replaced
        background = data.get("background", "")
        if background:
            background, replaced = locate(background)
            if not background:
                return False
            relocated |= replaced
        self.videos = data["videos"]
        self.background = background
        self.project_path = path
        self.saved_state = None if relocated else self.project_data()
        self.redraw("0" if self.videos else None)
        self.background_label.configure(text=Path(background).name if background else "標準の背景")
        self.root.title(f"メニュー付きDVDメーカー — {path.name}")
        self.status.configure(text="素材の場所を更新しました。プロジェクトを保存してください。"
                              if relocated else f"開きました：{path}")
        return True

    def selection(self):
        selected = self.tree.selection()
        if not selected:
            return None, None
        keys = selected[0].split(":")
        return int(keys[0]), int(keys[1]) if len(keys) == 2 else None

    def redraw(self, selected=None):
        self.tree.delete(*self.tree.get_children())
        for index, video in enumerate(self.videos):
            item = str(index)
            self.tree.insert("", "end", item, text=video["name"], values=("0:00",), open=True)
            for chapter, entry in enumerate(video["chapters"]):
                self.tree.insert(item, "end", f"{item}:{chapter}",
                                 text=entry["name"], values=(entry["time"],))
        if selected is not None:
            self.tree.selection_set(selected)

    def add_videos(self):
        initial_dir = UPLOAD_FOLDER if UPLOAD_FOLDER.is_dir() else Path.cwd()
        paths = filedialog.askopenfilenames(title="動画を選択", initialdir=initial_dir)
        self.import_videos(paths)

    def import_videos(self, paths):
        if paths:
            for path in paths:
                self.videos.append({"file": path, "name": Path(path).stem, "chapters": []})
            self.redraw(str(len(self.videos) - 1))

    @staticmethod
    def video_metadata(video):
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
             "-of", "json", video["file"]],
            capture_output=True, text=True, check=True, timeout=10, **SUBPROCESS_OPTIONS,
        )
        metadata = json.loads(result.stdout)
        duration = float(metadata["format"]["duration"])
        has_audio = any(stream["codec_type"] == "audio" for stream in metadata["streams"])
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("動画の長さを取得できませんでした。")
        return duration, has_audio

    def preview_chapters(self):
        index, _ = self.selection()
        if index is None:
            messagebox.showinfo("映像で章を指定", "先に一覧から動画を選択してください。")
            return
        video = self.videos[index]
        try:
            duration, has_audio = self.video_metadata(video)
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            messagebox.showerror("映像で章を指定", "動画の長さを取得できませんでした。")
            return

        def add_marker(seconds, window):
            chapters = video["chapters"]
            marker = {"time": f"{seconds:.3f}", "name": ""}
            try:
                ordered = sorted([*chapters, marker], key=lambda entry: chapter_seconds(entry["time"]))
                chapters_for({**video, "chapters": ordered}, duration)
            except ValueError as error:
                raise ValueError("章は動画の先頭・末尾や、ほかの章から1秒以上離してください。") from error
            name = simpledialog.askstring("章の名前", "メニューに表示する名前",
                                          initialvalue=f"第{len(chapters) + 2}章", parent=window)
            if name and name.strip():
                marker["name"] = name.strip()
                video["chapters"] = ordered
                self.redraw(f"{index}:{ordered.index(marker)}")
                return marker["name"]
            return None

        ChapterPreview(self.root, video["file"], duration, add_marker, has_audio=has_audio)

    def add_chapter(self):
        index, _ = self.selection()
        if index is None:
            messagebox.showinfo("章を追加", "先に一覧から動画を選択してください。")
            return
        time = simpledialog.askstring("章の開始時刻", "秒、または分:秒（例 2:30）")
        if not time:
            return
        chapters = self.videos[index]["chapters"]
        name = simpledialog.askstring("章の名前", "メニューに表示する名前",
                                      initialvalue=f"第{len(chapters) + 2}章")
        if name and name.strip():
            self.set_chapter(index, None, time, name)

    def edit_row(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.edit_entry()

    def edit_entry(self):
        index, chapter = self.selection()
        if index is None:
            return
        video = self.videos[index]
        entry = video if chapter is None else video["chapters"][chapter]
        name = simpledialog.askstring("名前の変更", "メニューに表示する名前",
                                      initialvalue=entry["name"], parent=self.root)
        if not name or not name.strip():
            return
        if chapter is None:
            video["name"] = name.strip()
            self.redraw(str(index))
            return
        time = simpledialog.askstring("章の開始時刻", "秒、または分:秒（例 2:30）",
                                      initialvalue=entry["time"], parent=self.root)
        if time is not None:
            self.set_chapter(index, chapter, time, name)

    def set_chapter(self, index, chapter, time, name):
        video = self.videos[index]
        entry = {"time": time.strip(), "name": name.strip()}
        chapters = video["chapters"].copy()
        if chapter is not None:
            del chapters[chapter]
        try:
            duration, _ = self.video_metadata(video)
            chapters.append(entry)
            chapters.sort(key=lambda marker: chapter_seconds(marker["time"]))
            chapters_for({**video, "chapters": chapters}, duration)
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
            messagebox.showerror("章を登録できませんでした", str(error), parent=self.root)
            return
        video["chapters"] = chapters
        self.redraw(f"{index}:{chapters.index(entry)}")

    def move_video(self, step):
        index, _ = self.selection()
        if index is None or not 0 <= index + step < len(self.videos):
            return
        target = index + step
        self.videos[index], self.videos[target] = self.videos[target], self.videos[index]
        self.redraw(str(target))

    def remove(self):
        index, chapter = self.selection()
        if index is None:
            return
        if chapter is None:
            del self.videos[index]
            self.redraw()
        else:
            del self.videos[index]["chapters"][chapter]
            self.redraw(str(index))

    def choose_background(self):
        path = filedialog.askopenfilename(title="背景画像を選択",
                                         filetypes=[("画像", "*.png *.jpg *.jpeg *.webp"), ("すべて", "*")])
        if path:
            self.background = path
            self.background_label.configure(text=Path(path).name)

    def start_menu_preview(self):
        if not self.videos:
            messagebox.showinfo("メニューを確認", "動画を1本以上追加してください。")
            return
        project = json.loads(self.project_data())
        self.menu_preview.state(["disabled"])
        self.status.configure(text="章選択メニューを準備中")
        Thread(target=self.render_menu_preview, args=(project,), daemon=True).start()

    def render_menu_preview(self, project):
        try:
            background, font, entries, _, pages = project_menus(project, Path.cwd())
            images = []
            for number in range(1, pages + 1):
                buttons = page_buttons(entries, number, pages)
                image = menu_image(background, buttons, number, pages, font)
                links = [(rectangle, int(action.removeprefix("jump menu ").rstrip(";")) - 1)
                         for _, action, rectangle, _ in buttons if action.startswith("jump menu ")]
                images.append((image.resize((640, 480), Image.Resampling.LANCZOS), links))
            self.events.put(("menu_ready", images))
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.events.put(("menu_error", str(error)))

    def show_menu_preview(self, images):
        window = tk.Toplevel(self.root)
        window.title("章選択メニューの確認")
        window.transient(self.root)
        picture = tk.Canvas(window, width=640, height=480, highlightthickness=0, borderwidth=0)
        picture.pack()
        picture_item = picture.create_image(0, 0, anchor="nw")
        page = ttk.Label(window, padding=(8, 4))
        page.pack(fill="x")
        row = ttk.Frame(window, padding=8)
        row.pack(fill="x")
        previous = ttk.Button(row, text="前へ")
        previous.pack(side="left")
        following = ttk.Button(row, text="次へ")
        following.pack(side="left", padx=6)
        ttk.Button(row, text="閉じる", command=window.destroy).pack(side="right")

        def show(index):
            image, links = images[index]
            picture.image = ImageTk.PhotoImage(image, master=window)
            picture.itemconfigure(picture_item, image=picture.image)
            page.configure(text=f"{index + 1} / {len(images)} ページ")

            def destination(event):
                x, y = event.x * 720 / 640, event.y
                return next((target for (left, top, right, bottom), target in links
                             if left <= x < right and top <= y < bottom), None)

            def follow_link(event):
                target = destination(event)
                if target is not None:
                    show(target)

            picture.bind("<Button-1>", follow_link)
            picture.bind("<Motion>", lambda event: picture.configure(
                cursor="hand2" if destination(event) is not None else ""))
            picture.configure(cursor="")
            previous.configure(command=lambda: show(index - 1))
            following.configure(command=lambda: show(index + 1))
            previous.state(["!disabled"] if index else ["disabled"])
            following.state(["!disabled"] if index < len(images) - 1 else ["disabled"])

        show(0)

    def start(self):
        if not self.videos:
            messagebox.showinfo("ISOを作成", "動画を1本以上追加してください。")
            return
        output = filedialog.asksaveasfilename(defaultextension=".iso", initialfile="chapter-dvd.iso",
                                             filetypes=[("DVDイメージ", "*.iso")])
        if not output:
            return
        if Path(output).exists():
            messagebox.showinfo("ISOを作成", "新しいファイル名を選択してください。")
            return
        data = self.project_data()
        self.generate.state(["disabled"])
        self.status.configure(text="ISOの作成を準備中")
        Thread(target=self.encode, args=(data, output), daemon=True).start()

    def encode(self, data, output):
        try:
            with tempfile.TemporaryDirectory(prefix="dvd-project-") as folder:
                project = Path(folder) / "project.json"
                project.write_text(data, encoding="utf-8")
                with subprocess.Popen(
                    [sys.executable, "-X", "utf8", str(Path(__file__).with_name("dvd.py")), str(project), output],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    **SUBPROCESS_OPTIONS
                ) as process:
                    lines = []
                    for line in process.stdout:
                        lines.append(line.rstrip())
                        self.events.put(("progress", line.rstrip()))
                    error = process.wait()
                self.events.put(("error" if error else "done", "\n".join(lines[-10:]) if error else output))
        except OSError as error:
            self.events.put(("error", str(error)))

    def close(self):
        if self.generate.instate(["disabled"]):
            messagebox.showinfo("ISOを作成中", "作成が終わるとウィンドウを閉じられます。")
            return
        if self.confirm_discard():
            self.root.destroy()

    def poll(self):
        while not self.events.empty():
            kind, text = self.events.get_nowait()
            if kind in ("menu_ready", "menu_error"):
                self.menu_preview.state(["!disabled"])
                if kind == "menu_ready":
                    self.status.configure(text="章選択メニューを表示しました")
                    self.show_menu_preview(text)
                else:
                    self.status.configure(text="メニューを表示できませんでした")
                    messagebox.showerror("メニューを表示できませんでした", text)
                continue
            if kind == "progress":
                self.status.configure(text=text)
                continue
            self.generate.state(["!disabled"])
            if kind == "error":
                self.status.configure(text="ISOの作成に失敗しました")
                messagebox.showerror("ISOの作成に失敗しました", text)
            else:
                self.status.configure(text="ISOを作成しました")
                messagebox.showinfo("ISOを作成しました", text)
        self.root.after(100, self.poll)


if __name__ == "__main__":
    root = tk.Tk()
    DVDApp(root, [str(Path(path).resolve()) for path in sys.argv[1:] if Path(path).is_file()])
    root.mainloop()
