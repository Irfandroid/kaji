# Dataset provenance

- **Dataset:** `gfissore/arxiv-abstracts-2021` (HuggingFace)
- **Page:** https://huggingface.co/datasets/gfissore/arxiv-abstracts-2021
- **License:** CC0-1.0, per the dataset card (`license: cc0-1.0` in the HuggingFace API `cardData` for this dataset, checked 2026-12-28).
- **Access:** datasets-server rows API, no token:
  `GET https://datasets-server.huggingface.co/rows?dataset=gfissore%2Farxiv-abstracts-2021&config=default&split=train&offset=<off>&length=100`
- **Corpus size:** 1,999,486 rows (config `default`, split `train`).
- **Snapshot:** `data/arxiv_sample.jsonl`, 1,500 rows, 1,885,239 bytes.

## How the sample was drawn

Deterministic, evenly spaced page sampling via `scripts/fetch_dataset.py`:

- Page size 100 rows. Pages are chosen evenly across the full corpus:
  `page_index = floor(i * total_pages / needed_pages)`, so sampled offsets span
  the whole 1,999,486-row range rather than one region.
- Starts with 15 pages for `--limit 1500`; if rows are dropped by validation it
  widens the page set and refetches. 33 pages were fetched in total.
- Rows dropped: empty title, empty id, abstract shorter than 80 characters.
- Whitespace collapsed in `title`, `abstract`, `authors`, `doi`, `journal_ref`,
  `comments`; deduplicated by `id`.
- Output: one JSON object per line, keys `id, title, abstract, authors,
  categories, doi, journal_ref, comments`, sorted ascending by `id`.
