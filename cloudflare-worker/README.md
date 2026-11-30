# Notion 笔记 Cloudflare Workers 代理部署指南

使用本 Worker 后，`notes.html` 可实时从你的 Notion 公开笔记库拉取文章并转为 Markdown 渲染，且带 5 分钟边缘缓存与白名单权限隔离（未分享给 Integration 的私人笔记绝对不可见）。

## 1. 创建 Notion Integration 并授权公开笔记
1. 打开 [Notion Integrations](https://www.notion.so/profile/integrations) → 点击 **New integration**。
2. 名称填 `Blog Notes Proxy`，权限仅需勾选 **Read content**，保存后复制生成的 `Internal Integration Secret`（即 `NOTION_TOKEN`）。
3. 在 Notion 中新建一个公开专用的 Database（或一个公开父页面），把你要展示的笔记放进去，点击右上角 `...` → **Connections / Connect to** → 选择 `Blog Notes Proxy`。
   - 如果是 Database，可增加一个 `Published`（Checkbox）列控制是否发布；若无该列则该库内所有页面均视为公开。
   - 从浏览器地址栏复制该 Database（或父页面）的 32 位 ID。

## 2. 部署到 Cloudflare Workers（免费）
1. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/) → **Workers & Pages** → **Create** → **Create Worker**。
2. 将 `cloudflare-worker/worker.js` 的内容完整粘贴进去并点击 **Deploy**。
3. 进入 Worker 的 **Settings → Variables and Secrets** 添加：
   - `NOTION_TOKEN`（类型选 **Secret**）：填第 1 步复制的 Integration Token。
   - `NOTION_DATABASE_ID`（或 `NOTION_PARENT_PAGE_ID`）：填第 1 步的 32 位 ID。
   - `ALLOWED_ORIGIN`（可选）：填 `https://runnlin.github.io`。
4. 复制你的 Worker 域名（如 `https://notion-notes.xxx.workers.dev`）。

## 3. 绑定到 `notes.html`
- **方式 A（推荐，所有人可见）**：在 `notes.html` 中搜索 `DEFAULT_NOTION_WORKER_URL`，填入你的 Worker URL 并提交推送。
- **方式 B（本地测试）**：直接在 `notes.html` 页面顶部点击「Notion 数据源」按钮粘贴 Worker URL 保存即可。
