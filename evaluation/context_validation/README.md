# 上下文组件隔离验证

运行结果写入仓库外的私有目录。内置素材均为虚构资料；不接受真实档案路径、不读取客户数据库、不自动触发付费模型。

`run.py` 执行原选择函数与新来源策略的回放，并可探测实际安装的 LangMem 在摘要前的裁剪行为。默认计量为 UTF-8 字节上界；`--counter cl100k_base` 使用统一编码估算，二者均不是供应商实际计费。

```text
python evaluation/context_validation/run.py --output <private-output>/replay.json
python evaluation/context_validation/run.py --probe-langmem --counter cl100k_base --output <private-output>/replay-components.json
```

LangMem 验证在独立环境使用 `langmem==0.0.30`、`langchain-core==1.9.1`、`langchain==1.5.2`、`langchain-openai==1.8.7`、`langchain-anthropic==1.9.0`、`langgraph==1.2.25` 和 `tiktoken==0.13.0`。这是已运行的比较环境，不是应用依赖升级方案。应用的 requirements/pyproject 未改变。

`live_summary.py` 是另外的显式付费入口，只发送两组内置合成消息。它通过 SSH 在现有模型主机内部读取供应商配置，密钥不离开主机。请求与结果逐次保存到私有调用账本，普通测试不会调用这个入口。

```text
python evaluation/context_validation/live_summary.py --live-synthetic --output <private-output>/live-summary.json
```

已保存的原提示结果可用 `--reuse-native` 复用，脚本先核对原始合成输入。比较时校验 LangMem 已摘要的消息集合与原提示来源完全一致；被替代的比较保留在结果中。超时、异常和缺失 usage 不能当作零成本。首次调试中发生过一次完成请求未落盘，已在[验证记录](../../docs/testing/care-context-validation-20261205.md)说明。

OpenViking 服务另用独立环境安装 `openviking==0.5.7`，实际解析到 SDK 0.1.22。Windows测试建议安装时使用 `--no-compile`，避免无关大型SDK的字节码编译扩大安装耗时。不要把这套服务依赖装进医院应用环境。

以下显式入口只启动本轮本地服务，嵌入与生成请求均指向脚本内的回环模型替身，没有真实模型费用；结束后停止本轮服务进程树。使用纯英文私有数据目录，禁止传入生产服务或客户数据：

```text
python evaluation/context_validation/probe_openviking.py --start-local-service --workdir <ascii-private-output>
```

它核对导入、原文件字节、检索接口、账号隔离及删除后不可读／不可检索。结果、配置和独立服务日志只写入指定私有目录。模拟模型的检索通过不等于真实语义检索质量通过，也不能拿它的模型用量冒充真实计费。后续仍需使用真实模型和冻结样本比较检索质量与完整任务成本。
