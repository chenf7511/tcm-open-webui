# 岐元中医智能体：开发交接入口

交接日期：2026-12-10。这里是新版平台完整源码，基于已上线的统一流式版本整理；不是旧岐元笔记仓库，也不是临床实验候选。

- 仓库：`https://github.com/chenf7511/tcm-open-webui.git`
- 本次交接分支：`codex/care-platform-handoff-20261210`
- **不要直接从当前 `main` 开始开发**：交接时它仍是上游基线，未包含完整新版。一个交接分支已经包含之前各层生产功能，不需要逐个合并历史PR。
- 线上：<https://care.ican.vip>；本次只整理代码与文档，不部署、不切换模型、不停止旧服务。

先读这三份：

1. [完整交接说明](docs/handoff/care-platform-handoff-20261210.md)：产品边界、架构、代码定位、运行与数据、测试、后续工作。
2. [Antigravity接续提示词](docs/handoff/ANTIGRAVITY_PROMPT.md)：可以直接复制到新工具的第一条消息。
3. [当前产品状态](docs/care-platform-status.md)和[机器可读交接基线](docs/handoff/baseline-20261210.json)：区分已部署、已测试和待完成。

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
