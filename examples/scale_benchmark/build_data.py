"""Deterministic at-scale data generator for `examples/scale_benchmark/`.

Generates in ~2-3 seconds:
  - ``data/commerce.sqlite`` (~18-22 MB real indexed SQLite DB: 115,250 rows)
      * customers       : 10,000 rows
      * merchants       :    250 rows
      * orders          : 80,000 rows
      * support_tickets : 25,000 rows
  - ``data/metadata.json`` (Datasette metadata for ``panasenco/mcp-sqlite``)
  - ``data/disputes.json`` (300 chargeback disputes linked to real orders)
  - ``data/gateway_events_2026-12-10.jsonl`` (12,000 JSONL lines, ~1.5 MB)
  - ``data/ground_truth.json`` (exact programmatic ground truth for S1-S5)
"""

from __future__ import annotations

import json
import math
import random
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = DATA_DIR / "commerce.sqlite"
METADATA_PATH = DATA_DIR / "metadata.json"
DISPUTES_PATH = DATA_DIR / "disputes.json"
EVENTS_PATH = DATA_DIR / "gateway_events_2026-12-10.jsonl"
TRUTH_PATH = DATA_DIR / "ground_truth.json"

REGIONS = ["us-east", "us-west", "eu-west", "eu-central", "apac"]
TIERS = ["free", "pro", "enterprise"]
CATEGORIES = [
    "cloud-infra",
    "saas-tools",
    "hardware",
    "security",
    "analytics",
    "payments-ops",
    "devtools",
    "ai-compute",
]
COUNTRIES = ["US", "GB", "DE", "SG", "CA", "FR", "JP", "AU"]
RISK_TIERS = ["low", "medium", "high"]
PAYMENT_METHODS = ["card", "ach", "wire", "sepa"]
TICKET_CATEGORIES = ["billing", "outage", "fraud", "api-error", "onboarding"]
DISPUTE_REASONS = ["fraudulent", "product_not_received", "duplicate", "subscription_canceled"]


def _percentile(sorted_vals: list[float], p: float) -> float:
    """Linear-interpolation percentile matching numpy/Excel PERCENTILE.INC (0 <= p <= 100)."""
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_vals[0]
    k = (n - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] + (k - f) * (sorted_vals[c] - sorted_vals[f])


def _pearson(xs: list[float], ys: list[float]) -> float:
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (den_x * den_y) if den_x and den_y else 0.0


def build_all(*, force: bool = False) -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not force and DB_PATH.exists() and TRUTH_PATH.exists() and EVENTS_PATH.exists():
        return json.loads(TRUTH_PATH.read_text(encoding="utf-8"))

    if DB_PATH.exists():
        DB_PATH.unlink()

    rng = random.Random(20261213)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;

        CREATE TABLE customers (
            customer_id TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            region TEXT NOT NULL,
            tier TEXT NOT NULL,
            signup_date TEXT NOT NULL,
            account_manager TEXT NOT NULL
        );

        CREATE TABLE merchants (
            merchant_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            country TEXT NOT NULL,
            risk_tier TEXT NOT NULL
        );

        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            merchant_id TEXT NOT NULL,
            order_date TEXT NOT NULL,
            amount_usd REAL NOT NULL,
            fulfillment_hours REAL NOT NULL,
            status TEXT NOT NULL,
            payment_method TEXT NOT NULL
        );

        CREATE TABLE support_tickets (
            ticket_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL,
            category TEXT NOT NULL
        );
        """
    )

    # 1. Customers (10,000)
    managers = ["alice", "bob", "carol", "dmitri", "elena", "farah", "goro", "hana"]
    cust_rows: list[tuple[Any, ...]] = []
    enterprise_cids: list[str] = []
    cust_region: dict[str, str] = {}
    cust_tier: dict[str, str] = {}
    start_signup = date(2023, 1, 1)
    for i in range(1, 10_001):
        cid = f"CUST-{i:05d}"
        reg = rng.choices(REGIONS, weights=[0.30, 0.22, 0.20, 0.14, 0.14], k=1)[0]
        tier = rng.choices(TIERS, weights=[0.55, 0.33, 0.12], k=1)[0]
        sdate = (start_signup + timedelta(days=rng.randint(0, 1400))).isoformat()
        mgr = rng.choice(managers)
        cust_rows.append((cid, f"user{i}@corp-{i % 400}.example.com", reg, tier, sdate, mgr))
        cust_region[cid] = reg
        cust_tier[cid] = tier
        if tier == "enterprise":
            enterprise_cids.append(cid)
    cur.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?)", cust_rows)

    # 2. Merchants (250)
    merch_rows: list[tuple[Any, ...]] = []
    merch_info: dict[str, dict[str, str]] = {}
    for i in range(1, 251):
        mid = f"MERCH-{i:04d}"
        cat = rng.choice(CATEGORIES)
        country = rng.choice(COUNTRIES)
        rtier = rng.choices(RISK_TIERS, weights=[0.65, 0.25, 0.10], k=1)[0]
        name = f"Acme {cat.title()} Vendor #{i}"
        merch_rows.append((mid, name, cat, country, rtier))
        merch_info[mid] = {"name": name, "category": cat, "country": country, "risk_tier": rtier}
    cur.executemany("INSERT INTO merchants VALUES (?, ?, ?, ?, ?)", merch_rows)

    # 3. Orders (80,000 across 2026)
    order_rows: list[tuple[Any, ...]] = []
    start_2026 = date(2026, 1, 1)
    disputed_candidates: list[tuple[str, str, str, float, str]] = []
    enterprise_order_by_cid: dict[str, list[str]] = defaultdict(list)

    for i in range(1, 80_001):
        oid = f"ORD-{i:06d}"
        cid = f"CUST-{rng.randint(1, 10_000):05d}"
        mid = f"MERCH-{rng.randint(1, 250):04d}"
        odate = (start_2026 + timedelta(days=rng.randint(0, 344))).isoformat()
        tier = cust_tier[cid]
        if tier == "enterprise":
            amt = round(rng.uniform(400.0, 9500.0), 2)
            # Mild positive correlation + heavy right tail for realistic p95/p99
            base_hrs = 2.0 + (amt / 1200.0) + rng.gauss(0, 2.2)
            if rng.random() < 0.04:
                base_hrs += rng.uniform(18.0, 55.0)
            f_hrs = round(max(0.5, base_hrs), 2)
        elif tier == "pro":
            amt = round(rng.uniform(50.0, 1200.0), 2)
            f_hrs = round(max(0.4, rng.expovariate(1 / 6.0)), 2)
        else:
            amt = round(rng.uniform(10.0, 250.0), 2)
            f_hrs = round(max(0.3, rng.expovariate(1 / 4.0)), 2)

        status = rng.choices(
            ["completed", "refunded", "disputed", "pending"],
            weights=[0.88, 0.05, 0.02, 0.05],
            k=1,
        )[0]
        pm = rng.choice(PAYMENT_METHODS)
        order_rows.append((oid, cid, mid, odate, amt, f_hrs, status, pm))
        if status == "disputed":
            disputed_candidates.append((oid, cid, mid, amt, odate))
        if tier == "enterprise":
            enterprise_order_by_cid[cid].append(oid)

    cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)", order_rows)

    # 4. Support Tickets (25,000)
    ticket_rows: list[tuple[Any, ...]] = []
    s5_target_cids = enterprise_cids[:6]  # Guarantee clear qualifying enterprise customers for S5
    for i in range(1, 25_001):
        tid = f"TKT-{i:06d}"
        cid = f"CUST-{rng.randint(1, 10_000):05d}"
        oid = f"ORD-{rng.randint(1, 80_000):06d}"
        created = (start_2026 + timedelta(days=rng.randint(0, 344))).isoformat()
        sev = rng.choices(
            ["low", "medium", "high", "critical"], weights=[0.45, 0.32, 0.16, 0.07], k=1
        )[0]
        st = rng.choices(["closed", "open"], weights=[0.78, 0.22], k=1)[0]
        cat = rng.choice(TICKET_CATEGORIES)
        ticket_rows.append((tid, cid, oid, created, sev, st, cat))

    # Ensure s5_target_cids each have at least 4 open high/critical tickets
    extra_idx = 25_001
    for cid in s5_target_cids:
        oid = enterprise_order_by_cid[cid][0] if enterprise_order_by_cid[cid] else "ORD-000001"
        for k in range(4):
            ticket_rows.append(
                (
                    f"TKT-{extra_idx:06d}",
                    cid,
                    oid,
                    f"2026-12-0{k + 1}",
                    "critical" if k == 0 else "high",
                    "open",
                    "fraud",
                )
            )
            extra_idx += 1

    cur.executemany("INSERT INTO support_tickets VALUES (?, ?, ?, ?, ?, ?, ?)", ticket_rows)

    # Create real indexes so SQL queries over 80K-115K rows are snappy
    cur.executescript(
        """
        CREATE INDEX idx_orders_date_status ON orders(order_date, status);
        CREATE INDEX idx_orders_customer ON orders(customer_id);
        CREATE INDEX idx_orders_merchant ON orders(merchant_id);
        CREATE INDEX idx_tickets_customer_status ON support_tickets(customer_id, status, severity);
        """
    )
    conn.commit()

    # 5. Disputes dataset (300 records for OAuth payments_api MCP — 12 pages of 25)
    rng.shuffle(disputed_candidates)
    selected_disputes = disputed_candidates[:294]
    # Add 1 guaranteed dispute for each of the 6 s5_target_cids
    disputes: list[dict[str, Any]] = []
    d_idx = 1
    for cid in s5_target_cids:
        oid = enterprise_order_by_cid[cid][0]
        row = cur.execute(
            "SELECT merchant_id, amount_usd, order_date FROM orders WHERE order_id = ?", (oid,)
        ).fetchone()
        disputes.append(
            {
                "disputeId": f"DSP-{d_idx:05d}",
                "orderId": oid,
                "customerId": cid,
                "merchantId": row[0],
                "amountUsd": float(row[1]),
                "status": "open",
                "reason": "fraudulent",
                "openedDate": "2026-12-05",
            }
        )
        d_idx += 1

    for oid, cid, mid, amt, odate in selected_disputes:
        st = rng.choices(
            ["open", "under_review", "won", "lost"], weights=[0.42, 0.33, 0.15, 0.10], k=1
        )[0]
        disputes.append(
            {
                "disputeId": f"DSP-{d_idx:05d}",
                "orderId": oid,
                "customerId": cid,
                "merchantId": mid,
                "amountUsd": float(amt),
                "status": st,
                "reason": rng.choice(DISPUTE_REASONS),
                "openedDate": odate,
            }
        )
        d_idx += 1

    DISPUTES_PATH.write_text(json.dumps(disputes, indent=2), encoding="utf-8")

    # 6. Large 1.5 MB / 12,000-line JSONL Gateway Event Stream (2026-12-10)
    degraded_merchants = {
        "MERCH-0012": 0.24,
        "MERCH-0045": 0.31,
        "MERCH-0088": 0.19,
        "MERCH-0123": 0.27,
        "MERCH-0199": 0.22,
        "MERCH-0230": 0.35,
    }
    base_dt = datetime.combine(date(2026, 12, 10), time(0, 0), tzinfo=timezone.utc)
    event_lines: list[str] = []
    merch_event_tot: Counter[str] = Counter()
    merch_event_err: Counter[str] = Counter()
    for n in range(12_000):
        mid = f"MERCH-{rng.randint(1, 250):04d}"
        err_prob = degraded_merchants.get(mid, 0.03)
        is_err = rng.random() < err_prob
        ts = (base_dt + timedelta(seconds=n * 7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec = {
            "event_id": f"EVT-{n + 1:06d}",
            "ts": ts,
            "merchant_id": mid,
            "region": rng.choice(REGIONS),
            "status": "error" if is_err else "ok",
            "http_code": rng.choice([500, 502, 503, 504]) if is_err else 200,
            "latency_ms": rng.randint(450, 3200) if is_err else rng.randint(18, 220),
            "trace_id": f"{rng.getrandbits(64):016x}",
        }
        event_lines.append(json.dumps(rec))
        merch_event_tot[mid] += 1
        if is_err:
            merch_event_err[mid] += 1

    EVENTS_PATH.write_text("\n".join(event_lines) + "\n", encoding="utf-8")

    # 7. Datasette-compatible metadata.json for `panasenco/mcp-sqlite`
    metadata = {
        "title": "Acme Commerce Warehouse",
        "description": (
            "115,250-row relational SQLite database "
            "(customers, merchants, orders, support_tickets)."
        ),
        "databases": {
            "commerce": {
                "tables": {
                    "customers": {
                        "description": (
                            "10,000 customer accounts with region "
                            "(us-east, us-west, eu-west, eu-central, apac) "
                            "and tier (free, pro, enterprise)."
                        )
                    },
                    "merchants": {
                        "description": (
                            "250 merchants with category, country, "
                            "and risk_tier (low, medium, high)."
                        )
                    },
                    "orders": {
                        "description": (
                            "80,000 orders across 2026 with amount_usd, fulfillment_hours, "
                            "status (completed, refunded, disputed, pending), and payment_method."
                        )
                    },
                    "support_tickets": {
                        "description": (
                            "25,000+ customer support tickets with severity "
                            "(low, medium, high, critical) and status (open, closed)."
                        )
                    },
                }
            }
        },
    }
    METADATA_PATH.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    # 8. Compute EXACT Ground Truth for S1-S5 directly from SQLite + JSON + JSONL
    # S1: Top 5 merchant categories by completed revenue in Q4 2026
    s1_rows = cur.execute(
        """
        SELECT m.category, ROUND(SUM(o.amount_usd), 2) AS rev
        FROM orders o
        JOIN merchants m ON o.merchant_id = m.merchant_id
        WHERE o.status = 'completed'
          AND o.order_date >= '2026-10-01'
          AND o.order_date <= '2026-12-31'
        GROUP BY m.category
        ORDER BY rev DESC
        LIMIT 5
        """
    ).fetchall()
    s1_truth = [{"category": r[0], "revenue_usd": round(float(r[1]), 2)} for r in s1_rows]

    # S2: Enterprise completed orders in Nov 2026 (p50/p95/p99, stddev, Pearson r)
    s2_rows = cur.execute(
        """
        SELECT o.amount_usd, o.fulfillment_hours
        FROM orders o
        JOIN customers c ON o.customer_id = c.customer_id
        WHERE c.tier = 'enterprise'
          AND o.status = 'completed'
          AND o.order_date >= '2026-11-01'
          AND o.order_date <= '2026-11-30'
        """
    ).fetchall()
    amounts = [float(r[0]) for r in s2_rows]
    hours = [float(r[1]) for r in s2_rows]
    hours_sorted = sorted(hours)
    s2_truth = {
        "count": len(s2_rows),
        "p50_hours": round(_percentile(hours_sorted, 50), 2),
        "p95_hours": round(_percentile(hours_sorted, 95), 2),
        "p99_hours": round(_percentile(hours_sorted, 99), 2),
        "amount_stddev": round(statistics.stdev(amounts), 2),
        "pearson_r": round(_pearson(amounts, hours), 4),
    }

    # S3: Active disputes (open or under_review) joined with SQLite orders/customers/merchants
    active_disputes = [d for d in disputes if d["status"] in ("open", "under_review")]
    region_totals: dict[str, float] = defaultdict(float)
    merchant_totals: dict[str, float] = defaultdict(float)
    for d in active_disputes:
        row = cur.execute(
            """
            SELECT c.region, o.merchant_id
            FROM orders o
            JOIN customers c ON o.customer_id = c.customer_id
            WHERE o.order_id = ?
            """,
            (d["orderId"],),
        ).fetchone()
        region_totals[row[0]] += float(d["amountUsd"])
        merchant_totals[row[1]] += float(d["amountUsd"])
    top3_merch = sorted(merchant_totals.items(), key=lambda kv: kv[1], reverse=True)[:3]
    s3_truth = {
        "active_dispute_count": len(active_disputes),
        "disputed_usd_by_region": {k: round(v, 2) for k, v in sorted(region_totals.items())},
        "top_merchants": [{"merchant_id": m, "disputed_usd": round(v, 2)} for m, v in top3_merch],
    }

    # S4: Gateway event stream -> merchants with >=30 events & error_rate > 15% + SQLite
    s4_flagged: list[dict[str, Any]] = []
    for mid, tot in merch_event_tot.items():
        if tot < 30:
            continue
        err_rate = round((merch_event_err[mid] / tot) * 100.0, 2)
        if err_rate > 15.0:
            row = cur.execute(
                """
                SELECT m.name, m.risk_tier, COALESCE(ROUND(SUM(o.amount_usd), 2), 0.0)
                FROM merchants m
                LEFT JOIN orders o ON m.merchant_id = o.merchant_id AND o.status = 'completed'
                WHERE m.merchant_id = ?
                GROUP BY m.merchant_id
                """,
                (mid,),
            ).fetchone()
            s4_flagged.append(
                {
                    "merchant_id": mid,
                    "name": row[0],
                    "risk_tier": row[1],
                    "event_count": tot,
                    "error_rate_pct": err_rate,
                    "lifetime_revenue_usd": round(float(row[2]), 2),
                }
            )
    s4_flagged.sort(key=lambda x: x["lifetime_revenue_usd"], reverse=True)
    s4_truth = {"flagged_merchants": s4_flagged}

    # S5: Enterprise customers with >=3 open high/critical tickets AND >=1 dispute in payments_api
    disputes_by_cid: dict[str, float] = defaultdict(float)
    for d in disputes:
        disputes_by_cid[d["customerId"]] += float(d["amountUsd"])
    s5_rows = cur.execute(
        """
        SELECT c.customer_id, COUNT(t.ticket_id) AS open_hi
        FROM customers c
        JOIN support_tickets t ON c.customer_id = t.customer_id
        WHERE c.tier = 'enterprise'
          AND t.status = 'open'
          AND t.severity IN ('high', 'critical')
        GROUP BY c.customer_id
        HAVING COUNT(t.ticket_id) >= 3
        ORDER BY c.customer_id
        """
    ).fetchall()
    s5_flagged = [
        {
            "customer_id": r[0],
            "open_high_tickets": int(r[1]),
            "total_disputed_usd": round(disputes_by_cid[r[0]], 2),
        }
        for r in s5_rows
        if r[0] in disputes_by_cid
    ]
    s5_truth = {"flagged_accounts": s5_flagged}

    conn.close()

    truth = {
        "db_size_bytes": DB_PATH.stat().st_size,
        "events_size_bytes": EVENTS_PATH.stat().st_size,
        "events_lines": len(event_lines),
        "disputes_count": len(disputes),
        "S1": {"top_categories": s1_truth},
        "S2": s2_truth,
        "S3": s3_truth,
        "S4": s4_truth,
        "S5": s5_truth,
    }
    TRUTH_PATH.write_text(json.dumps(truth, indent=2), encoding="utf-8")
    return truth


if __name__ == "__main__":
    t = build_all(force=True)
    print(f"Built commerce.sqlite : {t['db_size_bytes'] / (1024 * 1024):.2f} MB")
    ev_mb = t["events_size_bytes"] / (1024 * 1024)
    print(f"Built gateway events  : {ev_mb:.2f} MB ({t['events_lines']} lines)")
    print(f"S2 rows               : {t['S2']['count']} enterprise Nov orders")
    print(f"S3 active disputes    : {t['S3']['active_dispute_count']} / {t['disputes_count']}")
    print(f"S4 flagged merchants  : {len(t['S4']['flagged_merchants'])}")
    print(f"S5 flagged customers  : {len(t['S5']['flagged_accounts'])}")
