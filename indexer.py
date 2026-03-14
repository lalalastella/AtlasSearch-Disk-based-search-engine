#!/usr/bin/env python3
"""Build the on-disk inverted index for the ICS search engine.

This file is the indexing side of the project. Its main responsibilities are:
1. Walk the JSON corpus.
2. Extract text from HTML pages.
3. Tokenize and stem terms according to the spec.
4. Build postings lists with field information and positions.
5. Offload partial indexes to disk to keep memory usage bounded.
6. Merge all partial indexes into one final on-disk index.
7. Compute and store document metadata such as document length and PageRank.

The comments in this file are intentionally detailed so the team can use them
as speaking notes during the TA demo.
"""

import os
import re
import json
import time
import heapq
import argparse
import math
from urllib.parse import urldefrag


# ---------------------------------------------------------------------------
# Text processing helpers
# ---------------------------------------------------------------------------
def get_stemmer():
    """Create the Porter stemmer used by both indexing and retrieval.

    Porter stemming is required by the project spec. We construct it lazily so
    the script fails with a clean message if nltk is missing.
    """
    try:
        from nltk.stem import PorterStemmer
    except ImportError as e:
        raise SystemExit("Missing dependency.") from e
    return PorterStemmer()


# Extract important HTML tags.
def extract_text_fields(html_content: str):
    """Extract the text used for indexing from one HTML page.

    Returns a tuple of:
        (title_text, heading_text, bold_text, all_text)

    Why split the page into fields?
    - title/heading/bold terms get extra weight later during ranking.
    - all_text provides the main body text for the standard inverted index.

    The function must tolerate missing or malformed HTML, so it first tries
    lxml and then falls back to a regex-based text strip if parsing fails.
    """
    if not html_content:
        return "", "", "", ""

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

        # all_text is the main body text used to build the standard postings.
        all_text = doc.text_content() if doc is not None else ""
        return title_text, heading_text, bold_text, all_text

    except Exception:
        # Fallback: remove HTML tags and normalize whitespace.
        text = re.sub(r"<[^>]+>", " ", html_content)
        text = re.sub(r"\s+", " ", text).strip()
        return "", "", "", text


# Spec tokenization: every maximal alphanumeric run becomes one token.
def iter_alnum_tokens(text: str):
    """Yield tokens that match the project's tokenization rule.

    Instead of a regex tokenizer, this function scans the string character by
    character so the behavior is easy to explain: consecutive alphanumeric
    characters form one token, and every non-alphanumeric character acts as a
    boundary.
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


# Count unigrams and bigrams frequencies.
def count_terms(text: str, stemmer):
    """Count stemmed unigram and bigram frequencies for a text region.

    We reuse this helper for title/heading/bold fields so we can later store how
    many times each term appeared inside important HTML regions.
    """
    counts = {}
    tokens = []

    for raw in iter_alnum_tokens(text):
        term = stemmer.stem(raw.lower())
        if term:
            tokens.append(term)

    for term in tokens:
        counts[term] = counts.get(term, 0) + 1

    for i in range(len(tokens) - 1):
        bigram = f"{tokens[i]} {tokens[i + 1]}"
        counts[bigram] = counts.get(bigram, 0) + 1

    return counts


# Record word positions for proximity scoring during retrieval.
def get_terms_and_positions(text: str, stemmer):
    """Return a mapping term -> positions list.

    Positions are stored for two reasons:
    - they let us know the true tf of a term quickly via len(position_list)
    - they support proximity-based ranking bonuses in retrieval

    This implementation stores both unigrams and adjacent bigrams.
    """
    positions = {}
    tokens = []

    for raw in iter_alnum_tokens(text):
        term = stemmer.stem(raw.lower())
        if term:
            tokens.append(term)

    for i, term in enumerate(tokens):
        positions.setdefault(term, []).append(i)

    for i in range(len(tokens) - 1):
        bigram = f"{tokens[i]} {tokens[i + 1]}"
        positions.setdefault(bigram, []).append(i)

    return positions


# ---------------------------------------------------------------------------
# Progress-bar helpers
# ---------------------------------------------------------------------------
def render_progress_bar(done, total, width=32):
    """Render a simple terminal progress bar for indexing/merge status."""
    if total <= 0:
        return "[" + ("#" * width) + "]"
    frac = done / total
    filled = int(frac * width)
    if filled >= width:
        filled = width
    return "[" + ("#" * filled) + ("-" * (width - filled)) + "]"


def print_progress(done_files, total_files, docs_indexed, flush_count, stage="index", force_newline=False):
    """Print one updating terminal line with corpus progress information."""
    bar = render_progress_bar(done_files, total_files)
    pct = (done_files / total_files * 100.0) if total_files > 0 else 100.0
    msg = (
        f"\r{stage.upper():>5} {bar} "
        f"{done_files}/{total_files} ({pct:6.2f}%) | "
        f"Docs indexed: {docs_indexed} | "
        f"Flushes: {flush_count}"
    )
    print(msg, end="\n" if force_newline else "", flush=True)


# ---------------------------------------------------------------------------
# Partial-index writing and final merge
# ---------------------------------------------------------------------------
def write_partial_index(block_index, partial_path):
    """Write the current in-memory block index to one sorted partial file.

    Posting schema:
        [doc_id, tf_total, tf_title, tf_heading, tf_bold, positions]

    Why partial indexes?
    The Developer track expects the index to live on disk and also expects the
    implementation to avoid holding the entire inverted index in memory.
    """
    os.makedirs(os.path.dirname(partial_path), exist_ok=True)
    term_count = 0
    posting_count = 0

    with open(partial_path, "w", encoding="utf-8") as f:
        terms = sorted(block_index.keys())
        for term in terms:
            postings = block_index[term]
            postings.sort(key=lambda p: p[0])
            f.write(term)
            f.write("\t")
            f.write(json.dumps(postings, separators=(",", ":")))
            f.write("\n")
            term_count += 1
            posting_count += len(postings)

    return term_count, posting_count


def partial_reader(path):
    """Yield one (term, postings) pair at a time from a sorted partial file."""
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            term, postings_json = line.split("\t", 1)
            postings = json.loads(postings_json)
            yield term, postings


# Use a min-heap to merge all sorted partial indexes.
def kway_merge_partials(partial_paths, final_index_path, offsets_path, merge_progress_every=5000):
    """Perform a k-way merge over all partial index files.

    Because each partial file is individually sorted by term, we can merge them
    efficiently with a heap and write one globally sorted `final_index.tsv`.

    We also record the byte offset of each term. Retrieval later uses these
    offsets to seek directly to postings on disk without loading the whole index.
    """
    iters = [partial_reader(p) for p in partial_paths]
    heap = []

    # Prime the heap with the first record from every partial file.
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

            # Merge every heap entry for the same term into one final postings list.
            while heap and heap[0][0] == term:
                _, j, postings_j = heapq.heappop(heap)
                merged.extend(postings_j)
                try:
                    t2, p2 = next(iters[j])
                    heapq.heappush(heap, (t2, j, p2))
                except StopIteration:
                    pass

            # Advance the iterator that produced the first copy of this term.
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
                print(f"\nMERGE  wrote unique terms: {unique_tokens}", flush=True)

    with open(offsets_path, "w", encoding="utf-8") as f:
        json.dump(offsets, f)

    return unique_tokens


# ---------------------------------------------------------------------------
# Corpus discovery
# ---------------------------------------------------------------------------
def collect_json_paths(corpus_root):
    """Collect all JSON pages in the corpus ahead of time.

    We do a pre-scan so the progress bar can show a true percentage rather than
    an approximate one.
    """
    paths = []
    for root, _, files in os.walk(corpus_root):
        files.sort()
        for name in files:
            if name.endswith(".json"):
                paths.append(os.path.join(root, name))
    return paths


# ---------------------------------------------------------------------------
# Main indexing pipeline
# ---------------------------------------------------------------------------
def index_corpus(
    corpus_root,
    out_dir,
    flush_docs,
    max_postings,
    keep_partials,
    max_docs=None,
    progress_every=200,
):
    """Build the search index for the full corpus.

    High-level flow:
    1. Pass 1: scan pages and collect incoming anchor text by target URL.
    2. Pass 2: index documents, remove duplicates, and flush partial indexes.
    3. Build the PageRank graph from internal links.
    4. Merge partial indexes into one final on-disk index.
    5. Write doc metadata and summary statistics.
    """
    stemmer = get_stemmer()
    import hashlib
    from urllib.parse import urljoin, urldefrag
    import operator

    os.makedirs(out_dir, exist_ok=True)
    partial_dir = os.path.join(out_dir, "partials")
    final_index_path = os.path.join(out_dir, "final_index.tsv")
    doc_table_path = os.path.join(out_dir, "doc_table.tsv")
    stats_path = os.path.join(out_dir, "stats.json")

    json_paths = collect_json_paths(corpus_root)
    total_files = len(json_paths)
    if total_files == 0:
        raise SystemExit("No files found")

    # -------------------------------------------------------------------
    # Pass 1: collect anchor words that point TO each URL.
    # -------------------------------------------------------------------
    print("Starting Pass 1 to extract anchor words...")
    anchor_map = {}
    for path in json_paths:
        try:
            with open(path, "r", encoding="utf8") as f:
                obj = json.load(f)
            base_url = urldefrag(obj.get("url", ""))[0]
            content = obj.get("content", "")

            for match in re.finditer(
                r'<a\s+(?:[^>]*?\s+)?href=[\'"]([^\'" >]+)[\'"][^>]*>(.*?)</a>',
                content,
                re.IGNORECASE | re.DOTALL,
            ):
                link = urldefrag(urljoin(base_url, match.group(1)))[0]
                anchor_text = re.sub(r"<[^>]+>", " ", match.group(2))
                anchor_map.setdefault(link, []).append(anchor_text.strip())
        except Exception:
            continue
    print("Pass 1 complete.")

    # In-memory block that will periodically be flushed to partial TSV files.
    block_index = {}
    partial_paths = []

    # Counters used for stats and progress reporting.
    doc_id = 0
    docs_since_flush = 0
    approx_postings = 0
    flush_count = 0
    unreadable_json = 0
    skipped_no_url = 0
    skipped_exact = 0
    skipped_near = 0

    t0 = time.time()

    # Duplicate detection state.
    exact_hashes = set()
    near_hashes = set()

    # Metadata needed later for PageRank and document table output.
    url_to_id = {}
    out_graph_urls = {}
    doc_table_entries = {}

    done_files = 0
    for path in json_paths:
        done_files += 1
        if max_docs is not None and doc_id >= max_docs:
            break

        if done_files == 1 or (done_files % progress_every == 0) or (done_files == total_files):
            print_progress(done_files, total_files, doc_id, flush_count, stage="index", force_newline=False)

        try:
            with open(path, "r", encoding="utf8") as f:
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

        # Exact duplicate elimination: identical HTML bytes get indexed once.
        content_bytes = content.encode("utf8", errors="ignore")
        exact_hash = hashlib.md5(content_bytes).hexdigest()
        if exact_hash in exact_hashes:
            skipped_exact += 1
            continue
        exact_hashes.add(exact_hash)

        title_text, heading_text, bold_text, all_text = extract_text_fields(content)

        # Anchor text that points to this page is treated as extra evidence.
        target_anchors = " ".join(anchor_map.get(url, []))
        if target_anchors:
            all_text = all_text + " " + target_anchors
            bold_text = bold_text + " " + target_anchors

        # Build frequency and positional data used by the inverted index.
        term_positions = get_terms_and_positions(all_text, stemmer)
        tf_title = count_terms(title_text, stemmer)
        tf_heading = count_terms(heading_text, stemmer)
        tf_bold = count_terms(bold_text, stemmer)

        # Near-duplicate heuristic: hash the top unigram vocabulary profile.
        unigrams = {k: len(v) for k, v in term_positions.items() if " " not in k}
        top_50_terms = sorted(unigrams.items(), key=lambda item: item[1], reverse=True)[:50]
        fingerprint_str = ",".join(sorted([term for term, _freq in top_50_terms]))
        near_hash = hashlib.md5(fingerprint_str.encode("utf8")).hexdigest()

        if len(unigrams) > 10:
            if near_hash in near_hashes:
                skipped_near += 1
                continue
            near_hashes.add(near_hash)

        current_id = doc_id
        doc_id += 1
        url_to_id[url] = current_id

        # Record outgoing links for the PageRank graph.
        found_links = re.findall(r'href=[\'"]?([^\'" >]+)', content)
        valid_out_links = []
        for link in found_links:
            try:
                absolute_link = urljoin(url, link)
                absolute_link = urldefrag(absolute_link)[0]
                valid_out_links.append(absolute_link)
            except ValueError:
                continue
        out_graph_urls[current_id] = valid_out_links

        # Compute cosine-style document length from log-scaled tf weights.
        doc_length_sq = 0.0
        for term, pos_list in term_positions.items():
            c_total = len(pos_list)
            w_tf = 1.0 + math.log(c_total)
            doc_length_sq += (w_tf * w_tf)
        doc_length = math.sqrt(doc_length_sq)
        doc_table_entries[current_id] = (url, doc_length)

        # Add postings for every indexed term in this document.
        for term, pos_list in term_positions.items():
            c_total = len(pos_list)
            posting = [
                current_id,
                c_total,
                tf_title.get(term, 0),
                tf_heading.get(term, 0),
                tf_bold.get(term, 0),
                pos_list,
            ]
            block_index.setdefault(term, []).append(posting)
            approx_postings += 1

        docs_since_flush += 1

        # Flush to disk when the configured document or postings limit is hit.
        if docs_since_flush >= flush_docs or approx_postings >= max_postings:
            flush_count += 1
            partial_path = os.path.join(partial_dir, f"partial_000{flush_count}.tsv")
            write_partial_index(block_index, partial_path)
            partial_paths.append(partial_path)
            block_index.clear()
            docs_since_flush = 0
            approx_postings = 0

    # Flush the last in-memory block after the corpus loop ends.
    if block_index:
        flush_count += 1
        partial_path = os.path.join(partial_dir, f"partial_000{flush_count}.tsv")
        write_partial_index(block_index, partial_path)
        partial_paths.append(partial_path)
        block_index.clear()

    # -------------------------------------------------------------------
    # Build PageRank scores from the internal-link graph.
    # -------------------------------------------------------------------
    pagerank_scores = {i: 1.0 / doc_id for i in range(doc_id)}

    out_graph_ids = {}
    for i in range(doc_id):
        out_graph_ids[i] = []
        for target_url in out_graph_urls.get(i, []):
            if target_url in url_to_id:
                out_graph_ids[i].append(url_to_id[target_url])

    for _iteration in range(10):
        new_pr = {i: 0.15 / doc_id for i in range(doc_id)}
        for i in range(doc_id):
            targets = out_graph_ids.get(i, [])
            if len(targets) > 0:
                share = (pagerank_scores[i] * 0.85) / len(targets)
                for t in targets:
                    new_pr[t] += share
        pagerank_scores = new_pr

    # Write the document table consumed later by retrieval.
    with open(doc_table_path, "w", encoding="utf8") as doc_table_f:
        for i in range(doc_id):
            if i in doc_table_entries:
                url, length = doc_table_entries[i]
                pr = pagerank_scores[i]
                doc_table_f.write(f"{i}\t{url}\t{length:.6f}\t{pr:.6f}\n")

    # Save the graph as an auxiliary artifact for inspection.
    with open(os.path.join(out_dir, "link_graph.json"), "w", encoding="utf8") as f:
        json.dump({str(k): v for k, v in out_graph_ids.items()}, f)

    # -------------------------------------------------------------------
    # Merge all partial indexes into the final on-disk inverted index.
    # -------------------------------------------------------------------
    print("Starting kway merge of partial indexes...")
    offsets_path = os.path.join(out_dir, "term_offsets.json")
    unique_tokens = kway_merge_partials(partial_paths, final_index_path, offsets_path, merge_progress_every=5000)

    def file_size(path_):
        """Small helper used only for final statistics reporting."""
        return os.path.getsize(path_) if os.path.exists(path_) else 0

    final_size_bytes = file_size(final_index_path) + file_size(doc_table_path)
    elapsed = operator.sub(time.time(), t0)

    stats = {
        "indexed_documents": doc_id,
        "unique_tokens": unique_tokens,
        "final_index_size_kb": round(final_size_bytes / 1024.0, 2),
        "partial_offloads": flush_count,
        "elapsed_seconds": round(elapsed, 2),
        "unreadable_json": unreadable_json,
        "skipped_no_url": skipped_no_url,
        "skipped_exact": skipped_exact,
        "skipped_near": skipped_near,
    }
    with open(stats_path, "w", encoding="utf8") as f:
        json.dump(stats, f, indent=2)

    # Optional cleanup if the user does not want to keep intermediate files.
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


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
def main():
    """Parse CLI arguments and launch indexing."""
    ap = argparse.ArgumentParser(description="M3 Indexer (Developer Track)")
    ap.add_argument("--corpus", required=True, help="Root directory containing domain folders with .json pages")
    ap.add_argument("--out", default="index_out", help="Output directory")
    ap.add_argument("--flush-docs", type=int, default=5000, help="Flush partial index after N indexed documents")
    ap.add_argument("--max-postings", type=int, default=1200000, help="Flush if approximate postings in memory exceed this")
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
        progress_every=args.progress_every,
    )


if __name__ == "__main__":
    main()
