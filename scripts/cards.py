#!/usr/bin/env python3
"""Render every story card from the generated HTML to 1080x1920 PNGs via headless Chrome."""
import argparse
import glob
import os
import shutil
import subprocess
import sys

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    shutil.which("google-chrome"),
    shutil.which("chromium"),
    shutil.which("chromium-browser"),
]


def _playwright_candidates():
    base = os.path.expanduser("~/Library/Caches/ms-playwright")
    if not os.path.isdir(base):
        return []
    found = []
    for pat in ("**/chrome-headless-shell", "**/Chromium", "**/Google Chrome for Testing"):
        found.extend(sorted(glob.glob(os.path.join(base, pat), recursive=True), reverse=True))
    return found

CARD_IDS = [
    "open",
    "hours",
    "roster",
    "roles",
    "heat",
    "clock",
    "projects",
    "sitting",
    "arch",
    "summary",
]


def find_chrome():
    for c in CHROME_CANDIDATES + _playwright_candidates():
        if c and os.path.exists(c):
            return c
    return None


def export_cards(html_path, out_dir):
    chrome = find_chrome()
    if not chrome:
        raise RuntimeError("No Chrome/Chromium/Edge binary found for headless PNG export.")
    os.makedirs(out_dir, exist_ok=True)
    abs_html = os.path.abspath(html_path)
    saved = []
    for idx, cid in enumerate(CARD_IDS, 1):
        out_png = os.path.join(out_dir, f"{idx:02d}-{cid}.png")
        url = f"file://{abs_html}?still=1&card={cid}"
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--window-size=540,960",
            "--force-device-scale-factor=2",
            "--virtual-time-budget=3500",
            f"--screenshot={out_png}",
            url,
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0 and os.path.exists(out_png):
            saved.append(out_png)
    return saved


def main():
    ap = argparse.ArgumentParser(description="Export all 10 story cards as 1080x1920 PNGs.")
    ap.add_argument("html_path", help="Path to generated agent-wrapped-2026.html")
    ap.add_argument("--out", default="dist/cards")
    args = ap.parse_args()

    saved = export_cards(args.html_path, args.out)
    print(f"Exported {len(saved)} cards to {os.path.abspath(args.out)}")


if __name__ == "__main__":
    main()
