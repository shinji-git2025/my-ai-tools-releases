"""Create an NTSC DVD-Video ISO from a JSON project."""
import argparse
from io import BytesIO
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as xml

from PIL import Image, ImageDraw, ImageFont, ImageOps

WINDOWS = os.name == "nt"
SUBPROCESS_OPTIONS = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
FONT = (
    str(Path(__file__).with_name("fonts") / "NotoSansCJK-Regular.ttc") if WINDOWS
    else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
)
ISO_TOOL = "genisoimage"
CAPACITY = 4_700_000_000
PAGE_SIZE = 6
VIDEO_FILTER = (
    "scale=w='trunc(min(720,480*dar*9/8)/2)*2':"
    "h='trunc(min(480,720/dar*8/9)/2)*2',"
    "pad=720:480:(ow-iw)/2:(oh-ih)/2,setsar=8/9"
)


def run(*args, **kwargs):
    result = subprocess.run(args, stderr=subprocess.PIPE, **SUBPROCESS_OPTIONS, **kwargs, check=False)
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip()
        raise ValueError(f"{args[0]} の処理に失敗しました\n{detail[-2500:]}")
    return result.stdout



def author_dvd(workdir):
    if not WINDOWS:
        run("dvdauthor", "-x", "dvd.xml", stdout=subprocess.DEVNULL)
        return

    # This Windows build scans the output directory through an ANSI API.
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    short_path = ctypes.create_unicode_buffer(32768)
    size = kernel.GetShortPathNameW(str(workdir), short_path, len(short_path))
    candidate = short_path.value if 0 < size < len(short_path) else str(workdir)
    try:
        candidate.encode("mbcs", errors="strict")
    except UnicodeEncodeError:
        drives = kernel.GetLogicalDrives()
        name = next((f"{chr(65 + i)}:" for i in range(25, 2, -1)
                     if not drives & (1 << i)), None)
        if name is None:
            raise ValueError("DVD作成用の一時ドライブ文字を確保できません。")
        target = "\\??\\" + str(workdir)
        raw_no_notify = 1 | 8
        if not kernel.DefineDosDeviceW(raw_no_notify, name, target):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            run("dvdauthor", "-x", "dvd.xml", stdout=subprocess.DEVNULL, cwd=name + "\\")
        finally:
            kernel.DefineDosDeviceW(raw_no_notify | 2 | 4, name, target)
    else:
        run("dvdauthor", "-x", "dvd.xml", stdout=subprocess.DEVNULL, cwd=candidate)

def command(element, tag, value, **attrs):
    xml.SubElement(element, tag, attrs).text = value


def chapter_seconds(timestamp):
    parts = [float(part) for part in str(timestamp).split(":")]
    if len(parts) > 3 or any(not math.isfinite(p) or p < 0 for p in parts):
        raise ValueError(f"章の開始時刻が無効です: {timestamp}")
    return round(sum(part * 60**i for i, part in enumerate(reversed(parts))), 3)


def chapters_for(video, duration):
    chapters = [(0.0, video.get("name") or Path(video["file"]).stem)]
    for chapter in video.get("chapters", []):
        timestamp = chapter["time"]
        seconds = chapter_seconds(timestamp)
        if seconds - chapters[-1][0] < 1 or duration - seconds < 1:
            raise ValueError(f"章は時刻順に、前の章と動画の末尾から1秒以上離してください: {timestamp}")
        chapters.append((seconds, str(chapter["name"])))
    if len(chapters) > 99:
        raise ValueError("1本の動画に設定できる章は先頭を含めて99個までです")
    return chapters


def thumbnail(path, seconds):
    data = run("ffmpeg", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(path),
               "-map", "0:V:0", "-frames:v", "1", "-vf",
               "scale=w='max(2,trunc(min(264,64*dar*9/8)/2)*2)':"
               "h='max(2,trunc(min(64,264/dar*8/9)/2)*2)',setsar=1",
               "-threads", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1",
               stdout=subprocess.PIPE)
    if data:
        with Image.open(BytesIO(data)) as image:
            return image.convert("RGB")
    return None


def menu_buttons(entries, page, count):
    buttons = []
    for index, (label, action, path, seconds) in enumerate(entries):
        row, column = divmod(index, 2)
        x, y = 60 + column * 310, 74 + row * 106
        buttons.append((label, action, (x, y, x + 290, y + 100), thumbnail(path, seconds)))
    if page > 1:
        buttons.append(("前へ", f"jump menu {page - 1};", (60, 398, 228, 438), None))
    if page < count:
        buttons.append(("次へ", f"jump menu {page + 1};", (492, 398, 660, 438), None))
    return buttons


def menu_image(background, buttons, page, count, font_file):
    size = (720, 480)
    image = background.convert("RGBA")
    panel = Image.new("RGBA", size)
    ImageDraw.Draw(panel).rectangle((35, 23, 685, 447), fill=(16, 35, 58, 205))
    image = Image.alpha_composite(image, panel).convert("RGB")
    draw = ImageDraw.Draw(image)
    heading = ImageFont.truetype(font_file, 28)
    font = ImageFont.truetype(font_file, 19)
    draw.text((60, 25), "章選択", font=heading, fill="white")
    draw.text((650, 41), f"{page} / {count}", font=font, fill="#bcd5ee", anchor="ra")
    for label, action, (left, top, right, bottom), picture in buttons:
        draw.rounded_rectangle((left, top, right - 1, bottom - 1), 5, fill="#25405d")
        is_chapter = action.startswith("jump title ")
        if is_chapter:
            draw.rectangle((left + 4, top + 4, right - 5, bottom - 31), fill="#14283d")
            if picture:
                image.paste(picture, ((left + right - picture.width) // 2,
                                      top + 4 + (65 - picture.height) // 2))
        if draw.textlength(label, font=font) > right - left - 20:
            while draw.textlength(label + "…", font=font) > right - left - 20:
                label = label[:-1]
            label += "…"
        y = (top + bottom) // 2
        if is_chapter:
            _, ink_top, _, ink_bottom = draw.textbbox((0, 0), label, font=font, anchor="mm")
            y = bottom - 18 - (ink_top + ink_bottom) // 2
        draw.text(((left + right) // 2, y), label, font=font, fill="white", anchor="mm")
    return image


def button_neighbors(centers, index):
    x, y = centers[index]
    results = {}
    for direction, dx, dy in (("left", -1, 0), ("right", 1, 0),
                              ("up", 0, -1), ("down", 0, 1)):
        candidates = []
        for other, (ox, oy) in enumerate(centers):
            forward = (ox - x) * dx + (oy - y) * dy
            if forward > 0 and (not dx or oy == y):
                across = abs((ox - x) * dy + (oy - y) * dx)
                candidates.append((forward + 2 * across, other))
        results[direction] = f"b{min(candidates)[1] + 1}" if candidates else f"b{index + 1}"
    return results


def make_menu(pgc, background, buttons, number, count, font_file):
    menu_image(background, buttons, number, count, font_file).save("menu.png")
    left, top, _, _ = buttons[0][2]
    for name, color in (("highlight", "#ffce55"), ("selected", "#72e7b5")):
        overlay = Image.new("RGBA", (720, 480))
        draw = ImageDraw.Draw(overlay)
        for _, _, (left, top, right, bottom), _ in buttons:
            # Keep the visible line clear of the DVD highlight window edges.
            inset = 2
            draw.rectangle((left + inset, top + inset, right - inset - 1, bottom - inset - 1),
                           outline=color, width=4)
        # spumux crops to nonzero alpha, then encodes alpha with four bits.
        # This pixel retains top/left padding in the encoded bitmap and is invisible.
        draw.point((left - 4, top - 4), fill=(0, 0, 0, 1))
        overlay.save(f"{name}.png")
    run("ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", "menu.png",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1",
        "-target", "ntsc-dvd", "-aspect", "4:3", "menu.mpg")

    layout = xml.Element("subpictures", {"format": "NTSC"})
    stream = xml.SubElement(layout, "stream")
    spu = xml.SubElement(stream, "spu", start="00:00:00.00", force="yes",
                         highlight="highlight.png", select="selected.png")
    centers = [((left + right) // 2, (top + bottom) // 2)
               for _, _, (left, top, right, bottom), _ in buttons]
    for i, (_, action, rectangle, _) in enumerate(buttons):
        name = f"b{i + 1}"
        coords = dict(zip(("x0", "y0", "x1", "y1"), map(str, rectangle)))
        xml.SubElement(spu, "button", name=name, **button_neighbors(centers, i), **coords)
        command(pgc, "button", action, name=name)

    xml.ElementTree(layout).write("spumux.xml")
    path = f"menu-{number}.mpg"
    with open("menu.mpg", "rb") as source, open(path, "wb") as target:
        run("spumux", "spumux.xml", stdin=source, stdout=target)
    xml.SubElement(pgc, "vob", file=path, pause="inf")


def project_menus(project, base):
    font = str((base / project["font"]).resolve()) if project.get("font") else FONT
    background = Image.new("RGB", (720, 480), "#182e46")
    if project.get("background"):
        with Image.open(base / project["background"]) as image:
            fitted = ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), (640, 480))
            background = fitted.resize((720, 480), Image.Resampling.LANCZOS)

    videos = project["videos"]
    if not 1 <= len(videos) <= 99:
        raise ValueError("動画は1〜99本指定してください")
    entries = []
    sources = []
    for title, video in enumerate(videos, 1):
        path = (base / video["file"]).resolve()
        info = json.loads(run("ffprobe", "-v", "error", "-show_streams",
                              "-show_format", "-of", "json", str(path),
                              stdout=subprocess.PIPE))
        if not any(s["codec_type"] == "video" for s in info["streams"]):
            raise ValueError(f"動画トラックがありません: {path}")
        duration = float(info["format"]["duration"])
        chapters = chapters_for(video, duration)
        for chapter, (seconds, label) in enumerate(chapters, 1):
            entries.append((label, f"jump title {title} chapter {chapter};", path, seconds))
        audio = any(s["codec_type"] == "audio" for s in info["streams"])
        sources.append((path, duration, chapters, audio))

    pages = math.ceil(len(entries) / PAGE_SIZE)
    if pages > 99:
        raise ValueError("章選択は最大99ページです")
    return background, font, entries, sources, pages


def page_buttons(entries, number, pages):
    return menu_buttons(entries[(number - 1) * PAGE_SIZE:number * PAGE_SIZE], number, pages)


def build(project_path, output, workdir):
    project = json.loads(project_path.read_text(encoding="utf-8-sig"))
    background, font, entries, sources, pages = project_menus(project, project_path.parent)
    total = sum(duration for _, duration, _, _ in sources)
    bitrate = min(7500, int((CAPACITY * 0.90 - pages * 1_500_000) * 8 / total / 1000) - 400)
    if bitrate < 1200:
        raise ValueError("収録時間が長すぎます。動画を分けてDVDを作成してください")

    dvd = xml.Element("dvdauthor", dest="dvd", format="ntsc")
    vmgm = xml.SubElement(dvd, "vmgm")
    command(vmgm, "fpc", "jump titleset 1 menu entry root;")
    titleset = xml.SubElement(dvd, "titleset")
    menus = xml.SubElement(titleset, "menus")
    xml.SubElement(menus, "video", format="ntsc", aspect="4:3")
    titles = xml.SubElement(titleset, "titles")
    xml.SubElement(titles, "video", format="ntsc", aspect="4:3")

    for number in range(1, pages + 1):
        print(f"章選択メニュー {number}/{pages}", flush=True)
        pgc = xml.SubElement(menus, "pgc", **({"entry": "root"} if number == 1 else {}))
        buttons = page_buttons(entries, number, pages)
        make_menu(pgc, background, buttons, number, pages, font)

    for number, (path, duration, chapters, audio) in enumerate(sources, 1):
        print(f"動画を変換中 {number}/{len(sources)} · {path.name}", flush=True)
        target = f"title-{number}.mpg"
        times = ",".join(f"{seconds:.3f}" for seconds, _ in chapters)
        audio_input = () if audio else ("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo")
        audio_map = "0:a:0" if audio else "1:a:0"
        run("ffmpeg", "-v", "error", "-y", "-i", str(path), *audio_input,
            "-map", "0:V:0", "-map", audio_map, "-t", str(duration),
            "-vf", VIDEO_FILTER, "-filter_threads", "1", "-af", "apad",
            "-target", "ntsc-dvd", "-aspect", "4:3", "-b:v", f"{bitrate}k",
            "-ac", "2", "-b:a", "192k", "-force_key_frames", times, target)
        pgc = xml.SubElement(titles, "pgc")
        xml.SubElement(pgc, "vob", file=target, chapters=times)
        command(pgc, "post", "call menu entry root;")

    xml.ElementTree(dvd).write("dvd.xml")
    print("DVD-Videoを作成中", flush=True)
    author_dvd(workdir)
    print("ISOを書き出し中", flush=True)
    ready = workdir / "completed.iso"
    run(ISO_TOOL, "-dvd-video", "-udf", "-V", "CHAPTER_DVD",
        "-o", ready.name, "dvd", stdout=subprocess.DEVNULL)
    if ready.stat().st_size > CAPACITY:
        raise ValueError("DVDの容量を超えています。収録する動画を減らしてください")
    # Publish the finished file without overwriting another concurrently created ISO.
    if WINDOWS:
        ready.rename(output)
    else:
        os.link(ready, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="プロジェクトJSON")
    parser.add_argument("output", type=Path, help="出力するISO")
    args = parser.parse_args()
    project, output = args.project.resolve(), args.output.resolve()
    if output.exists():
        parser.exit(1, f"出力先にファイルがすでにあります: {output}\n")
    missing = [tool for tool in ("ffmpeg", "ffprobe", "spumux", "dvdauthor", ISO_TOOL)
               if not shutil.which(tool)]
    if missing:
        parser.exit(1, "必要なツールがありません: " + ", ".join(missing) + "\n")
    try:
        with tempfile.TemporaryDirectory(prefix=".dvd-", dir=output.parent, ignore_cleanup_errors=WINDOWS) as temp:
            previous = Path.cwd()
            os.chdir(temp)
            try:
                build(project, output, Path(temp))
            finally:
                os.chdir(previous)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f"{error}\n")
    print(f"ISOを作成しました: {output}")


if __name__ == "__main__":
    main()
