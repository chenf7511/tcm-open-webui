# 从Git开始的云端开发

2026-12-10更新。本项目的开发输入以Git仓库为准，不要求原电脑、原worktree、Windows路径、私有本机说明或之前聊天。生产数据与密钥继续在安全云端，基础源码开发和离线回归不需要这些权限。

## 在已有云端Linux终端开始

在自己的开发工作区执行，不在生产服务的源码、数据或发布目录中执行：

```sh
git clone --branch codex/care-platform-handoff-20261210 https://github.com/chenf7511/tcm-open-webui.git qiyuan-care
cd qiyuan-care
git switch -c feature/your-next-task
bash scripts/care-dev/bootstrap.sh
TIKTOKEN_CACHE_DIR="$PWD/.cache/care-tiktoken" .venv-care-test/bin/python test/run_care_regressions.py
```

脚本要求Python 3.11和SQLite>=3.35，按Git中的锁文件准备独立测试环境及有SHA校验的公开tokenizer。准备依赖需要网络，回归本身无需模型或短信权限。它不会下载生产库、创建真实账号、发送短信、调用模型或启动生产应用。

已有正确仓库时先检查分支和未提交修改，不覆盖已有工作。原服务器也可以作为远程目标，但应使用独立开发目录，并先核对CPU、内存和磁盘；不要在有限生产主机上直接跑内存密集的前端构建。

## 可选的开发容器

仓库带 `.devcontainer/devcontainer.json`：Python3.11、Node22，以及自动执行上述测试准备脚本。可以在支持Dev Containers的云端工具或GitHub Codespaces中使用同一配置；从**交接分支**创建，不从交接时仍是上游基线的main创建。配置不自动安装完整AI/RAG栈或运行12GB堆的前端构建，也不挂载生产数据。

GitHub Codespaces的开发容器配置来自仓库，见[GitHub说明](https://docs.github.com/en/codespaces/setting-up-your-project-for-codespaces/adding-a-dev-container-configuration/introduction-to-dev-containers)。运行和存储可能计入账号额度，使用前按已有账号策略选择；本次没有新建或计费运行一个Codespace。Antigravity能否直接接管某类远程终端，取决于其当前会话提供的能力，仓库配置不等于已建立该连接。

如果当前助手只有网页读取能力，先通过GitHub读取交接文档、梳理需求与改动面，说明需要云端执行入口；不能声称已克隆、测试或获得生产权限，也无需寻找用户电脑里的文件。

## 前端与完整开发应用

选择符合 `package.json` engines的Node22，使用 `npm ci`。前端开发为 `npm run dev -- --host 0.0.0.0`；Vite的 `WEBUI_BACKEND_URL` 默认指向同一云端工作区的localhost:8080。转发端口保持私有，不将开发应用直接公开给医院。

完整后台需要另外的应用虚拟环境安装 `backend/requirements.txt`，或使用已有受控应用镜像。轻量测试环境不能替代完整后台依赖。非敏感配置示例在 `.devcontainer/care.env.example`，其中 `DATA_DIR` 和 `STATIC_DIR` 均指向开发工作区内的独立目录（避免覆盖仓库跟踪的静态图标），`CARE_BRAND_NAME=岐元中医智能体` 与发布配置保持一致。完整后台经批准的启动方式见 `backend/start.sh`；直接Uvicorn必须显式注入稳定随机的 `WEBUI_SECRET_KEY`。不要把空开发环境视为已有真实医院账号和知识库。

在已安装完整后台依赖（含Playwright浏览器运行时）与 `npm ci` 的云端开发环境中，可执行完全隔离的桌面Chrome与移动端/微信小程序 `web-view`（含软键盘高度压缩视口 `390×440` 与WebKit `WKWebView` 引擎）端到端回归：

```sh
bash scripts/care-dev/run_browser_mobile_e2e.sh
```

该脚本自动创建临时合成SQLite库与本地确定性流式/原生工具桩服务，不连接生产库、短信网关或外部模型供应商。

前端完整构建消耗较大；构建前按交接文档核对内存。上游默认sourcemap和不可变资产校验继续保留。全仓类型检查仍有历史未清问题，不宣称绿色。

## 权限与生产资料接续

| 阶段 | 所需能力 | 获取位置 |
| --- | --- | --- |
| 读源码/文档、隔离回归 | GitHub读取及云端终端 | 当前公开仓库，无需原电脑文件 |
| 推送功能分支/草稿PR | 本人GitHub写权限 | 云端工具GitHub连接或Git凭据存储；不复制原电脑的token |
| 真实模型/短信开发测试 | 受控供应商权限与原QA预算 | 云端秘密管理或已授权隔离服务；先确认原账本，不另起空账本 |
| 查看生产清单/部署 | 被授权的云端SSH/运维连接 | 用户云账号或云端秘密管理，目标以 `CARE_SSH_TARGET` 注入；不是Git内的私钥 |
| 医院档案/原件/知识资产 | 现有应用与服务器的明确访问权限 | [交接说明第5节](care-platform-handoff-20261210.md#5-云端数据配置与发布)所列安全云端位置 |

`CARE_SSH_TARGET` 是运维连接约定，不是应用配置。缺少它时仍可读Git、改源码、跑离线验证，只将生产核对留待授权。公开Git可以保存配置模板、路径和校验方法，不能保存私钥、供应商密钥、真实档案和数据库。接入新云端执行环境可能需要用户一次性授权，不能由一段提示词绕过。

## 结果留存

开发代码、文档、配置模板、迁移与测试脚本提交Git并推送。新任务从交接分支建功能分支，保持每轮可审查的小范围提交。真实数据、用量账本、私密测试证据、原件和备份保留在原受控云端；不靠本机唯一副本维持开发。

GitHub回归使用与开发容器相同的 `scripts/care-dev/bootstrap.sh`，测试阶段继续在仅loopback的网络命名空间运行。CI验证环境脚本与391项工程测试；完整Codespaces实例、Antigravity远程接管、完整应用和临床效果是不同验证范围。

本次实际云端CI结果与验证边界见[云端接续验收](cloud-verification-20261210.md)。
