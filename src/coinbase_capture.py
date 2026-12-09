"""Record a Coinbase L3 REST snapshot and the public matches stream without placing orders."""
import argparse
import asyncio
import datetime
import json
from pathlib import Path
import time
import urllib.request

from websockets.asyncio.client import connect

REST = "https://api.exchange.coinbase.com"
SOCKET = "wss://ws-feed.exchange.coinbase.com"


def snapshot(product):
    request = urllib.request.Request(
        f"{REST}/products/{product}/book?level=3",
        headers={"User-Agent": "market-replay-lab/1", "Cache-Control": "no-cache"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        book = json.load(response)
    if not book["bids"] or not book["asks"]:
        raise RuntimeError("The Coinbase snapshot is empty")
    return book


async def capture(product, duration, output):
    async with connect(SOCKET, open_timeout=12, max_queue=128) as ws:
        await ws.send(json.dumps({"type": "subscribe", "product_ids": [product], "channels": ["matches"]}))
        with output.open("x", encoding="utf-8") as log:
            def write(kind, data):
                entry = {"kind": kind, "received_ns": time.time_ns(), "data": data}
                log.write(json.dumps(entry, separators=(",", ":")) + "\n")

            while True:
                message = json.loads(await asyncio.wait_for(ws.recv(), timeout=12))
                if message["type"] == "error":
                    raise RuntimeError(message)
                if message["type"] == "subscriptions":
                    if not any(channel["name"] == "matches" and product in channel["product_ids"]
                               for channel in message["channels"]):
                        raise RuntimeError("The requested matches subscription is missing")
                    break

            book = await asyncio.to_thread(snapshot, product)
            write("snapshot", book)
            until = time.monotonic() + duration
            received = 0
            while (remaining := until - time.monotonic()) > 0:
                try:
                    message = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
                except asyncio.TimeoutError:
                    break
                if message["type"] == "error":
                    raise RuntimeError(message)
                if message["type"] == "match" and message["product_id"] == product:
                    write("match", message)
                    received += 1
            write("complete", {"product": product, "duration_seconds": duration, "matches": received,
                               "completed_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    if received == 0:
        raise RuntimeError("The stream returned no live trades")
    print(f"product={product} snapshot_sequence={book['sequence']} live_matches={received} seconds={duration}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--product", choices=["BTC-USD", "ETH-USD"], default="BTC-USD")
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")
    asyncio.run(capture(args.product, args.seconds, args.output))


if __name__ == "__main__":
    main()
