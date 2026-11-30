/**
 * Cloudflare Worker: Notion Public Notes Proxy with Edge Caching
 *
 * Environment Variables (set in Cloudflare Workers Dashboard -> Settings -> Variables):
 *   - NOTION_TOKEN (Secret): Notion Internal Integration Token
 *   - NOTION_DATABASE_ID (Optional): Notion Database ID for blog/notes
 *   - NOTION_PARENT_PAGE_ID (Optional): Alternative parent Page ID containing child_page notes
 *   - ALLOWED_ORIGIN (Optional): e.g. "https://runnlin.github.io" (defaults to "*")
 *   - CACHE_TTL_SECONDS (Optional): Edge cache TTL in seconds (default: 300)
 */

const NOTION_API_BASE = 'https://api.notion.com/v1';
const NOTION_VERSION = '2022-06-28';

function corsHeaders(request, env) {
  const origin = request.headers.get('Origin') || '*';
  const allowed = env.ALLOWED_ORIGIN || '*';
  const allowOrigin = allowed === '*' ? '*' : (origin === allowed || origin.startsWith('http://localhost') || origin.startsWith('http://127.0.0.1') ? origin : allowed);
  return {
    'Access-Control-Allow-Origin': allowOrigin,
    'Access-Control-Allow-Methods': 'GET, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type',
  };
}

function jsonResp(data, status, request, env, cacheSeconds = 0) {
  const headers = {
    'Content-Type': 'application/json; charset=utf-8',
    ...corsHeaders(request, env),
  };
  if (cacheSeconds > 0) {
    headers['Cache-Control'] = `public, max-age=${cacheSeconds}, s-maxage=${cacheSeconds}`;
  }
  return new Response(JSON.stringify(data), { status, headers });
}

async function notionFetch(path, env, options = {}) {
  const res = await fetch(`${NOTION_API_BASE}${path}`, {
    ...options,
    headers: {
      'Authorization': `Bearer ${env.NOTION_TOKEN}`,
      'Notion-Version': NOTION_VERSION,
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`Notion API ${res.status}: ${errText}`);
  }
  return res.json();
}

function richTextToMd(richTexts) {
  if (!Array.isArray(richTexts)) return '';
  return richTexts.map(rt => {
    let text = rt.plain_text || '';
    const ann = rt.annotations || {};
    if (ann.code) text = '`' + text + '`';
    if (ann.bold) text = '**' + text + '**';
    if (ann.italic) text = '*' + text + '*';
    if (ann.strikethrough) text = '~~' + text + '~~';
    if (rt.href) text = `[${text}](${rt.href})`;
    return text;
  }).join('');
}

function plainText(richTexts) {
  if (!Array.isArray(richTexts)) return '';
  return richTexts.map(rt => rt.plain_text || '').join('');
}

function extractPageTitle(page) {
  const props = page.properties || {};
  for (const key of Object.keys(props)) {
    const p = props[key];
    if (p && p.type === 'title') {
      return plainText(p.title) || 'Untitled';
    }
  }
  return 'Untitled';
}

function extractPageTags(page) {
  const props = page.properties || {};
  for (const key of Object.keys(props)) {
    const p = props[key];
    if (p && p.type === 'multi_select') {
      return (p.multi_select || []).map(o => o.name);
    }
    if (p && p.type === 'select' && p.select) {
      return [p.select.name];
    }
  }
  return [];
}

function extractPagePreview(page) {
  const props = page.properties || {};
  for (const key of ['Summary', 'summary', 'Preview', 'preview', 'Description', 'description', '摘要']) {
    const p = props[key];
    if (p && p.type === 'rich_text') {
      const txt = plainText(p.rich_text);
      if (txt) return txt;
    }
  }
  return '';
}

function isPagePublished(page) {
  const props = page.properties || {};
  for (const key of ['Published', 'published', 'Public', 'public', '公开']) {
    const p = props[key];
    if (p && p.type === 'checkbox') {
      return Boolean(p.checkbox);
    }
  }
  // If no Published checkbox property exists, treat all pages in the shared DB as published
  return true;
}

async function listNotes(env) {
  if (env.NOTION_DATABASE_ID) {
    const data = await notionFetch(`/databases/${env.NOTION_DATABASE_ID}/query`, env, {
      method: 'POST',
      body: JSON.stringify({
        sorts: [{ timestamp: 'last_edited_time', direction: 'descending' }],
        page_size: 50,
      }),
    });
    return (data.results || [])
      .filter(isPagePublished)
      .map(page => ({
        id: page.id,
        title: extractPageTitle(page),
        tags: extractPageTags(page),
        createdAt: page.last_edited_time || page.created_time,
        preview: extractPagePreview(page) || '来自 Notion 实时同步的技术笔记',
        source: 'notion',
      }));
  }

  if (env.NOTION_PARENT_PAGE_ID) {
    const data = await notionFetch(`/blocks/${env.NOTION_PARENT_PAGE_ID}/children?page_size=50`, env);
    return (data.results || [])
      .filter(b => b.type === 'child_page')
      .map(b => ({
        id: b.id,
        title: b.child_page?.title || 'Untitled',
        tags: ['Notion'],
        createdAt: b.last_edited_time || b.created_time,
        preview: '来自 Notion 实时同步的技术笔记',
        source: 'notion',
      }));
  }

  throw new Error('Missing NOTION_DATABASE_ID or NOTION_PARENT_PAGE_ID');
}

function blockToMd(block, indent = '') {
  const t = block.type;
  const val = block[t];
  if (!val) return '';

  switch (t) {
    case 'paragraph':
      return `${indent}${richTextToMd(val.rich_text)}\n`;
    case 'heading_1':
      return `# ${richTextToMd(val.rich_text)}\n`;
    case 'heading_2':
      return `## ${richTextToMd(val.rich_text)}\n`;
    case 'heading_3':
      return `### ${richTextToMd(val.rich_text)}\n`;
    case 'bulleted_list_item':
      return `${indent}- ${richTextToMd(val.rich_text)}`;
    case 'numbered_list_item':
      return `${indent}1. ${richTextToMd(val.rich_text)}`;
    case 'to_do':
      return `${indent}- [${val.checked ? 'x' : ' '}] ${richTextToMd(val.rich_text)}`;
    case 'quote':
      return `${indent}> ${richTextToMd(val.rich_text)}\n`;
    case 'callout':
      return `> ${val.icon?.emoji || '💡'} ${richTextToMd(val.rich_text)}\n`;
    case 'code': {
      const lang = val.language === 'plain text' ? '' : (val.language || '');
      return `\`\`\`${lang}\n${plainText(val.rich_text)}\n\`\`\`\n`;
    }
    case 'divider':
      return `---\n`;
    case 'image': {
      const url = val.type === 'external' ? val.external?.url : val.file?.url;
      const cap = plainText(val.caption) || 'image';
      return url ? `![${cap}](${url})\n` : '';
    }
    default:
      return val.rich_text ? `${indent}${richTextToMd(val.rich_text)}\n` : '';
  }
}

async function fetchBlocksAsMarkdown(blockId, env, depth = 0) {
  let cursor = undefined;
  const lines = [];
  do {
    const qs = cursor ? `?page_size=100&start_cursor=${encodeURIComponent(cursor)}` : '?page_size=100';
    const data = await notionFetch(`/blocks/${blockId}/children${qs}`, env);
    for (const block of (data.results || [])) {
      const indent = '  '.repeat(depth);
      const md = blockToMd(block, indent);
      if (md !== '') lines.push(md);
      if (block.has_children && depth < 2 && block.type !== 'child_page') {
        const sub = await fetchBlocksAsMarkdown(block.id, env, depth + 1);
        if (sub) lines.push(sub);
      }
    }
    cursor = data.has_more ? data.next_cursor : undefined;
  } while (cursor);
  return lines.join('\n');
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders(request, env) });
    }
    if (request.method !== 'GET') {
      return jsonResp({ error: 'Method not allowed' }, 405, request, env);
    }
    if (!env.NOTION_TOKEN) {
      return jsonResp({ error: 'NOTION_TOKEN not configured' }, 500, request, env);
    }

    const url = new URL(request.url);
    const ttl = Math.max(30, parseInt(env.CACHE_TTL_SECONDS || '300', 10) || 300);
    const bypassCache = url.searchParams.get('refresh') === '1';
    const cache = caches.default;
    const cacheKey = new Request(url.origin + url.pathname + (url.searchParams.get('id') ? `?id=${url.searchParams.get('id')}` : ''));

    if (!bypassCache) {
      const cached = await cache.match(cacheKey);
      if (cached) {
        const res = new Response(cached.body, cached);
        Object.entries(corsHeaders(request, env)).forEach(([k, v]) => res.headers.set(k, v));
        return res;
      }
    }

    try {
      if (url.pathname === '/api/notes') {
        const notes = await listNotes(env);
        const resp = jsonResp({ ok: true, notes }, 200, request, env, ttl);
        ctx.waitUntil(cache.put(cacheKey, resp.clone()));
        return resp;
      }

      if (url.pathname === '/api/note') {
        const id = url.searchParams.get('id');
        if (!id) return jsonResp({ error: 'Missing id' }, 400, request, env);

        // Security check: ensure requested id belongs to the configured public notes list
        const allowedNotes = await listNotes(env);
        const match = allowedNotes.find(n => n.id === id);
        if (!match) {
          return jsonResp({ error: 'Note not found or not published' }, 404, request, env);
        }

        const markdown = await fetchBlocksAsMarkdown(id, env);
        const resp = jsonResp({ ok: true, id, title: match.title, markdown }, 200, request, env, ttl);
        ctx.waitUntil(cache.put(cacheKey, resp.clone()));
        return resp;
      }

      return jsonResp({ ok: true, service: 'runnlin-notion-notes-proxy' }, 200, request, env);
    } catch (err) {
      return jsonResp({ ok: false, error: err.message || 'Internal error' }, 500, request, env);
    }
  },
};
