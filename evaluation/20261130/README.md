# 2026-11-30 两平台隔离验证

后续唯一开发底座选用 **Open WebUI**。完整理由、实测边界与后续开发范围见 [SELECTION.md](SELECTION.md)。这是源码基线和隔离测试环境，不是医疗业务系统的生产发布。

| 对象 | 本轮开始核对的上游 main | 不移动的基线标签 | 体验入口 |
| --- | --- | --- | --- |
| Open WebUI | `926f826eaef6179c092a936eede6c7363e425975`，v0.13.5 | `baseline-20261130` | [Open WebUI](https://openwebui-eval.39.96.116.122.nip.io) |
| LibreChat | `4700c44eb77c142b4f9f8b87476924f22890eb39`，main 快照，界面版本号 v0.8.9 | `baseline-20261130` | [LibreChat](https://librechat-eval.39.96.116.122.nip.io) |

用户仓库为 [tcm-open-webui](https://github.com/chenf7511/tcm-open-webui) 和 [tcm-librechat](https://github.com/chenf7511/tcm-librechat)。开发与验证资料位于 `codex/hospital-evaluation-20261130` 分支。标签只标记未改动的上游应用源码；分支上后续增加的评测工具、CI 和文档不改变标签身份。没有合并或替换现有业务应用，也没有发布微信小程序。

## 可检查的证据

- [运行镜像、源码比对与 HTTPS 状态](evidence/runtime-lock.json)。两平台各抽查三个关键运行源码文件，与冻结提交逐字节一致。
- [Open WebUI 16 项接口检查](evidence/openwebui-http.json)、[7 项扩展检查](evidence/openwebui-extended.json)。
- [LibreChat 13 项接口检查](evidence/librechat-http.json)、[7 项扩展检查](evidence/librechat-extended.json)。
- [两平台跨会话复用项目资料](evidence/project-context.json)。以上合计 45 项命名检查通过，包含拒绝越权等反向检查。
- [Open WebUI 正文、重启与 SQLite 备份](evidence/openwebui-retention.json)、[LibreChat 正文、重启与 MongoDB 恢复](evidence/librechat-retention.json)。
- [向量库及附件恢复、合成 MCP 原文回执](evidence/backup-and-mcp.json)、[公网未登录访问保护](evidence/public-auth.json)。
- [界面操作记录](UI-CHECKS.md)及截图。

所有资料和角色均为合成测试数据。`doctor`、`nurse` 是测试身份标签，在平台内分别属于普通用户，并不代表已经实现了医疗职业授权模型。凭据、实际环境变量、会话 Token、数据库备份和原始服务日志不入库。

## 测试环境组成

`scripts/compose.yaml` 使用独立容器名、数据目录和数据库。只公开应用的 Caddy HTTPS 入口；应用宿主端口绑定 `127.0.0.1:28081/28082`，MongoDB、向量库、Meilisearch、Tika 和 RAG 服务不发布宿主端口。原业务反向代理路由保留。

Open WebUI 使用 slim 镜像、Tika 和 pgvector。LibreChat 使用主程序、MongoDB、Meilisearch、RAG API 和 pgvector。测试共享一个带预算限制的模型代理和合成 MCP 服务，分别使用隔离的向量数据库。运行摘要记录在 `runtime-lock.json`；共享实例的内存观测不能作为单平台容量基准。

文本使用 DeepSeek 的阿里云接口，视觉使用 Qwen，嵌入使用阿里云 `text-embedding-v4`。解析器位于服务器内。模型代理每个进程最多接受 80 次外部模型或嵌入请求，真实生成最多输出 2,048 Token。`eval-*` 是确定性的工具、延迟、429 和长正文测试夹具，不是真实模型。近 8 万字符的原样留存由夹具验证，不能当作真实模型长输出或诊疗质量验收。

## 复现和维护

这是针对本轮服务器的冻结验证配方，不是可以直接用于医院生产的通用安装器。脚本的测试根目录为 `/root/chat-platform-evaluation-20261130`，复制 `scripts/` 与 `fixtures/` 后执行。需要 Docker/Compose、Python 3.11，以及隔离的 Python 工具环境中的 httpx；不得为运行评测而修改现有业务的依赖环境。

1. 从两个仓库的 `baseline-20261130` 标签或本轮分支检出源码，保留上游 remote 与完整历史。
2. 私有凭据文件提供 `DASHSCOPE_API_KEY` 和可选的 `DASHSCOPE_BASE_URL`。显式执行 `python3.11 scripts/prepare_server.py --provider-env /path/to/private/provider.env`。此脚本只生成隔离环境文件，保留已经关闭的注册状态，不输出密钥。
3. 启动 `hospital-platform-eval-support.service`，再按 Compose 启动数据库和应用。四个账号由 `seed.py` 与 `verify_librechat.py seed` 创建；必须关闭注册后才能执行 `expose_evaluation.py`。后者先检查原业务健康、两个应用就绪和注册关闭，备份并验证 Caddy 配置，再仅追加两个测试站点。
4. 执行各 `verify_*.py`。测试会写入合成用户资料，并可能重启隔离容器，不能用于真实病例或直接对生产环境运行。
5. 完成后运行 `capture_runtime.py`，核对镜像指纹、源码、TLS 和原业务健康。运行镜像的源码身份与仓库文档提交身份分别记录。

LibreChat 官方镜像在阿里云直接下载大层出现超时。本轮通过该 fork 的 [镜像传输工作流](https://github.com/chenf7511/tcm-librechat/actions/workflows/hospital-evaluation-image-transport.yml) 获取同一提交的官方镜像，没有改用旧版或重新打包应用源码。下载压缩包校验 SHA256 后 `docker load`，并核对镜像 `BUILD_COMMIT` 和运行源码。CI 产物仅保留一天，需要时重新运行工作流。`load_baseline_image.sh` 记录本轮传输操作。`pull_policy: never` 防止本地已验证的 LibreChat 镜像被隐式重新拉取；其预期 Image ID 为 `sha256:71a331065b56ecb6525fd1dc206fdbd04f44b5e17583a772b8e2e8b9aa1aabb0`。

部分通用依赖通过镜像代理获取，实际摘要已记录。Open WebUI 与 RAG 镜像在配方中明确固定摘要。基线冻结不是完整供应链审计。

备份与恢复脚本只针对隔离数据库及合成附件。停止环境应使用本配方的 Compose 项目和容器名；移除测试站点时只删除 Caddy 中本轮标记的区块并验证、重载，不覆盖后续其他配置。不得把整个 Caddy 历史备份直接覆盖回去，也不要对服务器运行全局 Docker prune。
