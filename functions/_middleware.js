const TRACKED_PATHS = {
  '/run.sh': 'run_sh',
  '/agent-wrapped.tar.gz': 'bundle_dl',
};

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

export async function onRequest(context) {
  if (context.request.method === 'GET') {
    const event = TRACKED_PATHS[new URL(context.request.url).pathname];
    if (event) {
      context.waitUntil(bump(context.env, event).catch(() => {}));
    }
  }
  return context.next();
}
