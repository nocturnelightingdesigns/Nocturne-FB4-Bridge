"""
ILDA (.ild) reader and a page/cue content library built from a folder of ILDA files.

Supported ILDA formats: 0 (3D indexed), 1 (2D indexed), 2 (colour palette),
4 (3D true colour), 5 (2D true colour). Points come out as (x, y, r, g, b) with
x, y in -1..1 (y up) and r, g, b in 0..1, the same as the built-in content.

Mapping files to FB4 page/cue, first match wins:
  * file name with page and cue numbers: P001C023.ild, p1_c23.ild, "Page 1 Cue 23.ild",
    "1-23.ild", "01_023.ild"
  * file inside a page folder ("Page 5", "P005", "05 Waves", "5"): the cue number is
    the first number in the file name, or (if a file has no number) its sorted position.
"""
import os
import re
import struct
import threading

# ILDA standard default 64-colour palette
DEFAULT_PALETTE = [
    (255, 0, 0), (255, 16, 0), (255, 32, 0), (255, 48, 0), (255, 64, 0), (255, 80, 0), (255, 96, 0),
    (255, 112, 0), (255, 128, 0), (255, 144, 0), (255, 160, 0), (255, 176, 0), (255, 192, 0), (255, 208, 0),
    (255, 224, 0), (255, 240, 0), (255, 255, 0), (224, 255, 0), (192, 255, 0), (160, 255, 0), (128, 255, 0),
    (96, 255, 0), (64, 255, 0), (32, 255, 0), (0, 255, 0), (0, 255, 36), (0, 255, 73), (0, 255, 109),
    (0, 255, 146), (0, 255, 182), (0, 255, 219), (0, 255, 255), (0, 227, 255), (0, 198, 255), (0, 170, 255),
    (0, 142, 255), (0, 113, 255), (0, 85, 255), (0, 56, 255), (0, 28, 255), (0, 0, 255), (32, 0, 255),
    (64, 0, 255), (96, 0, 255), (128, 0, 255), (160, 0, 255), (192, 0, 255), (224, 0, 255), (255, 0, 255),
    (255, 32, 255), (255, 64, 255), (255, 96, 255), (255, 128, 255), (255, 160, 255), (255, 192, 255),
    (255, 224, 255), (255, 255, 255), (255, 224, 224), (255, 192, 192), (255, 160, 160), (255, 128, 128),
    (255, 96, 96), (255, 64, 64), (255, 32, 32),
]
_REC = {0: 8, 1: 6, 2: 3, 4: 10, 5: 8}


class IldaError(Exception):
    pass


def read_ilda(path, max_frames=2000):
    """Return a list of frames; each frame is a list of (x, y, r, g, b)."""
    with open(path, "rb") as f:
        data = f.read()
    frames, pos, palette = [], 0, list(DEFAULT_PALETTE)
    while pos + 32 <= len(data):
        if data[pos:pos + 4] != b"ILDA":
            # some files have junk/padding at the end; stop at the first non-header
            break
        fmt = data[pos + 7]
        count = struct.unpack_from(">H", data, pos + 24)[0]
        pos += 32
        if count == 0:
            break
        size = _REC.get(fmt)
        if size is None:
            raise IldaError("unsupported ILDA format %d" % fmt)
        end = pos + count * size
        if end > len(data):
            raise IldaError("file is cut off")
        if fmt == 2:
            palette = [tuple(data[pos + i * 3:pos + i * 3 + 3]) for i in range(count)]
            pos = end
            continue
        pts = []
        for i in range(count):
            o = pos + i * size
            x, y = struct.unpack_from(">hh", data, o)
            if fmt == 0:
                st, ci = data[o + 6], data[o + 7]
                c = palette[ci] if ci < len(palette) else (255, 255, 255)
            elif fmt == 1:
                st, ci = data[o + 4], data[o + 5]
                c = palette[ci] if ci < len(palette) else (255, 255, 255)
            elif fmt == 4:
                st = data[o + 6]
                c = (data[o + 9], data[o + 8], data[o + 7])
            else:  # 5
                st = data[o + 4]
                c = (data[o + 7], data[o + 6], data[o + 5])
            xf, yf = max(-1.0, x / 32767.0), max(-1.0, y / 32767.0)
            if st & 0x40:
                pts.append((xf, yf, 0.0, 0.0, 0.0))
            else:
                pts.append((xf, yf, c[0] / 255.0, c[1] / 255.0, c[2] / 255.0))
        frames.append(pts)
        pos = end
        if len(frames) >= max_frames:
            break
    if not frames:
        raise IldaError("no frames in file")
    return frames


def cap_points(pts, max_points):
    if len(pts) <= max_points:
        return pts
    step = len(pts) / float(max_points)
    return [pts[int(i * step)] for i in range(max_points)]


# ------------------------------------------------------------------ folder -> page/cue map
_PC_PATTERNS = [
    re.compile(r"p(?:age)?\s*[_\-\. ]?\s*0*(\d{1,3})\s*[_\-\. ]*\s*c(?:ue)?\s*[_\-\. ]?\s*0*(\d{1,3})", re.I),
    re.compile(r"^0*(\d{1,2})\s*[_\-\.]\s*0*(\d{1,3})$"),
]
_PAGE_DIR = re.compile(r"^(?:p(?:age)?\s*[_\-\. ]?\s*)?0*(\d{1,2})(?:\b|[_\-\. ]|$)", re.I)
_FIRST_NUM = re.compile(r"(\d{1,3})")


def scan_folder(folder):
    """Return (mapping {(page, cue): path}, unmapped [path], total_files)."""
    mapping, unmapped, total = {}, [], 0
    if not folder or not os.path.isdir(folder):
        return mapping, unmapped, 0
    by_dir = {}
    for root, _dirs, files in os.walk(folder):
        for fn in files:
            if fn.lower().endswith(".ild"):
                by_dir.setdefault(root, []).append(fn)
    for root, files in by_dir.items():
        files.sort(key=lambda s: s.lower())
        page_from_dir = None
        if os.path.abspath(root) != os.path.abspath(folder):
            m = _PAGE_DIR.match(os.path.basename(root).strip())
            if m:
                page_from_dir = int(m.group(1))
        position = 0
        for fn in files:
            total += 1
            path = os.path.join(root, fn)
            stem = os.path.splitext(fn)[0].strip()
            pc = None
            for pat in _PC_PATTERNS:
                m = pat.search(stem)
                if m:
                    pc = (int(m.group(1)), int(m.group(2)))
                    break
            if pc is None and page_from_dir is not None:
                position += 1
                m = _FIRST_NUM.search(stem)
                pc = (page_from_dir, int(m.group(1)) if m else position)
            if pc is None or pc[0] < 1 or pc[1] < 1 or pc[0] > 255 or pc[1] > 255:
                unmapped.append(path)
                continue
            mapping.setdefault(pc, path)
    return mapping, unmapped, total


class IldaLibrary:
    """Lazily parsed ILDA content, keyed by (page, cue)."""

    def __init__(self, folder="", max_points=700):
        self.lock = threading.Lock()
        self.max_points = max_points
        self.folder = ""
        self.mapping, self.unmapped, self.total = {}, [], 0
        self._cache = {}
        self.errors = {}
        self.set_folder(folder)

    def set_folder(self, folder):
        mapping, unmapped, total = scan_folder(folder)
        with self.lock:
            self.folder = folder or ""
            self.mapping, self.unmapped, self.total = mapping, unmapped, total
            self._cache.clear()
            self.errors.clear()

    def has(self, page, cue):
        return (page, cue) in self.mapping

    def frames(self, page, cue):
        key = (page, cue)
        with self.lock:
            fr = self._cache.get(key)
            path = self.mapping.get(key)
        if fr is not None or path is None:
            return fr
        try:
            fr = [cap_points(f, self.max_points) for f in read_ilda(path)]
        except (OSError, IldaError, struct.error) as e:
            with self.lock:
                self.errors[key] = "%s: %s" % (os.path.basename(path), e)
                self.mapping.pop(key, None)
            return None
        with self.lock:
            if len(self._cache) > 600:
                self._cache.clear()
            self._cache[key] = fr
        return fr

    def summary(self):
        with self.lock:
            pages = {}
            for p, _c in self.mapping:
                pages[p] = pages.get(p, 0) + 1
            return {"folder": self.folder, "files": self.total, "mapped": len(self.mapping),
                    "unmapped": list(self.unmapped), "pages": dict(sorted(pages.items())),
                    "errors": dict(self.errors)}


def write_ilda(path, frames, fmt=5):
    """Small writer (format 5), used for self-tests."""
    out = b""
    for i, pts in enumerate(frames):
        out += b"ILDA\x00\x00\x00" + bytes([fmt]) + b"frame   " + b"nocturne" + struct.pack(
            ">HHHBB", len(pts), i, len(frames), 0, 0)
        for k, (x, y, r, g, b) in enumerate(pts):
            st = 0x80 if k == len(pts) - 1 else 0
            if not (r or g or b):
                st |= 0x40
            out += struct.pack(">hhBBBB", int(x * 32767), int(y * 32767), st,
                               int(b * 255), int(g * 255), int(r * 255))
    out += b"ILDA\x00\x00\x00" + bytes([fmt]) + b"\x00" * 16 + struct.pack(">HHHBB", 0, 0, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(out)
