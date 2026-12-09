"""Send a sample alert to a locally running bridge.

    python scripts/send_test_alert.py --action BUY --qty 75
    python scripts/send_test_alert.py --action EXIT

Reads WEBHOOK_SECRET from the environment (or --secret). Uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="http://127.0.0.1:8000/webhook")
    p.add_argument("--secret", default=os.environ.get("WEBHOOK_SECRET", "change-me-webhook-secret"))
    p.add_argument("--symbol", default="NIFTY25DECFUT")
    p.add_argument("--action", default="BUY", choices=["BUY", "SELL", "EXIT"])
    p.add_argument("--qty", type=int, default=75)
    p.add_argument("--price", type=float, default=24850.5)
    args = p.parse_args()

    payload = {
        "secret": args.secret,
        "alert_id": f"demo-{time.time_ns()}",
        "symbol": args.symbol,
        "action": args.action,
        "price": args.price,
        "strategy": "ema_cross",
    }
    if args.action != "EXIT":
        payload["qty"] = args.qty

    req = urllib.request.Request(
        args.url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(resp.status, resp.read().decode())
    except urllib.error.HTTPError as exc:
        print(exc.code, exc.read().decode())


if __name__ == "__main__":
    main()
