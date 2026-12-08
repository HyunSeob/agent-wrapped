#!/bin/sh
# Inspect aggregate daily & total counts from Cloudflare D1 (no PII stored).
set -eu
echo "=== Totals ==="
npx --yes wrangler d1 execute agentwrapped-stats --remote --command \
  "SELECT event, SUM(count) AS total FROM daily_counts GROUP BY event ORDER BY total DESC;"
echo ""
echo "=== Last 14 Days ==="
npx --yes wrangler d1 execute agentwrapped-stats --remote --command \
  "SELECT day, event, count FROM daily_counts ORDER BY day DESC, count DESC LIMIT 80;"
