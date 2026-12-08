const ALLOWED = new Set([
  'pageview',
  'copy_cmd',
  'copy_prompt',
  'copy_src',
  'demo_open',
  'github_click',
]);

async function bump(env, event) {
  if (!env.STATS_DB) return;
  const now = new Date();
  const day = now.toISOString().slice(0, 10);
  const bucket = now.toISOString().slice(0, 15) + '0Z';
  await env.STATS_DB.batch([
    env.STATS_DB.prepare(
      'INSERT INTO daily_counts (day, event, count) VALUES (?1, ?2, 1) ' +
      'ON CONFLICT(day, event) DO UPDATE SET count = count + 1'
    ).bind(day, event),
    env.STATS_DB.prepare(
      'INSERT INTO bucket_counts (bucket, event, count) VALUES (?1, ?2, 1) ' +
      'ON CONFLICT(bucket, event) DO UPDATE SET count = count + 1'
    ).bind(bucket, event),
  ]);
}

export async function onRequestPost(context) {
  try {
    const raw = await context.request.text();
    let event = '';
    try { event = String(JSON.parse(raw).e || ''); } catch (_) { event = raw.trim(); }
    if (ALLOWED.has(event)) {
      context.waitUntil(bump(context.env, event).catch(() => {}));
    }
  } catch (_) {}
  return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } });
}
