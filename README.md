# Milestone 1 — Index Construction (Developer)

This repository contains a **Milestone 1 (M1)** indexer for the ICS Search Engine assignment.  
It builds an **on-disk inverted index** from a corpus of JSON web pages organized by domain folders (e.g., `xtune_ics_uci_edu/`, `www-db_ics_uci_edu/`).

M1 focuses on **index construction** only: generating an inverted index with **term frequency (tf)** per document, writing it to disk, and reporting required corpus/index analytics.

---

## What `indexer.py` Does

`indexer.py` implements a **block-based (SPIMI-style)** inverted index builder with:

1. **Streaming parsing** of JSON pages under a corpus root directory  
2. **Robust HTML-to-text extraction** (tolerates broken or missing HTML)
3. **Tokenization** into **alphanumeric sequences**
4. **Lowercasing + Porter stemming**
5. **In-memory block accumulation** of an inverted index
6. **Partial index offloading (flush) to disk** multiple times (≥ 3)
7. **K-way merge** of partial indexes into a single final index file
8. Outputs a `stats.json` containing required M1 analytics

It also prints a **terminal progress bar** while indexing so you can tell it is actively running.

---

## Input Corpus Layout

The indexer expects a corpus root directory containing one or more domain folders, each holding many `.json` files:

```
ROOT/
  xtune_ics_uci_edu/
    da5aff1b5ca2bad6....json
    ...
  www-db_ics_uci_edu/
    0a1b2c3d....json
    ...
  ...
```

Each JSON page should include:
- `url`: page URL (the indexer removes any `#fragment`)
- `content`: HTML (or plain text)
- `encoding`: informational; the indexer reads JSON as UTF-8

---

## Indexing Algorithm (High Level)

### 1) Text Extraction (Robust to Bad HTML)
We extract multiple text fields from each page:
- `<title>`
- headings: `<h1>`, `<h2>`, `<h3>`
- bold text: `<b>`, `<strong>`
- full page text

We try to parse HTML using `lxml` (tolerant and fast). If parsing fails, we fall back to a safe tag-stripping method and treat the result as plain text.

### 2) Tokenization + Stemming
For each text field:
- tokens are **maximal consecutive alphanumeric sequences** (letters/digits)
- tokens are **lowercased**
- tokens are **Porter-stemmed** (NLTK PorterStemmer)

**No stopword removal** is performed.

### 3) Posting Structure (M1 + Forward-Compatible)
For each term in a document we write one posting:

```
[doc_id, tf_total, tf_title, tf_heading, tf_bold]
```

- `tf_total` is the total term frequency in the full page text
- the other `tf_*` fields count occurrences in specific “important” regions

M1 only *requires* term frequency, but storing region-specific tf makes later ranking/boosting straightforward without re-indexing.

### 4) Partial Index Offload (Flush)
We maintain an in-memory map:

```
term -> list of postings
```

When a memory threshold is reached (by document count or approximate postings count), we:
- sort terms lexicographically
- sort postings by `doc_id`
- write a **sorted partial index** file to disk
- clear the in-memory block and continue

This ensures we **do not keep the entire inverted index in memory**, and the builder performs **at least 3 offloads** (required for Developer mode).

### 5) K-way Merge
After all partial indexes are written, we merge them with a standard **k-way merge**:
- all partial files are already sorted by term
- for the same term appearing in multiple partials, we concatenate postings and sort by `doc_id`
- output is one final sorted inverted index file

---

## Output Files

Running the indexer creates an output directory (default `index_out/`):

```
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
Tab-separated mapping from `doc_id` to URL:

```
doc_id <TAB> url
```

### `partials/partial_XXXX.tsv`
Each partial file is sorted by term. Each line:

```
term<TAB>[ [doc_id, tf_total, tf_title, tf_heading, tf_bold], ... ]
```

The postings list is stored as compact JSON on the same line.

### `final_index.tsv`
Same format as partials, but fully merged into one sorted file:

```
term<TAB>[ [doc_id, tf_total, tf_title, tf_heading, tf_bold], ... ]
```

### `stats.json`
Contains M1 analytics and build metadata:
- `indexed_documents`: number of pages indexed
- `unique_tokens`: number of unique terms (lines in `final_index.tsv`)
- `final_index_size_kb`: size of final artifacts (index + doc table + stats)
- `partial_offloads`: number of partial flushes (must be ≥ 3)
- plus some counters for unreadable JSON files, missing URLs, and timing

---

## How to Run

### Install Dependencies
```bash
pip install lxml nltk
```

NLTK PorterStemmer does not require additional corpora downloads.

### Run Indexer
```bash
python indexer.py --corpus /path/to/ROOT --out index_out --keep-partials
```

Recommended flags:
- `--keep-partials` keeps intermediate partial files so TAs can verify multiple offloads.

### Useful Parameters
- `--flush-docs N`  
  Flush every N indexed documents (default 5000). Lower this if you want more frequent offloads.
- `--max-postings M`  
  Flush when approximate in-memory posting count exceeds M (default 1,200,000).
- `--progress-every K`  
  Update the progress bar every K scanned files (default 200).
- `--max-docs X`  
  Debug mode: index only the first X documents.

Example:
```bash
python indexer.py --corpus /path/to/ROOT --out index_out --keep-partials --flush-docs 2000 --progress-every 100
```

---

## Progress Bar Behavior

The indexer performs an initial scan to count total `.json` files, then prints a one-line progress bar:

- `INDEX [####-----] done/total (%) | Docs indexed: ... | Flushes: ...`

During flush it prints a separate line, e.g.:
- `FLUSH wrote partial_0003.tsv | terms=... | postings=...`

During merge it prints a periodic counter of unique terms written.

This avoids ambiguity between “stuck” and “actively processing”.

---

## Notes on Correctness and Performance

- The design supports large corpora by ensuring the inverted index is not kept fully in RAM.
- Partial files are sorted by term and can be merged deterministically.
- The on-disk format is human-inspectable and easy to grade/debug.
- For later milestones, the stored per-field term frequencies enable scoring with “important word” boosts.

---

## Troubleshooting

### “Developer constraint not satisfied: partial offloads < 3”
Lower `--flush-docs` or `--max-postings` and rerun, e.g.:
```bash
python indexer.py --corpus /path/to/ROOT --out index_out --keep-partials --flush-docs 1500
```

### It’s slow / progress seems to update slowly
HTML parsing and stemming are CPU-heavy. The progress bar updates every `--progress-every` files; lower this value for more frequent updates.

### JSON decode errors
Unreadable JSON files are counted in `stats.json` under `unreadable_json_files`.

---

## License / Academic Integrity
Use this code consistent with your course’s collaboration and academic integrity policies.
