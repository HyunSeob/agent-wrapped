export async function onRequestGet(context) {
  const { env } = context;
  if (!env.STATS_DB) {
    return new Response(JSON.stringify({ error: 'DB unavailable' }), {
      status: 503,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  }

  const sinceBucket = new Date(Date.now() - 24 * 3600 * 1000).toISOString().slice(0, 15) + '0Z';
  const [totalsRes, bucketsRes, dailyRes, sharedCntRes, recentSharedRes] = await env.STATS_DB.batch([
    env.STATS_DB.prepare('SELECT event, SUM(count) AS total FROM daily_counts GROUP BY event'),
    env.STATS_DB.prepare('SELECT bucket, event, count FROM bucket_counts WHERE bucket >= ?1 ORDER BY bucket ASC').bind(sinceBucket),
    env.STATS_DB.prepare('SELECT day, event, count FROM daily_counts ORDER BY day DESC LIMIT 200'),
    env.STATS_DB.prepare('SELECT COUNT(*) AS n FROM shared_stories'),
    env.STATS_DB.prepare('SELECT id, handle, created_at FROM shared_stories ORDER BY created_at DESC LIMIT 30'),
  ]);

  const totals = {};
  for (const r of (totalsRes.results || [])) totals[r.event] = Number(r.total) || 0;

  return new Response(JSON.stringify({
    now: new Date().toISOString(),
    totals,
    buckets: bucketsRes.results || [],
    daily: dailyRes.results || [],
    shared_total: Number((sharedCntRes.results || [{}])[0].n) || 0,
    recent_shared: recentSharedRes.results || [],
  }), {
    status: 200,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    },
  });
}
