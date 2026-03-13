# ICS Search Engine (Developer Track) — Milestone 3

This repository contains our final **on-disk search engine** for the ICS Search Engine assignment (Developer Track).

The project includes:

- **Indexer** for building an inverted index from the ICS corpus
- **Retrieval engine** for ranked query processing
- **GUI interface** using Tkinter
- **Web interface** using Flask

The implementation is designed to satisfy the **Developer** constraints:

- index stored on disk (no database)
- multiple partial-index offloads during indexing
- final merged on-disk inverted index
- retrieval reads postings from disk on demand instead of loading the full inverted index into memory

---

## Features

### Core requirements
- Tokenization using **all alphanumeric sequences**
- **Lowercasing**
- **Porter stemming**
- **No stopword removal**
- Importance boosts for:
  - `<title>`
  - `<h1>`, `<h2>`, `<h3>`
  - `<b>`, `<strong>`
- Ranked retrieval with **tf-idf-based scoring**

### Additional improvements / bonus features
- Exact duplicate elimination
- Near-duplicate elimination
- 2-gram indexing
- Word position indexing for proximity scoring
- Anchor text indexing
- PageRank integration
- Local GUI search interface
- Local Web search interface

---

## Project Structure

```text
.
├── indexer.py
├── retrieval.py
├── gui.py
├── web_app.py
├── README.md
└── index_out/                # generated after indexing
    ├── final_index.tsv
    ├── doc_table.tsv
    ├── stats.json
    ├── term_offsets.json
    └── partials/
```

---

## Requirements

- Python 3.10+
- `lxml`
- `nltk`
- `flask`

Install dependencies:

```bash
pip install lxml nltk flask
```

No additional NLTK corpus download is required for `PorterStemmer`.

---

## Input Corpus Format

The indexer expects a corpus root directory containing domain folders, each with JSON pages:

```text
ROOT/
  domain_a/
    xxx.json
    yyy.json
  domain_b/
    zzz.json
```

Each JSON file should contain:

- `url`
- `content`
- `encoding`

Example:

```json
{
  "url": "https://www.ics.uci.edu/example",
  "content": "<html>...</html>",
  "encoding": "utf-8"
}
```

---

## How to Build the Index

Run:

```bash
python indexer.py --corpus /path/to/developer_corpus --out index_out --keep-partials
```

### Useful options

```bash
--flush-docs N
```
Flush partial index after indexing `N` documents.

```bash
--max-postings M
```
Flush partial index when approximate in-memory postings exceed `M`.

```bash
--keep-partials
```
Keep partial index files on disk. This is recommended for demo / TA verification.

```bash
--max-docs X
```
Debug mode: only index the first `X` documents.

```bash
--progress-every K
```
Update terminal progress every `K` scanned files.

### Example

```bash
python indexer.py \
  --corpus /path/to/developer_corpus \
  --out index_out \
  --keep-partials \
  --flush-docs 2000 \
  --progress-every 100
```

---

## Files Generated After Indexing

### `final_index.tsv`
The merged on-disk inverted index.

### `doc_table.tsv`
Maps each `doc_id` to:
- URL
- document length
- PageRank score

### `stats.json`
Contains indexing statistics such as:
- indexed document count
- unique token count
- final index size
- partial offload count
- elapsed time
- duplicate skip counts

### `partials/`
Contains partial index files generated during indexing.

### `term_offsets.json`
Stores term offsets created during merge.

---

## How to Run Search (Console)

Run:

```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv
```

Then type queries at the prompt.

Example queries:

```text
machine learning
information retrieval
master of software engineering
cristina lopes
ACM
```

---

## How to Run Search in Batch Mode

```bash
python retrieval.py \
  --index index_out/final_index.tsv \
  --docs index_out/doc_table.tsv \
  --queries "machine learning" "information retrieval" "ACM"
```

---

## Boolean-only Mode

To disable ranking and use strict boolean AND behavior:

```bash
python retrieval.py \
  --index index_out/final_index.tsv \
  --docs index_out/doc_table.tsv \
  --boolean-only
```

---

## How to Run the GUI

Make sure `index_out/` exists in the same directory as the Python files, then run:

```bash
python gui.py
```

The GUI will open a local search window where you can:
- type a query
- press Enter or click Search
- view the top ranked URLs and scores

---

## How to Run the Web Interface

Make sure `index_out/` exists in the same directory, then run:

```bash
python web_app.py
```

Then open the local address shown in the terminal, typically:

```text
http://127.0.0.1:5000/
```

The web interface supports:
- query input
- ranked results
- result count
- query latency display

---

## Retrieval Design Summary

At startup, the retrieval system:

1. loads a lightweight lexicon of term byte offsets from `final_index.tsv`
2. loads `doc_table.tsv`
3. does **not** load the full inverted index into memory

At query time, it:

1. tokenizes and stems the query
2. loads postings only for the needed terms
3. intersects unigram posting lists
4. applies tf-idf-based scoring
5. boosts important fields
6. uses proximity / bigrams / PageRank when available
7. returns the top ranked URLs

---

## Notes for Demo / TA Review

Recommended demo flow:

1. Show repository structure
2. Explain `indexer.py`:
   - tokenization
   - stemming
   - field weighting
   - duplicate detection
   - partial offloads
   - final merge
3. Explain `retrieval.py`:
   - on-disk posting access
   - lexicon offsets
   - boolean AND candidate generation
   - ranking formula
   - PageRank / proximity / bigram integration
4. Show `stats.json`
5. Show partial index files in `partials/`
6. Run several queries live in console / GUI / web interface

---

## Troubleshooting

### `FileNotFoundError: Index file not found`
Build the index first:

```bash
python indexer.py --corpus /path/to/corpus --out index_out --keep-partials
```

### `FileNotFoundError: Doc table not found`
Make sure `doc_table.tsv` exists under `index_out/`.

### GUI or Web app starts but shows no results
Check that:
- `index_out/final_index.tsv` exists
- `index_out/doc_table.tsv` exists
- the files are located relative to the scripts exactly as expected

### Missing dependency
Install required packages:

```bash
pip install lxml nltk flask
```

---

## Summary

This project implements a disk-based search engine from scratch for the ICS corpus, including:

- indexing
- ranked retrieval
- duplicate handling
- n-grams
- positions
- anchor text
- PageRank
- GUI / Web search interfaces

It is designed for the Developer Track with attention to:
- disk-based indexing
- multiple partial offloads
- low-memory retrieval
- practical search quality improvements