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

目前不自动连接或部署 OpenViking 服务。安装成功、SDK 能导入、服务能启动、真实资源检索和删除失效，是不同的验收阶段，分别记录。
