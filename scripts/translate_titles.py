"""Translate missing RSS titles in small batches using Gemini API.

The API key is read only from GEMINI_API_KEY and is never written to disk.
Translations are cached by article URL so scheduled runs only translate new titles.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
RSS_JSON = ROOT / "data" / "rss_lists" / "rss_articles_since_2000.json"
CACHE_JSON = ROOT / "data" / "title_translations.json"


def parse_json(text: str):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    return json.loads(text)


def resolve_model(client: httpx.Client, api_key: str, requested: str) -> str:
    """Resolve a model available to this API key; Gemini model availability varies by project."""
    if requested and requested.lower() not in {"auto", "latest"}:
        return requested
    resp = client.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"key": api_key},
    )
    resp.raise_for_status()
    models = resp.json().get("models", [])
    names = [
        str(m.get("name", "")).removeprefix("models/")
        for m in models
        if "generateContent" in (m.get("supportedGenerationMethods") or [])
    ]
    if not names:
        raise RuntimeError("API Key 没有返回可用的 generateContent 模型")
    preferred = [
        "gemini-3.1-flash-lite", "gemini-3-flash", "gemini-2.5-flash",
        "gemini-2.0-flash", "gemini-1.5-flash", "gemini-3.1-pro", "gemini-2.5-pro",
    ]
    lowered = {name.lower(): name for name in names}
    for wanted in preferred:
        if wanted in lowered:
            return lowered[wanted]
    flash = [name for name in names if "flash" in name.lower()]
    return sorted(flash or names)[0]


def translate_batch(client: httpx.Client, batch: list[dict], api_key: str, model: str) -> dict[str, str]:
    prompt = (
        "把下面体育新闻标题翻译成自然、简洁的简体中文。保留球队、球员、联赛和数字的准确性；"
        "不要添加标题中没有的事实。只返回 JSON 数组，每项格式为 "
        '{"url":"原 URL","title_zh":"中文标题"}。\n\n'
        + json.dumps(batch, ensure_ascii=False)
    )
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = client.post(
        endpoint,
        params={"key": api_key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        },
    )
    resp.raise_for_status()
    payload = resp.json()
    text = payload["candidates"][0]["content"]["parts"][0]["text"]
    result = parse_json(text)
    return {str(x.get("url")): str(x.get("title_zh", "")).strip() for x in result if x.get("url") and x.get("title_zh")}


def main() -> int:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[TITLE] 未配置 GEMINI_API_KEY，保留原文标题。")
        return 0
    if not RSS_JSON.exists():
        print("[TITLE] RSS JSON 不存在，跳过标题翻译。")
        return 0

    data = json.loads(RSS_JSON.read_text(encoding="utf-8-sig"))
    cache = json.loads(CACHE_JSON.read_text(encoding="utf-8")) if CACHE_JSON.exists() else {}
    missing = [
        {"url": a["url"], "title": a["title"], "lang": a.get("lang", "")}
        for a in data.get("articles", [])
        if not a.get("title_zh") and a.get("url") not in cache
    ]
    if not missing:
        print(f"[TITLE] 标题缓存已覆盖 {len(cache)} 条，无需新增调用。")
        return 0

    model = os.getenv("GEMINI_MODEL", "auto").strip()
    batch_size = 40
    translated = 0
    with httpx.Client(timeout=90.0) as client:
        try:
            model = resolve_model(client, api_key, model)
            print(f"[TITLE] 使用可用模型：{model}")
        except Exception as exc:
            print(f"[TITLE][WARN] 无法发现可用 Gemini 模型：{type(exc).__name__}: {exc}")
            return 0
        for start in range(0, len(missing), batch_size):
            batch = missing[start : start + batch_size]
            try:
                got = translate_batch(client, batch, api_key, model)
                cache.update(got)
                translated += len(got)
                print(f"[TITLE] 批次 {start + 1}-{start + len(batch)}：完成 {len(got)} 条")
            except Exception as exc:
                print(f"[TITLE][WARN] 批次 {start + 1}-{start + len(batch)} 失败：{type(exc).__name__}: {exc}")
            time.sleep(0.7)

    for article in data.get("articles", []):
        title_zh = cache.get(article.get("url", ""), "")
        if title_zh:
            article["title_zh"] = title_zh
    CACHE_JSON.parent.mkdir(parents=True, exist_ok=True)
    CACHE_JSON.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    RSS_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[TITLE] 本次新增中文标题 {translated} 条，缓存总数 {len(cache)} 条。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
