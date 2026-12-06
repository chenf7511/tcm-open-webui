# 原专家连接授权兼容修复

2026.12.06.2仅修复原ChatGPT连接重新授权时的scope兼容。用户实测旧地址返回“授权范围不受支持”；原注册客户端和域名已正确转到新后台，错误来自旧连接请求`expert:confirm`、新后台只接受`expert:push`。原系统将回传工具绑定`expert:confirm`，故兼容其原语义，不是新增授权能力。

服务端继续保留原scope拼写，重新同意后将confirm视作明确版本回传权限，不补read/write。旧连接原来总有轮换refresh且未请求offline_access；兼容该续连行为，授权页中文明确披露。没有复制旧Bearer/code/refresh；仍检查原resource、精确回调、PKCE、撤销、session、账号和指定专家资格，具体档案及医院权限不变。

热修复相对基线969acdc不引入未放行的临床策略。完整前端ff1b0f6构建通过；合成环境212项相关单元回归通过，包含真实issue_token/principal函数接线的scope与轮换/拒绝测试。本地默认Python缺依赖，云端单元进程显式清除应用测试预算环境，补齐只读测试辅助文件后运行；没有修改运行中应用预算或生产设置。

HTTP脚本`evaluation/iteration_validation/expert_http.py --legacy-scopes`使用虚构账号，原scope新授权、精确回传、刷新轮换/重放/撤销、原文/临床采用分离，以及只读连接不得写入或回传均实际通过，0次模型调用。390×844最终制品中文授权页已查看，清楚披露旧权限含义，URL保留原scope。按变更契约路径审计18/18覆盖，不是行覆盖率。生产307/版本核对按发布后实际证据补充；不能提前认定个人连接通过。

原地址继续为`https://api.ican.vip/expert-review/mcp`。修复部署后在原应用重新连接，再刷新工具清单；新版六个工具以`care_review`/`care_expert_opinion`命名。旧工具清单不因服务端上线自动变更，不能将旧名称的Unknown tool与域名或账号密码故障混淆。本人重新授权与工具刷新不由服务端代签。

已实际激活：前端ff1b0f6、后台71f7d47，沿用已验证镜像。生产原注册客户端的匿名旧scope授权探测返回307且跳转至新版care授权页；发现接口包含原scope。部署前后临床业务快照一致，旧`tcm-agent.service`继续active，主策略仍为v8；兼容回退点保留。该探测未提交同意、未签发真实个人授权，不能代替本人ChatGPT验收。
