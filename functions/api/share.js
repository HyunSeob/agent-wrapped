const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type',
};

function jsonRes(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...CORS },
  });
}

function randSlug(len = 7) {
  const chars = 'abcdefghjkmnpqrstuvwxyz23456789';
  const bytes = new Uint8Array(len);
  crypto.getRandomValues(bytes);
  let out = '';
  for (let i = 0; i < len; i++) out += chars[bytes[i] % chars.length];
  return out;
}

function sanitizeData(raw) {
  if (!raw || typeof raw !== 'object') return null;
  if (!raw.totals || !Array.isArray(raw.agents) || !raw.date_range) return null;
  const d = structuredClone(raw);
  // Always strip raw user prompts server-side so no private prompt can ever be published.
  if (d.longest_focus && typeof d.longest_focus === 'object') {
    d.longest_focus.first_prompt = '';
  }
  return d;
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

export async function onRequestOptions() {
  return new Response(null, { status: 204, headers: CORS });
}

export async function onRequestPost(context) {
  const { request, env } = context;
  if (!env.STATS_DB) return jsonRes({ error: 'Storage unavailable' }, 503);

  let rawText = '';
  try {
    rawText = await request.text();
  } catch (_) {
    return jsonRes({ error: 'Invalid body' }, 400);
  }
  if (rawText.length > 64 * 1024) {
    return jsonRes({ error: 'Payload too large' }, 413);
  }

  let body;
  try {
    body = JSON.parse(rawText);
  } catch (_) {
    return jsonRes({ error: 'Invalid JSON' }, 400);
  }

  const clean = sanitizeData(body.data);
  if (!clean) return jsonRes({ error: 'Missing required wrapped stats' }, 400);

  let handle = String(body.handle || '').trim().replace(/^@+/, '');
  if (handle && !/^[a-zA-Z0-9_-]{2,24}$/.test(handle)) {
    return jsonRes({ error: 'Handle must be 2-24 letters, numbers, - or _' }, 400);
  }

  const reserved = new Set(['api', 'u', 's', 'demo', 'index', 'previews', 'admin', 'stats', 'run']);
  let id = handle ? handle.toLowerCase() : randSlug(7);
  if (reserved.has(id)) id = `${id}-${randSlug(4)}`;

  const payload = JSON.stringify(clean);
  if (payload.length > 64 * 1024) {
    return jsonRes({ error: 'Sanitized payload too large' }, 413);
  }

  const now = new Date().toISOString();
  // Never overwrite an existing ID; append a short suffix if a handle is already claimed.
  for (let attempt = 0; attempt < 4; attempt++) {
    const candidate = attempt === 0 ? id : (handle ? `${handle.toLowerCase()}-${randSlug(4)}` : randSlug(7));
    try {
      await env.STATS_DB.prepare(
        'INSERT INTO shared_stories (id, handle, payload, created_at) VALUES (?1, ?2, ?3, ?4)'
      ).bind(candidate, handle || null, payload, now).run();
      context.waitUntil(bump(env, 'share_link').catch(() => {}));
      const base = new URL(request.url).origin;
      const pretty = handle && candidate === handle.toLowerCase() ? handle : candidate;
      return jsonRes({ id: candidate, handle: handle || null, url: `${base}/u/${pretty}` }, 201);
    } catch (err) {
      if (!String(err).includes('UNIQUE')) {
        return jsonRes({ error: 'Failed to save link' }, 500);
      }
    }
  }
  return jsonRes({ error: 'Could not allocate unique link' }, 409);
}
