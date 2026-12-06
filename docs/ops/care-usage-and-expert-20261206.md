# 机构用量与原专家连接

超级管理员进入“平台管理 → 用量与成本”，按机构、北京时间日期与用途查看统计和明细、导出CSV、配置后续用途及月度参考预算。一个业务轮次可能含多次模型/工具后续、摘要或长资料读取；每次真实外发尝试单独计量。实报输入/输出Token、其中缓存及推理子集分别展示，不能将子集重复加总。

台账独立于30天诊断正文留存，位于 `data/care_usage/usage.sqlite`，不存提示词或临床正文，并纳入独立SQLite在线备份。模型失败、取消或缺usage保持待核对，未取得价格也不记作免费；仅有价格覆盖的已知估算可累计。价格按供应商真实主机、模型及发生时间留快照，见[阿里云公开价格资料](https://help.aliyun.com/zh/model-studio/deepseek-v4-1-flash)。它不是供应商账单，也不是医院结算价格；后续调整价表不回写旧快照。

分类只有客户使用、开发测试和待核对，管理员配置有版本冲突和操作审计，只影响后续调用，不按账号所属机构猜测费用归属。生产默认待核对；应明确配置测试机构与正式机构。月预算只提示，不自动中断医生正在使用的会话。开发测试硬预算仅限明确隔离的staging环境，不能带入生产。覆盖开始前的新平台费用没有完整记录，不得反算成零；旧成本快照单独保全，不静默混算机构历史。

原正式专家地址继续为 `https://api.ican.vip/expert-review/mcp`。`CARE_PUBLIC_URL`指向新版网页登录，`CARE_EXPERT_PUBLIC_URL`保留原专家issuer/resource；代理只转发MCP、OAuth及必要well-known路径，原Web和小程序路由继续旧服务。兼容原公开OAuth客户端注册，不能复制旧Bearer或授权令牌。需要李老师在已有连接中刷新工具并可能重新授权；无需因此新建一个不同URL的连接，但未完成本人操作不能称已正式接通。

公开发现只展示工具schema；待办与临床内容每次仍检查OAuth、指定专家、机构成员及档案状态。医院发起请求后冻结原文；专家私有草稿、多轮讨论、明确回传、传输一致性核对和临床采用分开。回传原文不会由服务端概括或改写，普通诊疗不等待专家。旧业务审计与费用sidecar独立留存，不自动把旧全部就诊纳入新版待办。

当前工具为`list_pending_care_reviews`、`open_care_review`、`read_care_review_section`、`read_care_review_attachment`、`save_care_expert_opinion`及`push_care_expert_opinion`，以公开schema为参数依据。先列摘要供本人选择，再打开所选任务，按偏移读完冻结章节并核对完整哈希；仅OCR不能证明原图已被查看。保存意见只形成专家私有版本；本人明确要求回传这版后，push绑定该版本和正文摘要，医院再独立核对传输与决定临床采用。

部署使用 `update_care.py` 的固定制品、空闲队列和临床快照保护。先更新兼容后台，再导入原公开客户端，最后运行 `route_legacy_expert.py` 窄路径分流并核对两个域名。原始资料ZIP只在每份内容恢复校验且散文件精确符合冻结清单后清理；未登记的新文件必须保留。备份使用新版 `backup_care.py`；源码/配置回退保留当前临床数据库和新增表，不覆盖用户新数据。

费用配置使用`CARE_USAGE_ENABLED=true`、`CARE_USAGE_ENVIRONMENT=production`、`CARE_USAGE_DEFAULT_CATEGORY=unclassified`；`CARE_USAGE_DB`可覆盖台账路径，变更时需迁移原库并保持备份覆盖。`CARE_USAGE_TEST_BUDGET_CNY`仅用于隔离staging，生产部署会移除，不能用测试硬预算代替医院月度提醒。

管理接口前缀为`/api/v1/care-platform/usage`，仅平台超级管理员可用：`GET`查询与`GET /export`导出均要求`start`、`end`日期，可按`hospital_id`、`category`筛选；查询支持`limit`、`offset`。`PUT /settings/{hospital_id}`提交用途、可空`monthly_budget_cny`、`warning_percent`及当前`revision`，冲突409后应刷新再编辑；配置只作用后续调用。CSV最多10000条，超过时缩小查询范围。

2026.12.06.1已完成生产激活、2份原公开客户端导入、窄路径分流、两个域名及发布后备份核对；专家本人连接和微信真机仍待验收。详见[实际验证与限制](../testing/care-iteration-20261206.md)及[后续迭代](../architecture/care-next-iterations-20261206.md)。
