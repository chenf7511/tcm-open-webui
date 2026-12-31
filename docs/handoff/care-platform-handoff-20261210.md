# 新版岐元中医智能体完整开发交接

交接日期：2026-12-10，北京时间。本文面向接手开发的工程师和Antigravity，结合已部署版本与仓库核对，不依赖之前聊天记录。

## 1. 从哪个版本接手

仓库是 `chenf7511/tcm-open-webui`，交接分支为 `codex/care-platform-handoff-20261210`。它完整继承生产开发线，不需要先合并之前十几层PR。交接时GitHub `main` 仍为上游基线 `926f826`，**不是**新版产品。GitHub CLI总是明确指定 `-R chenf7511/tcm-open-webui`，否则fork自动推断可能指向 `open-webui/open-webui`。

生产核对结果：

| 项目 | 2026-12-10读取的值 |
| --- | --- |
| 产品入口 | <https://care.ican.vip> |
| 产品版本 | `2026.12.09.1` |
| 前端制品提交 | `fe9b28ff08709890aa4f0df9ffa581fcc5e18097` |
| 后台制品提交 | `c724c4917853d5d6f29e2465a4c7c37f8cfcde46` |
| 上一轮完整源码与验收记录基线 | `4d50408e271bf0b7a8793b74e6d01c1824e3c142` |
| 主方法论 | `care-master-20261205-v8` |
| 主模型供应商标识 | `deepseek-v4.1-flash-1017` |
| 容器 | `customer-care-preview`，只在回环端口 `28184` 暴露应用 |
| 实际发布清单 | `/root/customer-care-preview/release.json` |
| 运行源码/前端目录 | `/root/customer-care-preview/releases/c724c49/source`、同级 `frontend` |

本次交接增加文档、开发约定、小程序配置示例及云端开发容器/准备脚本，并让CI验证相同的环境准备链，不重新部署或改变模型。产品日期版本与上游 `package.json` 的 `0.13.5` 用途不同，不为交接修改上游依赖版本。

默认在云端Linux工作区从上述Git分支克隆，详见[云端开发指南](cloud-development.md)。不需要原电脑、原worktree、Windows目录或本机私人说明；代码、文档、开发容器、准备脚本与配置模板均从Git取得。生产凭据和真实业务数据由已授权的安全云端连接提供。

原 `tcm-agent` 是旧岐元笔记，当前产品是本仓库。交接时已核对旧开发机上本仓库20个worktree；除旧小程序工具生成的 `project.config.json` 外均无未提交修改。该配置不作为通用源码迁入，新分支提供独立示例。这是整理时的来源审计，不是继续开发所需的本机依赖。

## 2. 产品已经对齐的要求

这是面向社区医院等机构的**专家级中医辅助**，为医生提供中西医分析、康养及治疗辅助候选。医生最终决定是否采用。不能退化成只会建议再找线下医生的普通问答，也不能将候选直接写成已执行的处方。

- 通用用语为客户、档案、机构；服务对象也可能没有疾病，不绑定老人或住养场景。
- 每档案必须归属机构，一个长期共享会话。同机构授权医护共同使用，跨机构访问需显式权限；超级管理员可跨机构管理。
- 档案编号支持系统生成，姓名不作唯一键。防重需要结合已有标识和候选查重，不能把同名当同一人。
- 同一档案多个请求进入既有持久队列，后一个等前一个完成后读取最新证据；不把两份不同的AI回复并行写进同一会话。
- 首次采集采用标准化卡片；出生日期选择与历法解耦，常居地省市区联动。迁入资料继承既有采集状态。
- 新交流、完整方案、记录整理统一流式输出；完成后原文直接保存、审阅、修订和采用，不再推理生成一份不同的“正式版”。
- 停止、截断、异常、生成中人工资料变更均有明确状态；历史原文与生成依据保留。
- 旧诊断、康养、治疗辅助按原始时间、就诊、版本与确认状态只读继承；以后继续新会话，不搬回旧第二阶段生成逻辑。
- 医院说明、方法论、已确认经验可影响该机构后续会话；不把其他档案个人事实当共享记忆，也不声称自动训练模型权重。
- 专家复核由医护发起，李老师异步拉取和回传；采用及实际执行由医护确认。保留原MCP连接地址，避免要求专家重复配置。
- 医院用量、token和费用可追溯；完整回复耗时、首正文、思考/工具等待分开观察。

## 3. 架构及代码定位

技术栈为SvelteKit/Svelte/TypeScript前端、FastAPI/Python后台，沿用Open WebUI原生会话、工具和流式设施。应用主要数据在SQLite；独立费用台账、原始资料和知识索引有自己的持久化与访问边界。

| 责任 | 首先阅读 |
| --- | --- |
| 档案工作台与机构路由 | `src/routes/(app)/care/+page.svelte`、`src/lib/components/chat/CareSidebar.svelte` |
| 新建档案、防重、采集卡片 | `CareCreateArchive.svelte`、`CareIntakeCard.svelte`、`CareResidenceField.svelte`（均在上述components/chat目录） |
| 流式快捷任务、审阅采用和跟进 | `CareCompanion.svelte`、`CareQueueStatus.svelte`、`CareWorkflowState.svelte`、`Chat.svelte` |
| 历史结果展示 | `CareLegacyConversation.svelte`、`CareLegacyDocument.svelte`、`src/lib/utils/careLegacyCards.ts` |
| 平台管理/用量 | `src/routes/(app)/care/manage/+page.svelte`、`src/lib/components/admin/CareUsageDashboard.svelte` |
| 机构、档案、权限 | `backend/open_webui/routers/hospital.py`、`hospital_workspaces.py`、`care_platform.py`，以及对应models/utils |
| 手机号认证 | `routers/care_phone.py`、`utils/care_phone_provider.py`、`utils/care_sms_worker.py` |
| 原生请求、队列围栏、恢复 | `main.py`、`utils/care_queue.py`、`utils/care_queue_scope.py`、`utils/care_stream_checkpoint.py` |
| 同文保存、消息与依据关联 | `utils/care_streaming.py`、`utils/customer_care.py`、`routers/customer_care.py` |
| 上下文入口与预算 | `models/hospital.py`、`utils/care_context.py`、`care_context_budget.py`、`care_source_processing.py`、`utils/middleware.py` |
| 主提示、任务说明、采集目录 | `utils/care_prompts.py`、`customer_care_system.json`、`customer_care_intake.json` |
| 原生专业工具 | `backend/open_webui/tools/care.py`、`utils/hospital_knowledge.py`、`care_source_knowledge.py` |
| 状态原文、采用与反馈 | `utils/care_workflow.py`、`models/customer_care.py` |
| 诊断与成本 | `utils/care_trace.py`、`utils/care_usage.py`、`routers/care_usage.py` |
| 专家请求、OAuth/MCP | `routers/care_expert.py`、`care_expert_mcp.py`、`utils/care_expert_oauth.py`、`care_expert.py` |
| 历史导入/受限存档 | `scripts/care-migration/`、`utils/care_legacy.py`、`care_history_store.py`、`routers/care_history.py` |
| 数据库前向迁移 | `backend/open_webui/migrations/versions/` 中hospital/care相关版本 |
| 部署、备份、保留 | `deploy/update_care.py`、`backup_care.py`、`care_storage_retention.py`及对应systemd单元 |
| 微信薄壳 | `mobile/wechat-shell/`，见该目录README |

新流式路径：界面提交消息与显式任务 → 服务端验证机构/档案及入队 → 实际开始时读取当前证据 → 原生模型/工具循环与流式持久化 → 保留同一消息正文和推理时来源 → 医护审阅修订与采用 → 后续对话读取实际业务状态。

后台负责权限、顺序、真实性来源和操作许可，模型负责临床判断与候选。不要引入逐病规则或把医学动作藏在“先试一下再告诉我”的资料采集问句中。首流块、首思考、首正文与客户端渲染时间也不能混为一个TTFT指标。

## 4. 云端启动与测试

云端Linux为默认入口，使用Git中的 [bootstrap.sh](../../scripts/care-dev/bootstrap.sh)；`.devcontainer/devcontainer.json` 提供Python3.11/Node22配置，`.devcontainer/care.env.example`提供非敏感应用配置模板。完整说明见[云端开发](cloud-development.md)。

```sh
bash scripts/care-dev/bootstrap.sh
TIKTOKEN_CACHE_DIR="$PWD/.cache/care-tiktoken" .venv-care-test/bin/python test/run_care_regressions.py
```

下面的Windows命令仅供选择Windows开发环境时参考，不是Antigravity接续的必需步骤。

最轻的接手验证先运行离线回归，无需真实模型或短信密钥：

```powershell
py -3.11 -m venv .venv-care-test
.venv-care-test/Scripts/python.exe -m pip install -r test/care-requirements.lock
$env:TIKTOKEN_CACHE_DIR = Join-Path $PWD '.private/tiktoken'
New-Item -ItemType Directory -Force $env:TIKTOKEN_CACHE_DIR | Out-Null
$env:PYTHONPATH = 'deploy'
.venv-care-test/Scripts/python.exe -c "import os; from care_tokenizer_cache import ensure_cache; ensure_cache(os.environ['TIKTOKEN_CACHE_DIR'])"
Remove-Item Env:PYTHONPATH
.venv-care-test/Scripts/python.exe test/run_care_regressions.py
```

Python需3.11，SQLite需>=3.35。准备tokenizer时会获取校验过的公开词表；测试阶段不需要外部模型。CI见 `.github/workflows/care-regression.yml`，在仅loopback的网络环境运行，发现跳过也失败。上次最终结果391项、0失败、0跳过。

前端云端环境选择Node22，符合 `package.json` engines；旧开发机的Node24不是新环境要求。依赖按锁文件安装，`npm ci` 后运行 `npm run crypto:verify`、`npm run dev -- --host 0.0.0.0` 或 `npm run build`。Vite的 `WEBUI_BACKEND_URL` 默认 `http://localhost:8080`，代理API和WebSocket；需要改端口时用该环境变量，不修改API常量。开发端口通过云端工作区的私有转发访问。

完整后台需要独立环境安装 `backend/requirements.txt`，或者使用现有受控运行镜像。离线测试依赖环境不能启动完整应用。开发运行示意（先完成对应环境与本地配置）：

```powershell
$env:DATA_DIR = Join-Path $PWD '.private/dev-data'
$env:CARE_CLINICAL_PROMPT_VERSION = 'care-master-20261205-v8'
$env:CORS_ALLOW_ORIGIN = 'http://127.0.0.1:5173;http://localhost:5173'
# Direct Uvicorn bypasses start.sh key generation. Generate once, then reuse locally.
python -c "from pathlib import Path; import secrets; p=Path('.private/dev-session.key'); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(secrets.token_urlsafe(48),encoding='utf-8') if not p.exists() else None"
$env:WEBUI_SECRET_KEY = Get-Content -Raw .private/dev-session.key
python -m uvicorn open_webui.main:app --app-dir backend --host 127.0.0.1 --port 8080
```

不要挂载生产库来“本地调试”。空开发环境还需要虚构账号、机构、模型连接和短信测试配置；上述命令不是生产环境的一键复刻。真实短信依赖独立 `/opt/care-sms` 环境及供应商配置，见 `deploy/Dockerfile.care`，未配置时不能把登录发送失败当作业务源码缺失。

生产构建默认保留sourcemap；擅自关闭会使相同不可变文件名的字节与旧版本冲突。完整构建需要较多内存，脚本设12GB Node堆。Pyodide预处理需要下载轮子，网络失败应处理缓存/网络，不跳过必须的构建步骤。

`npm run check` 在上一轮仍有5375错误、209警告，未逐一证明均为上游既有；**没有全仓类型检查通过的结论**。不能为了交接伪造绿色状态，也不要将本次需求扩大为整仓修复。

真实HTTP与构建页面测试入口：`test/care_unified_stream_smoke.py`、`test/care_unified_stream_build_ui.mjs`；后者需要Playwright和隔离fixture路径环境变量。它们不是对生产URL随意执行的脚本，先阅读各自合成数据与QA标识检查。上一轮覆盖10项HTTP与5项桌面/手机检查，详见[流式验收](../testing/care-unified-stream-20261209.md)。

## 5. 云端、数据、配置与发布

生产访问通过云端执行环境的秘密管理或已授权运维连接接入，目标以 `CARE_SSH_TARGET` 等安全配置注入。不存在必须读取原电脑SSH或 `.private/OPS_LOCAL.md` 的步骤。缺少生产连接时仍可读取Git、修改源码和离线验证；只有实际生产核对与发布需要相应权限。配置约定和接入边界见[云端开发指南](cloud-development.md#权限与生产资料接续)，不要输出密钥或整个运行env。

| 内容 | 云端位置/读取方式 |
| --- | --- |
| 实际制品、固定提示、上代运行信息 | `/root/customer-care-preview/release.json` |
| 主业务数据与上传原件 | `/root/customer-care-preview/data/`；库为 `webui.db` |
| 独立用量库 | `data/care_usage/usage.sqlite`，不是主库的一张表 |
| 全量受限历史 | `data/retained_history/`；归属不明记录仅超级管理员可见 |
| 早期采集原包 | `/root/customer-care-preview/source-archives/`；批次与校验报告决定实际位置 |
| 解密材料 | `/root/.config/customer-care-preview/legacy-archive-keys/`，与原件分开保护 |
| 生产上下文配置 | `/root/customer-care-preview/context-standalone.json`；其他env/账号配置通过既有部署器定位，不能公开打印 |
| 上轮流式证据及可恢复源码 | `/root/care-unified-stream-20261209/` |
| 原隔离QA数据与累计账本 | `/root/care-iteration-qa-20261206/data/` |

真实数据不在Git，这一点不会因换开发工具而改变。受限历史、正式医院档案、专业知识索引、早期采集包是不同资产；文件数不能直接当成临床病例或有效知识数。早期81725文件已经去重并压缩保全，不要再复制1.93GB散文件。当前包及恢复限制见[保全记录](../ops/care-source-preservation-20261205.md)，其中2份历史密文待核对，不能宣称全解密。

独立知识索引曾记录17197份资料，计数不是专业命中率或医学有效性证明。真实机构/账号/资料数量会随业务增长，迁移前重新读清单。历史资料全部留存不代表都已转为机构工作档案。

发布复用 `deploy/update_care.py`，必须显式传入新前后端提交、各自制品SHA、期望旧提交、上下文配置、固定运行镜像与主提示版本。它的历史默认值不是当前线上，不能无参照抄。后台Git制品应包含 `backend`、`deploy`、`scripts/care-migration`，只打包 `backend` 会在离线账号迁移时失败。

流程须验证制品、空间和提示版本，等待无在途请求，保护业务快照，迁移并核验，再激活和检查健康。保留上一代不可变静态资产。`snapshot` 等老字段可能是历史记录，以当次 `snapshot_before_update`、`snapshot_after_update` 和实际校验为准。代码回退使用兼容旧运行版本保留新增结构，不能恢复旧库覆盖新业务。

每日同机备份与保留机制已有代码和运行单元。49GiB根分区及可用约15GiB是上次发布时点，继续操作前重查。先修保留机制再清存量，未知归属文件不自动删。尚未配置异地灾备，不能把同机硬链接、ZIP或导出当作异地恢复能力。

## 6. 专家、移动端和费用

专家原连接继续使用 `https://api.ican.vip/expert-review/mcp`，已分流至新后台；不能因为地址保留旧域名就擅自修改专家端URL。此前用户已重新授权与刷新，纯虚构固定意见回传验收完成。真实医疗复核仍需实际业务验收；传输核对不代表临床采用。不能自动读取未由操作者选中的真实专家请求。

网页优先，PC/手机访问同一后台；微信薄壳只嵌网页。具体导入路径及配置例见[薄壳说明](../../mobile/wechat-shell/README.md)。后续重点验证真实小程序键盘、文件/相机、长流与返回恢复，不能用390px浏览器验收冒充完整小程序真机验收。

原开发仿真累计授权100元，最后记录估价76.0775016元；这是2026-12-09时点，运行前查**原账本**。同一次会话的工具续调也计调用，分开记录首正文与完整耗时。不能复制一个空账本获得新的100元，也不能把开发上限强加到医院生产额度。供应商实际用量和版本化估价可追溯，估价不等于实付账单。

## 7. 已知限制与不要重复的实验

当前工程可用，不代表已经证明医学水平优于所有通用模型。统一流式解决重复生成与来源分叉问题，不自动解决所有医学推理错误。

| 已有工作 | 已知结论/保留点 |
| --- | --- |
| 同底座基线 | 8案、192轮、48文书、248调用已采集并工程审计；原任务非流式/流式条件有明确差异，不可当新流式方案的首字延时比较 |
| 固定失败输入、结构化合同实验 | 未证明可直接上线；仅字段合规不等于风险、事实和采用范围正确 |
| 更强模型筛选与多轮 | Qwen思考候选完成六案72轮/18文书/95调用，仍在早期采集对话出现确认阻断，未替换生产 |
| 当前流式真实小样本 | 2案，各在默认和显式思考配置跑3轮，共12轮；不是4个独立病例，不能外推全量安全 |
| 完整知识/图像/专家/薄壳 | 未在本轮统一流式下重新做完整验收 |
| 旧端切换 | 旧岐元笔记仍运行；停止写入后的最后增量及正式切换未完成 |

原实验源码和协议保存在本机独立Git分支，以及各自受限云端封存：`codex/care-reliability-closeout-20261208`（`50a1090`）、`codex/care-fixed-comparison-20261209`（`6cc1c72`）、`codex/care-clinical-contract-20261209`（`e50babd`）、`codex/care-route-verdict-20261209`（`fee531f`）。这些不是本交接生产线的祖先，不能一口气merge回来。交接分支不混入其未通过代码；需要恢复某个研究时先核对原封存清单及适用范围，不重跑付费实验来猜结果。

已有独立研究没有支持引入OpenViking/LangMem等重型系统作为当前必需依赖，也没有证明原生实现普遍优于它们；这是当前范围和复杂度选择。未来如确有场景再做有边界的比较，不把“未接入”写成“测试碾压”。

## 8. 下一阶段建议顺序

1. **接手验证**：确认仓库和实际云端基线，跑离线回归；用隔离虚构档案走迁入历史→补充事实→流式方案→人工修订采用→护士反馈→新变化→专家复核完整链，先不修改临床策略。
2. **一次有界质量验收**：固定案例、任务和阻断门槛，审查历史/附件/经验实际命中、未知与时间线、采用执行边界、专业可执行程度、重复追问和延时成本。原生工程检查、GPT评审和人工医学判断分开记录。
3. **按证据选一项改进**：统一流式后如仍有明确共性问题，优先修职责/上下文来源的共享入口，控制改动面；明确验收与停止条件，不继续无限逐病补丁或更换模型追分。
4. **发布使用准备**：完成手机网页与薄壳真机、账号审核/医院权限、专家真实流程、备份全应用恢复及异地备份方案。
5. **最终迁移与下线**：核对新旧使用入口、冻结旧写入、幂等最后增量、档案/版本/附件/账号与归属核验，切换入口观察后停旧服务。回退必须保留新写入。

开发结束更新产品状态和当轮证据，至少说明实际改动、实际验证、未覆盖内容、生产是否变化。不要用旧日期测试通过替代当前检查。

## 9. 文档导航

- 当前状态：[care-platform-status](../care-platform-status.md)。
- 统一流式：[设计](../design/care-unified-stream-20261209.md)、[交付与测试](../testing/care-unified-stream-20261209.md)。
- 上下文：[运行策略](../ops/care-context-policy.md)、[配置与基线](../testing/care-config-baseline-20261207.md)。
- 协作与专家：[架构](../architecture/care-reliability-queue-expert-review-20261204.md)、[运行与费用](../ops/care-usage-and-expert-20261206.md)。
- 独立平台及迁移：[运行说明](../ops/care-standalone-platform-20261205.md)、[验收记录](../testing/care-standalone-platform-20261205.md)。
- 管理与诊断：[账号管理](../ops/care-platform-administration-20261204.md)、[诊断说明](../ops/care-branding-and-diagnostics.md)。
- 数据与运维：[早期采集保全](../ops/care-source-preservation-20261205.md)、[存储保留](../ops/care-storage-retention-20261207.md)、[目录迁移](../testing/care-folder-reference-20261207.md)。
- 既有评测入口：[同底座协议](../../evaluation/paired_baseline/README.md)。

旧运行文档中的“当前版本”、路径和清理量可能是当时快照。读本文和当前release.json确认现状，保留旧文作为证据，不抹去其失败或限制。
