# Solana Ecosystem Watch

Solana Ecosystem Watch is a small, dependency-free report generator for public Solana health and validator signals. It produces a dark-theme HTML dashboard, a human-readable Markdown report, and machine-readable JSON from read-only JSON-RPC calls.

## Why it exists

Protocol teams and operators often need a repeatable answer to “is the network behaving normally?” without paying for a dashboard API or handing a private key to a script. This project makes the data path explicit and keeps the checks explainable.

## Quick start

```bash
python3 report.py --demo --out-dir sample/demo
open sample/demo/dashboard.html
```

The demo uses a deterministic fixture and never touches the network. For a live snapshot:

```bash
python3 report.py --out-dir sample/live
python3 report.py --out-dir sample/live --previous sample/live/report.json
```

The default endpoint is `https://api.mainnet-beta.solana.com`. Use `--rpc-url` to point at another public or self-hosted JSON-RPC endpoint. No API key, wallet, signing capability, or transaction submission is needed.

## Metrics and anomaly checks

The collector reads `getHealth`, `getEpochInfo`, `getSlot`, `getBlockHeight`, `getVoteAccounts`, `getInflationGovernor`, and `getSupply`. It reports epoch progress, block/slot position, current and delinquent vote accounts, activated stake, supply fields, and collection errors.

Alerts are intentionally conservative and inspectable:

- non-healthy RPC status;
- delinquent stake at or above 10% of observed vote-account stake;
- no current vote accounts;
- slot or block-height regression compared with a prior JSON snapshot;
- a large jump in delinquent vote accounts compared with a prior snapshot.

These are operational signals, not a claim that the chain or a protocol is safe. RPC providers can be stale or incomplete, so the report preserves collection errors instead of hiding them.

## Outputs

- `report.json` — schema-versioned metrics, source methods, alerts, and warnings.
- `report.md` — compact handoff for an operator or incident channel.
- `dashboard.html` — self-contained dashboard that can be opened locally or served as a static file.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests inject the deterministic fixture and verify rendering, anomaly explanations, and the three-file output contract. No live network is touched by the test suite.

## Data handling

Only public JSON-RPC reads are performed. The tool never asks for private keys, stores credentials, signs transactions, moves funds, or automatically claims that an alert is a vulnerability. Original code and sample data in this repository are provided for review and extension.
