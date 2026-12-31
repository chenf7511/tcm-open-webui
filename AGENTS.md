# 岐元中医智能体开发约定

先读 `START_HERE.md`、`docs/handoff/care-platform-handoff-20261210.md` 和 `docs/care-platform-status.md`。带日期的测试文档只代表当次结论；云端 `release.json` 才能确认当前实际制品。

## 云端工作区

默认从GitHub交接分支在云端Linux工作区开发，不依赖原电脑路径、原worktree或 `.private/OPS_LOCAL.md`。先读 `docs/handoff/cloud-development.md`；开发容器和配置模板已入Git。服务器访问通过云端秘密管理或已授权连接注入，源码与离线回归不需要生产凭据。

## 产品与架构

- 产品为专业医护使用的专家级中医辅助；提供中西医分析、康养与治疗辅助候选，采用、执行和疗效分别由真实业务记录确认。
- 机构为权限范围，档案属于机构；跨机构权限必须显式核验。医院经验不等于其他客户的个人事实。
- 新生成统一复用原生流式会话、档案串行队列、工具与上下文；回复完成后同文保存和人工审阅，不恢复旧第二阶段非流式生成链。
- 复用已有能力、标准库与既有依赖。避免逐病关键词补丁、额外分类/评判模型、自动重试追分和未经比较的重型框架。
- 未完成、停止、截断、异常或依据变更的内容不能冒充完整且可采用的方案；保留原文与生成时证据。

## Testing

Python 3.11、SQLite >= 3.35，轻量依赖为 `test/care-requirements.lock`。云端Linux运行：

```sh
bash scripts/care-dev/bootstrap.sh
TIKTOKEN_CACHE_DIR="$PWD/.cache/care-tiktoken" .venv-care-test/bin/python test/run_care_regressions.py
```

如另行使用Windows，可按下列方式准备校验过的公开tokenizer缓存后运行：

```powershell
$env:TIKTOKEN_CACHE_DIR = Join-Path $PWD '.private/tiktoken'
New-Item -ItemType Directory -Force $env:TIKTOKEN_CACHE_DIR | Out-Null
$env:PYTHONPATH = 'deploy'
.venv-care-test/Scripts/python.exe -c "import os; from care_tokenizer_cache import ensure_cache; ensure_cache(os.environ['TIKTOKEN_CACHE_DIR'])"
Remove-Item Env:PYTHONPATH
.venv-care-test/Scripts/python.exe test/run_care_regressions.py
```

创建环境和安装依赖命令见交接说明。测试运行器使用临时库，不能替代真实HTTP、网页或医学质量评估。全仓 `npm run check` 仍有大量未清问题，不能宣称类型检查全绿。UI变更需实际构建及浏览器验证。

## 数据与发布

- 不提交 `.private`、数据库、真实临床正文、附件、令牌、验证码、密钥或含凭据的配置。不要批量 `git add .`。
- 生产发布沿用 `deploy/update_care.py` 的预检、在途队列等待、快照、迁移、校验和回退；前后端提交可能不同，主提示版本单独固定。
- 后台制品必须包含 `backend`、`deploy`、`scripts/care-migration`，不能只打包后台Python目录。
- 代码回退保留新业务数据和兼容迁移，不能用旧数据库覆盖后续写入。
- 真实模型开发测试沿用原费用账本和已授权累计100元上限，不能靠复制账本重置预算。该上限不是医院真实业务额度。

## Windows

如果使用gstack，所有gstack Bash命令显式调用 `C:\Program Files\Git\bin\bash.exe`，不要使用会解析到WSL的未限定 `bash`。GitHub CLI明确传 `-R chenf7511/tcm-open-webui`，避免在fork中误操作上游仓库。
