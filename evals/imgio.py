"""evals/imgio.py -- tiny, dependency-free image helpers for the frozen eval harness.

stdlib + numpy only (``bpy`` is used opportunistically for fast PNG decoding when this
module runs inside Blender). Never imports blenduh.

* ``read_png(path)``  -> float32 (H, W, 4) in [0, 1], top row first, *encoded* values
  (no colour-space conversion: an 8-bit 128 reads as 128/255).
  Decoders, fastest first: Blender (``Non-Color``), ``ffmpeg`` rawvideo, pure Python.
* ``png_size(path)``  -> (W, H) from the IHDR chunk without decoding.
* ``write_png(path, img)`` -> 8-bit RGB/RGBA PNG (filter 0, zlib), deterministic bytes.
* ``resize_area(img, w, h)`` -> exact box-filter resample (area average).
* ``draw_text(img, text, x, y, scale, color)`` -> 5x7 bitmap font (A-Z 0-9 and ``()-_.:/%+=#'``).
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import zlib

import numpy as np

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


# --------------------------------------------------------------------------- PNG read
def png_size(path: str) -> tuple[int, int]:
    """(width, height) from the IHDR chunk; raises ValueError if not a PNG."""
    with open(path, "rb") as fh:
        head = fh.read(33)
    if len(head) < 33 or head[:8] != _PNG_SIG or head[12:16] != b"IHDR":
        raise ValueError(f"not a PNG: {path}")
    w, h = struct.unpack(">II", head[16:24])
    return int(w), int(h)


def _png_header(path: str) -> dict:
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:8] != _PNG_SIG:
        raise ValueError(f"not a PNG: {path}")
    pos, chunks = 8, []
    while pos + 8 <= len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        chunks.append((typ, data[pos + 8:pos + 8 + ln]))
        pos += 12 + ln
        if typ == b"IEND":
            break
    ihdr = next(c for t, c in chunks if t == b"IHDR")
    w, h, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", ihdr)
    return {"w": w, "h": h, "depth": depth, "ctype": ctype, "interlace": interlace, "chunks": chunks}


def _read_png_pure(path: str) -> np.ndarray:
    hd = _png_header(path)
    w, h, depth, ctype = hd["w"], hd["h"], hd["depth"], hd["ctype"]
    if hd["interlace"]:
        raise ValueError("interlaced PNG not supported by the pure decoder")
    if depth not in (8, 16) or (ctype == 3 and depth != 8):
        raise ValueError(f"unsupported PNG bit depth {depth} (colour type {ctype})")
    nch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    bpp = nch * depth // 8
    stride = w * bpp
    raw = zlib.decompress(b"".join(c for t, c in hd["chunks"] if t == b"IDAT"))
    out = np.zeros((h, stride), np.uint8)
    prev = np.zeros(stride, np.uint8)
    pos = 0
    for y in range(h):
        ft = raw[pos]
        line = np.frombuffer(raw, np.uint8, stride, pos + 1)
        pos += stride + 1
        if ft == 0:
            cur = line.copy()
        elif ft == 1:
            cur = (np.cumsum(line.reshape(-1, bpp).astype(np.uint32), axis=0) & 255).astype(np.uint8).ravel()
        elif ft == 2:
            cur = line + prev
        elif ft in (3, 4):
            c = bytearray(line.tobytes())
            p = prev.tobytes()
            if ft == 3:
                for i in range(stride):
                    a = c[i - bpp] if i >= bpp else 0
                    c[i] = (c[i] + ((a + p[i]) >> 1)) & 255
            else:
                for i in range(stride):
                    a = c[i - bpp] if i >= bpp else 0
                    b = p[i]
                    cc = p[i - bpp] if i >= bpp else 0
                    pa, pb, pc = abs(b - cc), abs(a - cc), abs(a + b - 2 * cc)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else cc)
                    c[i] = (c[i] + pr) & 255
            cur = np.frombuffer(bytes(c), np.uint8)
        else:
            raise ValueError(f"bad PNG filter type {ft}")
        out[y] = cur
        prev = cur
    if depth == 16:
        px = out.reshape(h, w * nch, 2).astype(np.uint16)
        vals = ((px[..., 0] << 8) | px[..., 1]).reshape(h, w, nch).astype(np.float32) / 65535.0
    else:
        vals = out.reshape(h, w, nch).astype(np.float32) / 255.0
    if ctype == 3:
        plte = next(c for t, c in hd["chunks"] if t == b"PLTE")
        pal = np.frombuffer(plte, np.uint8).reshape(-1, 3).astype(np.float32) / 255.0
        alpha = np.ones(len(pal), np.float32)
        trns = next((c for t, c in hd["chunks"] if t == b"tRNS"), None)
        if trns:
            alpha[:len(trns)] = np.frombuffer(trns, np.uint8).astype(np.float32) / 255.0
        idx = out.reshape(h, w)
        return np.dstack([pal[idx], alpha[idx]]).astype(np.float32)
    if nch == 1:
        return np.dstack([vals, vals, vals, np.ones((h, w), np.float32)])
    if nch == 2:
        g = vals[..., 0]
        return np.dstack([g, g, g, vals[..., 1]])
    if nch == 3:
        return np.dstack([vals, np.ones((h, w), np.float32)])
    return vals


def _read_png_ffmpeg(path: str) -> np.ndarray | None:
    exe = shutil.which("ffmpeg")
    if not exe:
        return None
    hd = _png_header(path)
    w, h, deep = hd["w"], hd["h"], hd["depth"] == 16
    fmt, nbytes = ("rgba64le", 8) if deep else ("rgba", 4)
    try:
        res = subprocess.run([exe, "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", fmt, "-"],
                             capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or len(res.stdout) != w * h * nbytes:
        return None
    if deep:
        return np.frombuffer(res.stdout, "<u2").reshape(h, w, 4).astype(np.float32) / 65535.0
    return np.frombuffer(res.stdout, np.uint8).reshape(h, w, 4).astype(np.float32) / 255.0


def _read_png_bpy(path: str) -> np.ndarray | None:
    try:
        import bpy  # noqa: PLC0415
    except ImportError:
        return None
    img = bpy.data.images.load(os.path.abspath(path), check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        w, h = img.size
        if w == 0 or h == 0:
            return None
        buf = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(buf)
        return np.ascontiguousarray(buf.reshape(h, w, 4)[::-1])
    finally:
        bpy.data.images.remove(img)


def read_png(path: str) -> np.ndarray:
    """Decode a PNG to float32 (H, W, 4) in [0, 1] (encoded values, top row first)."""
    for fn in (_read_png_bpy, _read_png_ffmpeg):
        try:
            arr = fn(path)
        except Exception:  # noqa: BLE001 - fall through to the next decoder
            arr = None
        if arr is not None:
            return arr
    return _read_png_pure(path)


# --------------------------------------------------------------------------- PNG write
def _chunk(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + typ + payload + struct.pack(">I", zlib.crc32(typ + payload) & 0xFFFFFFFF)


def write_png(path: str, img: np.ndarray) -> str:
    """Write (H, W, 3|4) float [0, 1] or uint8 to an 8-bit PNG. Returns ``path``."""
    a = np.asarray(img)
    if a.dtype != np.uint8:
        a = (np.clip(a, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    if a.ndim == 2:
        a = np.dstack([a, a, a])
    h, w, c = a.shape
    if c not in (3, 4):
        raise ValueError("write_png expects 3 or 4 channels")
    raw = np.zeros((h, w * c + 1), np.uint8)
    raw[:, 1:] = a.reshape(h, w * c)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6 if c == 4 else 2, 0, 0, 0)
    data = _PNG_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + _chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


# --------------------------------------------------------------------------- resampling
def _area_matrix(n_in: int, n_out: int) -> np.ndarray:
    """(n_out, n_in) box-filter weights: each output pixel averages its exact footprint."""
    m = np.zeros((n_out, n_in), np.float32)
    scale = n_in / n_out
    for o in range(n_out):
        a, b = o * scale, (o + 1) * scale
        i0, i1 = int(np.floor(a)), int(np.ceil(b))
        for i in range(i0, min(i1, n_in)):
            m[o, i] = max(0.0, min(b, i + 1) - max(a, i))
        m[o] /= max(m[o].sum(), 1e-12)
    return m


def resize_area(img: np.ndarray, w: int, h: int) -> np.ndarray:
    a = np.asarray(img, np.float32)
    if a.shape[1] == w and a.shape[0] == h:
        return a.copy()
    my, mx = _area_matrix(a.shape[0], h), _area_matrix(a.shape[1], w)
    t = np.tensordot(a, mx, axes=([1], [1]))           # (H, C, w)  BLAS
    t = np.tensordot(my, t, axes=([1], [0]))           # (h, C, w)
    return np.ascontiguousarray(t.transpose(0, 2, 1)).astype(np.float32)


def resize_nearest(img: np.ndarray, w: int, h: int) -> np.ndarray:
    a = np.asarray(img)
    ys = np.minimum((np.arange(h) + 0.5) * a.shape[0] / h, a.shape[0] - 1).astype(int)
    xs = np.minimum((np.arange(w) + 0.5) * a.shape[1] / w, a.shape[1] - 1).astype(int)
    return a[ys][:, xs]


# --------------------------------------------------------------------------- 5x7 bitmap font
_G = {  # 5x7 glyphs, rows top to bottom
    'A': ['.###.', '#...#', '#...#', '#####', '#...#', '#...#', '#...#'],
    'B': ['####.', '#...#', '#...#', '####.', '#...#', '#...#', '####.'],
    'C': ['.###.', '#...#', '#....', '#....', '#....', '#...#', '.###.'],
    'D': ['####.', '#...#', '#...#', '#...#', '#...#', '#...#', '####.'],
    'E': ['#####', '#....', '#....', '####.', '#....', '#....', '#####'],
    'F': ['#####', '#....', '#....', '####.', '#....', '#....', '#....'],
    'G': ['.###.', '#...#', '#....', '#.###', '#...#', '#...#', '.####'],
    'H': ['#...#', '#...#', '#...#', '#####', '#...#', '#...#', '#...#'],
    'I': ['.###.', '..#..', '..#..', '..#..', '..#..', '..#..', '.###.'],
    'J': ['..###', '...#.', '...#.', '...#.', '...#.', '#..#.', '.##..'],
    'K': ['#...#', '#..#.', '#.#..', '##...', '#.#..', '#..#.', '#...#'],
    'L': ['#....', '#....', '#....', '#....', '#....', '#....', '#####'],
    'M': ['#...#', '##.##', '#.#.#', '#.#.#', '#...#', '#...#', '#...#'],
    'N': ['#...#', '#...#', '##..#', '#.#.#', '#..##', '#...#', '#...#'],
    'O': ['.###.', '#...#', '#...#', '#...#', '#...#', '#...#', '.###.'],
    'P': ['####.', '#...#', '#...#', '####.', '#....', '#....', '#....'],
    'Q': ['.###.', '#...#', '#...#', '#...#', '#.#.#', '#..#.', '.##.#'],
    'R': ['####.', '#...#', '#...#', '####.', '#.#..', '#..#.', '#...#'],
    'S': ['.####', '#....', '#....', '.###.', '....#', '....#', '####.'],
    'T': ['#####', '..#..', '..#..', '..#..', '..#..', '..#..', '..#..'],
    'U': ['#...#', '#...#', '#...#', '#...#', '#...#', '#...#', '.###.'],
    'V': ['#...#', '#...#', '#...#', '#...#', '#...#', '.#.#.', '..#..'],
    'W': ['#...#', '#...#', '#...#', '#.#.#', '#.#.#', '#.#.#', '.#.#.'],
    'X': ['#...#', '#...#', '.#.#.', '..#..', '.#.#.', '#...#', '#...#'],
    'Y': ['#...#', '#...#', '.#.#.', '..#..', '..#..', '..#..', '..#..'],
    'Z': ['#####', '....#', '...#.', '..#..', '.#...', '#....', '#####'],
    '0': ['.###.', '#...#', '#..##', '#.#.#', '##..#', '#...#', '.###.'],
    '1': ['..#..', '.##..', '..#..', '..#..', '..#..', '..#..', '.###.'],
    '2': ['.###.', '#...#', '....#', '...#.', '..#..', '.#...', '#####'],
    '3': ['#####', '...#.', '..#..', '...#.', '....#', '#...#', '.###.'],
    '4': ['...#.', '..##.', '.#.#.', '#..#.', '#####', '...#.', '...#.'],
    '5': ['#####', '#....', '####.', '....#', '....#', '#...#', '.###.'],
    '6': ['..##.', '.#...', '#....', '####.', '#...#', '#...#', '.###.'],
    '7': ['#####', '....#', '...#.', '..#..', '.#...', '.#...', '.#...'],
    '8': ['.###.', '#...#', '#...#', '.###.', '#...#', '#...#', '.###.'],
    '9': ['.###.', '#...#', '#...#', '.####', '....#', '...#.', '.##..'],
    ' ': ['.....', '.....', '.....', '.....', '.....', '.....', '.....'],
    '(': ['...#.', '..#..', '.#...', '.#...', '.#...', '..#..', '...#.'],
    ')': ['.#...', '..#..', '...#.', '...#.', '...#.', '..#..', '.#...'],
    '-': ['.....', '.....', '.....', '#####', '.....', '.....', '.....'],
    '_': ['.....', '.....', '.....', '.....', '.....', '.....', '#####'],
    '.': ['.....', '.....', '.....', '.....', '.....', '.##..', '.##..'],
    ':': ['.....', '.##..', '.##..', '.....', '.##..', '.##..', '.....'],
    '/': ['....#', '....#', '...#.', '..#..', '.#...', '#....', '#....'],
    '%': ['##...', '##..#', '...#.', '..#..', '.#...', '#..##', '...##'],
    '+': ['.....', '..#..', '..#..', '#####', '..#..', '..#..', '.....'],
    '=': ['.....', '.....', '#####', '.....', '#####', '.....', '.....'],
    '#': ['.#.#.', '.#.#.', '#####', '.#.#.', '#####', '.#.#.', '.#.#.'],
    "'": ['..#..', '..#..', '.#...', '.....', '.....', '.....', '.....'],
    '?': ['.###.', '#...#', '....#', '...#.', '..#..', '.....', '..#..'],
}
FONT = {k: np.array([[c == "#" for c in row] for row in v], bool) for k, v in _G.items()}


def text_width(text: str, scale: int = 2) -> int:
    return max(0, len(text) * 6 * scale - scale)


def draw_text(img: np.ndarray, text: str, x: int, y: int, scale: int = 2, color=(1.0, 1.0, 1.0)) -> None:
    """Burn ``text`` (upper-cased) into float image ``img`` (H, W, >=3) in place."""
    col = np.asarray(color, np.float32)[:3]
    cx = int(x)
    for ch in str(text).upper():
        g = FONT.get(ch, FONT["?"])
        big = np.kron(g, np.ones((scale, scale), bool))
        h, w = big.shape
        y0, x0 = int(y), cx
        y1, x1 = min(img.shape[0], y0 + h), min(img.shape[1], x0 + w)
        if y1 > max(y0, 0) and x1 > max(x0, 0):
            sub = big[max(0, -y0):y1 - y0, max(0, -x0):x1 - x0]
            region = img[max(y0, 0):y1, max(x0, 0):x1, :3]
            region[sub] = col
        cx += 6 * scale
