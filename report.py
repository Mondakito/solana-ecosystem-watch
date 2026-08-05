#!/usr/bin/env python3
"""Generate a dependency-free Solana ecosystem health report.

The collector uses only standard-library HTTP and JSON-RPC calls. It is
designed to be safe to run from a cron job: it reads public chain state,
never signs transactions, and writes deterministic JSON, Markdown, and HTML
artifacts.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

DEFAULT_RPC_URL = "https://api.mainnet-beta.solana.com"
USER_AGENT = "solana-ecosystem-watch/1.0"


class RpcError(RuntimeError):
    """Raised when a JSON-RPC request fails."""


def rpc_call(method: str, params: Sequence[Any] | None = None, *, url: str = DEFAULT_RPC_URL) -> Any:
    """Call a public Solana JSON-RPC endpoint without third-party packages."""

    payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params or [])}
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise RpcError(f"{method}: {exc}") from exc
    if body.get("error"):
        raise RpcError(f"{method}: {body['error']}")
    return body.get("result")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _pct(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator * 100, 3)


def collect_snapshot(
    *,
    rpc_url: str = DEFAULT_RPC_URL,
    fetch: Callable[..., Any] = rpc_call,
) -> dict[str, Any]:
    """Collect public chain and validator metrics.

    ``fetch`` is injectable so tests and offline demos never touch a network.
    A partial report is still emitted if one optional method is unavailable.
    """

    errors: list[str] = []
    results: dict[str, Any] = {}
    calls = (
        ("health", "getHealth", []),
        ("epoch_info", "getEpochInfo", []),
        ("slot", "getSlot", []),
        ("block_height", "getBlockHeight", []),
        ("vote_accounts", "getVoteAccounts", []),
        ("inflation", "getInflationGovernor", []),
        ("supply", "getSupply", []),
    )
    for key, method, params in calls:
        try:
            results[key] = fetch(method, params, url=rpc_url)
        except RpcError as exc:
            errors.append(str(exc))
        except Exception as exc:  # Defensive: preserve the report on provider drift.
            errors.append(f"{method}: {exc}")

    epoch = results.get("epoch_info") or {}
    votes = results.get("vote_accounts") or {}
    current = votes.get("current") or []
    delinquent = votes.get("delinquent") or []
    current_stake = sum(_int(row.get("activatedStake")) for row in current)
    delinquent_stake = sum(_int(row.get("activatedStake")) for row in delinquent)
    total_stake = current_stake + delinquent_stake
    slots_in_epoch = _int(epoch.get("slotsInEpoch"))
    slot_index = _int(epoch.get("slotIndex"))

    metrics: dict[str, Any] = {
        "health": (
            (results.get("health") or {}).get("value", results.get("health"))
            if isinstance(results.get("health"), Mapping)
            else results.get("health")
        ),
        "epoch": _int(epoch.get("epoch")),
        "absolute_slot": _int(epoch.get("absoluteSlot"), _int(results.get("slot"))),
        "slot_index": slot_index,
        "slots_in_epoch": slots_in_epoch,
        "epoch_progress_pct": _pct(slot_index, slots_in_epoch),
        "block_height": _int(results.get("block_height")),
        "current_vote_accounts": len(current),
        "delinquent_vote_accounts": len(delinquent),
        "current_activated_stake": current_stake,
        "delinquent_activated_stake": delinquent_stake,
        "delinquent_stake_pct": _pct(delinquent_stake, total_stake),
        "total_supply": ((results.get("supply") or {}).get("value") or {}).get("total"),
        "circulating_supply": ((results.get("supply") or {}).get("value") or {}).get("circulating"),
        "inflation_initial": ((results.get("inflation") or {}).get("initial")),
        "inflation_terminal": ((results.get("inflation") or {}).get("terminal")),
    }
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {"rpc_url": rpc_url, "methods": [method for _, method, _ in calls]},
        "metrics": metrics,
        "anomalies": detect_anomalies(metrics, None),
        "collection_errors": errors,
    }


def detect_anomalies(metrics: Mapping[str, Any], previous: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Return explainable threshold alerts from current and prior snapshots."""

    alerts: list[dict[str, Any]] = []
    health = str(metrics.get("health") or "").lower()
    if health and health not in {"ok", "healthy"}:
        alerts.append({"code": "rpc_health", "severity": "high", "message": f"RPC health is {health}."})
    delinquent_pct = metrics.get("delinquent_stake_pct")
    if isinstance(delinquent_pct, (int, float)) and delinquent_pct >= 10:
        alerts.append(
            {
                "code": "delinquent_stake",
                "severity": "medium",
                "message": f"Delinquent stake is {delinquent_pct:.2f}% of observed vote-account stake.",
            }
        )
    if not metrics.get("current_vote_accounts"):
        alerts.append({"code": "no_vote_accounts", "severity": "high", "message": "No current vote accounts were returned."})

    if previous:
        old = previous.get("metrics", previous)
        for key, label in (("absolute_slot", "slot"), ("block_height", "block height")):
            now_value, old_value = _int(metrics.get(key)), _int(old.get(key))
            if old_value and now_value < old_value:
                alerts.append(
                    {
                        "code": f"{key}_regressed",
                        "severity": "high",
                        "message": f"{label.capitalize()} moved backwards from {old_value} to {now_value}.",
                    }
                )
        old_delinquent = _int(old.get("delinquent_vote_accounts"))
        now_delinquent = _int(metrics.get("delinquent_vote_accounts"))
        if now_delinquent >= old_delinquent + max(5, math.ceil(max(old_delinquent, 1) * 0.25)):
            alerts.append(
                {
                    "code": "delinquent_accounts_jump",
                    "severity": "medium",
                    "message": f"Delinquent vote accounts rose from {old_delinquent} to {now_delinquent}.",
                }
            )
    return alerts


def render_markdown(report: Mapping[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        "# Solana Ecosystem Watch",
        "",
        f"Generated: `{report['generated_at']}`",
        f"Source: `{report['source']['rpc_url']}`",
        "",
        "## Snapshot",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| RPC health | `{m.get('health') or 'unavailable'}` |",
        f"| Epoch | `{m.get('epoch')}` ({m.get('epoch_progress_pct') or 'n/a'}% complete) |",
        f"| Absolute slot | `{m.get('absolute_slot')}` |",
        f"| Block height | `{m.get('block_height')}` |",
        f"| Current vote accounts | `{m.get('current_vote_accounts')}` |",
        f"| Delinquent vote accounts | `{m.get('delinquent_vote_accounts')}` |",
        f"| Delinquent stake | `{m.get('delinquent_stake_pct') or 'n/a'}%` |",
        "",
        "## Alerts",
        "",
    ]
    alerts = report.get("anomalies") or []
    if alerts:
        lines.extend(f"- **{a['severity']}** `{a['code']}` — {a['message']}" for a in alerts)
    else:
        lines.append("- No threshold alerts in this snapshot.")
    if report.get("collection_errors"):
        lines.extend(["", "## Collection warnings", ""])
        lines.extend(f"- {error}" for error in report["collection_errors"])
    lines.extend(
        [
            "",
            "## Method",
            "",
            "Metrics come from public Solana JSON-RPC reads. No wallet, private key, transaction, or API key is used. Alerts are deliberately explainable threshold checks, not a claim of protocol safety.",
            "",
        ]
    )
    return "\n".join(lines)


def render_html(report: Mapping[str, Any]) -> str:
    m = report["metrics"]
    cards = [
        ("RPC health", m.get("health") or "Unavailable"),
        ("Epoch", f"{m.get('epoch')} · {m.get('epoch_progress_pct') or 'n/a'}%"),
        ("Block height", m.get("block_height")),
        ("Delinquent stake", f"{m.get('delinquent_stake_pct') or 'n/a'}%"),
    ]
    card_html = "".join(
        f'<article class="card"><span>{html.escape(str(label))}</span><strong>{html.escape(str(value))}</strong></article>'
        for label, value in cards
    )
    alert_html = "".join(
        f'<li class="{html.escape(a["severity"])}"><b>{html.escape(a["code"])}</b> — {html.escape(a["message"])}</li>'
        for a in (report.get("anomalies") or [])
    ) or "<li class='ok'>No threshold alerts in this snapshot.</li>"
    data = html.escape(json.dumps(report, indent=2, sort_keys=True))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Solana Ecosystem Watch</title><style>
:root{{color-scheme:dark;--bg:#0b1020;--panel:#131b2e;--text:#e8eefc;--muted:#9aa8c7;--accent:#55d6be;--warn:#f4c95d;--high:#ff7b7b}}
*{{box-sizing:border-box}}body{{margin:0;background:linear-gradient(135deg,#0b1020,#172544);color:var(--text);font:16px/1.5 system-ui,sans-serif}}
main{{max-width:1000px;margin:auto;padding:48px 22px}}h1{{font-size:clamp(2rem,5vw,4rem);margin:0 0 8px}}.muted{{color:var(--muted)}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:30px 0}}.card{{background:var(--panel);border:1px solid #283552;border-radius:16px;padding:20px}}.card span{{display:block;color:var(--muted);font-size:.85rem}}.card strong{{display:block;font-size:1.7rem;margin-top:6px}}section{{background:rgba(19,27,46,.8);border:1px solid #283552;border-radius:16px;padding:22px;margin-top:18px}}li{{margin:10px 0}}li.ok{{color:var(--accent)}}li.medium{{color:var(--warn)}}li.high{{color:var(--high)}}details{{margin-top:22px}}pre{{white-space:pre-wrap;overflow:auto;background:#090e1a;padding:16px;border-radius:12px;color:#c7d2eb}}
</style></head><body><main><p class="muted">PUBLIC JSON-RPC · NO KEYS · READ-ONLY</p><h1>Solana Ecosystem Watch</h1><p class="muted">Generated {html.escape(str(report['generated_at']))}</p>
<div class="grid">{card_html}</div><section><h2>Alerts</h2><ul>{alert_html}</ul></section><section><h2>Validator view</h2><p>Current vote accounts: <b>{m.get('current_vote_accounts')}</b> · Delinquent: <b>{m.get('delinquent_vote_accounts')}</b> · Slot: <b>{m.get('absolute_slot')}</b></p></section><details><summary>Raw report JSON</summary><pre>{data}</pre></details></main></body></html>"""


def demo_fetch(method: str, params: Sequence[Any] | None = None, **_: Any) -> Any:
    """Deterministic fixture used by tests and the offline demo."""

    return {
        "getHealth": "ok",
        "getEpochInfo": {"epoch": 777, "slotIndex": 500, "slotsInEpoch": 1000, "absoluteSlot": 123456},
        "getSlot": 123456,
        "getBlockHeight": 98765,
        "getVoteAccounts": {
            "current": [{"activatedStake": 600}, {"activatedStake": 400}],
            "delinquent": [{"activatedStake": 20}],
        },
        "getInflationGovernor": {"initial": 0.08, "terminal": 0.015},
        "getSupply": {"value": {"total": 6000000, "circulating": 5000000}},
    }[method]


def write_report(report: Mapping[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")
    (out_dir / "dashboard.html").write_text(render_html(report), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc-url", default=DEFAULT_RPC_URL)
    parser.add_argument("--out-dir", type=Path, default=Path("sample/live"))
    parser.add_argument("--previous", type=Path, help="previous report.json used for anomaly comparison")
    parser.add_argument("--demo", action="store_true", help="use deterministic fixture; never touches the network")
    args = parser.parse_args(argv)
    previous = None
    if args.previous and args.previous.exists():
        previous = json.loads(args.previous.read_text(encoding="utf-8"))
    report = collect_snapshot(rpc_url=args.rpc_url, fetch=demo_fetch if args.demo else rpc_call)
    report["anomalies"] = detect_anomalies(report["metrics"], previous)
    write_report(report, args.out_dir)
    print(json.dumps({"out_dir": str(args.out_dir), "alerts": len(report["anomalies"]), "errors": len(report["collection_errors"])}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
