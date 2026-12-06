# grok-radar

grok-radar runs a small, read-only probe over a topic and stores the result in a local vault. The default adapter is a deterministic mock: no API key, no network, no spend. Two live adapters, `xai_api` and `grok_cli`, stay off until you opt in. A live probe is refused above **$0.25**, and recorded spend stops at **$3**.

This is the Day 1–3 scaffold. It does not post, pay, create accounts, or call MCP. The only posts in the repository are four short fictional ones about a lantern trial in the made-up town of Northglass.

## Offline example

Requires Python 3.11 or newer. From a fresh clone, with no install and no API key:

```bash
bash examples/offline.sh
```

The same command is `make example`. Tests:

```bash
make test
```

`examples/offline.sh` finishes in seconds. It writes `.grok-radar/public` and `.grok-radar/private` in the current directory. Both are gitignored. Run it again and it returns the stored observation instead of doing new work.

```text
adapter: mock
model: mock-heuristic-v1
observation: vault://public/obs_dcb68a3130ed6b0c
cost_usd: 0.000000
spent_usd: 0.000000
cumulative_cap_usd: 3.000000
summary: 4 synthetic posts on northglass-lanterns. Highest like count is 18 from @ada_northglass: ...
```

`bash examples/offline.sh --json` prints the observation document only. The `example` command always uses the mock adapter, even if `GROK_RADAR_ADAPTER` or `XAI_API_KEY` is set in the environment.

## What a probe does

A probe takes a topic, one question, and 1 to 8 posts in the `xpost.v1` shape. Day 1–3 accepts only synthetic posts: `synthetic` must be true, ids start with `syn_`, and each text is a single line of at most 500 characters. The runner writes two records:

- `vault://public/obs_…` — the observation (`radar.observation.v1`). Safe to publish when every input was synthetic.
- `vault://private/rcpt_…` — a receipt with token counts, the USD figures, and a SHA-256 of the prompt. The prompt body and any API key stay out of the receipt.

The cost ledger is `_cost_ledger.jsonl` inside the private root. It is append-only and is not a document id, so `vault get` cannot read it.

Probe ids are a hash of the adapter, model, topic, question, and post ids. Repeating a probe returns the stored observation and does not call the adapter again.

## Adapters

| Name | When it runs | Spend |
| --- | --- | --- |
| `mock` | Default. Heuristic over the fixture. | $0 |
| `xai_api` | `--allow-live` or `GROK_RADAR_ALLOW_LIVE=1`, and `XAI_API_KEY` in the environment. | Estimated, then metered |
| `grok_cli` | Same opt-in, plus a local `grok` binary. Offline flags are the default. | Estimated, then raised if the CLI reports more |

`xai_api` sends one non-streaming chat-completions request to `https://api.x.ai/v1/chat/completions`. The key is an `Authorization` header only. It is not written to the vault, argv, or error text. Server-side search is not enabled. Image, video, and voice models are rejected. Output is capped at 512 tokens.

`grok_cli` writes the prompt to the child's stdin. `-p` is the headless switch and does not take the prompt as its next argument. The key is not placed on argv. The child environment keeps `PATH`, `HOME`, and locale, and receives `XAI_API_KEY` only when `GROK_RADAR_PASSTHROUGH_XAI_KEY=1`. The default arguments are:

```text
grok -p --output-format json --model grok-4.7 --disable-web-search --disallowed-tools search_tool,use_tool
```

`GROK_RADAR_CLI_OFFLINE=0` drops the last two flags. `GROK_RADAR_CLI_ARGS` replaces the base list. `--always-approve` is rejected wherever it appears. If `grok` is not on `PATH`, the adapter stops before any spend.

```bash
python3 -m grok_radar probe \
  --fixture src/grok_radar/fixtures/northglass_lanterns.json \
  --adapter xai_api \
  --allow-live
```

Set `PYTHONPATH=src` when you have not installed the package. An optional install is `pip install -e .`, which adds the `grok-radar` command. The offline path does not need it.

## Cost guard

Live calls are priced at the published grok-4.7 long-context rates: **$4 / 1M input tokens** and **$12 / 1M output tokens**. Short prompts are therefore overestimated, which stops early rather than late. A live success is never recorded as $0; the ledger keeps at least the estimate. If the provider reports a higher usage, that higher figure is what gets recorded, the observation is still stored, and the process exits 3 when the figure is above the per-probe cap.

`GROK_RADAR_PROBE_CAP_USD` and `GROK_RADAR_CUMULATIVE_CAP_USD` may lower the caps. Values above $0.25 or $3 are rejected. The cumulative cap must be at least the per-probe cap.

```bash
PYTHONPATH=src python3 -m grok_radar cost
```

## Vaults

Public and private roots are resolved directories. They must not be the same path and must not contain each other. Callers pass an id, not a filesystem path:

```bash
PYTHONPATH=src python3 -m grok_radar vault get vault://public/obs_dcb68a3130ed6b0c
```

Ids match `^[a-z][a-z0-9_]{0,80}$`. Symlinks and `..` are refused. A missing id in one scope does not reveal whether the other scope has it.

Defaults are `./.grok-radar/public` and `./.grok-radar/private`. Override with `--public-root` and `--private-root`, or with `GROK_RADAR_PUBLIC_ROOT` and `GROK_RADAR_PRIVATE_ROOT`.

## MCP

`grok-radar mcp list` prints the public-read allowlist (post lookup, user lookup, news, trends, spaces, communities, and list reads). `grok-radar mcp check NAME` exits 0 for a name on that list and exits 3 otherwise. Unknown tools are denied. Bookmarks, the home timeline, and chat are denied in this slice even though some of them only read, because they are private account data.

`dispatch_readonly` checks the allowlist and then raises, because no MCP transport is connected yet. Nothing in this repository can publish a post or send a message.

## Shared schema

`schema/xpost.v1.json` is the post contract for this project and for the separate `x-post-simulator` project. `schema/observation.v1.json` is the public observation. The Python checkers in `src/grok_radar/schema.py` enforce the same fields without a JSON Schema package. A simulator fixture can be passed to `probe --fixture` when it uses this shape and marks every post `synthetic: true`.

## Configuration

See `.env.example`. grok-radar does not load a dotenv file. Export the variables yourself. Do not commit a real `XAI_API_KEY`.

| Variable | Default |
| --- | --- |
| `GROK_RADAR_ADAPTER` | `mock` |
| `GROK_RADAR_ALLOW_LIVE` | off |
| `GROK_RADAR_PROBE_CAP_USD` | `0.25` (ceiling) |
| `GROK_RADAR_CUMULATIVE_CAP_USD` | `3` (ceiling) |
| `GROK_RADAR_MODEL` | `grok-4.7` |
| `GROK_RADAR_CLI_BIN` | `grok` |
| `GROK_RADAR_CLI_ARGS` | `-p`, `--output-format json`, `--model grok-4.7`, plus offline flags |
| `GROK_RADAR_PASSTHROUGH_XAI_KEY` | off |

Exit codes: `0` success, `2` usage, `3` a vault, schema, policy, or cost refusal, `4` an adapter failure.

## One live search probe

This asks xAI for one responses call with both `web_search` and `x_search`. It refuses when `XAI_API_KEY` is unset. The HTTP timeout defaults to 90 seconds (`GROK_RADAR_HTTP_TIMEOUT` or `--timeout`). `--dry-run` prints a conservative upper bound (output tokens, 5000 reasoning tokens, 2 web searches, 16 X posts, 2 profiles) and does not open a socket. That bound is what the $0.25 check uses, so a call whose worst case would pass $0.25 is refused first. A real call writes the full summary, citation URLs, author handles, and dates to `_search_cache.jsonl`, writes token and search-source counts on the cost ledger, and files each citation as an unreviewed candidate in the private vault. Printed summaries are truncated; the cache keeps the full text and does not keep other people's post bodies.

On a machine that has a key, dry-run first:

```bash
PYTHONPATH=src python3 -m grok_radar probe \
  --live-search \
  --topic northglass-lanterns \
  --question "What is publicly said about the lantern trial?" \
  --dry-run
```

Then one live call:

```bash
PYTHONPATH=src python3 -m grok_radar probe \
  --live-search \
  --topic northglass-lanterns \
  --question "What is publicly said about the lantern trial?" \
  --allow-live
```

The same $0.25 and $3 caps apply. This repository's checks do not run that live call.

List candidates, open each source, promote the ones you verified, then render the Chinese W50 draft from reviewed public observations:

```bash
PYTHONPATH=src python3 -m grok_radar inbox
PYTHONPATH=src python3 -m grok_radar promote --id obs_0123456789abcdef \
  --title "Short heading" \
  --summary "The claim as you checked it against the source" \
  --source-date 2026-12-06 --handle someone \
  --verification verified --verified-on 2026-12-07 \
  --confidence 0.85 --action-tip "One thing a reader can do"
PYTHONPATH=src python3 -m grok_radar w50 --out w50-draft.md
```

Search candidates are placeholders: they have a URL but no date and no claim, because the API does not return them. `promote` therefore takes the verified fields on the command line. `--verification` is `verified`, `partial`, or `unverified`, and the draft prints it next to each conclusion. A promote with no fields keeps the old behaviour and copies the placeholder as is.

A first-party page that no probe cited, such as a program page, can be added without another probe:

```bash
PYTHONPATH=src python3 -m grok_radar official \
  --url https://example.com/program --topic w50-example \
  --title "What the page says" --summary "..." \
  --source-date 2026-12-07 --verification verified --verified-on 2026-12-07 \
  --confidence 0.95 --action-tip "..."
```

`official` takes only `https` URLs and refuses anything but `--verification verified`. The record uses adapter `manual`, costs $0, and is marked `source_kind: official`. Open the page yourself before you run it; the command does not fetch anything.

`w50` needs at least five reviewed observations and lists them newest source first. Each conclusion has a source link, the source date, the verification status, a confidence, and one actionable tip. Dates are UTC.

## Vault MCP

Another agent can query the public vault over stdio. The tools are `vault_search`, `vault_get`, `vault_list_entities`, and `vault_read_claims`. Private receipts are not served.

```bash
PYTHONPATH=src python3 -m grok_radar mcp serve \
  --public-root .grok-radar/public \
  --private-root .grok-radar/private
```

`.grok/workflows/radar-offline.js` is a read-only workflow that points an agent at the frozen share file instead of the network.

## Shared week file

`schema/share/example-w01.json` is share version `example-w01`. It freezes the reviewed W01 facts for `xpost.v1`, `radar.observation.v1`, and `radar.fact.v1`. `x-post-simulator` can read that path. A later W50 export uses the same fact shape with `"week": "W50"` and is not committed here.

## Check everything

```bash
bash scripts/verify.sh
```

That copies the tree without `.git`, scans the copy, then runs the tests and the offline example. The elapsed time is printed with milliseconds and must stay under five minutes.

## Decisions for this slice

The Day 1–3 brief file was not available in the build environment. The scaffold follows the constraints that were: MIT license, English and Chinese READMEs, a keyless offline example, the three adapters, read-only MCP, no posting or payments or account creation, synthetic fixtures only, separate vault roots addressed by id, and the $0.25 / $3 stop with mock as the default. Choices made where that left room:

- Python 3.11 and the standard library only, so the offline example does not wait on pip.
- Posts use `xpost.v1` and `syn_` ids. Real post ids are rejected until a later slice has a private ingestion path.
- The example command ignores live environment variables, so a shell that already has a key cannot make the documented example spend money.
- Fixture probes use chat completions. The one search probe uses the responses API with `web_search` and `x_search`, priced at the grok-4.7 long-context rate plus a $0.025 reserve per search tool.
- The Grok CLI default is `grok -p --output-format json --model grok-4.7`, plus `--disable-web-search` and `--disallowed-tools search_tool,use_tool` while offline. `-p` is the headless switch. The prompt stays on stdin. `--always-approve` is rejected.
- Plan v3 was still not on disk for this run. Day 4–8 in the task list is what landed: the four vault MCP tools, `example-w01`, the single search probe, the workflow, and `scripts/verify.sh`.
- A repeated probe id does not call the model again.
- `x-post-simulator` is not copied into this repository.

## Left for Gate 2

- Live search probes have been run from a machine with `XAI_API_KEY` outside this tree, 4 calls for about $0.32 in total. This tree itself never calls xAI during checks.
- Confirm `grok -p` against the installed binary. No `grok` binary was available here.
- Point `x-post-simulator` at `schema/share/example-w01.json` and adjust fields if that repo's reader differs.
- Keep the reviewed W50 export outside git. The committed sample is W01 only.
- Diff observations over time.
- The public X MCP allowlist is still a denylist with no network transport. The stdio server only reads this vault.

## License

MIT. See [LICENSE](LICENSE).
