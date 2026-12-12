# Scaling Benchmarks

Does letting an AI agent **call MCP servers directly from Python (`mcp-code`)** outperform giving it **raw MCP tools + a separate `run_python` sandbox** — and at what data scale does it pay off?

To measure this objectively, we maintain a deterministic, reproducible benchmark suite in [`examples/scale_benchmark/`](https://github.com/VasuDevAiNamaha/mcp-code/tree/main/examples/scale_benchmark) covering five workloads from **~1 KB SQL lookups** up to **2.3 MB JSONL streams, 115K-row SQLite joins, and authenticated OAuth writes**.

---

## Headline Comparison (Raw MCP + Separate Python vs. `mcp-code`)

- **Harness & Controls:** `langchain.agents.create_agent`, identical neutral system prompt, `PolicyGate.safe_default()` (destructive tools blocked), objective ground-truth + side-effect graders, `meta/muse-ember-1.1:free` (1M context, `temperature=0`, `max_tokens=8192`).
- **Compiled Data:** [`summary.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/summary.json) · [`scale_results_v013.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/scale_results_v013.json) · [`scale_results_3arm_v012.json`](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/scale_results_3arm_v012.json)

| Workload | Raw MCP + Separate Python | **`mcp-code`** (Python → Broker → MCP) | Token Savings | Speedup |
| :--- | :--- | :--- | ---: | ---: |
| **Simple SQL lookup** *(~1 KB control)* | PASS · 3t · **7,028 tok** · 36.7s | PASS · 3t · 11,049 tok · **31.2s** | +57.2% *(control)* | **1.18×** |
| **Statistical analytics** *(758 rows → p50/p95/p99, stddev, Pearson r)* | PASS · 9t · 116,459 tok · 46.6s | **PASS · 4t · 18,448 tok · 31.6s** | **-84.2% (6.3×)** | **1.47×** |
| **Paginated OAuth API + SQL join** *(12 pages × 80K rows)* | PASS · 9t · 1,274,999 tok · 107.4s | **PASS · 4t · 25,365 tok · 31.3s** | **-98.0% (50.3×)** | **3.43×** |
| **Large log stream + SQL join** *(2.3 MB / 12K JSONL × 115K SQL)* | PASS\* · 10t · 9,105,436 tok · 122.4s | **PASS · 3t · 14,210 tok · 41.9s** | **-99.84% (640.8×)** | **2.92×** |
| **Multi-server risk workflow** *(3 MCPs + 6 guarded OAuth writes)* | PASS · 8t · 34,789 tok · 31.6s | **PASS · 5t · 22,686 tok · 34.8s** | **-34.8% (1.5×)** | 0.91× |
| **Total (all 5 workloads)** | `5/5*` · 39 turns · `10,538,711` tok · `344.6s` | **`5/5` · 19 turns · `91,758` tok · `170.8s`** | **-99.13% (114.9×)** | **2.02×** |

### Context Compression

Across all five workloads, `mcp-code` processed **`2,618,753` characters** of raw MCP payloads inside Python while sending only **`36,485` characters** into the LLM context window (**98.6% compression**). The baseline pushed **`2,974,100` characters** directly into prompt history.

```mermaid
xychart-beta
    title "Total Tokens by Workload (Capped at 1.5M; Log Stream Baseline Hit 9.11M)"
    x-axis ["SQL (1KB)", "Stats (85KB)", "OAuth+SQL (300KB)", "Logs+SQL (2.3MB)", "3-MCP Writes"]
    y-axis "Total Tokens" 0 --> 1500000
    bar "Raw MCP + Python" [7028, 116459, 1274999, 1500000, 34789]
    bar "mcp-code" [11049, 18448, 25365, 14210, 22686]
```

---

## Why Raw MCP + Separate `run_python` Still Fails at Scale

### Three-Architecture Comparison

We also evaluated raw MCP tools with **no** code execution (`direct_mcp`) alongside `mcp_plus_code` and `mcp-code` ([baseline data](https://github.com/VasuDevAiNamaha/mcp-code/blob/main/examples/scale_benchmark/results/scale_results_3arm_v012.json)):

| Architecture | Pass Rate | Total Tokens | Behavior on 2.3 MB JSONL Stream |
| :--- | :---: | ---: | :--- |
| **Direct MCP only** (no Python) | `3/5` (`60%`) | `1,189,742` | **FAIL** — 1.01M tokens on Turn 1, unable to aggregate 12,000 lines |
| **Raw MCP + separate `run_python`** (baseline) | `4/5` (`80%`) | `1,265,071` | **FAIL** — 1.01M tokens on Turn 1; cannot pass 2.3 MB into Python |
| **`mcp-code` (`v0.1.2`)** | **`5/5` (`100%`)** | **`102,387`** | **PASS** — 21,310 tokens, 3 scripts |
| **`mcp-code` (`v0.1.3` — typed `ToolResult[T]` + caching)** | **`5/5` (`100%`)** | **`91,758`** | **PASS** — **14,210 tokens, 2 scripts** |

!!! warning "Why the 2.3 MB baseline run marked `PASS*` while burning 9.11M tokens"
    Inspecting the verbatim scripts from the `Raw MCP + Separate Python` run revealed that after Turn 1 dumped 2.3 MB (~1M tokens) into context, its standalone `run_python` sandbox had no bridge to read that MCP payload. Across 7 scripts, the agent broke out of its temp directory, scanned local drives and `os.environ`, and read the underlying data file directly off the local disk behind the MCP server's back — re-sending the 1M-token Turn-1 dump on every turn (**9.11M tokens total**). Against any remote or container-isolated MCP server, that bypass is impossible and the workload fails outright.

    By contrast, `mcp-code` solved the same workload in **2 scripts / 3 turns / `14,210` tokens (640.8× fewer)** inside a stripped-environment `SubprocessSandbox` with zero host-file bypass and zero secret exposure.

---

## Real Code Generated by Live Agents Using `mcp-code`

Both snippets below come from live runs (**100% first-try script success across all 5 workloads**):

### Paginated OAuth API + 80K-Row SQLite Join

```python
import json
from collections import defaultdict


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

### Streaming 2.3 MB (12,000 JSONL Lines) in One Script

Because `PythonClassRenderer` exposes `fetch_gateway_events(day: str) -> ToolResult[str]` directly from MCP 2.3 `outputSchema`, the agent parsed all 12,000 lines immediately on its first script:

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

## Decision Matrix: When to Use `mcp-code`

| Workload | Recommendation | Measured Result |
| :--- | :--- | :--- |
| **Paginated APIs, multi-server joins, statistics, large logs/JSON/CSV, guarded batch writes** | **`mcp-code`** | **84%–99.84% fewer tokens**, **2×–3.4× faster**, **100% pass rate** |
| **Single-call lookups returning < 2 KB** | Direct MCP (or `mcp-code` in a shared multi-tool agent) | Direct MCP is slightly lighter (`7,028` vs. `11,049` tokens) |

---

## Reproduce Locally

```bash
git clone https://github.com/VasuDevAiNamaha/mcp-code.git
cd mcp-code/examples/scale_benchmark
uv sync

export OR_API="sk-or-v1-..."   # Free OpenRouter API key works ($0.00 default model)
uv run python -u run_scale_benchmark.py --arms mcp_plus_code mcp_code
```
