#!/usr/bin/env python3
"""One-command runner: extract 2026 logs across all coding agents and build the offline story."""
import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from extract import extract
from build import build_html


def main():
    ap = argparse.ArgumentParser(description="Generate your 2026 Agent Wrapped story.")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--open", dest="open_browser", action="store_true", help="Open generated HTML in default browser")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    json_path = os.path.join(args.out_dir, f"wrapped-{args.year}.json")
    html_path = os.path.join(args.out_dir, f"agent-wrapped-{args.year}.html")

    print(f"Scanning local {args.year} coding agent logs...")
    data = extract(args.year)
    if not data:
        print(f"No {args.year} sessions found.", file=sys.stderr)
        sys.exit(1)

    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)

    build_html(json_path, html_path)
    t = data["totals"]
    print(f"Done! {t['hours_together']}h together ({t['agent_hours']}h agent labor, {t['leverage']}x leverage)")
    print(f"HTML: {html_path}")

    if args.open_browser:
        if sys.platform == "darwin":
            subprocess.run(["open", html_path], check=False)
        elif sys.platform.startswith("linux"):
            subprocess.run(["xdg-open", html_path], check=False)


if __name__ == "__main__":
    main()
