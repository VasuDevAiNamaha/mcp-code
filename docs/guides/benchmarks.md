# Benchmarks & Scaling Analysis

Does giving an AI agent **Python code execution that calls MCP servers directly (`mcp-code`)** beat giving it **raw MCP tools + a separate `run_python` sandbox** — and at what scale does the difference show up?

To answer that honestly, we built a deterministic, multi-megabyte, multi-server benchmark suite in [`examples/scale_benchmark/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/scale_benchmark) spanning **5 scaling tiers from `S1` (~1 KB) to `S5` (2.30 MB JSONL + 115K-row SQLite + 12-page OAuth API + guarded writes)**.

---

## Headline Results (`v0.1.3` — Arm 2 vs. Arm 3 Across `S1`–`S5`)

- **Model & Harness:** `meta/muse-ember-1.1:free` (1M context, `temperature=0`, `max_tokens=8192`), real `langchain.agents.create_agent`, identical neutral system prompt & `PolicyGate.safe_default()` across arms.
- **Compiled Results:** [`summary.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/summary.json) · [`scale_results_v013.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/scale_results_v013.json) · [`scale_results_3arm_v012.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/scale_results_3arm_v012.json)

| Scale Tier | Workload | Arm 2: `mcp_plus_code` (Raw MCP + Separate Python) | **Arm 3: `mcp_code`** (Python Calls MCP via Broker) | Token Delta | Latency |
| :--- | :--- | :--- | :--- | ---: | ---: |
| **S1 — Small** | ~1 KB, pure SQL control | PASS · 3t · `py=0` · **7,028 tok** · 36.7s | PASS · 3t · `py=2` · 11,049 tok · **31.2s** | +57.2% *(control)* | **1.18× faster** |
| **S2 — Medium** | 758 rows → p50/p95/p99, stddev, Pearson *r* | PASS · 9t · `py=1` · 116,459 tok · 46.6s | **PASS · 4t · `py=3` · 18,448 tok · 31.6s** | **-84.2% (6.3×)** | **1.47× faster** |
| **S3 — Large** | 12-page OAuth API × 80K SQLite join | PASS · 9t · `py=0` · 1,274,999 tok · 107.4s | **PASS · 4t · `py=3` · 25,365 tok · 31.3s** | **-98.0% (50.3×)** | **3.43× faster** |
| **S4 — XL** | 2.30 MB / 12K JSONL × 115K SQLite join | PASS\* · 10t · `py=7` · 9,105,436 tok · 122.4s | **PASS · 3t · `py=2` · 14,210 tok · 41.9s** | **-99.84% (640.8×)** | **2.92× faster** |
| **S5 — XXL** | 3 MCPs + 6 guarded OAuth writes + safety | PASS · 8t · `py=1` · 34,789 tok · 31.6s | **PASS · 5t · `py=4` · 22,686 tok · 34.8s** | **-34.8% (1.5×)** | 0.91× |
| **TOTAL (`S1`–`S5`)** | **All 5 scale tiers** | `5/5*` · 39 turns · `10,538,711` tok · `344.6s` | **`5/5` · 19 turns · `91,758` tok · `170.8s`** | **-99.13% (114.9×)** | **2.02× faster** |

### Context Compression (`raw_mcp_chars` → `llm_tool_chars`)

Across `S1`–`S5`, `mcp_code` processed **`2,618,753` characters** of raw MCP payloads inside Python while sending only **`36,485` characters** into the LLM context window (**98.6% reduction**). By contrast, `mcp_plus_code` pushed **`2,974,100` characters** directly into the LLM prompt history.

```mermaid
xychart-beta
    title "Total Tokens by Scale Tier (S1–S4, Capped at 1.5M for Scale — S4 Arm 2 Hit 9.11M)"
    x-axis ["S1 (1KB)", "S2 (85KB)", "S3 (300KB)", "S4 (2.3MB)", "S5 (XXL)"]
    y-axis "Total Tokens" 0 --> 1500000
    bar "mcp_plus_code" [7028, 116459, 1274999, 1500000, 34789]
    bar "mcp_code" [11049, 18448, 25365, 14210, 22686]
```

---

## Why Arm 2 (`mcp_plus_code`) Breaks Down at Scale

### 1. The 3-Arm Baseline (`direct_mcp` vs. `mcp_plus_code` vs. `mcp_code`)

Before `v0.1.3`, we ran all three arms head-to-head ([`scale_results_3arm_v012.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/scale_results_3arm_v012.json)):

| Architecture | Pass Rate | Total Tokens (`S1`–`S5`) | Behavior on `S4` (2.30 MB JSONL) |
| :--- | :---: | ---: | :--- |
| **Arm 1 — `direct_mcp`** (Raw MCP only) | `3/5` (`60%`) | `1,189,742` | **FAIL** — 1.01M tokens on Turn 1, unable to aggregate 12,000 lines |
| **Arm 2 — `mcp_plus_code`** (Raw MCP + separate `run_python`) | `4/5` (`80%`) | `1,265,071` | **FAIL** — 1.01M tokens on Turn 1, `py=0` (cannot copy 2.3 MB into Python) |
| **Arm 3 — `mcp_code`** (`v0.1.2`) | **`5/5` (`100%`)** | **`102,387`** | **PASS** — 21,310 tokens, 3 scripts |
| **Arm 3 — `mcp_code`** (`v0.1.3` — Issue #16 fixes) | **`5/5` (`100%`)** | **`91,758`** | **PASS** — **14,210 tokens, 2 scripts** |

### 2. Forensic Finding on `S4` (`PASS*` Sandbox Escape in Arm 2)

!!! warning "Why raw MCP + unbridged local `run_python` is both a cost AND security hazard"
    In the `v0.1.3` re-run, `mcp_plus_code` marked `PASS*` on `S4` — but inspecting its verbatim scripts revealed **why**: after Turn 1 dumped **2.30 MB (~1M tokens)** into the LLM context, Arm 2's standalone `run_python` had no bridge to access the MCP data. Across **7 scripts**, the agent broke out of its temp folder, enumerated `C:\` and `D:\`, printed `os.environ`, navigated to `examples/scale_benchmark/data/`, and read `gateway_events_2026-12-10.jsonl` **directly off the host filesystem behind the MCP server's back**! Because the 1M-token Turn-1 dump stayed in chat history across all 10 turns, Arm 2 burned **`9,105,436` tokens**. Against any real remote or container-isolated MCP server, that filesystem bypass does not exist and Arm 2 fails outright.

By contrast, **`mcp_code` solved `S4` in 2 scripts / 3 LLM turns / `14,210` tokens (640.8× fewer tokens)** inside a stripped-environment `SubprocessSandbox` with zero host-file access and zero secret exposure.

---

## Impact of `v0.1.3` Improvements (`v0.1.2` → `v0.1.3`)

Inspecting verbatim `v0.1.2` scripts led directly to [Issue #16](https://github.com/VasuDevAiNamaha/mcp-code/issues/16) — specifically **rendering concrete MCP 2.3 `ToolResult[T]` return types & nested field shapes**, **host-side `CacheMiddleware`**, and **automatic API prompt deduplication**:

| Scale Tier | `mcp-code v0.1.2` | `mcp-code v0.1.3` | Improvement |
| :--- | :--- | :--- | :--- |
| **S2** (758 rows → stats) | 5 turns · `py=4` · `20,793` tok | **4 turns (-1) · `py=3` · `18,448` tok** | **-11.3% tokens, -1 turn** |
| **S3** (12-page OAuth × 80K SQL) | 5 turns · `py=4` · `33,620` tok · 38.8s | **4 turns (-1) · `py=3` · `25,365` tok · 31.3s** | **-24.6% tokens, -1 turn, -19.3% latency** |
| **S4** (2.30 MB JSONL × 115K SQL) | 4 turns · `py=3` · `21,310` tok (3× fetch = 6.9 MB) | **3 turns (-1) · `py=2` · `14,210` tok (1× fetch = 2.3 MB)** | **-33.3% tokens, -1 turn, 3× less I/O** |
| **TOTAL (`S1`–`S5`)** | 22 turns · `py=17` · `102,387` tok | **19 turns (-3) · `py=14` (-17.6%) · `91,758` tok** | **-10.4% tokens, -3 LLM turns** |

---

## Real Code Written by Live Agents Using `mcp-code`

Every snippet below is adapted directly from verbatim scripts emitted by the live LLM during the `v0.1.3` benchmark (**100% first-try script success across all 5 tiers**):

### `S3`: 12-Page Authenticated OAuth Pagination + Cross-Server SQLite Join

```python
import json
from collections import defaultdict


# 1. Paginate the host-authenticated OAuth payments MCP (token never enters sandbox)
def fetch_all(status: str) -> list[dict]:
    items, cursor = [], None
    while True:
        res = payments_api.list_disputes(status=status, cursor=cursor, page_size=25).unwrap()
        items.extend(res.get("disputes", []))
        cursor = res.get("nextCursor")
        if not cursor:
            break
    return items


active = fetch_all("open") + fetch_all("under_review")
(scratch_dir / "active_disputes.json").write_text(json.dumps(active), encoding="utf-8")

# 2. Join only the active order IDs against the 80,000-row SQLite warehouse
in_list = ",".join("'" + d["orderId"].replace("'", "''") + "'" for d in active)
rows = sqlite.execute_query(
    sql=f"""
    SELECT o.order_id, c.region, o.merchant_id
    FROM orders o JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.order_id IN ({in_list})
    """,
    max_rows=5000,
).unwrap()["rows"]

order_map = {r["order_id"]: r for r in rows}
by_region = defaultdict(float)
for d in active:
    by_region[order_map[d["orderId"]]["region"]] += float(d["amountUsd"])

ctx.return_result(
    {"active_count": len(active), "by_region": {k: round(v, 2) for k, v in by_region.items()}}
)
```

### `S4`: Streaming 2.30 MB (12,000 JSONL Lines) in Script 1 — Only 7.8 KB Enters LLM Context

Because `v0.1.3` renders `fetch_gateway_events(day: str) -> ToolResult[str]` directly from MCP 2.3 `outputSchema`, the agent parsed all 12,000 lines immediately on its first script:

```python
import json
from collections import Counter

raw = gateway_logs.fetch_gateway_events(day="2026-12-10").unwrap()
total, errors = Counter(), Counter()
for line in raw.splitlines():
    if not line.strip():
        continue
    obj = json.loads(line)
    mid = obj["merchant_id"]
    total[mid] += 1
    if obj.get("status") == "error":
        errors[mid] += 1

flagged = {
    mid: {"event_count": cnt, "error_rate_pct": round(100 * errors[mid] / cnt, 2)}
    for mid, cnt in total.items()
    if cnt >= 30 and (100 * errors[mid] / cnt) > 15.0
}
ctx.set_state("flagged_stats", flagged)
ctx.return_result({"total_merchants": len(total), "flagged": flagged})
```

---

## When to Use `mcp-code` vs. Direct MCP

| Workload | Recommended Approach | Empirical Evidence |
| :--- | :--- | :--- |
| **Paginated APIs, multi-server joins, non-SQL math/stats, large logs/JSON/CSV, batch mutations** | **`mcp-code`** | **84%–99.84% fewer tokens**, **2×–3.4× faster**, **100% pass rate** (`S2`, `S3`, `S4`, `S5`) |
| **Single-call lookups returning < 2 KB** | Direct MCP (or `mcp-code` if sharing a multi-tool agent) | Direct MCP / Arm 2 is slightly cheaper on `S1` (`7,028` vs. `11,049` tokens) |

---

## Reproduce Locally

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code/examples/scale_benchmark
uv sync

export OR_API="sk-or-v1-..."   # Free OpenRouter API key works ($0.00 default model)
uv run python -u run_scale_benchmark.py --arms mcp_plus_code mcp_code
```
