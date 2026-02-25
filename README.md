# ICS Search Engine Assignment (Developer Track)
## Milestone 1 + Milestone 2 README

This repository contains an **on-disk search engine pipeline** for the ICS Search Engine assignment:

- **Milestone 1 (M1): Index Construction** via `indexer.py`
- **Milestone 2 (M2): Retrieval / Query Processing** via `retrieval.py` *(renamed from `search_m2.py`)*

The implementation is designed for the **Developer** option:
- builds an inverted index on disk (not in a database),
- performs **multiple partial-index offloads** during indexing,
- reads postings from disk on demand during retrieval (instead of loading the full inverted index into memory).

---

## Project Overview

### `indexer.py` (Milestone 1)
Builds an **on-disk inverted index** from a corpus of JSON web pages organized by domain folders (e.g., `xtune_ics_uci_edu/`, `www-db_ics_uci_edu/`).

Key features:
1. Streaming parse of JSON files under a corpus root
2. Robust HTML text extraction (tolerates broken or missing HTML)
3. Tokenization into **alphanumeric sequences**
4. Lowercasing + **Porter stemming**
5. In-memory block accumulation of inverted index data
6. **Partial index offload (flush) to disk** multiple times (≥ 3)
7. **K-way merge** of partial indexes into one final on-disk index
8. Progress bar in terminal
9. `stats.json` output for required analytics

### `retrieval.py` (Milestone 2)
Implements a **console-based search interface** over the M1 index.

Key features:
1. Query normalization that matches indexing (alphanumeric tokenization + lowercase + Porter stemming)
2. **Boolean AND retrieval** (minimum M2 behavior)
3. Optional **tf-idf ranking** (plus title/heading/bold boosts if present in postings)
4. Reads postings from disk on demand using byte offsets (does **not** load full inverted index)
5. Prints top-k URLs with query latency
6. Includes an `--m2-demo` mode for running common milestone test queries

---

## Input Corpus Layout

The indexer expects a corpus root directory with one or more domain folders, each containing `.json` files:

```text
ROOT/
  xtune_ics_uci_edu/
    da5aff1b5ca2bad6....json
    ...
  www-db_ics_uci_edu/
    0a1b2c3d....json
    ...
  ...
```

Each JSON page is expected to include at least:
- `url`
- `content`
- `encoding`

The indexer removes any URL fragment (`#...`) before storing the URL in the doc table.

---

## Tokenization / Normalization Rules (Used in M1 and M2)

Both indexing and retrieval follow the same normalization pipeline:

- **Token definition:** maximal consecutive **alphanumeric** sequences
- **Case normalization:** lowercase
- **Stemming:** Porter stemmer (NLTK)
- **No stopword removal**

This keeps indexing and querying consistent.

---

## M1 Index Construction Details (`indexer.py`)

### Text Fields Extracted
For each page, the indexer extracts:
- `<title>`
- headings: `<h1>`, `<h2>`, `<h3>`
- bold text: `<b>`, `<strong>`
- full page text

These are used to build postings with forward-compatible field counts.

### Posting Format (Forward-Compatible)
Each posting is stored as:

```text
[doc_id, tf_total, tf_title, tf_heading, tf_bold]
```

- `tf_total`: total term frequency in page text
- `tf_title`, `tf_heading`, `tf_bold`: frequency in important regions

> M1 only requires term frequency, but storing field-specific counts makes later ranking easier without re-indexing.

### Partial Index Offload (Flush)
The indexer uses a block-based approach:

```text
term -> list of postings
```

When the in-memory block reaches a threshold (document count or approximate posting count), it:
1. sorts terms lexicographically,
2. sorts postings by `doc_id`,
3. writes a `partial_XXXX.tsv`,
4. clears the in-memory block.

This ensures the entire inverted index is not kept in RAM and supports the Developer requirement of multiple offloads.

### K-way Merge
After all partials are written, `indexer.py` merges them into one final sorted index file:
- all partial files are term-sorted,
- same-term postings are merged and sorted by `doc_id`,
- final output is `final_index.tsv`.

---

## M2 Retrieval Details (`retrieval.py`)

### Startup Strategy
`retrieval.py` **does not load the entire inverted index into memory**.

Instead, on startup it:
- scans `final_index.tsv` once,
- builds a small **lexicon of byte offsets** (`term -> (byte_offset, byte_length)`),
- loads `doc_table.tsv` (`doc_id -> URL`),
- reads postings from disk **only for query terms**.

This keeps memory usage lower while still enabling fast lookup.

### Retrieval Behavior
By default, `retrieval.py` supports:
- **AND semantics** across all query terms
- optional **tf-idf ranking** of matched documents
- top-k result display (default 5)

For strict minimum M2 behavior (boolean only, no ranking):
```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv --boolean-only
```

### Ranking (Optional but Included)
If field counts are present in postings, `retrieval.py` can boost:
- title matches
- heading matches
- bold matches

This improves relevance and is useful for later milestones.

---

## Output Files (Generated by M1)

Running `indexer.py` creates an output directory (default `index_out/`):

```text
index_out/
  doc_table.tsv
  final_index.tsv
  stats.json
  partials/
    partial_0001.tsv
    partial_0002.tsv
    ...
```

### `doc_table.tsv`
Tab-separated mapping:
```text
doc_id<TAB>url
```

### `partials/partial_XXXX.tsv`
Each line:
```text
term<TAB>[ [doc_id, tf_total, tf_title, tf_heading, tf_bold], ... ]
```

### `final_index.tsv`
Same format as partials, but fully merged into one sorted index file.

### `stats.json`
Contains analytics and metadata such as:
- `indexed_documents`
- `unique_tokens`
- `final_index_size_kb`
- `partial_offloads`
- timing and error counters

---

## Installation

Install dependencies:
```bash
pip install lxml nltk
```

Notes:
- `lxml` is used for robust HTML parsing
- NLTK PorterStemmer does **not** require extra corpus downloads

---

## How to Run (M1)

### Build the Index
```bash
python indexer.py --corpus /path/to/ROOT --out index_out --keep-partials
```

Recommended:
- `--keep-partials` so TAs can verify multiple partial offloads.

### Useful M1 Parameters
- `--flush-docs N` — flush after N indexed documents (default: 5000)
- `--max-postings M` — flush when approximate in-memory postings exceed M (default: 1,200,000)
- `--progress-every K` — update terminal progress bar every K scanned files (default: 200)
- `--max-docs X` — debug mode: index only first X documents

Example:
```bash
python indexer.py --corpus /path/to/ROOT --out index_out --keep-partials --flush-docs 2000 --progress-every 100
```

---

## How to Run (M2)

### Interactive Console Search
```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv
```

Example queries:
```text
search> machine learning
search> ACM
search> master of software engineering
```

### Demo Mode (Common M2 Queries)
```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv --m2-demo
```

### Non-Interactive Batch Queries
```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv --queries "cristina lopes" "machine learning" "ACM"
```

### Top-k and Ranking Controls
```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv --top-k 5
```

Optional weighting (when using ranking mode):
```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv --title-weight 3.0 --heading-weight 2.0 --bold-weight 1.5
```

---

## Progress and Logging

### `indexer.py`
Shows a terminal progress bar:
- `INDEX [####-----] done/total (%) | Docs indexed: ... | Flushes: ...`

Also prints:
- flush events (`partial_XXXX.tsv`)
- merge progress (unique terms written)

### `retrieval.py`
Prints startup logs:
- lexicon entries loaded (offsets only)
- doc table size
- ranking mode

Each query prints:
- normalized query terms
- number of AND matches
- elapsed time (ms)
- top-k URLs (with scores unless `--boolean-only`)

---

## Troubleshooting

### M1: “partial offloads < 3”
Lower `--flush-docs` or `--max-postings`, then rerun:
```bash
python indexer.py --corpus /path/to/ROOT --out index_out --keep-partials --flush-docs 1500
```

### M1: Progress seems slow
HTML parsing and stemming are CPU-heavy. Lower `--progress-every` to print updates more frequently.

### M1: JSON decode errors
Unreadable JSON files are counted in `stats.json` as `unreadable_json_files`.

### M2: No results for a query
Possible causes:
- query terms are not present after stemming/normalization,
- AND semantics are too strict (all terms must appear),
- index was built from a partial/debug corpus (`--max-docs`).

### M2: Wrong file name in commands
This README assumes the retrieval script is named:
```text
retrieval.py
```

If your file has a different name, update the commands accordingly.

---

## License / Academic Integrity

Use this code in accordance with your course’s collaboration and academic integrity policies.
