# grok-radar

grok-radar 对一个主题做一次只读探测，并把结果放进本地保险库。默认适配器是确定性的离线模拟：不需要 API 密钥，不开网络，不产生费用。`xai_api` 和 `grok_cli` 两个线上适配器在你明确打开之前不会运行。单次线上探测超过 **0.25 美元** 会被拒绝，已记录的花费在 **3 美元** 处停止。

这是第 1–3 天的脚手架。它不会发帖、付款、创建账号，也不会调用 MCP。仓库里仅有的帖子是四条虚构短文，讲的是虚构小镇 Northglass 的一场河灯试验。

## 离线示例

需要 Python 3.11 或更高版本。全新克隆后，不必安装依赖，也不必准备密钥：

```bash
bash examples/offline.sh
```

同一条命令也是 `make example`。测试：

```bash
make test
```

`examples/offline.sh` 几秒内结束。它在当前目录写入 `.grok-radar/public` 和 `.grok-radar/private`。两者都已被 git 忽略。再跑一次会直接返回已保存的观察记录，而不会重新计算。

```text
adapter: mock
model: mock-heuristic-v1
observation: vault://public/obs_dcb68a3130ed6b0c
cost_usd: 0.000000
spent_usd: 0.000000
cumulative_cap_usd: 3.000000
summary: 4 synthetic posts on northglass-lanterns. Highest like count is 18 from @ada_northglass: ...
```

`bash examples/offline.sh --json` 只打印观察记录的 JSON。`example` 命令始终使用 mock 适配器，即使环境里已经设置了 `GROK_RADAR_ADAPTER` 或 `XAI_API_KEY`。

## 一次探测做什么

一次探测包含一个主题、一个问题，以及 1 到 8 条 `xpost.v1` 帖子。第 1–3 天只接受合成帖：`synthetic` 必须为 true，id 以 `syn_` 开头，正文是单行且不超过 500 个字符。运行器写入两份记录：

- `vault://public/obs_…` — 观察记录（`radar.observation.v1`）。输入全部是合成帖时，这份记录可以公开。
- `vault://private/rcpt_…` — 收据，包含 token 数量、美元金额，以及提示词的 SHA-256。提示词正文和 API 密钥不会进入收据。

费用账本是私有根目录里的 `_cost_ledger.jsonl`。它只追加，而且不是文档 id，因此 `vault get` 读不到它。

探测 id 由适配器、模型、主题、问题和帖子 id 哈希而来。重复同一次探测会返回已保存的观察记录，不会再次调用适配器。

## 适配器

| 名称 | 何时运行 | 花费 |
| --- | --- | --- |
| `mock` | 默认。对夹具做确定性归纳。 | 0 美元 |
| `xai_api` | `--allow-live` 或 `GROK_RADAR_ALLOW_LIVE=1`，且环境中有 `XAI_API_KEY`。 | 先估算，再按用量记账 |
| `grok_cli` | 同样的开关，另外需要本机的 `grok` 可执行文件。 | 先估算；若 CLI 报告更高费用，则记更高的数 |

`xai_api` 只向 `https://api.x.ai/v1/chat/completions` 发送一次非流式对话补全请求。密钥只出现在 `Authorization` 头里，不会写入保险库、命令行参数或错误文本。服务端搜索不会打开。图像、视频和语音模型会被拒绝。输出上限是 512 个 token。

`grok_cli` 把提示词写到子进程的标准输入。`-p` 是无界面开关，下一个参数不是提示词本身。密钥不会出现在 argv 里。子进程环境只保留 `PATH`、`HOME` 和区域设置；只有在 `GROK_RADAR_PASSTHROUGH_XAI_KEY=1` 时才会传入 `XAI_API_KEY`。默认参数是：

```text
grok -p --output-format json --model grok-4.7 --disable-web-search --disallowed-tools search_tool,use_tool
```

`GROK_RADAR_CLI_OFFLINE=0` 会去掉最后两个参数。`GROK_RADAR_CLI_ARGS` 替换基础参数列表。`--always-approve` 在任何位置都会被拒绝。如果 `PATH` 上没有 `grok`，适配器会在产生任何花费之前停止。

```bash
python3 -m grok_radar probe \
  --fixture src/grok_radar/fixtures/northglass_lanterns.json \
  --adapter xai_api \
  --allow-live
```

未安装包时请设置 `PYTHONPATH=src`。可选安装是 `pip install -e .`，它会提供 `grok-radar` 命令。离线路径不需要这一步。

## 费用护栏

线上调用按已公布的 grok-4.7 长上下文价格估算：**输入每百万 token 4 美元**，**输出每百万 token 12 美元**。短提示会被高估，从而提前停止，而不是事后超支。成功的线上调用不会被记成 0 美元；账本至少记下估算值。如果服务商报告了更高的用量，就记录那个更高的数字，观察记录仍然会保存；若该数字超过单次上限，进程以退出码 3 结束。

`GROK_RADAR_PROBE_CAP_USD` 和 `GROK_RADAR_CUMULATIVE_CAP_USD` 只能把上限调低。高于 0.25 美元或 3 美元的值会被拒绝。累计上限不得低于单次上限。

```bash
PYTHONPATH=src python3 -m grok_radar cost
```

## 保险库

公开根和私有根是解析后的目录。它们不能是同一路径，也不能互相包含。调用方只传 id，不传文件系统路径：

```bash
PYTHONPATH=src python3 -m grok_radar vault get vault://public/obs_dcb68a3130ed6b0c
```

id 必须匹配 `^[a-z][a-z0-9_]{0,80}$`。符号链接和 `..` 会被拒绝。在一个范围内找不到 id 时，不会透露另一个范围里有没有它。

默认目录是 `./.grok-radar/public` 和 `./.grok-radar/private`。可以用 `--public-root` 与 `--private-root` 覆盖，也可以用 `GROK_RADAR_PUBLIC_ROOT` 与 `GROK_RADAR_PRIVATE_ROOT`。

## MCP

`grok-radar mcp list` 打印公开只读工具名单（帖子查询、用户查询、新闻、趋势、Spaces、社区，以及列表读取）。`grok-radar mcp check 名称` 在名单内时退出码为 0，否则为 3。未知工具一律拒绝。书签、主页时间线和私信在这一阶段也被拒绝：它们虽然是读取，但属于私人账号数据。

`dispatch_readonly` 先检查名单，然后直接报错，因为 MCP 传输还没有接上。这个仓库里没有任何代码可以发帖或发送消息。

## 共享 schema

`schema/xpost.v1.json` 是本项目和另一个独立项目 `x-post-simulator` 共用的帖子契约。`schema/observation.v1.json` 是公开的观察记录。`src/grok_radar/schema.py` 用同样的字段做检查，不依赖 JSON Schema 库。模拟器产出的夹具只要符合这个形状，并且每条帖子都标了 `synthetic: true`，就可以交给 `probe --fixture`。

## 配置

见 `.env.example`。grok-radar 不会自动加载 dotenv 文件，需要你自己导出变量。不要把真实的 `XAI_API_KEY` 提交进仓库。

| 变量 | 默认 |
| --- | --- |
| `GROK_RADAR_ADAPTER` | `mock` |
| `GROK_RADAR_ALLOW_LIVE` | 关闭 |
| `GROK_RADAR_PROBE_CAP_USD` | `0.25`（上限） |
| `GROK_RADAR_CUMULATIVE_CAP_USD` | `3`（上限） |
| `GROK_RADAR_MODEL` | `grok-4.7` |
| `GROK_RADAR_CLI_BIN` | `grok` |
| `GROK_RADAR_CLI_ARGS` | `-p`、`--output-format json`、`--model grok-4.7`，外加离线参数 |
| `GROK_RADAR_PASSTHROUGH_XAI_KEY` | 关闭 |

退出码：`0` 成功，`2` 用法错误，`3` 保险库、schema、策略或费用被拒绝，`4` 适配器失败。

## 一次线上搜索探测

这条命令向 xAI 发一次同时带 `web_search` 和 `x_search` 的 responses 请求。没有 `XAI_API_KEY` 时会拒绝。HTTP 超时默认 90 秒（`GROK_RADAR_HTTP_TIMEOUT` 或 `--timeout`）。`--dry-run` 打印一个保守上界（输出 token、5000 个推理 token、2 次网页搜索、16 条 X 帖子、2 个账号），并且不会打开网络。0.25 美元的检查用的就是这个上界。真正的调用会把完整摘要、引用链接、作者名和日期写入 `_search_cache.jsonl`，把 token 和搜索来源数量写入费用账本，并把每条引用放进私有保险库，作为未审阅的候选。终端上的摘要会被截断；缓存保留全文，但不保留别人帖子的正文。

在已经配置密钥的机器上，先做 dry-run：

```bash
PYTHONPATH=src python3 -m grok_radar probe \
  --live-search \
  --topic northglass-lanterns \
  --question "What is publicly said about the lantern trial?" \
  --dry-run
```

然后再做一次真实调用：

```bash
PYTHONPATH=src python3 -m grok_radar probe \
  --live-search \
  --topic northglass-lanterns \
  --question "What is publicly said about the lantern trial?" \
  --allow-live
```

0.25 美元和 3 美元的上限同样生效。本仓库的检查不会执行那次真实调用。

列出候选、逐条打开来源核对，提升核对过的几条，再从已审阅的公开观察记录写出中文 W50 草稿：

```bash
PYTHONPATH=src python3 -m grok_radar inbox
PYTHONPATH=src python3 -m grok_radar promote --id obs_0123456789abcdef \
  --title "一句话标题" \
  --summary "对照来源核对过的结论" \
  --source-date 2026-12-06 --handle someone \
  --verification verified --verified-on 2026-12-07 \
  --confidence 0.85 --action-tip "读者能做的一件事"
PYTHONPATH=src python3 -m grok_radar w50 --out w50-draft.md
```

搜索候选只是占位记录：有链接，但没有日期和结论，因为接口没有返回这些。所以 `promote` 通过命令行接收核对后的字段。`--verification` 取 `verified`、`partial` 或 `unverified`，草稿会把它印在每条结论旁边。不带任何字段的 `promote` 保持旧行为，原样复制占位记录。

如果某个官方页面没有被任何探测引用（比如项目介绍页），可以不再探测，直接加入：

```bash
PYTHONPATH=src python3 -m grok_radar official \
  --url https://example.com/program --topic w50-example \
  --title "页面写了什么" --summary "..." \
  --source-date 2026-12-07 --verification verified --verified-on 2026-12-07 \
  --confidence 0.95 --action-tip "..."
```

`official` 只接受 `https` 链接，并且只接受 `--verification verified`。记录的适配器是 `manual`，费用为 0，并带有 `source_kind: official`。运行前请自己打开页面核对；这条命令不会去抓取网页。

`w50` 至少需要五条已审阅观察，并按来源日期从新到旧排列。每条结论都有来源链接、来源日期、核验状态、置信度和一条可执行建议。日期按 UTC 记。

## 保险库 MCP

另一个代理可以通过 stdio 查询公开保险库。工具是 `vault_search`、`vault_get`、`vault_list_entities` 和 `vault_read_claims`。私有收据不会被提供。

```bash
PYTHONPATH=src python3 -m grok_radar mcp serve \
  --public-root .grok-radar/public \
  --private-root .grok-radar/private
```

`.grok/workflows/radar-offline.js` 是一个只读工作流，让代理去读冻结的共享文件，而不是去访问网络。

## 共享的周文件

`schema/share/example-w01.json` 的共享版本是 `example-w01`。它冻结了 `xpost.v1`、`radar.observation.v1` 和 `radar.fact.v1` 的已审阅 W01 事实。`x-post-simulator` 可以读这个路径。以后的 W50 导出使用同样的事实形状，并把 `"week"` 写成 `"W50"`，不会提交进这个仓库。

## 一次检查全部

```bash
bash scripts/verify.sh
```

它把目录复制一份（不带 `.git`），扫描这份副本，再跑测试和离线示例。耗时会精确到毫秒，并且必须在五分钟以内。

## 这一阶段的决定

构建环境里没有第 1–3 天的简报文件。脚手架按当时写明的约束实现：MIT 许可证、中英 README、无密钥的离线示例、三个适配器、只读 MCP、不发帖不付款不建号、只用合成夹具、公开与私有保险库按 id 寻址，以及默认 mock、0.25 / 3 美元的硬停止。约束没有写死的地方，采用了这些选择：

- 只用 Python 3.11 标准库，离线示例不必等 pip。
- 帖子使用 `xpost.v1` 和 `syn_` id。在出现私有导入路径之前，真实帖子 id 会被拒绝。
- `example` 命令忽略线上环境变量，因此已经配置了密钥的 shell 也不会让文档中的示例花钱。
- 夹具探测使用 chat completions。唯一的搜索探测使用 responses API，带 `web_search` 和 `x_search`，按 grok-4.7 长上下文价格再加每个搜索工具 0.025 美元的预留来估算。
- Grok CLI 的默认是 `grok -p --output-format json --model grok-4.7`，离线时再加上 `--disable-web-search` 和 `--disallowed-tools search_tool,use_tool`。`-p` 是无界面开关。提示词走标准输入。`--always-approve` 会被拒绝。
- 这一轮构建环境里仍然没有 plan v3 文件。按任务清单压缩实现了第 4–8 天：四个保险库 MCP 工具、`example-w01`、单次搜索探测、工作流，以及 `scripts/verify.sh`。
- 重复的探测 id 不会再次调用模型。
- 不把 `x-post-simulator` 复制进这个仓库。

## 留给 Gate 2

- 线上搜索探测已经在这棵树之外、有 `XAI_API_KEY` 的机器上跑过，共 4 次，合计约 0.32 美元。这棵树自己的检查从不调用 xAI。
- 用本机安装的 `grok` 核对 `grok -p`。这里没有 `grok` 可执行文件。
- 让 `x-post-simulator` 读取 `schema/share/example-w01.json`。如果那边的读取器字段不同，再对齐。
- 已审阅的 W50 导出放在 git 之外。提交进仓库的样本只有 W01。
- 对比不同时间的观察记录。
- 公开的 X MCP 名单仍然只是拒绝名单，没有网络传输。stdio 服务只读这个保险库。

## 许可证

MIT。见 [LICENSE](LICENSE)。
