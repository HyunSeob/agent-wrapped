function escAttr(s) {
  return String(s ?? '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
}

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

export async function onRequestGet(context) {
  const { request, env, params } = context;
  const rawId = String(params.id || '').trim();
  const id = rawId.toLowerCase();
  if (!id || !/^[a-z0-9_-]{2,32}$/.test(id) || !env.STATS_DB) {
    return Response.redirect(new URL('/', request.url), 302);
  }

  const row = await env.STATS_DB.prepare(
    'SELECT id, handle, payload FROM shared_stories WHERE id = ?1'
  ).bind(id).first();

  if (!row) {
    return new Response(
      '<!doctype html><meta charset="utf-8"><title>Not found — Agent Wrapped 2026</title>' +
      '<body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#0E0E0D;color:#F3EEE6;font:16px/1.6 system-ui,sans-serif;text-align:center;padding:24px">' +
      '<div><h1 style="font-size:24px;margin:0 0 8px">Shared story not found</h1>' +
      '<p style="opacity:.68;margin:0 0 20px">This Agent Wrapped link does not exist.</p>' +
      '<a href="/" style="color:#F3EEE6">Build your own 2026 Agent Wrapped →</a></div></body>',
      { status: 404, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
    );
  }

  const assetRes = await env.ASSETS.fetch(new Request(new URL('/demo.html', request.url)));
  if (!assetRes.ok) {
    return new Response('Template unavailable', { status: 500 });
  }
  let html = await assetRes.text();

  let data;
  try {
    data = JSON.parse(row.payload);
  } catch (_) {
    return new Response('Corrupted story', { status: 500 });
  }

  const t = data.totals || {};
  const arch = (data.archetype && data.archetype.title) || 'The Conductor';
  const year = data.year || 2026;
  const agentsN = Array.isArray(data.agents) ? data.agents.length : 1;
  const label = row.handle ? `${row.handle}'s ${year} Agent Wrapped` : `${year} Agent Wrapped`;
  const ogTitle = `${label} — ${arch} (${t.leverage || 1}×)`;
  const ogDesc = `${t.hours_together || 0}h at the desk · ${t.agent_hours || 0}h of coding agent runtime across ${agentsN} ${agentsN === 1 ? 'agent' : 'agents'}. Run yours locally (0 bytes uploaded).`;
  const origin = new URL(request.url).origin;
  const canonical = `${origin}/u/${encodeURIComponent(row.handle && row.handle.toLowerCase() === row.id ? row.handle : row.id)}`;

  const ogTags = [
    `<meta name="description" content="${escAttr(ogDesc)}">`,
    `<link rel="canonical" href="${escAttr(canonical)}">`,
    `<meta property="og:type" content="website">`,
    `<meta property="og:site_name" content="Agent Wrapped">`,
    `<meta property="og:title" content="${escAttr(ogTitle)}">`,
    `<meta property="og:description" content="${escAttr(ogDesc)}">`,
    `<meta property="og:url" content="${escAttr(canonical)}">`,
    `<meta property="og:image" content="${escAttr(origin + '/og.png')}">`,
    `<meta property="og:image:width" content="1200">`,
    `<meta property="og:image:height" content="630">`,
    `<meta name="twitter:card" content="summary_large_image">`,
    `<meta name="twitter:title" content="${escAttr(ogTitle)}">`,
    `<meta name="twitter:description" content="${escAttr(ogDesc)}">`,
    `<meta name="twitter:image" content="${escAttr(origin + '/og.png')}">`,
  ].join('\n');

  html = html.replace(/<title>[^<]*<\/title>/, `<title>${escAttr(ogTitle)}</title>\n${ogTags}`);

  const safeJson = JSON.stringify(data).replace(/<\//g, '<\\/');
  const sharedMeta = JSON.stringify({ id: row.id, handle: row.handle || null, url: canonical }).replace(/<\//g, '<\\/');
  const replaced = html.replace(
    /const DATA = [\s\S]*?;\n\n\(function \(\)/,
    () => `const DATA = ${safeJson};\nwindow.__SHARED_STORY__ = ${sharedMeta};\n\n(function ()`
  );
  if (replaced === html) {
    return new Response('Injection marker mismatch', { status: 500 });
  }

  context.waitUntil(bump(env, 'share_view').catch(() => {}));
  return new Response(replaced, {
    status: 200,
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'public, max-age=300',
    },
  });
}
