"""Turns a time range into a vertical clip: 9:16 layout, bouncy word captions, hook title, cover."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config, roman
from .media import NO_WINDOW, run

W, H = config.OUT_W, config.OUT_H
RATIOS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080),
          "4:5": (1080, 1350), "original": None}


def output_size(ratio, src_w, src_h):
    if ratio not in RATIOS:
        raise ValueError("Choose a supported aspect ratio.")
    if ratio != "original":
        return RATIOS[ratio]
    scale = min(1, 1920 / max(src_w, src_h))
    return max(2, round(src_w * scale / 2) * 2), max(2, round(src_h * scale / 2) * 2)

# ASS colours are &HBBGGRR. `size` is the ASS font size (line height); _Font turns it into real pixels.
STYLES = {
    "bounce": {"label": "Bounce", "font": "Poppins ExtraBold", "size": 132, "base": "FFFFFF", "active": "00F0FF",
               "strong": "FFFFFF", "outline": 7, "pop": 112, "upper": True, "per": 3},
    "hype": {"label": "Hype", "font": "Anton", "size": 152, "base": "FFFFFF", "active": "3C3CFF",
             "strong": "00D7FF", "outline": 7, "pop": 114, "upper": True, "per": 2},
    "clean": {"label": "Clean", "font": "Poppins ExtraBold", "size": 100, "base": "FFFFFF", "active": "6BD7FF",
              "strong": "FFFFFF", "outline": 5, "pop": 106, "upper": False, "per": 4},
}
HOOK = {"font": "Poppins ExtraBold", "size": 96, "ink": "14100E", "box": "FFFFFF", "pad_x": 36, "pad_y": 22, "radius": 26,
        "max_w": 900}
FONT_FILES = {"Poppins ExtraBold": "Poppins-ExtraBold.ttf", "Anton": "Anton-Regular.ttf", "Archivo Black": "ArchivoBlack-Regular.ttf"}
CAP_MAX_W = 960   # captions never run wider than this, whatever is said


class _Font:
    """Measures text exactly as the renderer will draw it, so every word can be placed by hand: the highlighted
    word can grow without pushing its neighbours, and the heading box fits its text."""
    _cache: dict = {}

    def __init__(self, name):
        import struct
        path = Path(__file__).resolve().parent / "fonts" / FONT_FILES.get(name, FONT_FILES["Poppins ExtraBold"])
        d = path.read_bytes()
        tables = {}
        for i in range(struct.unpack(">H", d[4:6])[0]):
            tag, _, off, _ = struct.unpack(">4sIII", d[12 + 16 * i: 28 + 16 * i])
            tables[tag] = off
        self.upm = struct.unpack(">H", d[tables[b"head"] + 18: tables[b"head"] + 20])[0]
        o = tables[b"OS/2"]
        self.asc, self.desc = struct.unpack(">HH", d[o + 74: o + 78])      # what the renderer sizes the font by
        self.cap = struct.unpack(">h", d[o + 88: o + 90])[0] or int(self.upm * 0.7)
        self.path = str(path)
        self._pil = {}

    @classmethod
    def get(cls, name):
        if name not in cls._cache:
            cls._cache[name] = cls(name)
        return cls._cache[name]

    def em(self, size):
        return size * self.upm / (self.asc + self.desc)

    def width(self, text, size):
        """Pixels wide at this ASS size."""
        try:
            from PIL import ImageFont
            if "f" not in self._pil:
                self._pil["f"] = ImageFont.truetype(self.path, 200)
            return self._pil["f"].getlength(text) * self.em(size) / 200
        except Exception:  # noqa: BLE001 - no measuring library: a fair estimate keeps clips rendering
            return len(text) * self.em(size) * 0.62

    def cap_shift(self, size):
        """How far below the anchor the middle of a capital letter sits when text is centred on a point."""
        return ((self.asc - self.desc) / 2 - self.cap / 2) * size / (self.asc + self.desc)


CAPTION_LEAD = 0.0  # measured: word stamps are within 0.15 s of the voice, so no shift is needed
def install_fonts():
    """Copy the bundled caption fonts next to the data, so captions look the same on every machine and server."""
    src = Path(__file__).resolve().parent / "fonts"
    for f in src.glob("*.ttf"):
        if not (config.FONTS_DIR / f.name).exists():
            shutil.copyfile(f, config.FONTS_DIR / f.name)


LAYOUTS = {"blur": "Full frame + blurred fill", "zoom": "Zoomed in + blurred fill", "crop": "Fill the screen (centre crop)",
           "stack": "Facecam above full gameplay", "gameplay": "Gameplay fills the screen, facecam in the corner", "fit": "Fit entire video (no crop)"}


def _ts(t):
    t = max(0.0, t)
    h, m = int(t // 3600), int(t % 3600 // 60)
    return f"{h}:{m:02d}:{t % 60:05.2f}"


def _clean(text):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", re.sub(r"[{}\\]", "", str(text))).strip()


def _key(word):
    return re.sub(r"[^a-z0-9']", "", word.lower())


def _groups(words, per):
    out, cur = [], []
    for w in words:
        if cur and (len(cur) >= per or sum(len(x["w"]) for x in cur) + len(w["w"]) > 16
                    or w["s"] - cur[-1]["e"] > 0.45 or cur[-1]["w"][-1:] in ".?!"):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def geometry(src_w, src_h, layout, canvas_h=H):
    """Where the video sits in the 1080x1920 frame, and where hook and captions go."""
    H = canvas_h
    if layout == "fit":
        return layout, H, H * 0.15, H * 0.82
    if src_h >= src_w and layout not in ("crop", "blur", "stack"):
        layout = "crop"
    if layout == "blur":
        fg_h = min(H, int(round(W * src_h / src_w / 2)) * 2)
    elif layout == "zoom":
        fg_h = min(H, 1000)
    else:
        fg_h = H
    top = (H - fg_h) // 2
    if layout in ("crop", "gameplay"):
        return layout, fg_h, H * 300 / 1920, H * 1380 / 1920
    if H == config.OUT_H:
        return layout, fg_h, max(230, top - 190), min(1640, top + fg_h + 180)
    return layout, fg_h, min(H * 0.2, max(80, top - 190)), min(H * 0.86, top + fg_h + 180)


def _hook_events(hook, dur, y, scale=1):
    """The heading: dark text in a white rounded box that fits it, on one line or two balanced ones."""
    f, size = _Font.get(HOOK["font"]), round(HOOK["size"] * scale)
    words = hook.split()
    if not words:
        return []
    lines = [" ".join(words)]
    if f.width(lines[0], size) > HOOK["max_w"] and len(words) > 1:      # two lines, split where they come out most even
        cut = min(range(1, len(words)), key=lambda i: max(f.width(" ".join(words[:i]), size), f.width(" ".join(words[i:]), size)))
        lines = [" ".join(words[:cut]), " ".join(words[cut:])]
    widest = max(f.width(l, size) for l in lines)
    if widest > HOOK["max_w"]:
        size = max(40, int(size * HOOK["max_w"] / widest))
        widest = max(f.width(l, size) for l in lines)
    line_h = f.em(size) * 1.16
    bw, bh = widest + 2 * HOOK["pad_x"], line_h * len(lines) + 2 * HOOK["pad_y"]
    x0, y0, r = (W - bw) / 2, y - bh / 2, min(HOOK["radius"], bh / 2)
    x1, y1 = x0 + bw, y0 + bh
    n = lambda v: f"{v:.0f}"                                                         # noqa: E731
    box = (f"m {n(x0 + r)} {n(y0)} l {n(x1 - r)} {n(y0)} b {n(x1)} {n(y0)} {n(x1)} {n(y0)} {n(x1)} {n(y0 + r)} "
           f"l {n(x1)} {n(y1 - r)} b {n(x1)} {n(y1)} {n(x1)} {n(y1)} {n(x1 - r)} {n(y1)} "
           f"l {n(x0 + r)} {n(y1)} b {n(x0)} {n(y1)} {n(x0)} {n(y1)} {n(x0)} {n(y1 - r)} "
           f"l {n(x0)} {n(y0 + r)} b {n(x0)} {n(y0)} {n(x0)} {n(y0)} {n(x0 + r)} {n(y0)}")
    span = f"{_ts(0)},{_ts(dur)}"
    ev = [f"Dialogue: 3,{span},Hook,,0,0,0,,{{\\an7\\pos(0,0)\\fad(160,0)\\c&H{HOOK['box']}&\\p1}}{box}{{\\p0}}"]
    for i, line in enumerate(lines):
        cy = y - line_h * (len(lines) - 1) / 2 + i * line_h - f.cap_shift(size)
        ev.append(f"Dialogue: 4,{span},Hook,,0,0,0,,{{\\an5\\pos({W // 2},{cy:.0f})\\fad(160,0)\\fs{size}}}{line}")
    return ev


def build_ass(words, start, end, hook, style_name, highlight, hook_y, cap_y, canvas_h=H) -> str:
    H = canvas_h
    scale = min(1, max(0.4, H / 1920 * 1.6))
    st = dict(STYLES.get(style_name, STYLES["bounce"]))
    st["size"] = round(st["size"] * scale)
    words = [dict(w, s=w["s"] - CAPTION_LEAD, e=w["e"] - CAPTION_LEAD) for w in words]
    strong = {_key(h) for h in highlight if _key(h)}
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{st['font']},{st['size']},&H00{st['base']},&H00{st['base']},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{st['outline']},0,5,0,0,0,1
Style: Hook,{HOOK['font']},{HOOK['size']},&H00{HOOK['ink']},&H00{HOOK['ink']},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    dur = end - start
    ev = _hook_events(_clean(hook), dur, hook_y, scale)
    f = _Font.get(st["font"])
    inside = [dict(w, w=_clean(w["w"])) for w in words if w["s"] >= start - 0.05 and w["s"] < end]
    inside = sorted((w for w in inside if w["w"]), key=lambda w: w["s"])
    for i, w in enumerate(inside[:-1]):
        w["e"] = max(w["s"], min(w["e"], inside[i + 1]["s"]))
    groups = _groups(inside, st["per"])
    for gi, g in enumerate(groups):
        g_start = max(0.0, g[0]["s"] - start)
        g_end = min(g[-1]["e"] + 0.25, groups[gi + 1][0]["s"] if gi + 1 < len(groups) else end) - start
        if g_end - g_start < 0.02:
            continue
        texts = []
        for x in g:
            t = re.sub(r"[.,;:]+$", "", x["w"])
            texts.append(t.upper() if st["upper"] else t)
        if not all(roman.drawable(t) for t in texts):
            # A script the caption font cannot draw (Japanese, Thai, Chinese...): its words cannot be measured, so
            # they are not placed one by one. The line is drawn whole and centred, in a font the system has for it.
            line = " ".join(texts)
            fs = max(44, min(int(st["size"] * 0.7), int(1500 / max(1, len(line)) * 1.6)))
            ev.append(f"Dialogue: 1,{_ts(g_start)},{_ts(g_end)},Cap,,60,60,0,,{{\\an5\\pos({W // 2},{cap_y:.0f})\\q0\\fs{fs}}}{line}")
            continue
        size = st["size"]
        gap = f.width("n n", size) - 2 * f.width("n", size) + (2 * st["outline"] + 6) * size / st["size"]   # a space, plus room for both outlines
        total = sum(f.width(t, size) for t in texts) + gap * (len(texts) - 1)
        if total > CAP_MAX_W:                                  # a long phrase: shrink it to fit, never run off the frame
            size = max(36, int(size * CAP_MAX_W / total))
            gap = f.width("n n", size) - 2 * f.width("n", size) + (2 * st["outline"] + 6) * size / st["size"]   # a space, plus room for both outlines
            total = sum(f.width(t, size) for t in texts) + gap * (len(texts) - 1)
        cy = cap_y - f.cap_shift(size)
        x = (W - total) / 2
        p = st["pop"]
        for i, (w, t) in enumerate(zip(g, texts)):
            wd = f.width(t, size)
            p = max(104, min(st["pop"], 100 + int(2200 / max(wd, 1))))   # long words grow less, so they never touch their neighbours
            pos = f"\\an5\\pos({x + wd / 2:.0f},{cy:.0f})\\fs{size}"
            x += wd + gap
            a = max(g_start, w["s"] - start)
            b = (g[i + 1]["s"] - start) if i + 1 < len(g) else g_end
            base = st["strong"] if _key(w["w"]) in strong else st["base"]
            if a - g_start >= 0.02:                                                   # waiting to be said
                ev.append(f"Dialogue: 1,{_ts(g_start)},{_ts(a)},Cap,,0,0,0,,{{{pos}\\c&H{base}&}}{t}")
            if b - a >= 0.02:                                                         # being said: colour and a quick pop, in front
                ev.append(f"Dialogue: 2,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{{pos}\\c&H{st['active']}&\\fscx94\\fscy94"
                          f"\\t(0,90,\\fscx{p}\\fscy{p})\\t(90,200,\\fscx{p - 5}\\fscy{p - 5})}}{t}")
            if g_end - b >= 0.02:                                                     # said
                ev.append(f"Dialogue: 1,{_ts(b)},{_ts(g_end)},Cap,,0,0,0,,{{{pos}\\c&H{base}&\\fscx{p - 5}\\fscy{p - 5}"
                          f"\\t(0,90,\\fscx100\\fscy100)}}{t}")
    return head + "\n".join(ev) + "\n"


PIP_W = 380            # how wide the facecam is in the 1080-wide frame
PIP_MARGIN = 26


def _filter(layout, fg_h, facecam=None, size=None, crop_x=0.5, crop_y=0.5):
    W, H = size or (config.OUT_W, config.OUT_H)
    position = f":(iw-ow)*{crop_x:.4f}:(ih-oh)*{crop_y:.4f}"
    if layout == "stack" and facecam:
        fx, fy, fw, fh = (int(v) for v in facecam)
        if fw > 8 and fh > 8:
            cam_h = max(2, round(H * .32 / 2) * 2)
            game_h = H - cam_h
            return (f"[0:v]fps={config.OUT_FPS},split=2[game][cam];"
                    f"[cam]crop={fw}:{fh}:{fx}:{fy},scale={W}:{cam_h}:force_original_aspect_ratio=increase,"
                    f"crop={W}:{cam_h},setsar=1[top];"
                    f"[game]scale={W}:{game_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                    f"pad={W}:{game_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[bottom];"
                    f"[top][bottom]vstack=inputs=2[v0];")
    if layout == "fit":
        return (f"[0:v]fps={config.OUT_FPS},scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v0];")
    if layout == "gameplay" and facecam:
        # The game fills the screen, and the webcam sits in the top corner of it, so a viewer sees
        # the play and the face at the same time.
        fx, fy, fw, fh = (int(v) for v in facecam)
        if fw > 8 and fh > 8:
            pip_h = max(2, int(round(PIP_W * fh / fw)))
            return (f"[0:v]fps={config.OUT_FPS},split=2[base][fc];"
                    f"[base]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}{position},setsar=1[b];"
                    f"[fc]crop={fw}:{fh}:{fx}:{fy},scale={PIP_W}:{pip_h},setsar=1[p];"
                    f"[b][p]overlay={W - PIP_W - PIP_MARGIN}:{PIP_MARGIN}[v0];")
    if layout == "crop" or (layout == "gameplay" and not facecam):
        return f"[0:v]fps={config.OUT_FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}{position},setsar=1[v0];"
    foreground = (f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1[fg];"
                  if layout == "blur" else
                  f"[b]scale={W}:{fg_h}:force_original_aspect_ratio=increase,crop={W}:{fg_h}{position},setsar=1[fg];")
    return (f"[0:v]fps={config.OUT_FPS},split=2[a][b];"
            f"[a]scale={max(2, round(W / 8) * 2)}:{max(2, round(H / 8) * 2)}:force_original_aspect_ratio=increase,"
            f"crop={max(2, round(W / 8) * 2)}:{max(2, round(H / 8) * 2)},boxblur=6:2,"
            f"scale={W}:{H},eq=brightness=-0.14:saturation=1.15[bg];"
            + foreground + f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v0];")


def _hook_y(layout, hook_y, facecam=None):
    """Where the heading goes. In the gameplay layout the webcam sits in the top corner, so a heading
    across the top would run under it: it goes just below the picture instead."""
    if layout == "gameplay" and facecam and len(facecam) == 4 and facecam[2] > 8:
        return PIP_MARGIN + int(round(PIP_W * facecam[3] / facecam[2])) + 32
    return hook_y


_qsv_ok = None
RENDER_SECONDS = 600      # one clip's video encode; far beyond normal, so a frozen encoder is stopped, not waited on


def render_clip(src: Path, out_dir: Path, name: str, clip: dict, words: list, src_w: int, src_h: int) -> dict:
    """Writes <name>.mp4, <name>.jpg and <name>.ass into out_dir. Returns file names."""
    out_dir.mkdir(parents=True, exist_ok=True)
    start, end = clip["start"], clip["end"]
    size = output_size(clip.get("aspect_ratio", "9:16"), src_w, src_h)
    canvas_h = round(W * size[1] / size[0])
    layout, fg_h, hook_y, cap_y = geometry(src_w, src_h, clip.get("layout", "blur"), canvas_h)
    face = clip.get("facecam")
    if face:
        try:
            fx, fy, fw, fh = map(int, face)
            face = [fx, fy, fw, fh] if fx >= 0 and fy >= 0 and fw > 8 and fh > 8 and fx + fw <= src_w and fy + fh <= src_h else None
        except (TypeError, ValueError):
            face = None
    if layout == "stack":
        if not face:
            layout = "blur"
            _, fg_h, hook_y, cap_y = geometry(src_w, src_h, "blur", canvas_h)
        else:
            hook_y, cap_y = canvas_h * .36, canvas_h * .85
    if layout == "gameplay" and not (face and len(face) == 4):
        layout = "crop"     # no webcam found: the game fills the screen, which is still the right shape
    hook_y = _hook_y(layout, hook_y * size[0] / W, face) * W / size[0]
    # The clip is made in a short work folder and moved into place afterwards. The caption step of ffmpeg cannot
    # open files whose full path is longer than 260 characters on Windows, which a data folder deep inside other
    # folders easily reaches. Inside the work folder every name is short and relative (a drive colon would also
    # break the filter syntax).
    work = Path(tempfile.mkdtemp(prefix="pk"))
    try:
        removed = 0.0
        manual_ranges = clip.get("keep_ranges")
        if manual_ranges:
            from . import editing
            spans = editing.ranges(manual_ranges, start, end)
            source_start = start
            src, words, length = _join_spans(work, src, start, end, words,
                                           [(a - source_start, b - source_start) for a, b in spans])
            removed = end - start - length
            start, end = 0.0, length
        elif clip.get("auto_edit"):
            try:
                edit = _shorten_pauses(work, src, start, end, words)
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                edit = None   # A pacing pass must never cost the viewer an otherwise usable clip.
            if edit:
                src, words, length = edit
                removed = end - start - length
                start, end = 0.0, length
        ass = build_ass(words if clip.get("captions", True) else [], start, end, clip.get("hook", ""),
                        clip.get("style", "bounce"), clip.get("highlight_words", []), hook_y, cap_y, canvas_h)
        result = _render_in(work, src, out_dir, name, start, end, layout, round(fg_h * size[0] / W / 2) * 2,
                            ass, face=face, preserve_audio=clip.get("preserve_audio", False), size=size,
                            crop_x=clip.get("crop_x", 0.5), crop_y=clip.get("crop_y", 0.5))
        if clip.get("auto_edit") or manual_ranges:
            result["removed_pause_seconds"] = round(removed, 2)
        result["edited_duration"] = round(end - start, 3)
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _keep_spans(silences, length, words, start):
    """Remove a few long pauses, preserving edges and any transcribed speech."""
    cursor, budget = 0.0, min(length * 0.30, 20.0)
    spans = []
    for silence_start, silence_end in silences:
        a = max(1.0, cursor, silence_start + 0.4)
        b = min(length - 1.0, silence_end - 0.4, a + budget)
        if b - a < 1.0 or any(word["s"] < start + b + 0.2 and word["e"] > start + a - 0.2 for word in words):
            continue
        spans.append((cursor, a))
        cursor = b
        budget -= b - a
        if len(spans) == 6 or budget < 1.0:
            break
    return spans + [(cursor, length)] if spans else []


def _shorten_pauses(work, src, start, end, words):
    length = end - start
    if length < 8:
        return None
    inputs = ["ffmpeg", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(src)]
    detected = subprocess.run(inputs + ["-vn", "-af", "silencedetect=noise=-36dB:d=2", "-f", "null", "-"],
                              capture_output=True, text=True, errors="replace", timeout=30, creationflags=NO_WINDOW)
    if detected.returncode:
        return None
    markers = re.findall(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)", detected.stderr)
    silences, opened = [], None
    for tag, value in markers:
        if tag == "start":
            opened = float(value)
        elif opened is not None:
            silences.append((opened, float(value)))
            opened = None
    if opened is not None:
        silences.append((opened, length))
    spans = _keep_spans(silences, length, words, start)
    if not spans:
        return None
    return _join_spans(work, src, start, end, words, spans)


def _join_spans(work, src, start, end, words, spans):
    inputs = ["ffmpeg", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src)]
    filters, outputs, edited_words = [], [], []
    elapsed = 0.0
    for i, (a, b) in enumerate(spans):
        filters.extend([f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]",
                        f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]"])
        outputs.append(f"[v{i}][a{i}]")
        edited_words.extend(dict(word, s=elapsed + max(0.0, word["s"] - start - a),
                                 e=elapsed + min(b - a, word["e"] - start - a))
                            for word in words if word["s"] < start + b and word["e"] > start + a)
        elapsed += b - a
    filters.append("".join(outputs) + f"concat=n={len(spans)}:v=1:a=1[v][a]")
    edited = work / "paced.mp4"
    run(inputs + ["-y", "-v", "error", "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
                  "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-c:a", "aac", str(edited)], timeout=150)
    return edited, edited_words, elapsed


def _render_in(work: Path, src: Path, out_dir: Path, name: str, start, end, layout, fg_h, ass: str, face=None,
               preserve_audio=False, size=None, crop_x=0.5, crop_y=0.5) -> dict:
    global _qsv_ok
    (work / f"{name}.ass").write_text(ass, encoding="utf-8")
    (work / "f").mkdir()
    for f in config.FONTS_DIR.glob("*.ttf"):
        shutil.copyfile(f, work / "f" / f.name)
    fc = _filter(layout, fg_h, face, size, crop_x, crop_y) + f"[v0]ass={name}.ass:fontsdir=f[v]"
    audio_filter = [] if preserve_audio else ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"]
    base = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src),
            "-filter_complex", fc, "-map", "[v]", "-map", "0:a:0", *audio_filter,
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", "-pix_fmt"]
    encoders = []
    if _qsv_ok is not False:
        encoders.append(("qsv", ["nv12", "-c:v", "h264_qsv", "-global_quality", "23", "-preset", "fast"]))
    encoders.append(("x264", ["yuv420p", "-c:v", "libx264", "-crf", "21", "-preset", "veryfast"]))
    err = None
    for label, enc in encoders:
        p = subprocess.run(base + enc + [f"{name}.mp4"], cwd=work, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=RENDER_SECONDS)
        if p.returncode == 0:
            if label == "qsv":
                _qsv_ok = True
            break
        err = p.stderr[-1200:]
        if label == "qsv":
            _qsv_ok = False
    else:
        raise RuntimeError(f"Render failed: {err}")
    cover_t = min(1.2, (end - start) / 2)
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{cover_t:.2f}", "-i", f"{name}.mp4", "-frames:v", "1",
         "-q:v", "3", f"{name}.jpg"], cwd=work)
    for ext in ("mp4", "jpg", "ass"):
        shutil.move(str(work / f"{name}.{ext}"), str(out_dir / f"{name}.{ext}"))
    width, height = size or (W, H)
    return {"file": f"{name}.mp4", "cover": f"{name}.jpg", "layout": layout,
            "output_width": width, "output_height": height}
