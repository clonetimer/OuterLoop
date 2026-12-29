# 真实模型接入前的离线检查

预检分两步。工作台检查填写的配置，评测主机上的命令行再检查本地环境。这两步都不会进行 DNS 查询、连接模型、下载权重或发起 R0/R1 评测。`real_model_verified` 始终为 `false`。

## 准备本地服务配置

以 [LM Studio 本地配置示例](../examples/local_provider.json) 为起点。示例中的 `qwen-demo` 是占位标识，端口和上下文容量需要按实际部署填写。

| 字段 | 示例 | 作用 |
| --- | --- | --- |
| `model_spec` | `openai-api/lmstudio/qwen-demo` | Inspect 模型标识。将最后一段替换成本机服务公布的模型 ID。 |
| `base_url` | `http://127.0.0.1:1234/v1` | 兼容接口的根地址，省略具体请求路径。 |
| `temperature` | `0.2` | 两次评测使用同一采样温度。后端可能另有限制。 |
| `max_output_tokens` | `512` | 每次生成的输出上限。 |
| `context_window` | `8192` | 本次部署配置的有效总上下文上限。 |
| `reserved_tokens` | `2048` | 为任务、消息模板、工具定义和输出预留的总量，必须大于输出上限。 |

示例可分配给外部指令的额度为 8192 − 2048 = 6144 个 Token，其中预留部分扣除最大输出后，还有 1536 个 Token 留给任务与其他开销。请按最长任务设置预留，并在正式运行时核对服务端实际用量。可选的 [Token 预算](TOKEN_BUDGET.md) 用本地分词器计算渲染后的外部指令。

### 可用的模型标识

| 接口 | 模型标识格式 | 接口根地址 | 评测主机环境变量 |
| --- | --- | --- | --- |
| 本机 LM Studio | `openai-api/lmstudio/<模型ID>` | 例如 `http://127.0.0.1:1234/v1` | `LMSTUDIO_API_KEY` |
| 其他 OpenAI 兼容接口 | `openai-api/<服务名>/<模型ID>` | 受信任的 HTTPS 地址，以 `/v1` 结尾 | 大写服务名加 `_API_KEY` |
| 原生 OpenAI | `openai/<模型ID>` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| 原生 Anthropic | `anthropic/<模型ID>` | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` |

本预检接受的小写服务名以字母开头，后续可包含字母、数字、分隔用的连字符和下划线。构造环境变量名时用下划线替换连字符。原生接口保留各自的服务名。兼容接口也接受 HTTP 回环地址 `127.0.0.1`、`localhost` 和 `[::1]`。禁止在 URL 中填写用户名、密码、查询参数或片段。仅使用经独立确认的地址。

工作台只核对上述字段，不读取环境变量、本地文件或安装列表。配置中请勿包含 API 密钥、请求头、个人路径或其他秘密。模型标识和接口地址可能写入报告。

## 在评测主机复核

请在安装 OuterLoop 的 Python 环境中运行此步骤。便携工作台包只提供配置检查。所需依赖为 `outerloop[inspect,inspect-openai]` 或 `outerloop[inspect,inspect-anthropic]`。使用本地分词器时还需要 `tokens` 扩展。离线环境应事先准备依赖包和本地分词器。

将对应服务的凭据通过评测主机的受控环境提供。若本机服务明确关闭鉴权，可在本机专属的适配器变量中使用非敏感占位值。不要将云服务密钥用于本地兼容服务。如已设置同前缀的 `_BASE_URL`，其值必须与配置中的地址一致。预检仅判断变量是否已设置及格式是否符合要求，无法确认密钥有效性。

```bash
outerloop provider-preflight --config examples/local_provider.json --output checks/local.json
```

提供本地分词器时，在配置中同时增加 `tokenizer_id` 与独立留存的 64 位小写 `tokenizer_sha256`。分词器路径仅通过命令行参数提供。预检核对原始文件指纹，禁用截断与填充，再验证固定短文本能否确定性分词。正式评测仍需对实际冻结内容执行预算检查。

```bash
outerloop provider-preflight --config local-pinned.json --tokenizer-json trusted/tokenizer.json --output checks/pinned.json
```

每次选择新的输出文件。退出码 0 表示所选离线检查通过。退出码 3 表示有检查未通过或输入输出错误。请逐项查看 `checks` 中的 `fail` 和 `unchecked`。预检检查安装版本元数据，不能证明依赖能成功导入，也不测试模型目录、接口能力、网络连接、真实上下文长度、输出质量或发布条件。

## 在已有评测程序中使用

仅使用本人检查过的本地配置。在评测主机上重新预检，再将通过的参数传给 [Inspect 评测回调](INSPECT_AI.md)。以下示例创建回调，不调用模型。

```python
from pathlib import Path
from outerloop.comparison import read_json
from outerloop.inspect_runtime import make_inspect_runners
from outerloop.provider_preflight import check_provider_host

cfg = read_json(Path("examples/local_provider.json").read_bytes())
check = check_provider_host(cfg)
if not check["passed"]:
    raise RuntimeError("Resolve host checks before preparing a campaign")
r0, r1 = make_inspect_runners(
    **check["runner_kwargs"],
    task_factory=task_factory,
    task_fingerprint=task_fingerprint,
    baseline_instructions=baseline_instructions,
    task_revision=task_revision,
    scorer_revision=scorer_revision,
)
```

任务工厂、任务及评分器版本、基线和指纹由原评测协议提供。开启分词器检查时，向 `check_provider_host` 传入 `tokenizer_json=Path(...)`，再按同一份配置构建 `TokenBudget` 并交给 `run_campaign`。预检生成的 `run_config_sha256` 使用与评测回调相同的参数序列化方式。请同时留存模型标识、配置文件摘要、可信分词器指纹及原始评测日志。

该配置仅供主机端 Inspect 评测使用。隔离演化仍采用既有的受控模型转发机制。预检不会扩展容器可访问的接口或替代真实模型验收。
