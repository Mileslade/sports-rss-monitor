/*
 * Cloudflare Worker translation endpoint template.
 * Secrets to add in the Worker dashboard (never commit them):
 *   GEMINI_API_KEY
 *   TRANSLATE_TOKEN (optional but strongly recommended)
 *   GEMINI_MODEL (optional, default: gemini-3.1-flash-lite)
 */
export default {
  async fetch(request, env) {
    const origin = request.headers.get('Origin') || '';
    const allowOrigin = env.ALLOWED_ORIGIN || '*';
    const cors = {
      'Access-Control-Allow-Origin': allowOrigin === '*' ? '*' : (origin === allowOrigin ? origin : allowOrigin),
      'Access-Control-Allow-Headers': 'Content-Type, Authorization',
      'Access-Control-Allow-Methods': 'POST, OPTIONS',
      'Content-Type': 'application/json; charset=utf-8',
    };
    if (request.method === 'OPTIONS') return new Response(null, {headers: cors});
    if (request.method !== 'POST') return new Response(JSON.stringify({error: '仅支持 POST'}), {status: 405, headers: cors});
    if (env.TRANSLATE_TOKEN) {
      const got = request.headers.get('Authorization') || '';
      if (got !== `Bearer ${env.TRANSLATE_TOKEN}`) return new Response(JSON.stringify({error: '接口令牌不正确'}), {status: 401, headers: cors});
    }
    if (!env.GEMINI_API_KEY) return new Response(JSON.stringify({error: 'Worker 未配置 GEMINI_API_KEY'}), {status: 500, headers: cors});
    try {
      const body = await request.json();
      const article = body.article || {};
      if (!article.url) return new Response(JSON.stringify({error: '缺少文章 URL'}), {status: 400, headers: cors});
      const page = await fetch(article.url, {headers: {'User-Agent': 'Mozilla/5.0 sports-rss-monitor/1.0'}, redirect: 'follow'});
      if (!page.ok) return new Response(JSON.stringify({error: `原文页面返回 HTTP ${page.status}`}), {status: 502, headers: cors});
      const html = await page.text();
      const articleHtml = extractArticleHtml(html);
      const text = extractText(articleHtml).slice(0, 60000);
      const imageUrl = extractFirstImage(articleHtml, article.url);
      const prompt = `你是一名体育媒体编辑。请把下面这篇体育文章准确翻译成简体中文，输出适合新闻稿件页面展示的内容。

要求：
1. 只翻译正文，删除广告、赞助、推荐阅读、订阅提示、导航、评论、社交分享和 URL 等无关内容。
2. 保持事实、数字、时间、队名、人名和段落顺序，不添加原文没有的信息，不要编造。
3. 使用自然、专业的中文体育报道表达；标题要简洁准确，导语概括文章核心事实。
4. body_zh 必须按原文段落分隔，每个段落之间使用两个换行，不要输出 Markdown 标记。
5. 只返回 JSON，不要代码围栏：{"title_zh":"...","summary_zh":"...","body_zh":"..."}。

原文标题：${article.title}
RSS 摘要：${article.desc || ''}
文章正文：${text}`;
      const model = env.GEMINI_MODEL || 'gemini-3.1-flash-lite';
      const api = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(env.GEMINI_API_KEY)}`;
      const r = await fetch(api, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({contents: [{parts: [{text: prompt}]}], generationConfig: {responseMimeType: 'application/json'}})});
      const raw = await r.json();
      if (!r.ok) return new Response(JSON.stringify({error: raw.error?.message || 'Gemini 请求失败'}), {status: 502, headers: cors});
      const out = raw.candidates?.[0]?.content?.parts?.[0]?.text || '{}';
      return new Response(JSON.stringify({translation: JSON.parse(out), image_url: imageUrl}), {headers: cors});
    } catch (e) {
      return new Response(JSON.stringify({error: String(e.message || e)}), {status: 500, headers: cors});
    }
  }
};

function extractArticleHtml(html) {
  return html.match(/<article\b[^>]*>([\s\S]*?)<\/article>/i)?.[1]
    || html.match(/<main\b[^>]*>([\s\S]*?)<\/main>/i)?.[1]
    || html;
}

function extractText(article) {
  return article
    // Remove non-content elements and common advertising/recommendation blocks.
    .replace(/<(script|style|noscript|iframe|svg|canvas|video|audio|nav|footer|aside|form|button|input|select|textarea)[^>]*>[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<(div|section|aside)[^>]*(?:id|class)=["'][^"']*(?:advert|ad-|ads|promo|sponsor|related|recommend|newsletter|subscribe|social|share|comment|paywall|outbrain|taboola)[^"']*["'][^>]*>[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<img\b[^>]*>/gi, '\n')
    // Keep anchor text but discard external link markup and tracking URLs.
    .replace(/<a\b[^>]*>([\s\S]*?)<\/a>/gi, ' $1 ')
    .replace(/https?:\/\/[^\s<]+/gi, ' ')
    .replace(/<(p|h[1-6]|li|blockquote|pre|br|div|section|header)[^>]*>/gi, '\n')
    .replace(/<\/(p|h[1-6]|li|blockquote|pre|div|section|header)>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&').replace(/&lt;/gi, '<').replace(/&gt;/gi, '>')
    .split(/\n+/)
    .map(line => line.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .join('\n\n');
}

function extractFirstImage(article, baseUrl) {
  const tags = [...article.matchAll(/<img\b[^>]*>/gi)].map(m => m[0]);
  for (const tag of tags) {
    const attrs = Object.fromEntries([...tag.matchAll(/([\w:-]+)\s*=\s*["']([^"']*)["']/gi)].map(m => [m[1].toLowerCase(), m[2]]));
    const hint = `${attrs.class || ''} ${attrs.id || ''} ${attrs.alt || ''}`.toLowerCase();
    if (/avatar|author|logo|icon|advert|sponsor|recommend|related|social/.test(hint)) continue;
    let src = attrs.src || attrs['data-src'] || attrs['data-original'] || attrs['data-lazy-src'] || '';
    if (!src && attrs.srcset) src = attrs.srcset.split(',')[0].trim().split(/\s+/)[0];
    if (!src || /^data:|^blob:/i.test(src)) continue;
    try {
      const url = new URL(src.replace(/&amp;/g, '&'), baseUrl);
      if (/^https?:$/.test(url.protocol)) return url.href;
    } catch (_) {}
  }
  const og = article.match(/<meta\b[^>]*(?:property|name)=["']og:image["'][^>]*content=["']([^"']+)["']/i)
    || article.match(/<meta\b[^>]*content=["']([^"']+)["'][^>]*(?:property|name)=["']og:image["']/i);
  if (og) {
    try { return new URL(og[1].replace(/&amp;/g, '&'), baseUrl).href; } catch (_) {}
  }
  return '';
}
