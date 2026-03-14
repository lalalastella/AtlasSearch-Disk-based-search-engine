# ICS Search Engine (Developer Track) — Final M3 Version

This repository contains our final **disk-based search engine** for the ICS Search Engine assignment.

Our final system includes:

- an **indexer** that builds an on-disk inverted index from the corpus
- a **retrieval engine** that performs Boolean AND candidate generation with ranked results
- a **Tkinter GUI** for local desktop search demos
- a **Flask web interface** for browser-based demos

The implementation is designed around the **Developer Track** constraints:

- the index is stored on disk
- indexing uses **multiple partial offloads** instead of holding the full index in memory
- the final index is merged into a single on-disk file
- retrieval reads postings **on demand via byte offsets** rather than loading the full inverted index into RAM

---

## Final Ranking Design

The final ranking path in this version is intentionally fixed to:

**TF-IDF + field-aware boosts + proximity bonus + PageRank**

We intentionally expose only the **PageRank-enhanced** mode in the final GUI/web experience so the bonus implementation maps cleanly to the rubric.

---

## Features

### Core requirements
- tokenization using **all alphanumeric sequences**
- **lowercasing**
- **Porter stemming**
- **no stopword removal**
- field-aware boosting for:
  - `<title>`
  - `<h1>`, `<h2>`, `<h3>`
  - `<b>`, `<strong>`
- ranked retrieval with **tf-idf-based scoring**

### Additional improvements / bonus features
- exact duplicate elimination
- near-duplicate elimination
- 2-gram indexing
- word position indexing for proximity scoring
- anchor text indexing
- PageRank integration
- local GUI search interface
- local web search interface

---

## Repository Structure

```text
.
├── indexer.py
├── retrieval.py
├── gui.py
├── web_app.py
├── README.md
└── index_out/                     # generated after indexing
    ├── final_index.tsv
    ├── doc_table.tsv
    ├── stats.json
    ├── term_offsets.json
    ├── link_graph.json
    └── partials/
```

---

## Dependencies

- Python 3.10+
- `lxml`
- `nltk`
- `flask`

Install them with:

```bash
pip install lxml nltk flask
```

No extra NLTK downloads are required for `PorterStemmer`.

---

## Expected Corpus Format

The indexer expects a corpus root directory that contains domain folders, each with JSON files.

Example:

```text
ROOT/
  domain_a/
    page1.json
    page2.json
  domain_b/
    page3.json
```

Each JSON file should contain at least:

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
Flush a partial index after indexing `N` documents.

```bash
--max-postings M
```
Flush a partial index when the approximate number of postings in memory exceeds `M`.

```bash
--keep-partials
```
Keep partial index files on disk. This is useful for demo and TA inspection.

```bash
--max-docs X
```
Debug mode: only index the first `X` documents.

```bash
--progress-every K
```
Update the terminal progress display every `K` scanned files.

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

## Output Files After Indexing

### `final_index.tsv`
The final merged inverted index. Each line stores one term and its postings list.

### `doc_table.tsv`
Document metadata table containing:
- `doc_id`
- URL
- document length
- PageRank score

### `stats.json`
Summary statistics such as:
- number of indexed documents
- number of unique tokens
- final index size
- number of partial offloads
- total indexing time
- duplicate elimination counts

### `term_offsets.json`
Byte offsets recorded during final merge.

### `link_graph.json`
Internal link graph used to derive PageRank-related information.

### `partials/`
Intermediate partial indexes created during offloading.

---

## How Retrieval Works

At startup, the retrieval engine:

1. scans `final_index.tsv`
2. builds an in-memory **lexicon of byte offsets only**
3. loads `doc_table.tsv`
4. does **not** load the full inverted index into memory

At query time, it:

1. tokenizes and stems the query
2. loads only the postings needed for the query terms
3. intersects unigram postings with **Boolean AND semantics**
4. ranks the candidates with:
   - tf-idf
   - field boosts
   - document length normalization
   - proximity bonus
   - PageRank bonus

---

## Run Search in the Terminal

Run:

```bash
python retrieval.py --index index_out/final_index.tsv --docs index_out/doc_table.tsv
```

Then type queries in the prompt.

Example queries:

```text
machine learning
information retrieval
master of software engineering
cristina lopes
ACM
```

---

## Run Search in Batch Mode

```bash
python retrieval.py \
  --index index_out/final_index.tsv \
  --docs index_out/doc_table.tsv \
  --queries "machine learning" "information retrieval" "ACM"
```

---

## Run Boolean-only Mode

To disable ranking and keep only Boolean AND retrieval:

```bash
python retrieval.py \
  --index index_out/final_index.tsv \
  --docs index_out/doc_table.tsv \
  --boolean-only
```

---

## Run the GUI

Make sure `index_out/` exists in the same directory as the Python files, then run:

```bash
python gui.py
```

The GUI supports:
- typing a query
- pressing Enter or clicking **Search**
- seeing top ranked URLs and scores
- seeing result count and query latency

---

## Run the Web Interface

Make sure `index_out/` exists in the same directory, then run:

```bash
python web_app.py
```

Then open the local address shown in the terminal, typically:

```text
http://127.0.0.1:8080/
```

The web interface shows:
- the query box
- result count
- latency
- the fixed ranking label: **TF-IDF + PageRank**
- top ranked URLs and scores

---

## Suggested Demo Flow

A clean TA/demo walkthrough is:

1. show the repository structure
2. explain `indexer.py`
   - tokenization
   - stemming
   - field extraction
   - duplicate handling
   - partial offloads
   - final merge
3. explain `retrieval.py`
   - byte-offset lexicon
   - disk-backed postings reads
   - Boolean AND candidate generation
   - tf-idf scoring
   - field boosts
   - proximity bonus
   - PageRank bonus
4. show `stats.json`
5. show the `partials/` directory if needed
6. run several queries in terminal / GUI / web

---

## Notes for Question Answering During Demo

If the TA asks what the final ranking is, the shortest accurate answer is:

> We use Boolean AND to generate candidates, then rank with tf-idf, field-aware boosts, proximity, and PageRank.

If the TA asks how the system remains disk-based, the shortest accurate answer is:

> We only keep a term-to-byte-offset lexicon in memory. The postings themselves stay on disk and are loaded on demand.

If the TA asks why partial indexes exist, the shortest accurate answer is:

> Partial indexes keep indexing memory bounded, and then we merge them into one final sorted index.

---

## Troubleshooting

### `Index file not found`
Build the index first:

```bash
python indexer.py --corpus /path/to/corpus --out index_out --keep-partials
```

### `Doc table not found`
Make sure `doc_table.tsv` exists inside `index_out/`.

### GUI or web app opens but shows no results
Check that:
- `index_out/final_index.tsv` exists
- `index_out/doc_table.tsv` exists
- the files are placed relative to the scripts exactly as expected

### Missing dependency
Install required packages:

```bash
pip install lxml nltk flask
```

---

## Summary

This project implements a full disk-based search engine for the ICS corpus, including:

- indexing
- ranked retrieval
- duplicate handling
- 2-grams
- positions / proximity
- anchor text
- PageRank
- GUI and web interfaces

The final version is tuned for a clear Developer Track demo:
- partial offloads during indexing
- final merged on-disk inverted index
- on-demand postings reads
- one clean final PageRank-enhanced ranking path
