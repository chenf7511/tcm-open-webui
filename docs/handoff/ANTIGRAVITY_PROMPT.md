# 给Antigravity的云端接续提示词

以下整段可直接复制为新会话第一条消息。全部项目上下文从Git取得，不需要原电脑文件。

```text
请接手“岐元中医智能体”新版平台，采用云端开发，不依赖我电脑上的任何文件或之前聊天。

仓库：https://github.com/chenf7511/tcm-open-webui.git
完整交接分支：codex/care-platform-handoff-20261210
在线入口：https://github.com/chenf7511/tcm-open-webui/blob/codex/care-platform-handoff-20261210/START_HERE.md

先在你可用的云端Linux工作区克隆该分支；已有正确仓库则先核对未提交修改。不要从main或旧tcm-agent开始。阅读 START_HERE.md、AGENTS.md、docs/handoff/cloud-development.md、docs/handoff/care-platform-handoff-20261210.md、docs/handoff/baseline-20261210.json 和 docs/care-platform-status.md。这些文件是交接依据，不要求我提供本机路径或重新解释历史。

仓库已有 .devcontainer/devcontainer.json（Python3.11/Node22）、scripts/care-dev/bootstrap.sh 和非敏感配置模板。按云端指南准备隔离环境并运行工程回归。若你当前没有远程终端，先在线读取上述Git文档、完成接手分析，再明确说明缺少的云端执行能力；不要假装已经执行，也不要转而依赖我的电脑。

产品是面向专业医护的专家级中医辅助。机构内共享档案，每档案一个长期会话，请求串行；新分析、方案和记录整理统一流式输出，同一回复直接审阅采用。旧岐元笔记只继承数据和历史AI原文，不恢复第二阶段非流式生成流程。候选、采用、执行和疗效必须区分，个人事实不能跨档案/机构传播。

保持单主模型、一条上下文主链，优先复用原生能力，避免病种关键词补丁、额外评判模型和无限调参。未通过的实验分支不要合入。按交接文档确认当前线上版本，历史测试结果不冒充新验证。

代码、文档和配置模板以Git为准。真实档案、数据库、用量账本和密钥保留在受控云端，生产访问通过已授权云端连接或秘密管理注入，不读取本机SSH文件，也不把密钥提交Git。没有生产权限仍可做源码开发和离线测试。真实模型测试必须先查原QA账本及累计100元授权，不新建空账本重置额度。不要直接在生产运行目录调试或覆盖数据。

先报告你核实的项目状态、未完成事项和推荐下一步，然后在本次授权范围内推进；暂不自行下线旧平台、切换模型或部署生产。每轮将可审查的代码和文档推送功能分支，报告实际验证与限制。
```
