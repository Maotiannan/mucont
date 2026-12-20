# MuCont

MuCont 是一个可独立运行的外贸业务工作台，覆盖报价与 PI、采购、合同附页、配货、出货、发票和产品资料。前端使用 Next.js，后端使用 FastAPI 和 PostgreSQL，文件任务由同版本的独立 worker 处理。

## 独立运行

默认使用本站管理员和本地客户目录。无需 Ledger 账号、协作站、公司内网、NAS 或对象存储。新实例只初始化本地管理员与通用模板，不预装客户、单据、图片或其他站点的登录数据。

1. 准备 Docker Compose、一个未被使用且与宿主机路由不重叠的私有 IPv4 子网，以及面向用户的 HTTPS 入口。
2. 在项目目录以私有权限建立配置文件。

   ```sh
   umask 077
   cp .env.example .env
   ```

3. 设置 `PUBLIC_ORIGIN` 为实际 HTTPS 来源，例如 `https://contracts.example.org`，不含路径和末尾斜杠。设置 `APP_SUBNET`，分别用独立的 `openssl rand -hex 32` 结果填写 `ADMIN_PASSWORD`、`SESSION_SECRET`、`DB_PASSWORD`。保护该文件，勿将 Compose 展开的环境或凭据写入日志。
4. 启动新实例。首次创建空数据库时会应用模式迁移。请勿指向其他实例的数据库或文件卷。

   ```sh
   docker compose config --quiet
   docker compose build api web
   docker compose up -d --wait
   docker compose ps
   curl -fsS http://127.0.0.1:18473/mucont/api/platform/version
   ```

5. 将外层 HTTPS 网关的 `/mucont` 及 `/mucont/*` 路径原样转到本机 18473 端口，保留 Host、Origin 和路径。若网关也在容器中，应使用其能到达的专用上游。不要直接暴露后端、数据库或明文登录入口。建议使用独立域名，避免与其他应用共用浏览器的同源权限。

登录后在「设置 → 客户信息」新建客户，填入一个或多个 ORDER NO 别名，预览并确认。PI 先按完整别名匹配，再兼容末尾数字批次号。没有唯一匹配时手动选择客户。PI 清单中的「备注」显示本单备注。发票信保字段仍保留独立含义。

## 数据和文件

- `database` 卷保存 PostgreSQL 数据，`documents` 卷保存应用文件。备份或恢复时在排空写入和后台任务后配对保存两个卷，单独保护私有配置。不要使用 `docker compose down -v` 做常规更新。
- 正式签发前请配置本公司的抬头、银行资料及授权图形。在图形资产中维护名为「卖方签字图」的真实授权签字图。没有合法签字图时保留签发拦截。仓库中的进仓单为通用空白模板，实际仓库地址、预约说明和印章须自行维护。
- 接口边界和配置见 [运行说明](docs/standalone.md)。禁用外部服务后不自动共享、同步账单或查询其他站的客户资料。原有字段名和接口类型保留兼容。汇率刷新仍使用公开汇率来源，可手动录入。

## 开发验证

向主线推送或提交 PR 时，GitHub Actions 会并行执行 API 测试和 Web 测试、类型检查及生产构建。检查只使用合成资料，不连接部署实例。

```sh
cd apps/api
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.lock
.venv/bin/python -m pytest -q
cd ../web
npm ci
npm test
npx tsc --noEmit
NEXT_PUBLIC_BASE_PATH=/mucont NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL=/mucont/api npm run build
```

Web 使用 Node.js 22.23 或兼容版本。浏览器验收只应在独立的回环测试站进行，使用合成账号并设置 `MU_CONTRACT_E2E_WEB_BASE_URL`、`MUCONT_TEST_ACCOUNT`、`MUCONT_TEST_PASSWORD` 后运行 `npx playwright test tests/standalone.spec.ts`。用例会新建合成客户和 PI，请勿将测试端口转发到业务实例。

[版本文件](VERSION) 是版本号的唯一来源，执行 `node apps/web/scripts/sync-version.mjs` 同步应用元数据。进仓单字体按随附的 [SIL OFL](apps/api/src/mu_contract_api/modules/inbound_orders/assets/OFL.txt) 分发。
