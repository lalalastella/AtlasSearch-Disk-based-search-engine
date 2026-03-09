#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import json
import time
import heapq
import argparse
import math
from urllib.parse import urldefrag

# ---------- Stemming (Porter) ----------
def get_stemmer():
    try:
        from nltk.stem import PorterStemmer
    except ImportError as e:
        raise SystemExit(
            "Missing dependency."
        ) from e
    return PorterStemmer()

# ---------- Robust HTML parsing ----------
def extract_text_fields(html_content: str):
    """
    Returns (title_text, heading_text, bold_text, all_text).
    Must tolerate broken/missing HTML.
    """
    if not html_content:
        return "", "", "", ""

    # Try lxml 
    try:
        from lxml import html as lxml_html
        doc = lxml_html.fromstring(html_content)

        title_nodes = doc.xpath("//title")
        title_text = ""
        if title_nodes:
            title_text = " ".join([t.text_content() for t in title_nodes if t is not None])

        heading_nodes = doc.xpath("//h1|//h2|//h3")
        heading_text = ""
        if heading_nodes:
            heading_text = " ".join([h.text_content() for h in heading_nodes if h is not None])

        bold_nodes = doc.xpath("//b|//strong")
        bold_text = ""
        if bold_nodes:
            bold_text = " ".join([b.text_content() for b in bold_nodes if b is not None])

        all_text = doc.text_content() if doc is not None else ""

        return title_text, heading_text, bold_text, all_text

    except Exception:
        # Fallback: strip tags crudely, treat as plain text
        text = re.sub(r"<[^>]+>", " ", html_content)
        text = re.sub(r"\s+", " ", text).strip()
        return "", "", "", text

# ---------- Tokenization: alphanumeric sequences ----------
def iter_alnum_tokens(text: str):
    """
    Spec: tokens are all alphanumeric sequences.
    Implemented as maximal consecutive runs where char.isalnum() == True.
    """
    if not text:
        return
    buf = []
    for ch in text:
        if ch.isalnum():
            buf.append(ch)
        else:
            if buf:
                yield "".join(buf)
                buf.clear()
    if buf:
        yield "".join(buf)

def count_terms(text: str, stemmer):
    counts = {}
    tokens = []
    
    for raw in iter_alnum_tokens(text):
        term = raw.lower()
        term = stemmer.stem(term)
        if term:
            tokens.append(term)
            
    for term in tokens:
        counts[term] = counts.get(term, 0) + 1
        
    for i in range(len(tokens) - 1):
        bigram = f"{tokens[i]} {tokens[i+1]}"
        counts[bigram] = counts.get(bigram, 0) + 1
        
    return counts

# ---------- Progress display ----------
def render_progress_bar(done, total, width=32):
    if total <= 0:
        return "[" + ("#" * width) + "]"
    frac = done / total
    filled = int(frac * width)
    if filled >= width:
        filled = width
    return "[" + ("#" * filled) + ("-" * (width - filled)) + "]"

def print_progress(done_files, total_files, docs_indexed, flush_count, stage="index", force_newline=False):
    bar = render_progress_bar(done_files, total_files)
    pct = (done_files / total_files * 100.0) if total_files > 0 else 100.0
    msg = (
        f"\r{stage.upper():>5} {bar} "
        f"{done_files}/{total_files} ({pct:6.2f}%) | "
        f"Docs indexed: {docs_indexed} | "
        f"Flushes: {flush_count}"
    )
    # Print one-line updating progress
    print(msg, end="\n" if force_newline else "", flush=True)

# ---------- Partial index IO ----------
def write_partial_index(block_index, partial_path):
    """
    block_index: dict[str, list[list[int]]]
      posting = [doc_id, tf_total, tf_title, tf_heading, tf_bold]
    Writes sorted-by-term lines to partial_path.
    """
    os.makedirs(os.path.dirname(partial_path), exist_ok=True)
    term_count = 0
    posting_count = 0

    with open(partial_path, "w", encoding="utf-8") as f:
        terms = list(block_index.keys())
        terms.sort()
        for term in terms:
            postings = block_index[term]
            postings.sort(key=lambda p: p[0])  # sort by doc_id
            f.write(term)
            f.write("\t")
            f.write(json.dumps(postings, separators=(",", ":")))
            f.write("\n")
            term_count += 1
            posting_count += len(postings)

    return term_count, posting_count

def partial_reader(path):
    """
    Generator yielding (term, postings_list) from a sorted partial TSV.
    """
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            term, postings_json = line.split("\t", 1)
            postings = json.loads(postings_json)
            yield term, postings

def kway_merge_partials(partial_paths, final_index_path, offsets_path, merge_progress_every=5000):
    """
    K-way merge sorted partial files into one sorted final index.
    Prints merge progress periodically.
    """
    iters = [partial_reader(p) for p in partial_paths]
    heap = []

    # prime heap
    for i, it in enumerate(iters):
        try:
            term, postings = next(it)
            heapq.heappush(heap, (term, i, postings))
        except StopIteration:
            continue

    os.makedirs(os.path.dirname(final_index_path), exist_ok=True)
    offsets = {}
    unique_tokens = 0

    with open(final_index_path, "w", encoding="utf-8") as out:
        while heap:
            term, i, postings = heapq.heappop(heap)

            merged = postings

            # merge all same-term entries currently on heap
            while heap and heap[0][0] == term:
                _, j, postings_j = heapq.heappop(heap)
                merged.extend(postings_j)

                # advance iterator j
                try:
                    t2, p2 = next(iters[j])
                    heapq.heappush(heap, (t2, j, p2))
                except StopIteration:
                    pass

            # advance iterator i
            try:
                t2, p2 = next(iters[i])
                heapq.heappush(heap, (t2, i, p2))
            except StopIteration:
                pass

            merged.sort(key=lambda p: p[0])

            pos = out.tell()
            offsets[term] = pos
            
            out.write(term)
            out.write("\t")
            out.write(json.dumps(merged, separators=(",", ":")))
            out.write("\n")

            unique_tokens += 1
            if unique_tokens % merge_progress_every == 0:
                # newline so it doesn't fight with the carriage-return progress line
                print(f"\nMERGE  wrote unique terms: {unique_tokens}", flush=True)

    with open(offsets_path, "w", encoding="utf-8") as f:
        json.dump(offsets, f)

    return unique_tokens

# File collection
def collect_json_paths(corpus_root):
    """
    Pre-scan all .json files under corpus_root so we can show a true percentage progress bar.
    """
    paths = []
    for root, _, files in os.walk(corpus_root):
        files.sort()
        for name in files:
            if name.endswith(".json"):
                paths.append(os.path.join(root, name))
    return paths

# Indexer
def index_corpus(
    corpus_root,
    out_dir,
    flush_docs,
    max_postings,
    keep_partials,
    max_docs=None,
    progress_every=200
):
    stemmer = get_stemmer()

    os.makedirs(out_dir, exist_ok=True)
    partial_dir = os.path.join(out_dir, "partials")
    final_index_path = os.path.join(out_dir, "final_index.tsv")
    doc_table_path = os.path.join(out_dir, "doc_table.tsv")
    stats_path = os.path.join(out_dir, "stats.json")

    json_paths = collect_json_paths(corpus_root)
    total_files = len(json_paths)
    if total_files == 0:
        raise SystemExit(f"No .json files found under: {corpus_root}")

    block_index = {}
    partial_paths = []

    doc_id = 0
    docs_since_flush = 0
    approx_postings = 0
    flush_count = 0
    unreadable_json = 0
    skipped_no_url = 0
    
    # NEW: Counters for duplicates
    skipped_exact = 0
    skipped_near = 0

    import math
    import time
    import hashlib
    t0 = time.time()

    # NEW: Sets to track duplicate hashes
    exact_hashes = set()
    near_hashes = set()

    doc_table_f = open(doc_table_path, "w", encoding="utf-8")
    try:
        done_files = 0
        for path in json_paths:
            done_files += 1

            if max_docs is not None and doc_id >= max_docs:
                break

            if done_files == 1 or (done_files % progress_every == 0) or (done_files == total_files):
                print_progress(done_files, total_files, doc_id, flush_count, stage="index", force_newline=False)

            try:
                with open(path, "r", encoding="utf-8") as f:
                    obj = json.load(f)
            except Exception:
                unreadable_json += 1
                continue

            url = obj.get("url", "")
            if not url:
                skipped_no_url += 1
                continue

            url = urldefrag(url)[0]
            content = obj.get("content", "")

            # EXACT DUPLICATE DETECTION 
            content_bytes = content.encode('utf-8', errors='ignore')
            exact_hash = hashlib.md5(content_bytes).hexdigest()
            if exact_hash in exact_hashes:
                skipped_exact += 1
                continue
            exact_hashes.add(exact_hash)

            title_text, heading_text, bold_text, all_text = extract_text_fields(content)

            tf_total = count_terms(all_text, stemmer)
            tf_title = count_terms(title_text, stemmer)
            tf_heading = count_terms(heading_text, stemmer)
            tf_bold = count_terms(bold_text, stemmer)

            # NEAR DUPLICATE DETECTION
            # Filter out bigrams so the fingerprint is stable
            unigrams = {k: v for k, v in tf_total.items() if " " not in k}
            # Sort by highest frequency, take top 50 words
            top_50_terms = sorted(unigrams.items(), key=lambda x: (-x[1], x[0]))[:50]
            # Alphabetize the words to create a consistent string fingerprint
            fingerprint_str = ",".join(sorted([term for term, freq in top_50_terms]))
            near_hash = hashlib.md5(fingerprint_str.encode('utf-8')).hexdigest()
            
            # If the page doesn't have enough words, ignore near dup check 
            if len(unigrams) > 10:
                if near_hash in near_hashes:
                    skipped_near += 1
                    continue
                near_hashes.add(near_hash)

            current_id = doc_id
            doc_id += 1

            doc_length_sq = 0.0
            for term, c_total in tf_total.items():
                w_tf = 1.0 + math.log(c_total)
                doc_length_sq += (w_tf * w_tf)
            doc_length = math.sqrt(doc_length_sq)

            doc_table_f.write(str(current_id))
            doc_table_f.write("\t")
            doc_table_f.write(url)
            doc_table_f.write("\t")
            doc_table_f.write(f"{doc_length:.6f}")
            doc_table_f.write("\n")

            for term, c_total in tf_total.items():
                posting = [
                    current_id,
                    c_total,
                    tf_title.get(term, 0),
                    tf_heading.get(term, 0),
                    tf_bold.get(term, 0),
                ]

                if term not in block_index:
                    block_index[term] = [posting]
                else:
                    block_index[term].append(posting)

                approx_postings += 1

            docs_since_flush += 1

            if docs_since_flush >= flush_docs or approx_postings >= max_postings:
                flush_count += 1
                partial_path = os.path.join(partial_dir, f"partial_{flush_count:04d}.tsv")
                term_ct, post_ct = write_partial_index(block_index, partial_path)
                partial_paths.append(partial_path)

                print_progress(done_files, total_files, doc_id, flush_count, stage="index", force_newline=True)
                print(
                    f"FLUSH wrote {os.path.basename(partial_path)} | terms={term_ct:,} | postings={post_ct:,}",
                    flush=True
                )

                block_index.clear()
                docs_since_flush = 0
                approx_postings = 0

        print_progress(min(done_files, total_files), total_files, doc_id, flush_count, stage="index", force_newline=True)

        if block_index:
            flush_count += 1
            partial_path = os.path.join(partial_dir, f"partial_{flush_count:04d}.tsv")
            term_ct, post_ct = write_partial_index(block_index, partial_path)
            partial_paths.append(partial_path)

            print(
                f"FLUSH wrote {os.path.basename(partial_path)} | terms={term_ct:,} | postings={post_ct:,}",
                flush=True
            )
            block_index.clear()

    finally:
        doc_table_f.close()

    if flush_count < 3:
        raise SystemExit(
            f"Developer constraint not satisfied: partial offloads = {flush_count} (< 3).\n"
            f"Lower --flush-docs or --max-postings and rerun."
        )

    print("\nStarting k-way merge of partial indexes...", flush=True)
    
    offsets_path = os.path.join(out_dir, "term_offsets.json")
    unique_tokens = kway_merge_partials(partial_paths, final_index_path, offsets_path, merge_progress_every=5000)
    print(f"\nMERGE done. unique_terms={unique_tokens:,}", flush=True)

    def file_size(path_):
        return os.path.getsize(path_) if os.path.exists(path_) else 0

    final_size_bytes = file_size(final_index_path) + file_size(doc_table_path)
    elapsed = time.time() - t0

    stats = {
        "indexed_documents": doc_id,
        "unique_tokens": unique_tokens,
        "final_index_size_kb": round(final_size_bytes / 1024.0, 2),
        "partial_offloads": flush_count,
        "elapsed_seconds": round(elapsed, 2),
        "unreadable_json_files": unreadable_json,
        "skipped_no_url": skipped_no_url,
        "skipped_exact_duplicates": skipped_exact,
        "skipped_near_duplicates": skipped_near,
        "paths": {
            "doc_table": doc_table_path,
            "final_index": final_index_path,
            "partials_dir": partial_dir if keep_partials else None
        }
    }

    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)

    stats["final_index_size_kb"] = round(
        (final_size_bytes + file_size(stats_path)) / 1024.0, 2
    )
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)

    if not keep_partials:
        for p in partial_paths:
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            os.rmdir(partial_dir)
        except OSError:
            pass

    print("\nDONE. Stats:")
    print(json.dumps(stats, indent=2), flush=True)

def main():
    ap = argparse.ArgumentParser(description="M1 Indexer (Developer) - progress bar + partial offload + merge")
    ap.add_argument("--corpus", required=True, help="Root directory containing domain folders with .json pages")
    ap.add_argument("--out", default="index_out", help="Output directory")
    ap.add_argument("--flush-docs", type=int, default=5000, help="Flush partial index after N indexed documents")
    ap.add_argument("--max-postings", type=int, default=1200000, help="Flush if approx postings in memory exceeds this")
    ap.add_argument("--keep-partials", action="store_true", help="Keep partial index files on disk")
    ap.add_argument("--max-docs", type=int, default=None, help="Debug: limit number of indexed documents")
    ap.add_argument("--progress-every", type=int, default=200, help="Update progress bar every N scanned files")
    args = ap.parse_args()

    index_corpus(
        corpus_root=args.corpus,
        out_dir=args.out,
        flush_docs=args.flush_docs,
        max_postings=args.max_postings,
        keep_partials=args.keep_partials,
        max_docs=args.max_docs,
        progress_every=args.progress_every
    )

if __name__ == "__main__":
    main()
