"""Fetch a deterministic, evenly spaced sample of arxiv abstracts from the HF datasets-server."""

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROWS_URL = "https://datasets-server.huggingface.co/rows"
DATASET = "gfissore/arxiv-abstracts-2021"
TOTAL_ROWS = 1_999_486
BATCH = 100
MIN_ABSTRACT = 80
ATTEMPTS = 3


def clean(text):
    return " ".join(str(text or "").split())


def fetch_page(client, offset):
    params = {
        "dataset": DATASET,
        "config": "default",
        "split": "train",
        "offset": offset,
        "length": BATCH,
    }
    for attempt in range(ATTEMPTS):
        try:
            resp = client.get(ROWS_URL, params=params, timeout=60)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}", request=resp.request, response=resp
                )
            resp.raise_for_status()
            return resp.json()["rows"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            if attempt == ATTEMPTS - 1:
                raise
            print(f"retry offset={offset}: {exc}", file=sys.stderr)
            time.sleep(2**attempt)
    return []


def normalize(row):
    return {
        "id": clean(row.get("id")),
        "title": clean(row.get("title")),
        "abstract": clean(row.get("abstract")),
        "authors": clean(row.get("authors")),
        "categories": [clean(c) for c in (row.get("categories") or []) if clean(c)],
        "doi": clean(row.get("doi")),
        "journal_ref": clean(row.get("journal-ref")),
        "comments": clean(row.get("comments")),
    }


def valid(item):
    return item["id"] and item["title"] and len(item["abstract"]) >= MIN_ABSTRACT


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=1500)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    total_pages = (TOTAL_ROWS + BATCH - 1) // BATCH
    needed_pages = (args.limit + BATCH - 1) // BATCH
    fetched = {}  # page_index -> rows
    seen = {}  # id -> item
    order = []  # valid ids in page order

    with httpx.Client() as client, ThreadPoolExecutor(max_workers=args.workers) as pool:
        while True:
            pages = sorted({int(i * total_pages / needed_pages) for i in range(needed_pages)})
            todo = [p for p in pages if p not in fetched]
            results = pool.map(lambda p: fetch_page(client, p * BATCH), todo)
            for p, rows in zip(todo, results):
                fetched[p] = rows
            for p in pages:
                for entry in fetched[p]:
                    item = normalize(entry["row"])
                    if valid(item) and item["id"] not in seen:
                        seen[item["id"]] = item
                        order.append(item["id"])
            if len(order) >= args.limit or needed_pages >= total_pages:
                break
            needed_pages = min(total_pages, int(needed_pages * 1.2) + 1)

    items = [seen[i] for i in order[: args.limit]]
    items.sort(key=lambda x: x["id"])

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for item in items:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    cats = Counter(c for item in items for c in item["categories"])
    print(f"pages fetched: {len(fetched)}")
    print(f"rows written: {len(items)}")
    print(f"file bytes: {out.stat().st_size}")
    print("top 10 categories:")
    for cat, n in cats.most_common(10):
        print(f"  {cat}: {n}")


if __name__ == "__main__":
    main()
