# 客户工作台独立云端试用 · 2026-12-03

本文保留2026-12-03首次部署及当日更新的快照，表中的提交和账号登录方式不代表后续运行状态。当前医院人员及管理员的统一手机号验证码入口见[医院工作空间指南](care-hospital-platform-20261204.md)和[平台管理说明](care-platform-administration-20261204.md)；实际启用版本以服务器 release.json 为准。

正式试用入口：<https://care.ican.vip/care>。访问域名首页会自动进入 `/care`；原临时入口 <https://care-preview.39.96.116.122.nip.io/care> 继续保留。

该入口直接访问阿里云服务器，不依赖 Windows、Vite、5173 端口或本地 SSH 隧道。首次部署时沿用原试用账号和密码，注册入口关闭；此处为历史记录，当前登录步骤以上述指南为准。用户已添加 `care` 的 A 记录，值为 `39.96.116.122`；北京时间 2026-12-03 09:01 完成主域名绑定，HTTPS 证书校验、应用版本、健康检查和 HTTP 转 HTTPS 验证通过。原岐元笔记健康检查及进程状态正常。

## 服务与数据边界

| 项目 | 当前值 |
| --- | --- |
| 主机 | `39.96.116.122` |
| 新应用容器 | `customer-care-preview` |
| 内网监听 | `127.0.0.1:28184` → 容器 `8080` |
| 服务单元 | `customer-care-preview.service`，已启用 |
| 容器重启策略 | `unless-stopped` |
| 安装根目录 | `/root/customer-care-preview` |
| 持久资料 | `/root/customer-care-preview/data` |
| 向量库 | `hospital-eval-pgvector` 容器内的 `customer_care_preview` 数据库 |
| 反向代理片段 | `/etc/caddy/customer-care-preview.caddy` |
| 当前前端源提交 | `214d6ec84ed3a59058238eabd96ffc87a2fea14f` |
| 后台源提交 | `541b15ad6865e0ad4b48c068f0603899ca8fdbf1`，后台代码与当前提交一致 |
| 基础镜像 | `sha256:ac84352b677ab62ebcd82b0c514eb285020c68389b1cd81f9672de10dd87cec6` |

前后端以同源方式提供。代码和前端构建挂载为只读；数据、上传文件及可写静态资源写入独立数据目录。CPU 上限 0.6 核，内存 650 MiB、内存加交换上限 1000 MiB，日志轮转为 5 MiB × 3。systemd、Docker、Caddy 均已启用自动启动；PostgreSQL 容器具有重启策略。应用和向量数据库仍与其他试用应用共用主机及向量库容器，并非独占虚拟机。

岐元笔记 `https://api.ican.vip` 的 `tcm-agent.service`、代码和数据库均未修改。部署前后 `MainPID=767311`，公网健康检查正常。共享 Caddy 仅追加独立配置片段的 import，原有站点块保持原文。原试用容器 `hospital-resident-qa-20261201` 已停止并保留，避免两份客户数据同时继续使用。

## 迁移与模型路径

停止原 QA 容器后复制完整数据目录，并克隆独立向量库。安装清单 `/root/customer-care-preview/release.json` 保存镜像、源提交、两个发布包哈希及 12 张业务/协作表的逐行摘要。迁移前后的 39 份档案（含回收站）、会话、附件关联、采集、方案、任务、反馈和权限数据摘要一致。不会自动清理此前遗留的合成档案。

配置变更仅作用于复制出来的试用数据库。模型请求直接使用既有阿里云供应商配置，文本模型为 `deepseek-v4.1-flash-1017`，另配置 `qwen3-vl-plus`。沿用模型访问权限，医生菜单默认仅有文本模型。原测试代理的 80 次调用限制及 `eval-*` 模型不用于此云端入口。应用部署在云端不等于模型离线运行，模型推理仍调用现有阿里云 API。

所有密钥及账号保留在仅主机可读文件中，不写入仓库和此文档。

## 构建产物

2026-12-03 10:22（北京时间）完成日期与常居地控件的前端更新。当前前端目录为 `/root/customer-care-preview/releases/214d6ec/frontend`，包 `care-frontend-214d6ec.tar.gz` 大小 84,166,760 字节，SHA-256 为 `e34bf898a90cad391e142d845cd6cbaff29e75fb917a78586e6bf65a43b050be`。复用同一后台、数据、上传目录和向量库；切换前后 12 张业务表摘要一致。旧容器 `customer-care-preview-previous-20261203022203` 已停止并设置 `restart=no`，可用于回退；保留 388 个旧版不可变资源，保护已经打开的页面。当前主服务仍自动启动。

更新由服务器独立单元 `customer-care-preview-frontend-update-214d6ec.service` 执行并成功结束，不依赖本机 SSH 保持连接。主机脚本为 `/root/customer-care-preview/update_care_frontend.py`，发布清单及切换前备份位于原根目录与 `backups`。健康校验跟随当前发布清单中的提交，首次安装仍校验固定初始提交。验证详见[日期与常居地控件修正](../testing/intake-date-residence-20261203.md)。

以下为首次云端部署时的构建记录：

本地使用 Node 22 完成 `scripts/prepare-pyodide.js` 和 Vite 正式构建，避免在小内存云主机编译。应用源为上述提交；构建过程将 Pyodide 的 XlsxWriter 离线包锁定为 3.3.5，更新后的锁文件随运维代码保存。产物以 SHA-256 校验为准：

| 文件 | SHA-256 |
| --- | --- |
| `care-frontend-541b15a.tar.gz` | `7700bc8591893265fcef9f0371dd85290be34307c62761c0b27cc84fe11d54b5` |
| `care-backend-541b15a.tar` | `f5c21d2bd8d1c22404364a56de1e5030deb2e0501ceddbbf1a4209191245d63b` |

服务器原件位于 `/root/hospital-workspace-qa-20261201`。前端 `_app/version.json` 返回完整源提交，运行时健康检查同时校验容器标签及该版本，防止误认其他端口服务。

## 已完成验证

- 正式前端构建成功；未声称项目既有的全部类型检查问题已经修复。
- 云端首次采集脚本通过：原 58 项目录兼容、生产版三步展示、主诉与重点情况、部分保存与共享续填、缺失状态、冲突保护、完成状态、字段清空及旧客户端兼容。本次新建的合成档案已由脚本自动清理。
- 医生、护士、专家登录并读取同一份活动目录（2 份），非团队账号返回 404，未登录返回 401。
- 临时公网 HTTPS 下，真实模型非流式和 SSE 流式请求均通过，测试仅发送非临床的 `Only reply OK.`，未创建客户档案。
- 浏览器成功加载 HTTPS 登录页面、中文控件和前端资源；没有未捕获脚本错误。未以自动输入密码的方式进行登录后界面回归，登录后流程主要通过 API 验证。
- 浏览器直接建立 `wss://…/ws/socket.io/?EIO=4&transport=websocket` 连接并取得 Engine.IO 握手。此部署仅启用 WebSocket 传输，polling 请求返回 `Invalid transport` 属于预期配置。
- 单独重启新容器后，公网健康检查、业务数据摘要、权限及模型请求重新验证通过。未重启整台云主机。
- 原岐元笔记公网健康检查通过，进程未重启，原 Caddy 站点文本保留。
- 自有域名 `care.ican.vip` 的 A 记录生效，主机及客户端 HTTPS 校验通过；浏览器加载登录页和资源正常。访问 HTTP 会跳转到 HTTPS，域名首页进入客户工作台。域名绑定只平滑重载 Caddy，没有重启应用。

公网验证脚本副本为 `/root/hospital-workspace-qa-20261201/care_cloud_verify.py`。其中迁移摘要核对仅适用于尚无真实新写入的迁移验收阶段；后续正常使用导致摘要变化，不能据此判为数据损坏。卡片回归脚本为仓库 `test/first_intake_cards_smoke.py`，账号路径应指向主机私有文件。

## 运维与域名启用

安装脚本 `deploy/care_cloud.py` 固定针对这一个试用实例，默认只打印计划，已经安装后拒绝覆盖现有数据。失败安装可用 journal 核实后隔离保留相关容器、数据及向量库，恢复原 QA；成功实例不能使用失败安装恢复命令。

```sh
systemctl status customer-care-preview.service
docker ps --filter name=customer-care-preview
docker logs --tail 60 customer-care-preview
curl -fsS https://care-preview.39.96.116.122.nip.io/health
```

当前域名已启用。将来需要重新应用此域名路由时，可将仓库脚本复制到主机并执行：

```sh
/usr/bin/python3.11 /root/hospital-workspace-qa-20261201/care_cloud.py --apply --route --primary
curl -I -fsS https://care.ican.vip/care
curl -fsS https://api.ican.vip/health
```

脚本确认 `care.ican.vip` 解析包含本机公网 IP 后才启用该站点，校验 Caddy 配置再平滑重载。临时域名继续保留。不要将原岐元笔记域名指向此容器。

## 备份与回退

迁移前 SQLite 备份为 `/root/customer-care-preview/backups/before-cloud-config.db`；原 QA 数据和向量库仍在。首次路由前的 Caddy 原文保存在 `backups/Caddyfile-before`。完整恢复还需要相应上传文件和向量库，不能只恢复一个 SQLite 文件。

如需回退应用，在停止新写入后先保留新实例完整数据及向量库备份，再决定迁移最新写入还是恢复旧快照。直接启动旧 QA 并切换路由会丢失迁移后新记录的可见性。只撤销本应用的 Caddy 片段并平滑重载，不把共享 Caddyfile 整体覆盖为旧备份。不要重启或停止 `tcm-agent.service`。
