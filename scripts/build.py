#!/usr/bin/env python3
"""Inject extracted wrapped JSON into template/index.html to create a single offline HTML file."""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TEMPLATE = os.path.join(ROOT, "template", "index.html")


def build_html(json_path, out_path, template_path=DEFAULT_TEMPLATE):
    with open(json_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    with open(template_path, "r", encoding="utf-8") as fh:
        tpl = fh.read()

    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    marker = "/*__WRAPPED_DATA__*/null"
    if marker not in tpl:
        raise RuntimeError(f"Template marker {marker!r} not found in {template_path}")

    html = tpl.replace(marker, payload, 1)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out_path


def main():
    ap = argparse.ArgumentParser(description="Build standalone offline Agent Wrapped HTML.")
    ap.add_argument("json_path", help="Path to wrapped-2026.json")
    ap.add_argument("out_path", help="Output HTML path")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE)
    args = ap.parse_args()

    out = build_html(args.json_path, args.out_path, args.template)
    print(f"Built {out} ({os.path.getsize(out):,} bytes)")


if __name__ == "__main__":
    main()
