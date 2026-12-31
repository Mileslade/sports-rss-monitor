/*
 * Cloudflare Worker translation endpoint template.
 * Secrets to add in the Worker dashboard (never commit them):
 *   GEMINI_API_KEY
 *   TRANSLATE_TOKEN (optional but strongly recommended)
 *   GEMINI_MODEL (optional, e.g. gemini-2.5-flash)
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
      const html = await page.text();
      const text = extractText(html).slice(0, 80000);
      const prompt = `请将下面体育文章翻译成简体中文。保持事实、数字、专有名词和段落结构，不要编造。只返回 JSON：{"title_zh":"...","summary_zh":"...","body_zh":"..."}。原文标题：${article.title}\n文章正文：${text}`;
      const model = env.GEMINI_MODEL || 'gemini-2.5-flash';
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
  const article = html.match(/<article\b[^>]*>([\s\S]*?)<\/article>/i)?.[1] || html;
  return article.replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<noscript[\s\S]*?<\/noscript>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&').replace(/&lt;/gi, '<').replace(/&gt;/gi, '>')
    .replace(/\s+/g, ' ').trim();
}
