# 免费部署说明

## GitHub Actions + Pages

`.github/workflows/publish-rss.yml` 每 5 分钟抓取一次 45 个官方体育 RSS，生成 `rss-list.html`、JSON 和 CSV，并部署到 GitHub Pages。脚本显式使用空代理参数，不依赖本机 `127.0.0.1:8800`。

页面已改为左右铺满；窄屏仍会保留表格横向滚动，避免操作列被裁切。

仓库 Settings → Pages → Source 选择 **GitHub Actions** 后，在 Actions 页面手动运行一次 `Publish sports RSS monitor`，确认页面地址可访问。

## 独立全文翻译页

RSS 列表中的“打开全文翻译页”会打开 `translate.html?url=...`。页面不要求用户填写 API Key；需要把 `worker/translate-worker.js` 部署为 Cloudflare Worker，并在 Worker Secrets 中添加：

- `GEMINI_API_KEY`
- `TRANSLATE_TOKEN`（推荐）
- `ALLOWED_ORIGIN`（填 GitHub Pages 地址）
- `GEMINI_MODEL`（可不填，默认 `gemini-3.1-flash-lite`）

把 Worker URL 写入 `web/translate-config.js` 的 `SPORTS_TRANSLATE_ENDPOINT` 后重新发布，用户即可点击按钮直接翻译，无需再输入接口地址或 API Key。测试阶段前端每天最多成功翻译 20 篇；当前只展示译文，不会自动写入或发布 CMS。

## 中文标题

如需自动把 RSS 标题翻译成中文，在仓库 `Settings → Secrets and variables → Actions` 添加 `GEMINI_API_KEY`。workflow 会批量翻译缺失标题，并把 URL→中文标题缓存到 `data/title_translations.json`，后续只处理新标题。未配置密钥时保持原文标题，不会产生模型调用费用。
