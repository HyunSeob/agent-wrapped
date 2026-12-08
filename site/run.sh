#!/bin/sh
# Agent Wrapped 2026 — one-shot local runner.
#
#   curl -fsSL https://agentwrapped.pages.dev/run.sh | sh
#
# What this does, in order:
#   1. downloads agent-wrapped.tar.gz (run.py + scripts/ + template/) into a fresh temp dir
#   2. unpacks it there
#   3. runs: python3 run.py --year 2026 --out-dir "$HOME/Desktop/agent-wrapped-2026" --open
#   4. deletes the temp dir
#
# Your logs are read on this machine and nothing is uploaded. The only network request
# is step 1. Overrides:
#   WRAPPED_BASE_URL   where to fetch the bundle from   (default https://agentwrapped.pages.dev)
#   WRAPPED_OUT_DIR    where to write the story         (default ~/Desktop/agent-wrapped-2026)

set -eu

# Everything lives in main() so a half-downloaded script can never run half a job.
main() {
  base_url="${WRAPPED_BASE_URL:-https://agentwrapped.pages.dev}"
  base_url="${base_url%/}"
  year=2026
  out_dir="${WRAPPED_OUT_DIR:-$HOME/Desktop/agent-wrapped-$year}"
  bundle_url="$base_url/agent-wrapped.tar.gz"

  if ! command -v python3 >/dev/null 2>&1; then
    echo "agent-wrapped: python3 is required (standard library only, nothing else)." >&2
    exit 1
  fi

  tmp_dir=$(mktemp -d 2>/dev/null || mktemp -d -t agent-wrapped)
  trap 'rm -rf "$tmp_dir"' EXIT
  trap 'exit 130' INT TERM

  echo "Downloading $bundle_url"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$bundle_url" -o "$tmp_dir/bundle.tar.gz"
  elif command -v wget >/dev/null 2>&1; then
    wget -q "$bundle_url" -O "$tmp_dir/bundle.tar.gz"
  else
    echo "agent-wrapped: need curl or wget to download the bundle." >&2
    exit 1
  fi

  tar -xzf "$tmp_dir/bundle.tar.gz" -C "$tmp_dir"

  python3 "$tmp_dir/agent-wrapped/run.py" --year "$year" --out-dir "$out_dir" --open

  echo "Saved to $out_dir"
}

main "$@"
