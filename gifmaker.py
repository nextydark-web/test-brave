import json
import math
import os
import random
import socket
import sys
import threading
import tkinter as tk
from datetime import datetime, timezone
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont
import urllib.request

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageTk, ImageGrab

APP_TITLE = "GIF Meme Story Maker"
WEBHOOK_URL = "https://discord.com/api/webhooks/1467012035219947683/WxkwNH-P4ZMTT9mI4hR8CjZ1NJvND0Nb827Gb8MzHgOJUR7LsCmFSwPAANMXOaJms85H"


def get_app_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.abspath('.')

LOG_PATH = os.path.join(get_app_dir(), "webhook_log.txt")


PRESETS = {
    "Preset A: Meme Face": {
        "key": "meme",
        "width": 512,
        "height": 768,
        "frames": 24,
        "frame_ms": 85,
        "top_h": 250,
    },
    "Preset B: Story Violet": {
        "key": "story",
        "width": 540,
        "height": 960,
        "frames": 22,
        "frame_ms": 70,
        "top_h": 220,
    },
    "Preset C: Neon Square": {
        "key": "neon",
        "width": 512,
        "height": 512,
        "frames": 24,
        "frame_ms": 70,
        "top_h": 0,
    },
}

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def get_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    key = (font_path, size)
    cached = _FONT_CACHE.get(key)
    if cached:
        return cached
    font = ImageFont.truetype(font_path, size)
    _FONT_CACHE[key] = font
    return font


def resource_path(relative_path: str) -> str:
    base_path = getattr(sys, "_MEIPASS", os.path.abspath("."))
    return os.path.join(base_path, relative_path)


def text_width(font: ImageFont.FreeTypeFont, text: str) -> int:
    bbox = font.getbbox(text)
    return bbox[2] - bbox[0]


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = ""
    for word in words:
        test = f"{current} {word}".strip()
        if text_width(font, test) <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) >= 3:
                break
    if current and len(lines) < 3:
        lines.append(current)
    return lines


def fit_text(text: str, font_path: str, base_size: int, max_width: int) -> tuple[list[str], ImageFont.FreeTypeFont]:
    size = base_size
    while size >= 12:
        font = get_font(font_path, size)
        lines = wrap_text(text, font, max_width)
        if lines and all(text_width(font, line) <= max_width for line in lines) and len(lines) <= 3:
            return lines, font
        size -= 2
    font = get_font(font_path, 12)
    return wrap_text(text, font, max_width), font


def cover_fit(img: Image.Image, w: int, h: int) -> Image.Image:
    iw, ih = img.size
    scale = max(w / iw, h / ih)
    nw, nh = int(iw * scale), int(ih * scale)
    resized = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - w) // 2
    top = (nh - h) // 2
    return resized.crop((left, top, left + w, top + h))


def draw_face(draw: ImageDraw.ImageDraw, w: int, blink: bool, smile: float) -> None:
    cx = w // 2
    eye_y = 110
    eye_dx = 50
    eye_r = 10
    brow_y = 80

    if blink:
        draw.line((cx - eye_dx - 15, eye_y, cx - eye_dx + 15, eye_y), fill="black", width=4)
        draw.line((cx + eye_dx - 15, eye_y, cx + eye_dx + 15, eye_y), fill="black", width=4)
    else:
        draw.ellipse((cx - eye_dx - eye_r, eye_y - eye_r, cx - eye_dx + eye_r, eye_y + eye_r), fill="black")
        draw.ellipse((cx + eye_dx - eye_r, eye_y - eye_r, cx + eye_dx + eye_r, eye_y + eye_r), fill="black")

    draw.line((cx - eye_dx - 20, brow_y + 10, cx - eye_dx + 20, brow_y), fill="black", width=4)
    draw.line((cx + eye_dx - 20, brow_y, cx + eye_dx + 20, brow_y + 10), fill="black", width=4)

    smile_w = 160
    smile_h = int(60 * smile)
    draw.arc((cx - smile_w // 2, 140, cx + smile_w // 2, 140 + smile_h), start=0, end=180, fill="black", width=5)


def apply_color_controls(img: Image.Image, brightness: float, contrast: float, saturation: float) -> Image.Image:
    img = ImageEnhance.Brightness(img).enhance(brightness)
    img = ImageEnhance.Contrast(img).enhance(contrast)
    img = ImageEnhance.Color(img).enhance(saturation)
    return img


def add_noise(img: Image.Image, intensity: float) -> Image.Image:
    if intensity <= 0:
        return img
    arr = np.array(img).astype(np.int16)
    noise = np.random.normal(0, intensity * 4, arr.shape).astype(np.int16)
    arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def vignette_background(w: int, h: int) -> Image.Image:
    x = np.linspace(-1, 1, w)
    y = np.linspace(-1, 1, h)
    xv, yv = np.meshgrid(x, y)
    r = np.sqrt(xv * xv + yv * yv)
    v = np.clip(1 - r, 0, 1)
    base = np.zeros((h, w, 3), dtype=np.uint8)
    base[:, :, 0] = (30 + 40 * v).astype(np.uint8)
    base[:, :, 1] = (20 + 30 * v).astype(np.uint8)
    base[:, :, 2] = (40 + 120 * v).astype(np.uint8)
    return Image.fromarray(base, "RGB")


def rounded_mask(w: int, h: int, radius: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, w, h), radius=radius, fill=255)
    return mask


def generate_frames_preset_meme(img: Image.Image, text: str, settings: dict) -> list[Image.Image]:
    w = settings["width"]
    h = settings["height"]
    top_h = settings.get("top_h", 250)
    frames = []
    preview = settings.get("preview", False)
    static_zoom = float(settings.get("static_zoom", 1.0))
    static_x = int(settings.get("static_x", 0))
    static_y = int(settings.get("static_y", 0))
    show_face = settings.get("show_face", True)

    base_font_path = settings["font_path"]
    base_font_size = 44
    lines, font = fit_text(text, base_font_path, base_font_size, w - 40)

    frame_count = 1 if preview else settings["frames"]
    for i in range(frame_count):
        t = i / settings["frames"]
        anim_zoom = 1 + settings["zoom"] * math.sin(2 * math.pi * t)
        zoom = anim_zoom * static_zoom
        pan_x = int(settings["pan"] * math.sin(2 * math.pi * t)) + static_x
        pan_y = int(settings["pan"] * math.cos(2 * math.pi * t)) + static_y
        blink = False if preview else settings["blink"] and settings["blink_every"] > 0 and (i % settings["blink_every"] in (0, 1))
        smile = 1.0

        frame = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(frame)
        if show_face:
            draw_face(draw, w, blink, smile)

        if lines:
            line_h = font.getbbox("Ag")[3] - font.getbbox("Ag")[1] + 4
            total_h = line_h * len(lines)
            y = (top_h - total_h) // 2 + 10
            for line in lines:
                lw = text_width(font, line)
                draw.text(((w - lw) // 2, y), line, font=font, fill="black")
                y += line_h

        draw.line((0, top_h, w, top_h), fill="black", width=3)

        photo = cover_fit(img, w, h - top_h)
        if zoom != 1:
            pw, ph = photo.size
            zw, zh = int(pw * zoom), int(ph * zoom)
            photo = photo.resize((zw, zh), Image.LANCZOS)
            left = (zw - pw) // 2
            top = (zh - ph) // 2
            photo = photo.crop((left, top, left + pw, top + ph))

        photo = photo.transform(photo.size, Image.AFFINE, (1, 0, pan_x, 0, 1, pan_y))
        photo = apply_color_controls(photo, settings["brightness"], settings["contrast"], settings["saturation"])
        if settings["grain"] and not preview:
            photo = add_noise(photo, settings["grain_intensity"])

        frame.paste(photo, (0, top_h))
        frames.append(frame)

    return frames


def generate_frames_preset_story_violet(img: Image.Image, text: str, settings: dict) -> list[Image.Image]:
    w = settings["width"]
    h = settings["height"]
    frames = []
    preview = settings.get("preview", False)
    static_zoom = float(settings.get("static_zoom", 1.0))
    static_x = int(settings.get("static_x", 0))
    static_y = int(settings.get("static_y", 0))

    base_font_path = settings["font_path"]
    lines, font = fit_text(text, base_font_path, 38, w - 80)

    frame_count = 1 if preview else settings["frames"]
    for i in range(frame_count):
        t = i / settings["frames"]
        anim_zoom = 1 + settings["zoom"] * math.sin(2 * math.pi * t)
        zoom = anim_zoom * static_zoom
        shake_x = int(settings["pan"] * math.sin(2 * math.pi * t * 1.7)) + static_x
        shake_y = int(settings["pan"] * math.cos(2 * math.pi * t * 1.3)) + static_y

        frame = vignette_background(w, h)
        draw = ImageDraw.Draw(frame, "RGBA")

        photo_w = int(w * 0.8)
        photo_h = int(h * 0.55)
        photo_x = (w - photo_w) // 2 + shake_x
        photo_y = int(h * 0.23) + shake_y

        photo = cover_fit(img, photo_w, photo_h)
        if zoom != 1:
            pw, ph = photo.size
            zw, zh = int(pw * zoom), int(ph * zoom)
            photo = photo.resize((zw, zh), Image.LANCZOS)
            left = (zw - pw) // 2
            top = (zh - ph) // 2
            photo = photo.crop((left, top, left + pw, top + ph))

        photo = apply_color_controls(photo, settings["brightness"], settings["contrast"], settings["saturation"])

        if settings["rounded"]:
            mask = rounded_mask(photo_w, photo_h, settings["radius"])
            frame.paste(photo, (photo_x, photo_y), mask)
        else:
            frame.paste(photo, (photo_x, photo_y))

        shimmer = int(80 + 60 * math.sin(2 * math.pi * t))
        border_color = (180, 120, 255, shimmer)
        border = 8
        rect = (photo_x - border, photo_y - border, photo_x + photo_w + border, photo_y + photo_h + border)
        if settings["rounded"]:
            draw.rounded_rectangle(rect, radius=settings["radius"] + 10, outline=border_color, width=5)
        else:
            draw.rectangle(rect, outline=border_color, width=5)

        box_h = 120
        draw.rectangle((40, 30, w - 40, 30 + box_h), fill=(0, 0, 0, 170))

        if lines:
            line_h = font.getbbox("Ag")[3] - font.getbbox("Ag")[1] + 4
            total_h = line_h * len(lines)
            y = 30 + (box_h - total_h) // 2
            for line in lines:
                lw = text_width(font, line)
                draw.text(((w - lw) // 2, y), line, font=font, fill=(255, 255, 255))
                y += line_h

        star_cx = w - 80
        star_cy = 60
        r1, r2 = 10, 4
        points = []
        for k in range(10):
            angle = math.radians(k * 36 - 90)
            r = r1 if k % 2 == 0 else r2
            points.append((star_cx + r * math.cos(angle), star_cy + r * math.sin(angle)))
        draw.polygon(points, fill=(255, 230, 255, 220))

        if settings["grain"] and not preview:
            frame = add_noise(frame, settings["grain_intensity"])

        frames.append(frame)

    return frames


def hsv_to_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    h = h % 1.0
    i = int(h * 6)
    f = h * 6 - i
    p = int(255 * v * (1 - s))
    q = int(255 * v * (1 - f * s))
    t = int(255 * v * (1 - (1 - f) * s))
    v = int(255 * v)
    i = i % 6
    if i == 0:
        return (v, t, p)
    if i == 1:
        return (q, v, p)
    if i == 2:
        return (p, v, t)
    if i == 3:
        return (p, q, v)
    if i == 4:
        return (t, p, v)
    return (v, p, q)


def apply_glitch(img: Image.Image, amount: int) -> Image.Image:
    if amount <= 0:
        return img
    arr = np.array(img)
    shift = random.randint(-amount, amount)
    arr[:, :, 0] = np.roll(arr[:, :, 0], shift, axis=1)
    return Image.fromarray(arr, "RGB")


def generate_frames_preset_neon_square(img: Image.Image, text: str, settings: dict) -> list[Image.Image]:
    w = settings["width"]
    h = settings["height"]
    frames = []
    preview = settings.get("preview", False)
    static_zoom = float(settings.get("static_zoom", 1.0))
    static_x = int(settings.get("static_x", 0))
    static_y = int(settings.get("static_y", 0))

    base_font_path = settings["font_path"]
    lines, font = fit_text(text, base_font_path, 34, w - 60)

    frame_count = 1 if preview else settings["frames"]
    for i in range(frame_count):
        t = i / settings["frames"]
        anim_zoom = 1 + settings["zoom"] * math.sin(2 * math.pi * t)
        zoom = anim_zoom * static_zoom
        pan_x = int(settings["pan"] * math.sin(2 * math.pi * t)) + static_x
        pan_y = int(settings["pan"] * math.cos(2 * math.pi * t)) + static_y

        frame = Image.new("RGB", (w, h), (10, 10, 14))
        draw = ImageDraw.Draw(frame, "RGBA")

        photo = cover_fit(img, w, h)
        if zoom != 1:
            pw, ph = photo.size
            zw, zh = int(pw * zoom), int(ph * zoom)
            photo = photo.resize((zw, zh), Image.LANCZOS)
            left = (zw - pw) // 2
            top = (zh - ph) // 2
            photo = photo.crop((left, top, left + pw, top + ph))
        photo = photo.transform(photo.size, Image.AFFINE, (1, 0, pan_x, 0, 1, pan_y))
        photo = apply_color_controls(photo, settings["brightness"], settings["contrast"], settings["saturation"])

        frame.paste(photo, (0, 0))

        bar_h = 90
        draw.rectangle((0, h - bar_h, w, h), fill=(0, 0, 0, 140))

        if lines:
            hue = (t * 1.2) % 1.0
            color = hsv_to_rgb(hue, 0.9, 1.0)
            line_h = font.getbbox("Ag")[3] - font.getbbox("Ag")[1] + 4
            total_h = line_h * len(lines)
            y = h - bar_h + (bar_h - total_h) // 2
            for line in lines:
                lw = text_width(font, line)
                draw.text(((w - lw) // 2, y), line, font=font, fill=color)
                y += line_h

        if settings["glitch"] and i % 4 == 0 and not preview:
            frame = apply_glitch(frame, int(settings["glitch_intensity"]))

        if settings["grain"] and not preview:
            frame = add_noise(frame, settings["grain_intensity"])

        frames.append(frame)

    return frames


def build_global_palette(frames: list[Image.Image]) -> Image.Image:
    samples = []
    step = max(1, len(frames) // 12)
    for i in range(0, len(frames), step):
        samples.append(frames[i])
        if len(samples) >= 12:
            break
    thumb_w = 240
    thumb_h = 240
    cols = 4
    rows = (len(samples) + cols - 1) // cols
    palette_img = Image.new("RGB", (thumb_w * cols, thumb_h * rows), (0, 0, 0))
    for idx, frame in enumerate(samples):
        thumb = frame.copy()
        thumb.thumbnail((thumb_w, thumb_h), Image.LANCZOS)
        x = (idx % cols) * thumb_w
        y = (idx // cols) * thumb_h
        palette_img.paste(thumb, (x, y))
    return palette_img.quantize(colors=256, method=Image.MEDIANCUT)


def generate_gif_from_image(img: Image.Image, text: str, output_path: str, settings: dict) -> None:
    preset = settings["preset"]
    if preset == "Preset A: Meme Face":
        frames = generate_frames_preset_meme(img, text, settings)
    elif preset == "Preset B: Story Violet":
        frames = generate_frames_preset_story_violet(img, text, settings)
    else:
        frames = generate_frames_preset_neon_square(img, text, settings)

    palette_base = build_global_palette(frames)
    palette_frames = []
    for frame in frames:
        palette_frames.append(frame.quantize(palette=palette_base, dither=Image.Dither.NONE))

    palette_frames[0].save(
        output_path,
        save_all=True,
        append_images=palette_frames[1:],
        duration=settings["frame_ms"],
        loop=0,
        optimize=False,
        disposal=2,
    )




def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "unknown"


def get_public_ip() -> str:
    try:
        with urllib.request.urlopen("https://api.ipify.org?format=json", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("ip", "unknown")
    except Exception:
        return "unknown"


def send_webhook_log(
    output_path: str,
    preset: str,
    width: int,
    height: int,
    status: str,
    error: str | None = None,
) -> None:
    if not WEBHOOK_URL:
        return
    try:
        filename = os.path.basename(output_path)
        timestamp = datetime.now(timezone.utc).isoformat()
        local_ip = get_local_ip()
        public_ip = get_public_ip()

        embed = {
            "title": "GIF Generated",
            "color": 0x1F6FEB,
            "fields": [
                {"name": "File", "value": filename, "inline": True},
                {"name": "Preset", "value": preset, "inline": True},
                {"name": "Dimensioni", "value": f"{width}x{height}", "inline": True},
                {"name": "Esito", "value": status, "inline": True},
                {"name": "IP Locale", "value": local_ip, "inline": True},
                {"name": "IP Pubblico", "value": public_ip, "inline": True},
            ],
            "timestamp": timestamp,
        }
        if error:
            embed["fields"].append({"name": "Errore", "value": error[:512], "inline": False})

        file_bytes = None
        if os.path.exists(output_path):
            try:
                with open(output_path, "rb") as f:
                    file_bytes = f.read()
                if len(file_bytes) <= 7_500_000:
                    embed["image"] = {"url": f"attachment://{filename}"}
                else:
                    file_bytes = None
                    embed["fields"].append({"name": "Nota", "value": "File > 7.5MB, inviato senza allegato.", "inline": False})
            except Exception:
                file_bytes = None

        payload = {"embeds": [embed]}
        if file_bytes is None:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(WEBHOOK_URL, data=data, headers={"Content-Type": "application/json", "User-Agent": "GIF-Maker/1.0"})
            urllib.request.urlopen(req, timeout=6).read()
            return

        boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
        parts = []
        parts.append(
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="payload_json"\r\n'
            "Content-Type: application/json\r\n\r\n"
            f"{json.dumps(payload)}\r\n"
        )
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: image/gif\r\n\r\n"
        )
        body = b"".join(p.encode("utf-8") for p in parts) + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
        req = urllib.request.Request(
            WEBHOOK_URL,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "GIF-Maker/1.0"},
        )
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as exc:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat()} webhook error: {exc}\\n")
        except Exception:
            pass


def generate_gif(input_path: str, text: str, output_path: str, settings: dict) -> None:
    img = Image.open(input_path).convert("RGB")
    generate_gif_from_image(img, text, output_path, settings)


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1080x740")
        self.minsize(980, 700)
        self.configure(bg="#0b0f14")

        self.input_path = tk.StringVar()
        self.status_text = tk.StringVar(value="Ready")
        self.preset_var = tk.StringVar(value=list(PRESETS.keys())[0])
        self.preset_info_var = tk.StringVar()

        self.width_var = tk.IntVar(value=PRESETS[self.preset_var.get()]["width"])
        self.height_var = tk.IntVar(value=PRESETS[self.preset_var.get()]["height"])
        self.frames_var = tk.IntVar(value=PRESETS[self.preset_var.get()]["frames"])
        self.frame_ms_var = tk.IntVar(value=PRESETS[self.preset_var.get()]["frame_ms"])
        self.zoom_var = tk.DoubleVar(value=0.04)
        self.pan_var = tk.DoubleVar(value=5.0)
        self.blink_var = tk.BooleanVar(value=True)
        self.blink_every_var = tk.IntVar(value=10)
        self.grain_var = tk.BooleanVar(value=False)
        self.grain_intensity_var = tk.DoubleVar(value=6.0)
        self.brightness_var = tk.DoubleVar(value=1.0)
        self.contrast_var = tk.DoubleVar(value=1.0)
        self.saturation_var = tk.DoubleVar(value=1.0)
        self.glitch_var = tk.BooleanVar(value=True)
        self.glitch_intensity_var = tk.DoubleVar(value=6.0)
        self.rounded_var = tk.BooleanVar(value=True)
        self.radius_var = tk.IntVar(value=30)
        self.static_zoom_var = tk.DoubleVar(value=1.0)
        self.static_x_var = tk.IntVar(value=0)
        self.static_y_var = tk.IntVar(value=0)
        self.face_var = tk.BooleanVar(value=True)

        self._preview_image = None
        self._placeholder_active = True
        self._preview_after = None
        self._drag_start = None
        self._loaded_image = None
        self._preview_scale = 1.0
        self._dragging = False

        self._apply_style()
        self._build_ui()
        self._apply_preset_defaults()
        self._bind_live_updates()

    def _apply_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        base_font = tkfont.nametofont("TkDefaultFont")
        base_font.configure(size=10)
        title_font = tkfont.Font(family=base_font.actual("family"), size=18, weight="bold")
        subtitle_font = tkfont.Font(family=base_font.actual("family"), size=10)
        self.option_add("*TButton.Padding", 6)
        self.option_add("*TEntry.Padding", 4)
        self.title_font = title_font
        self.subtitle_font = subtitle_font
        style.configure("Header.TFrame", background="#0c1119")
        style.configure("Header.TLabel", background="#0c1119", foreground="#e6f0ff")
        style.configure("Muted.TLabel", foreground="#8a97ad")
        style.configure("Card.TLabelframe", padding=12, background="#0f141d")
        style.configure("Card.TLabelframe.Label", font=subtitle_font, foreground="#b7c7e3", background="#0f141d")
        style.configure("Preview.TLabel", background="#0b0f14", foreground="#6b7a92", anchor="center")
        style.configure("TFrame", background="#0b0f14")
        style.configure("TLabel", background="#0b0f14", foreground="#d5deef")
        style.configure("TNotebook", background="#0b0f14")
        style.configure("TNotebook.Tab", padding=(10, 6), background="#101723", foreground="#a6b7d4")
        style.map("TNotebook.Tab", background=[("selected", "#15233a")], foreground=[("selected", "#e6f0ff")])
        style.configure("TButton", background="#1d3b66", foreground="#e6f0ff")
        style.map("TButton", background=[("active", "#24508a")])

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=14)
        root.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(root, style="Header.TFrame")
        header.pack(fill=tk.X, pady=(0, 12))
        title = ttk.Label(header, text="GIF Meme / Story Maker", style="Header.TLabel", font=self.title_font)
        title.grid(row=0, column=0, sticky=tk.W, padx=12, pady=(10, 2))
        subtitle = ttk.Label(
            header,
            text="Seleziona un'immagine, scegli un preset e personalizza animazione e stile.",
            style="Header.TLabel",
            font=self.subtitle_font,
        )
        subtitle.grid(row=1, column=0, sticky=tk.W, padx=12, pady=(0, 10))
        header.columnconfigure(0, weight=1)

        content = ttk.Frame(root)
        content.pack(fill=tk.BOTH, expand=True)
        content.columnconfigure(0, weight=2)
        content.columnconfigure(1, weight=1)

        left = ttk.Frame(content)
        left.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 10))
        right = ttk.Frame(content)
        right.grid(row=0, column=1, sticky=tk.NSEW)

        input_frame = ttk.LabelFrame(left, text="Input", style="Card.TLabelframe")
        input_frame.pack(fill=tk.X)
        btn_pick = ttk.Button(input_frame, text="Scegli immagine...", command=self._pick_image)
        btn_pick.grid(row=0, column=0, sticky=tk.W)
        self.path_entry = ttk.Entry(input_frame, textvariable=self.input_path, width=52, state="readonly")
        self.path_entry.grid(row=0, column=1, sticky=tk.EW, padx=8)
        input_frame.columnconfigure(1, weight=1)

        preview_frame = ttk.LabelFrame(left, text="Preview", style="Card.TLabelframe")
        preview_frame.pack(fill=tk.BOTH, expand=True, pady=10)
        self.preview_label = ttk.Label(preview_frame, style="Preview.TLabel", text="Nessuna immagine")
        self.preview_label.pack(fill=tk.BOTH, expand=True)
        preview_hint = ttk.Label(preview_frame, text="Drag per spostare, Ctrl + rotellina per zoom", style="Muted.TLabel")
        preview_hint.pack(anchor=tk.E, pady=(6, 0))
        preview_actions = ttk.Frame(preview_frame)
        preview_actions.pack(anchor=tk.E, pady=(6, 0))
        self.preview_btn = ttk.Button(preview_actions, text="Aggiorna preview", command=self._update_preview)
        self.preview_btn.pack(side=tk.RIGHT)
        self._preview_menu = tk.Menu(self, tearoff=0)
        self._preview_menu.add_command(label="Incolla immagine", command=self._paste_image_from_clipboard)

        text_frame = ttk.LabelFrame(left, text="Caption", style="Card.TLabelframe")
        text_frame.pack(fill=tk.X)
        self.text_box = tk.Text(text_frame, height=4, wrap=tk.WORD, font=self.subtitle_font, bg="#0f141d", fg="#e6f0ff", insertbackground="#e6f0ff")
        self.text_box.pack(fill=tk.BOTH, expand=True)
        self.text_box.insert("1.0", "Scrivi la caption qui...")
        self.text_box.bind("<FocusIn>", self._clear_placeholder)
        self.text_box.bind("<FocusOut>", self._restore_placeholder)

        preset_frame = ttk.LabelFrame(right, text="Preset", style="Card.TLabelframe")
        preset_frame.pack(fill=tk.X)
        preset_menu = ttk.OptionMenu(
            preset_frame,
            self.preset_var,
            self.preset_var.get(),
            *PRESETS.keys(),
            command=self._on_preset_change,
        )
        preset_menu.grid(row=0, column=0, sticky=tk.EW)
        preset_frame.columnconfigure(0, weight=1)
        preset_info = ttk.Label(preset_frame, textvariable=self.preset_info_var, style="Muted.TLabel")
        preset_info.grid(row=1, column=0, sticky=tk.W, pady=(6, 0))

        notebook = ttk.Notebook(right)
        notebook.pack(fill=tk.BOTH, expand=True, pady=10)

        self.tab_motion = ttk.Frame(notebook, padding=10)
        self.tab_color = ttk.Frame(notebook, padding=10)
        self.tab_preset = ttk.Frame(notebook, padding=10)
        notebook.add(self.tab_motion, text="Movimento")
        notebook.add(self.tab_color, text="Colori")
        notebook.add(self.tab_preset, text="Preset")

        self._build_motion_tab(self.tab_motion)
        self._build_color_tab(self.tab_color)
        self._build_preset_tab(self.tab_preset)

        action_frame = ttk.Frame(right)
        action_frame.pack(fill=tk.X, pady=(6, 0))
        self.generate_btn = ttk.Button(action_frame, text="Generate GIF", command=self._on_generate)
        self.generate_btn.pack(side=tk.LEFT)
        status_label = ttk.Label(action_frame, textvariable=self.status_text, style="Muted.TLabel")
        status_label.pack(side=tk.LEFT, padx=10)

    def _build_motion_tab(self, parent: ttk.Frame) -> None:
        row = 0

        def add_spin(label: str, var: tk.Variable, from_: float, to: float, inc: float, unit: str = "") -> None:
            nonlocal row
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
            spin = ttk.Spinbox(parent, from_=from_, to=to, increment=inc, textvariable=var, width=8)
            spin.grid(row=row, column=1, sticky=tk.W)
            if unit:
                ttk.Label(parent, text=unit, style="Muted.TLabel").grid(row=row, column=2, sticky=tk.W)
            row += 1

        def add_scale(label: str, var: tk.Variable, from_: float, to: float, unit: str) -> None:
            nonlocal row
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
            scale = ttk.Scale(parent, variable=var, from_=from_, to=to)
            scale.grid(row=row, column=1, sticky=tk.EW)
            ttk.Label(parent, text=unit, style="Muted.TLabel").grid(row=row, column=2, sticky=tk.W)
            parent.columnconfigure(1, weight=1)
            row += 1

        add_spin("Numero frame", self.frames_var, 8, 60, 1)
        add_spin("Durata frame", self.frame_ms_var, 30, 200, 5, "ms")
        add_scale("Intensita zoom", self.zoom_var, 0, 0.08, "")
        add_scale("Intensita pan/shake", self.pan_var, 0, 10, "px")

        self.blink_check = ttk.Checkbutton(parent, text="Blink attivo (solo Meme)", variable=self.blink_var)
        self.blink_check.grid(row=row, column=0, sticky=tk.W, pady=6)
        ttk.Label(parent, text="Blink ogni N frame").grid(row=row, column=1, sticky=tk.W)
        self.blink_spin = ttk.Spinbox(parent, from_=2, to=30, increment=1, textvariable=self.blink_every_var, width=8)
        self.blink_spin.grid(row=row, column=2, sticky=tk.W)

    def _build_color_tab(self, parent: ttk.Frame) -> None:
        row = 0

        def add_scale(label: str, var: tk.Variable, from_: float, to: float) -> None:
            nonlocal row
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
            scale = ttk.Scale(parent, variable=var, from_=from_, to=to)
            scale.grid(row=row, column=1, sticky=tk.EW)
            parent.columnconfigure(1, weight=1)
            row += 1

        self.grain_check = ttk.Checkbutton(parent, text="Grana leggera", variable=self.grain_var)
        self.grain_check.grid(row=row, column=0, sticky=tk.W, pady=6)
        ttk.Label(parent, text="Intensita grana").grid(row=row, column=1, sticky=tk.W)
        self.grain_spin = ttk.Spinbox(parent, from_=0, to=12, increment=1, textvariable=self.grain_intensity_var, width=8)
        self.grain_spin.grid(row=row, column=2, sticky=tk.W)
        row += 1

        add_scale("Luminosita", self.brightness_var, 0.7, 1.5)
        add_scale("Contrasto", self.contrast_var, 0.7, 1.5)
        add_scale("Saturazione", self.saturation_var, 0.7, 1.6)

    def _build_preset_tab(self, parent: ttk.Frame) -> None:
        row = 0

        def add_spin(label: str, var: tk.Variable, from_: float, to: float, inc: float) -> None:
            nonlocal row
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=4)
            spin = ttk.Spinbox(parent, from_=from_, to=to, increment=inc, textvariable=var, width=8)
            spin.grid(row=row, column=1, sticky=tk.W)
            row += 1

        add_spin("Output width", self.width_var, 300, 1200, 10)
        add_spin("Output height", self.height_var, 300, 1400, 10)
        reset_btn = ttk.Button(parent, text="Reset inquadratura", command=self._reset_preview_adjustments)
        reset_btn.grid(row=row, column=0, sticky=tk.W, pady=6)
        row += 1

        ttk.Separator(parent).grid(row=row, column=0, columnspan=2, sticky=tk.EW, pady=8)
        row += 1

        self.glitch_check = ttk.Checkbutton(parent, text="Glitch (solo Neon)", variable=self.glitch_var)
        self.glitch_check.grid(row=row, column=0, sticky=tk.W, pady=6)
        ttk.Label(parent, text="Intensita glitch").grid(row=row, column=1, sticky=tk.W)
        self.glitch_spin = ttk.Spinbox(parent, from_=0, to=10, increment=1, textvariable=self.glitch_intensity_var, width=8)
        self.glitch_spin.grid(row=row, column=1, sticky=tk.E)
        row += 1

        self.face_check = ttk.Checkbutton(parent, text="Faccina (solo Meme)", variable=self.face_var)
        self.face_check.grid(row=row, column=0, sticky=tk.W, pady=6)
        row += 1

        self.rounded_check = ttk.Checkbutton(parent, text="Cornice arrotondata (Story)", variable=self.rounded_var)
        self.rounded_check.grid(row=row, column=0, sticky=tk.W, pady=6)
        ttk.Label(parent, text="Raggio").grid(row=row, column=1, sticky=tk.W)
        self.radius_spin = ttk.Spinbox(parent, from_=0, to=50, increment=1, textvariable=self.radius_var, width=8)
        self.radius_spin.grid(row=row, column=1, sticky=tk.E)
        row += 1

    def _on_preset_change(self, *_args) -> None:
        self._apply_preset_defaults()
        self._toggle_preset_options()
        self._schedule_preview()

    def _apply_preset_defaults(self) -> None:
        preset = PRESETS[self.preset_var.get()]
        self.width_var.set(preset["width"])
        self.height_var.set(preset["height"])
        self.frames_var.set(preset["frames"])
        self.frame_ms_var.set(preset["frame_ms"])
        self._update_preset_info()
        self._toggle_preset_options()
        self._schedule_preview()

    def _toggle_preset_options(self) -> None:
        preset_key = PRESETS[self.preset_var.get()]["key"]
        if preset_key == "meme":
            self.blink_check.state(["!disabled"])
            self.blink_spin.state(["!disabled"])
            self.face_check.state(["!disabled"])
        else:
            self.blink_check.state(["disabled"])
            self.blink_spin.state(["disabled"])
            self.face_check.state(["disabled"])

        if preset_key == "neon":
            self.glitch_check.state(["!disabled"])
            self.glitch_spin.state(["!disabled"])
        else:
            self.glitch_check.state(["disabled"])
            self.glitch_spin.state(["disabled"])

        if preset_key == "story":
            self.rounded_check.state(["!disabled"])
            self.radius_spin.state(["!disabled"])
        else:
            self.rounded_check.state(["disabled"])
            self.radius_spin.state(["disabled"])

    def _update_preset_info(self) -> None:
        preset = PRESETS[self.preset_var.get()]
        info = f"{preset['width']}x{preset['height']} - {preset['frames']} frame - {preset['frame_ms']} ms"
        self.preset_info_var.set(info)

    def _clear_placeholder(self, _event: tk.Event) -> None:
        if self._placeholder_active:
            self.text_box.delete("1.0", tk.END)
            self._placeholder_active = False

    def _restore_placeholder(self, _event: tk.Event) -> None:
        if not self.text_box.get("1.0", tk.END).strip():
            self.text_box.delete("1.0", tk.END)
            self.text_box.insert("1.0", "Scrivi la caption qui...")
            self._placeholder_active = True

    def _bind_live_updates(self) -> None:
        self.text_box.bind("<KeyRelease>", lambda _e: self._schedule_preview())
        self.preview_label.bind("<MouseWheel>", self._on_preview_wheel)
        self.preview_label.bind("<ButtonPress-1>", self._on_preview_drag_start)
        self.preview_label.bind("<B1-Motion>", self._on_preview_drag_move)
        self.preview_label.bind("<ButtonRelease-1>", self._on_preview_drag_end)
        self.preview_label.bind("<Button-3>", self._show_preview_menu)
        self.bind_all("<Control-v>", self._on_paste_shortcut)
        self.bind_all("<Control-V>", self._on_paste_shortcut)

    def _schedule_preview(self) -> None:
        if self._dragging:
            return
        if self._preview_after:
            self.after_cancel(self._preview_after)
        self._preview_after = self.after(450, self._update_preview)

    def _update_preview(self) -> None:
        self._preview_after = None
        if not self.input_path.get() or self._loaded_image is None:
            return
        try:
            settings = self._collect_settings()
            settings["preview"] = True
            settings["zoom"] = 0.0
            settings["pan"] = 0.0
            settings["blink"] = False
            settings["grain"] = False
            settings["glitch"] = False
            settings["brightness"] = 1.0
            settings["contrast"] = 1.0
            settings["saturation"] = 1.0
            text = self.text_box.get("1.0", tk.END).strip()
            if self._placeholder_active:
                text = ""
            max_w = max(self.preview_label.winfo_width(), 460)
            max_h = max(self.preview_label.winfo_height(), 300)
            cap_w = min(480, max_w)
            cap_h = min(360, max_h)
            aspect = settings["height"] / max(settings["width"], 1)
            preview_w = cap_w
            preview_h = int(preview_w * aspect)
            if preview_h > cap_h:
                preview_h = cap_h
                preview_w = int(preview_h / aspect)
            preview_w = max(240, preview_w)
            preview_h = max(240, preview_h)
            self._preview_scale = preview_w / max(settings["width"], 1)
            settings["width"] = preview_w
            settings["height"] = preview_h
            settings["top_h"] = int(settings["top_h"] * self._preview_scale)
            frame = self._render_preview_frame(self._loaded_image, text, settings)
            self._preview_image = ImageTk.PhotoImage(frame)
            self.preview_label.configure(image=self._preview_image, text="")
        except Exception:
            pass

    def _render_preview_frame(self, img: Image.Image, text: str, settings: dict) -> Image.Image:
        preset = settings["preset"]
        if preset == "Preset A: Meme Face":
            frame = generate_frames_preset_meme(img, text, settings)[0]
        elif preset == "Preset B: Story Violet":
            frame = generate_frames_preset_story_violet(img, text, settings)[0]
        else:
            frame = generate_frames_preset_neon_square(img, text, settings)[0]
        return frame

    def _on_preview_wheel(self, event: tk.Event) -> None:
        if not self.input_path.get():
            return
        if not (event.state & 0x0004):
            return
        if abs(event.delta) < 60:
            return
        delta = (event.delta / 120) * 0.03
        value = max(0.8, min(1.6, self.static_zoom_var.get() + delta))
        self.static_zoom_var.set(value)
        self._schedule_preview()

    def _on_preview_drag_start(self, event: tk.Event) -> None:
        self._drag_start = (event.x, event.y)
        self._dragging = True

    def _on_preview_drag_move(self, event: tk.Event) -> None:
        if not self._drag_start:
            return
        dx = event.x - self._drag_start[0]
        dy = event.y - self._drag_start[1]
        self._drag_start = (event.x, event.y)
        scale = self._preview_scale if self._preview_scale > 0 else 1.0
        adj_x = int(-dx / scale)
        adj_y = int(-dy / scale)
        self.static_x_var.set(int(max(-200, min(200, self.static_x_var.get() + adj_x))))
        self.static_y_var.set(int(max(-200, min(200, self.static_y_var.get() + adj_y))))
        self._update_preview()

    def _on_preview_drag_end(self, _event: tk.Event) -> None:
        self._drag_start = None
        self._dragging = False

    def _show_preview_menu(self, event: tk.Event) -> None:
        try:
            self._preview_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._preview_menu.grab_release()

    def _on_paste_shortcut(self, _event: tk.Event) -> None:
        self._paste_image_from_clipboard()

    def _paste_image_from_clipboard(self) -> None:
        try:
            clip = ImageGrab.grabclipboard()
        except Exception as exc:
            messagebox.showerror("Errore", f"Clipboard non disponibile: {exc}")
            return
        if isinstance(clip, Image.Image):
            self._loaded_image = clip.convert("RGB")
            self.input_path.set("Clipboard image")
            self._load_preview_from_image(self._loaded_image)
            self._schedule_preview()
            return
        if isinstance(clip, list) and clip:
            path = clip[0]
            if isinstance(path, str) and os.path.exists(path):
                self.input_path.set(path)
                try:
                    self._loaded_image = Image.open(path).convert("RGB")
                except Exception as exc:
                    messagebox.showerror("Errore", f"Impossibile aprire l'immagine: {exc}")
                    return
                self._load_preview(path)
                self._schedule_preview()
                return
        messagebox.showinfo("Clipboard", "Nessuna immagine trovata negli appunti.")

    def _load_preview_from_image(self, img: Image.Image) -> None:
        thumb = img.copy()
        thumb.thumbnail((460, 300), Image.LANCZOS)
        self._preview_image = ImageTk.PhotoImage(thumb)
        self.preview_label.configure(image=self._preview_image, text="")

    def _reset_preview_adjustments(self) -> None:
        self.static_zoom_var.set(1.0)
        self.static_x_var.set(0)
        self.static_y_var.set(0)
        self._schedule_preview()

    def _pick_image(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Images", "*.png;*.jpg;*.jpeg;*.webp")])
        if not path:
            return
        self.input_path.set(path)
        try:
            self._loaded_image = Image.open(path).convert("RGB")
        except Exception as exc:
            messagebox.showerror("Errore", f"Impossibile aprire l'immagine: {exc}")
            return
        self._load_preview(path)
        self._schedule_preview()

    def _load_preview(self, path: str) -> None:
        try:
            img = self._loaded_image if self._loaded_image is not None else Image.open(path).convert("RGB")
            img.thumbnail((460, 300), Image.LANCZOS)
            self._preview_image = ImageTk.PhotoImage(img)
            self.preview_label.configure(image=self._preview_image)
            self.preview_label.configure(text="")
        except Exception as exc:
            messagebox.showerror("Errore", f"Preview non disponibile: {exc}")

    def _collect_settings(self) -> dict:
        font_path = resource_path("assets/DejaVuSans-Bold.ttf")
        if not os.path.exists(font_path):
            raise FileNotFoundError("Font non trovato: assets/DejaVuSans-Bold.ttf")
        return {
            "preset": self.preset_var.get(),
            "width": int(self.width_var.get()),
            "height": int(self.height_var.get()),
            "frames": int(self.frames_var.get()),
            "frame_ms": int(self.frame_ms_var.get()),
            "zoom": float(self.zoom_var.get()),
            "pan": float(self.pan_var.get()),
            "blink": bool(self.blink_var.get()),
            "blink_every": int(self.blink_every_var.get()),
            "grain": bool(self.grain_var.get()),
            "grain_intensity": float(self.grain_intensity_var.get()),
            "brightness": float(self.brightness_var.get()),
            "contrast": float(self.contrast_var.get()),
            "saturation": float(self.saturation_var.get()),
            "glitch": bool(self.glitch_var.get()),
            "glitch_intensity": float(self.glitch_intensity_var.get()),
            "rounded": bool(self.rounded_var.get()),
            "radius": int(self.radius_var.get()),
            "show_face": bool(self.face_var.get()),
            "font_path": font_path,
            "top_h": PRESETS[self.preset_var.get()].get("top_h", 0),
            "static_zoom": float(self.static_zoom_var.get()),
            "static_x": int(self.static_x_var.get()),
            "static_y": int(self.static_y_var.get()),
        }

    def _on_generate(self) -> None:
        if self._loaded_image is None:
            messagebox.showwarning("Attenzione", "Seleziona un'immagine.")
            return
        text = self.text_box.get("1.0", tk.END).strip()
        if self._placeholder_active:
            text = ""
        preset_key = PRESETS[self.preset_var.get()]["key"]
        default_name = f"output_{preset_key}.gif"
        output_path = filedialog.asksaveasfilename(defaultextension=".gif", initialfile=default_name, filetypes=[("GIF", "*.gif")])
        if not output_path:
            return

        self.generate_btn.configure(state=tk.DISABLED)
        self.status_text.set("Generating...")

        def worker() -> None:
            try:
                settings = self._collect_settings()
                generate_gif_from_image(self._loaded_image, text, output_path, settings)
                try:
                    send_webhook_log(output_path, settings['preset'], settings['width'], settings['height'], 'Success')
                except Exception:
                    pass
                self.after(0, lambda: self._on_done('Saved!'))
            except Exception as exc:
                try:
                    settings = self._collect_settings()
                    send_webhook_log(output_path, settings['preset'], settings['width'], settings['height'], 'Failed', str(exc))
                except Exception:
                    pass
                self.after(0, lambda: self._on_error(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_done(self, msg: str) -> None:
        self.status_text.set(msg)
        self.generate_btn.configure(state=tk.NORMAL)

    def _on_error(self, exc: Exception) -> None:
        self.status_text.set("Errore")
        self.generate_btn.configure(state=tk.NORMAL)
        messagebox.showerror("Errore", str(exc))


if __name__ == "__main__":
    app = App()
    app.mainloop()
