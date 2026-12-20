# 独立版运行说明

## 账号与业务归属

默认一个本地内部管理员。登录只建立本站会话，Cookie 限定 `/mucont/`，HTTPS、HttpOnly、SameSite。受保护接口每次校验身份。变更管理员口令或会话密钥后，需要重新创建本站 API 和 worker，旧会话会失效。本版没有复制外部组织架构，也没有对外开放账号注册。

客户主档的内部主键和稳定编码分别保存。为兼容既有单据模型，编码仍使用 `muledger_customer_id` 字段，本地编码带 `mc-` 前缀。客户更新需要先预览并提交相同内容和版本。新单读取会保存客户快照，重放同一读取编号会返回同一快照。生成唛头时按已绑定客户重新读取当前值，空唛头仍为空。修改客户不会回写已签发文件。

## 接口

下列路径相对于 `/mucont/api`。请求体为 JSON。应用内的写入需要本站来源和登录会话。

| 请求 | 用途 |
| --- | --- |
| GET /platform/version | 应用版本 |
| GET /customers/master-data | 本地客户清单 |
| POST /customers/local/preview | 核验名称、订单别名冲突和编辑版本，返回确认内容与摘要 |
| POST /customers/local/execute | 提交预览的 values 和 preview，过期或重复写入返回 409 |
| GET /customers/options | 分页搜索本地客户 |
| POST /customers/order-profile/preview | 按订单别名匹配，不创建客户 |
| POST /customers/profile-reads | 针对业务对象冻结客户读取证据 |

外部身份、财务交付、预付款和协作接口保留路由、数据结构与鉴权实现，独立配置默认关闭。未启用的跨站入口拒绝请求，后台不运行财务投递。独立客户与外部客户编码不可互换。切换客户目录前必须另行审查身份映射，不要将已有独立站直接连到其他系统。工厂的独立外部查询仍要求显式签发的专用凭证。

## 模板与发布

通用模板没有实际公司账户、历史签章、预约二维码和仓库照片。抬头通过 COMPANY、COMPANY_ADDRESS、COMPANY_PHONE、COMPANY_EMAIL 提供。可在私有 Compose 覆盖文件中为 API 和 worker 设置同一套 MUCONT_BENEFICIARY、MUCONT_BANK_ADDRESS、MUCONT_BANK、MUCONT_BANK_ACCOUNT、MUCONT_BANK_BRANCH、MUCONT_WEBSITE、MUCONT_CONTACT、MUCONT_FAX 等，更新后先检查样张。所有私有覆盖文件放在仓库外。

独立站只允许站内网关连接数据库和文件服务所在的专用网络。默认站内网关仅发布到宿主机回环。对外开放前用 HTTPS 检查登录、退出、未登录拒绝、反代路径、模板预览与文件下载。保留当前镜像及配对数据备份，升级前先在隔离目录验证恢复。涉及 schema 变更时不可单独回退应用镜像。
