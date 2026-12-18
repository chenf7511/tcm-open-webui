# 岐元中医智能体：开发交接入口

> **2026-12-18 最新接续入口（迁回 Codex 必读）**：线上已升级至 **`2026.12.17.2`**（提交 `df4d5cb`），合作医院最新增量档案与微信小程序业务域名校验均已就位。接手请**先读 [2026-12-18 迁回 Codex 接续说明](docs/handoff/CODEX_RETURN_HANDOFF_20261218.md)**、[当前产品状态](docs/care-platform-status.md) 与 [机器可读交接基线](docs/handoff/baseline-20261210.json)，再参考下方初始架构说明。

初始整理日期：2026-12-10。这里是新版平台完整源码，基于已上线的统一流式版本持续演进；不是旧岐元笔记仓库，也不是临床实验候选。

- 仓库：`https://github.com/chenf7511/tcm-open-webui.git`
- 开发主交接分支：`codex/care-platform-handoff-20261210`
- **不要直接从当前 `main` 开始开发**：交接时它仍是上游基线，未包含完整新版。一个交接分支已经包含各层生产功能，不需要逐个合并历史PR。
- 线上：<https://care.ican.vip>（当前生产版本 `2026.12.17.2`，详见 `release.json` 与 `docs/care-platform-status.md`）。

先读这四份：

1. **[2026-12-18 迁回 Codex 接续说明](docs/handoff/CODEX_RETURN_HANDOFF_20261218.md)** 与 **[迁回 Codex 长期主开发提示词](docs/handoff/CODEX_RETURN_PROMPT.md)**：12 月 10 日至 18 日已上线 4 个版本、长期架构与产品边界、服务器增量同步状态、小程序打包与后续智能体迭代主线。
2. [当前产品状态](docs/care-platform-status.md)和[机器可读交接基线](docs/handoff/baseline-20261210.json)：区分已部署、已测试和待完成。
3. [完整架构与代码定位说明](docs/handoff/care-platform-handoff-20261210.md)：产品边界、架构、代码定位、运行与数据、测试规范（注：文中第 1 节表格为 12 月 10 日初始快照，当前生产提交以 `baseline-20261210.json` 为准）。
4. [云端开发指南](docs/handoff/cloud-development.md) / [Antigravity历史接续提示词](docs/handoff/ANTIGRAVITY_PROMPT.md)。

**从云端开始，不需要原电脑文件。** 将[Antigravity接续提示词](docs/handoff/ANTIGRAVITY_PROMPT.md)复制到新会话，让它在可用的云端Linux工作区克隆本分支。运行环境、准备脚本和权限说明见[云端开发指南](docs/handoff/cloud-development.md)。

```sh
git clone --branch codex/care-platform-handoff-20261210 https://github.com/chenf7511/tcm-open-webui.git qiyuan-care
cd qiyuan-care
git switch -c feature/your-next-task
bash scripts/care-dev/bootstrap.sh
TIKTOKEN_CACHE_DIR="$PWD/.cache/care-tiktoken" .venv-care-test/bin/python test/run_care_regressions.py
```

仓库已包含开发容器配置（Python3.11/Node22）和非敏感配置模板。可以使用已有云端终端，也可在支持Dev Containers的平台使用这些配置；生产访问通过云端连接授权，不读取原电脑SSH文件。

Git保留代码、迁移脚本、测试和设计文档；真实档案、附件、数据库、短信/模型密钥和运行配置不放进Git。仅有源码不能恢复业务数据。它们的位置及接续方式见交接说明，不要把缺少密钥误判为代码丢失。

上游README、许可证及署名继续保留。源码中的上游模块名不代表产品界面应再次露出上游品牌。
