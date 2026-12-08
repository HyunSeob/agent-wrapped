#!/usr/bin/env python3
"""Build the static landing-site artefacts for Agent Wrapped.

    python3 site/build_site.py                      # demo.html + previews + tarball + og.png
    python3 site/build_site.py --site-url https://example.dev   # also swap the public URL
    python3 site/build_site.py --skip-previews --skip-og        # no headless Chrome needed

Outputs (all inside site/):
  index.html                    public URL and the print crop boxes refreshed in place
  demo.html                     the real story template + synthetic demo-data.json
  previews/card-NN-<id>.png     the ten story cards, screenshotted from demo.html (540x960)
  previews/arch-<key>.png       card 09 once per archetype print (540x960)
  agent-wrapped.tar.gz          what run.sh downloads (run.py, scripts/, template/)
  agent-wrapped.tar.gz.sha256
  og.png                        1200x630 social preview

Everything pictured comes from demo-data.json, which is synthetic. Previews and og.png need a
Chrome/Chromium binary, plus a connection if the web fonts are not cached. Python standard
library only.
"""
import argparse
import collections
import concurrent.futures
import gzip
import hashlib
import html
import io
import os
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib

# The one place the public URL lives. Change it here (or pass --site-url) and rebuild.
SITE_URL = "https://agentwrapped.pages.dev"

SITE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SITE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from build import build_html  # noqa: E402  (scripts/build.py — same injector the CLI uses)
from cards import CARD_IDS, find_chrome  # noqa: E402

BUNDLE_NAME = "agent-wrapped"
BUNDLE_EXCLUDE_DIRS = {"__pycache__"}
BUNDLE_EXCLUDE_FILES = {"build_ko_preview.py", "stats.sh", ".DS_Store"}
URL_FILES = ("index.html", "run.sh")

PREVIEW_DIR = os.path.join(SITE, "previews")
PREVIEW_CSS = (360, 640)   # viewport the card is laid out in
PREVIEW_SCALE = 1.5        # -> 540x960 PNGs
ARCH_KEYS = ("conductor", "polyglot", "night_shift", "marathoner", "terminal_whisperer", "relentless_shipper")
OG_CARDS = ("card-04-roles.png", "arch-conductor.png", "card-06-clock.png")   # left, centre, right


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


# ── 1. Public URL ──────────────────────────────────────────────────────────
def sync_site_url(new_url):
    """Rewrite the canonical URL in index.html and run.sh to `new_url`.

    The current value is read from <meta name="site-url"> in index.html, so the swap
    is a plain string replace and works however many times you rebuild.
    """
    new_url = new_url.rstrip("/")
    m = re.search(r'<meta name="site-url" content="([^"]+)"', _read(os.path.join(SITE, "index.html")))
    if not m:
        raise RuntimeError('index.html is missing <meta name="site-url" content="...">')
    old_url = m.group(1).rstrip("/")
    if old_url == new_url:
        return False
    for name in URL_FILES:
        path = os.path.join(SITE, name)
        _write(path, _read(path).replace(old_url, new_url))
    print(f"site url  {old_url} -> {new_url}")
    return True


# ── 2. Demo story ──────────────────────────────────────────────────────────
def build_demo():
    out = os.path.join(SITE, "demo.html")
    build_html(os.path.join(SITE, "demo-data.json"), out, os.path.join(ROOT, "template", "index.html"))
    print(f"demo      {os.path.relpath(out, ROOT)} ({os.path.getsize(out):,} bytes)")
    return out


# ── 3. Card previews ───────────────────────────────────────────────────────
def chrome_shot(chrome, url, out, css_size, scale=1.0, budget_ms=3500):
    """Screenshot `url` with headless Chrome. Returns True when a PNG was written."""
    with tempfile.TemporaryDirectory() as profile:
        cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               f"--user-data-dir={profile}", f"--window-size={css_size[0]},{css_size[1]}",
               f"--force-device-scale-factor={scale}", f"--virtual-time-budget={budget_ms}",
               f"--screenshot={out}", url]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return os.path.exists(out) and os.path.getsize(out) > 0


def png_decode(data):
    """Decode an 8-bit RGB/RGBA non-interlaced PNG into (width, height, RGB bytes)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, head = 8, [], None
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        pos += 12 + size
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
    w, h, depth, ctype, _, _, interlace = head
    if depth != 8 or ctype not in (2, 6) or interlace:
        raise ValueError("unsupported PNG layout")
    bpp = 3 if ctype == 2 else 4
    stride = w * bpp
    raw = zlib.decompress(b"".join(idat))
    prev, rows = bytearray(stride), []
    for y in range(h):
        base = y * (stride + 1)
        ftype, row = raw[base], bytearray(raw[base + 1:base + 1 + stride])
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif ftype == 2:
            row = bytearray((a + b) & 255 for a, b in zip(row, prev))
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(row)
        prev = row
    rgb = b"".join(bytes(r) for r in rows)
    if bpp == 4:
        rgb = bytes(v for i, v in enumerate(rgb) if i % 4 != 3)
    return w, h, rgb


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png_encode_indexed(w, h, rgb, colours=256):
    """Re-encode RGB bytes as an 8-bit palette PNG (variance-driven median cut, no dithering).

    The cards are flat colour plus print grain, so 256 colours is visually lossless and
    roughly halves the file.
    """
    r, g, b = rgb[0::3], rgb[1::3], rgb[2::3]
    exact = collections.Counter(zip(r, g, b))
    bins = {}   # 5-bit cell -> [pixels, sum r, sum g, sum b]
    for (cr, cg, cb), n in exact.items():
        cell = bins.setdefault((cr >> 3, cg >> 3, cb >> 3), [0, 0, 0, 0])
        cell[0] += n; cell[1] += n * cr; cell[2] += n * cg; cell[3] += n * cb
    cells = [(k, v[0], v[1] / v[0], v[2] / v[0], v[3] / v[0]) for k, v in bins.items()]

    def describe(box):
        """(squared error along the widest axis, that axis, weighted mean on it)."""
        total = sum(c[1] for c in box)
        best = (0.0, 0, 0.0)
        for axis in (2, 3, 4):
            mean = sum(c[1] * c[axis] for c in box) / total
            err = sum(c[1] * (c[axis] - mean) ** 2 for c in box)
            if err > best[0]:
                best = (err, axis, mean)
        return best

    boxes = [(cells, describe(cells))]
    while len(boxes) < colours:
        i = max(range(len(boxes)), key=lambda j: boxes[j][1][0])
        box, (err, axis, mean) = boxes[i]
        if err <= 0 or len(box) < 2:
            break
        lo = [c for c in box if c[axis] <= mean]
        hi = [c for c in box if c[axis] > mean]
        if not lo or not hi:
            break
        boxes[i:i + 1] = [(lo, describe(lo)), (hi, describe(hi))]

    palette, cell_index = bytearray(), {}
    for idx, (box, _) in enumerate(boxes):
        total = sum(c[1] for c in box)
        palette += bytes(min(255, round(sum(c[1] * c[a] for c in box) / total)) for a in (2, 3, 4))
        for c in box:
            cell_index[c[0]] = idx
    lut = {col: cell_index[(col[0] >> 3, col[1] >> 3, col[2] >> 3)] for col in exact}
    indices = bytes(map(lut.__getitem__, zip(r, g, b)))
    scan = b"".join(b"\x00" + indices[y * w:(y + 1) * w] for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
            + _chunk(b"PLTE", bytes(palette)) + _chunk(b"IDAT", zlib.compress(scan, 9)) + _chunk(b"IEND", b""))


def find_print(w, h, rgb):
    """Bounding box of the light paper print on a dark card, as fractions (x, y, width, height)."""
    bright = bytes(1 if v > 150 else 0 for v in range(256))
    mask = rgb[1::3].translate(bright)   # green channel is a fair luma stand-in

    def longest_run(flags, bridge):
        """Longest stretch of set flags, reading gaps of up to `bridge` (rules, chart axes) as set."""
        runs = []
        for i, on in enumerate(flags):
            if not on:
                continue
            if runs and i - runs[-1][1] <= bridge:
                runs[-1][1] = i + 1
            else:
                runs.append([i, i + 1])
        return max(runs, key=lambda r: r[1] - r[0], default=(0, 0))

    y0, y1 = longest_run([mask[y * w:(y + 1) * w].count(1) > 0.2 * w for y in range(h)], h * 0.015)
    if y1 - y0 < 0.3 * h:
        return None
    band = mask[y0 * w:y1 * w]
    x0, x1 = longest_run([band[x::w].count(1) > 0.2 * (y1 - y0) for x in range(w)], w * 0.015)
    if x1 - x0 < 0.3 * w:
        return None
    # 1px inset keeps the anti-aliased edge out of the crop
    return ((x0 + 1) / w, (y0 + 1) / h, (x1 - x0 - 2) / w, (y1 - y0 - 2) / h)


def preview_jobs(demo_path):
    base = f"file://{demo_path}?still=1"
    jobs = [(f"card-{i:02d}-{cid}.png", f"{base}&card={cid}", None) for i, cid in enumerate(CARD_IDS, 1)]
    jobs += [(f"arch-{key}.png", f"{base}&card=arch&arch={key}", key) for key in ARCH_KEYS]
    return jobs


def _render_preview(job):
    """Worker: screenshot one card, shrink the PNG, and locate the print on archetype cards."""
    chrome, (name, url, arch_key) = job
    out = os.path.join(PREVIEW_DIR, name)
    with tempfile.TemporaryDirectory() as tmp:
        shot = os.path.join(tmp, name)
        if not chrome_shot(chrome, url, shot, PREVIEW_CSS, PREVIEW_SCALE):
            return name, None, None
        with open(shot, "rb") as fh:
            data = fh.read()
    box = None
    try:
        w, h, rgb = png_decode(data)
        if arch_key:
            box = find_print(w, h, rgb)
        small = png_encode_indexed(w, h, rgb)
        if len(small) < len(data):
            data = small
    except Exception as exc:   # keep Chrome's own PNG rather than lose the preview
        print(f"previews  {name}: kept unoptimised ({exc})", file=sys.stderr)
    with open(out, "wb") as fh:
        fh.write(data)
    return name, len(data), box


CROP_RE = re.compile(r"(/\* print-crop:start[^\n]*\*/\n)(.*?)([ \t]*/\* print-crop:end \*/)", re.S)


def sync_print_crop(boxes):
    """Rewrite the print-crop CSS block in index.html: where each print sits inside its card PNG."""
    index = os.path.join(SITE, "index.html")
    text = _read(index)
    if not CROP_RE.search(text):
        raise RuntimeError("index.html is missing the /* print-crop:start */ … /* print-crop:end */ block")
    rules = "".join(
        f'.print[data-arch="{key}"] {{ --px: {x:.4f}; --py: {y:.4f}; --pw: {w:.4f}; --ph: {h:.4f}; }}\n'
        for key, (x, y, w, h) in boxes.items())
    new = CROP_RE.sub(lambda m: m.group(1) + rules + m.group(3), text, count=1)
    if new != text:
        _write(index, new)
    return new != text


def build_previews(demo_path):
    chrome = find_chrome()
    if not chrome:
        print("previews  skipped: no Chrome/Chromium found (previews/ left unchanged)", file=sys.stderr)
        return False
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    jobs = [(chrome, job) for job in preview_jobs(demo_path)]
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(6, os.cpu_count() or 2)) as pool:
        results = list(pool.map(_render_preview, jobs))
    failed = [name for name, size, _ in results if size is None]
    if failed:
        print(f"previews  failed: Chrome produced no screenshot for {', '.join(failed)}", file=sys.stderr)
    wanted = {job[1][0] for job in jobs}
    for stale in sorted(set(os.listdir(PREVIEW_DIR)) - wanted):
        if stale.endswith(".png"):
            os.remove(os.path.join(PREVIEW_DIR, stale))
    boxes = {name[len("arch-"):-len(".png")]: box for name, size, box in results if box}
    missing = [k for k in ARCH_KEYS if k not in boxes]
    if missing:
        print(f"previews  print not located for {', '.join(missing)}; index.html crop left unchanged", file=sys.stderr)
    else:
        sync_print_crop({k: boxes[k] for k in ARCH_KEYS})
    done = [size for _, size, _ in results if size]
    print(f"previews  {os.path.relpath(PREVIEW_DIR, ROOT)}/ ({len(done)} of {len(jobs)} PNGs, {sum(done):,} bytes)")
    return not failed


# ── 4. Download bundle ─────────────────────────────────────────────────────
def _bundle_members():
    yield "run.py"
    for extra in ("README.md", "LICENSE"):
        if os.path.exists(os.path.join(ROOT, extra)):
            yield extra
    yield os.path.join("template", "index.html")
    for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, "scripts")):
        dirnames[:] = sorted(d for d in dirnames if d not in BUNDLE_EXCLUDE_DIRS)
        for f in sorted(filenames):
            if f in BUNDLE_EXCLUDE_FILES or f.endswith((".pyc", ".pyo")):
                continue
            yield os.path.relpath(os.path.join(dirpath, f), ROOT)


def build_bundle():
    """Reproducible tarball: sorted members, fixed mtime/owner, gzip without timestamp."""
    out = os.path.join(SITE, f"{BUNDLE_NAME}.tar.gz")
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel in sorted(set(_bundle_members())):
            src = os.path.join(ROOT, rel)
            info = tar.gettarinfo(src, arcname=f"{BUNDLE_NAME}/{rel}")
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 1767225600  # 2026-01-01T00:00:00Z
            info.mode = 0o755 if rel == "run.py" else 0o644
            with open(src, "rb") as fh:
                tar.addfile(info, fh)
    with open(out, "wb") as fh, gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
        gz.write(raw.getvalue())
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    _write(out + ".sha256", f"{digest}  {BUNDLE_NAME}.tar.gz\n")
    with tarfile.open(out) as tar:
        n = len(tar.getmembers())
    print(f"bundle    {os.path.relpath(out, ROOT)} ({os.path.getsize(out):,} bytes, {n} files, sha256 {digest[:12]}…)")
    return out


# ── 5. Open Graph card ─────────────────────────────────────────────────────
OG_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,400..700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
  :root { --bg:#0E0E0D; --paper:#F3EEE6; --dim:rgba(243,238,230,.66); --line:rgba(243,238,230,.14);
    --sans:"Bricolage Grotesque", -apple-system, "Helvetica Neue", sans-serif; --mono:"JetBrains Mono", ui-monospace, Menlo, monospace; }
  * { margin:0; padding:0; box-sizing:border-box; }
  html, body { width:1200px; height:630px; overflow:hidden; background:var(--bg); color:var(--paper);
    font-family:var(--sans); -webkit-font-smoothing:antialiased; }
  .copy { position:absolute; left:64px; top:60px; bottom:56px; width:500px; display:flex; flex-direction:column; }
  .mark { display:flex; gap:7px; height:22px; }
  .mark i { width:7px; border-radius:2px; background:var(--c); }
  h1 { margin-top:34px; font:600 82px/.98 var(--sans); letter-spacing:-.038em; }
  p { margin-top:26px; max-width:440px; font:400 29px/1.28 var(--sans); letter-spacing:-.012em; color:var(--dim); }
  .host { margin-top:auto; font:500 22px/1 var(--mono); }
  .fan { position:absolute; left:592px; top:0; width:608px; height:630px; }
  .fan img { position:absolute; display:block; border-radius:12px;
    box-shadow:0 0 0 1px var(--line), 0 30px 60px rgba(0,0,0,.6), 0 6px 16px rgba(0,0,0,.45); }
  .fan .l { width:226px; left:22px; top:128px; transform:rotate(-7deg); }
  .fan .r { width:226px; left:342px; top:128px; transform:rotate(7deg); }
  .fan .c { width:296px; left:148px; top:52px; }
</style></head><body>
<div class="copy">
  <div class="mark"><i style="--c:#D97757"></i><i style="--c:#10A37F"></i><i style="--c:#4E8DF5"></i><i style="--c:#8B6DF6"></i><i style="--c:#E8A838"></i></div>
  <h1>Agent Wrapped 2026</h1>
  <p>10 story cards + 1 collectible print from your local coding-agent logs</p>
  <div class="host">__HOST__</div>
</div>
<div class="fan"><img class="l" src="__LEFT__" alt=""><img class="r" src="__RIGHT__" alt=""><img class="c" src="__CENTRE__" alt=""></div>
</body></html>
"""


def og_markup(site_url):
    left, centre, right = (f"file://{os.path.join(PREVIEW_DIR, name)}" for name in OG_CARDS)
    fill = {
        "__HOST__": html.escape(re.sub(r"^https?://", "", site_url.rstrip("/"))),
        "__LEFT__": left, "__CENTRE__": centre, "__RIGHT__": right,
    }
    out = OG_HTML
    for token, value in fill.items():
        out = out.replace(token, value)
    return out


def build_og(site_url):
    chrome = find_chrome()
    out = os.path.join(SITE, "og.png")
    if not chrome:
        print("og        skipped: no Chrome/Chromium found (og.png left unchanged)", file=sys.stderr)
        return None
    missing = [name for name in OG_CARDS if not os.path.exists(os.path.join(PREVIEW_DIR, name))]
    if missing:
        print(f"og        skipped: previews/{', previews/'.join(missing)} not built yet (og.png left unchanged)", file=sys.stderr)
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "og.html")
        _write(src, og_markup(site_url))
        shot = os.path.join(tmp, "og.png")
        if not chrome_shot(chrome, f"file://{src}", shot, (1200, 630), 1, 4000):
            print("og        failed: Chrome produced no screenshot", file=sys.stderr)
            return None
        os.replace(shot, out)
    print(f"og        {os.path.relpath(out, ROOT)} ({os.path.getsize(out):,} bytes)")
    return out


def main():
    ap = argparse.ArgumentParser(description="Build the Agent Wrapped landing-site artefacts.")
    ap.add_argument("--site-url", default=SITE_URL, help=f"public base URL (default {SITE_URL})")
    ap.add_argument("--skip-previews", action="store_true", help="do not re-render previews/*.png")
    ap.add_argument("--skip-og", action="store_true", help="do not re-render og.png")
    args = ap.parse_args()

    sync_site_url(args.site_url)
    demo = build_demo()
    if not args.skip_previews:
        build_previews(demo)
    build_bundle()
    if not args.skip_og:
        build_og(args.site_url)


if __name__ == "__main__":
    main()
