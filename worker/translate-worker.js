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
      const text = extractText(html).slice(0, 60000);
      const prompt = `请将下面体育文章翻译成简体中文。只处理正文，不要翻译或保留广告、赞助、推荐阅读、订阅提示、导航、评论、社交分享、外链 URL 等无关内容。保持事实、数字、专有名词和段落结构，不要编造。只返回 JSON：{"title_zh":"...","summary_zh":"...","body_zh":"..."}。原文标题：${article.title}\n文章正文：${text}`;
      const model = env.GEMINI_MODEL || 'gemini-3.1-flash-lite';
      const api = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(env.GEMINI_API_KEY)}`;
      const r = await fetch(api, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({contents: [{parts: [{text: prompt}]}], generationConfig: {responseMimeType: 'application/json'}})});
      const raw = await r.json();
      if (!r.ok) return new Response(JSON.stringify({error: raw.error?.message || 'Gemini 请求失败'}), {status: 502, headers: cors});
      const out = raw.candidates?.[0]?.content?.parts?.[0]?.text || '{}';
      return new Response(JSON.stringify({translation: JSON.parse(out)}), {headers: cors});
    } catch (e) {
      return new Response(JSON.stringify({error: String(e.message || e)}), {status: 500, headers: cors});
    }
  }
};

function extractText(html) {
  const article = html.match(/<article\b[^>]*>([\s\S]*?)<\/article>/i)?.[1]
    || html.match(/<main\b[^>]*>([\s\S]*?)<\/main>/i)?.[1]
    || html;
  return article
    // Remove non-content elements and common advertising/recommendation blocks.
    .replace(/<(script|style|noscript|iframe|svg|canvas|video|audio|nav|footer|aside|form|button|input|select|textarea)[^>]*>[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<(div|section|aside)[^>]*(?:id|class)=["'][^"']*(?:advert|ad-|ads|promo|sponsor|related|recommend|newsletter|subscribe|social|share|comment|paywall|outbrain|taboola)[^"']*["'][^>]*>[\s\S]*?<\/\1>/gi, ' ')
    // Keep anchor text but discard external link markup and tracking URLs.
    .replace(/<a\b[^>]*>([\s\S]*?)<\/a>/gi, ' $1 ')
    .replace(/https?:\/\/[^\s<]+/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&').replace(/&lt;/gi, '<').replace(/&gt;/gi, '>')
    .replace(/\s+/g, ' ').trim();
}
