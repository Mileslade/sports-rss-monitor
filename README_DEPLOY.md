# 免费部署说明

## GitHub Actions + Pages

`.github/workflows/publish-rss.yml` 每 15 分钟抓取一次 45 个官方体育 RSS，生成 `rss-list.html`、JSON 和 CSV，并部署到 GitHub Pages。脚本显式使用空代理参数，不依赖本机 `127.0.0.1:8800`。

仓库 Settings → Pages → Source 选择 **GitHub Actions** 后，在 Actions 页面手动运行一次 `Publish sports RSS monitor`，确认页面地址可访问。

## 独立全文翻译页

RSS 列表中的“打开全文翻译页”会打开 `translate.html?url=...`。页面本身不保存 API Key；需要把 `worker/translate-worker.js` 部署为 Cloudflare Worker，并在 Worker Secrets 中添加：

- `GEMINI_API_KEY`
- `TRANSLATE_TOKEN`（推荐）
- `ALLOWED_ORIGIN`（填 GitHub Pages 地址）
- `GEMINI_MODEL`（按账号可用模型填写）

随后在翻译页输入 Worker URL 和令牌，点击“开始实际翻译”。当前只展示译文，不会自动写入或发布 CMS。
