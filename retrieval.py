#!/usr/bin/env python3
"""Disk-backed retrieval engine for the ICS search engine.

This file is the query-time side of the project. Its responsibilities are:
1. Normalize the query using the same tokenization and stemming as the indexer.
2. Read postings lists from the final on-disk index via byte offsets.
3. Intersect postings lists for Boolean AND candidate generation.
4. Rank candidates with tf-idf, field boosts, proximity, and PageRank.
5. Expose both a CLI interface and a reusable SearchEngineM2 class for the
   GUI and web front ends.

The comments are written as explanation notes that are easy to reuse during a
TA demo.
"""

from __future__ import annotations

import os
import json
import math
import time
import argparse
from collections import OrderedDict
from typing import Dict, List, Tuple


# ---------------------------------------------------------------------------
# Query normalization helpers
# ---------------------------------------------------------------------------
def get_stemmer():
    """Create the Porter stemmer used to normalize query terms."""
    try:
        from nltk.stem import PorterStemmer
    except ImportError as e:
        raise SystemExit(
            "Missing dependency: nltk\n"
            "Install with: pip install nltk\n"
            "Then rerun."
        ) from e
    return PorterStemmer()


def iter_alnum_tokens(text: str):
    """Yield tokens according to the assignment spec.

    The tokenizer matches maximal alphanumeric runs, which keeps indexing and
    retrieval behavior consistent.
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


def normalize_query(query: str, stemmer) -> Tuple[List[str], List[str]]:
    """Normalize a raw query into unique unigrams and unique adjacent bigrams.

    Query normalization uses:
    - lowercase
    - Porter stemming
    - de-duplication while preserving original order

    We return both unigram and bigram terms because the ranker can use both.
    """
    tokens = []
    for raw in iter_alnum_tokens(query):
        term = stemmer.stem(raw.lower())
        if term:
            tokens.append(term)

    seen_uni = set()
    unigrams = []
    for t in tokens:
        if t not in seen_uni:
            seen_uni.add(t)
            unigrams.append(t)

    seen_bi = set()
    bigrams = []
    for i in range(len(tokens) - 1):
        bi = f"{tokens[i]} {tokens[i + 1]}"
        if bi not in seen_bi:
            seen_bi.add(bi)
            bigrams.append(bi)

    return unigrams, bigrams


# ---------------------------------------------------------------------------
# Disk-backed final index reader
# ---------------------------------------------------------------------------
class FinalIndexReader:
    """Read postings from `final_index.tsv` using a byte-offset lexicon.

    Important design point:
    - We load only offsets at startup.
    - We do *not* load the full inverted index into memory.
    - At query time we seek directly to the bytes for the requested term.

    This is the main Developer-track idea that keeps memory usage small.
    """

    def __init__(self, index_path: str, postings_cache_size: int = 64):
        self.index_path = index_path
        self.lexicon: Dict[str, Tuple[int, int]] = {}
        self._cache: OrderedDict[str, List[list]] = OrderedDict()
        self._cache_max = max(1, postings_cache_size)
        self._build_lexicon_offsets()

    def _build_lexicon_offsets(self):
        """Scan the final index once and remember each term's byte range."""
        if not os.path.exists(self.index_path):
            raise FileNotFoundError(f"Index file not found: {self.index_path}")

        t0 = time.perf_counter()
        count = 0
        with open(self.index_path, "rb") as f:
            while True:
                offset = f.tell()
                line = f.readline()
                if not line:
                    break
                try:
                    tab_pos = line.index(b"\t")
                    term = line[:tab_pos].decode("utf-8")
                except Exception:
                    continue
                self.lexicon[term] = (offset, len(line))
                count += 1

        ms = (time.perf_counter() - t0) * 1000.0
        print(f"[startup] lexicon entries loaded: {count:,} (offsets only) in {ms:.1f} ms")

    def get_postings(self, term: str) -> List[list]:
        """Fetch one term's postings list from disk, with a tiny LRU cache.

        The cache is intentionally small. Its goal is not to hold the whole
        index, only to avoid repeated disk reads for very common query terms.
        """
        if term in self._cache:
            self._cache.move_to_end(term)
            return self._cache[term]

        meta = self.lexicon.get(term)
        if meta is None:
            return []
        offset, byte_len = meta

        with open(self.index_path, "rb") as f:
            f.seek(offset)
            line = f.read(byte_len)

        try:
            _, postings_json = line.decode("utf-8").rstrip("\n").split("\t", 1)
            postings = json.loads(postings_json)
        except Exception:
            postings = []

        self._cache[term] = postings
        self._cache.move_to_end(term)
        if len(self._cache) > self._cache_max:
            self._cache.popitem(last=False)
        return postings


# ---------------------------------------------------------------------------
# Document table loading
# ---------------------------------------------------------------------------
def load_doc_table(doc_table_path: str):
    """Load document metadata needed at query time.

    The document table stores one row per doc_id. Retrieval uses it to map:
    - doc_id -> URL
    - doc_id -> document vector length
    - doc_id -> PageRank score
    """
    if not os.path.exists(doc_table_path):
        raise FileNotFoundError("Doc table not found")

    urls = []
    lengths = []
    pageranks = []
    with open(doc_table_path, "r", encoding="utf8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            try:
                parts = line.split("\t")
                doc_id = int(parts[0])
                url = parts[1]
                length = float(parts[2]) if len(parts) > 2 else 1.0
                pr = float(parts[3]) if len(parts) > 3 else 1.0
            except ValueError:
                continue

            while doc_id >= len(urls):
                urls.append("")
                lengths.append(1.0)
                pageranks.append(1.0)

            urls[doc_id] = url
            lengths[doc_id] = length
            pageranks[doc_id] = pr

    return urls, lengths, pageranks


# ---------------------------------------------------------------------------
# Posting parsing and Boolean candidate generation
# ---------------------------------------------------------------------------
def parse_posting(post: list):
    """Parse one posting record from the final index.

    Current posting layout:
        [doc_id, tf_total, tf_title, tf_heading, tf_bold, positions]

    The function returns the numeric fields that the ranker actually needs.
    """
    if not isinstance(post, list) or len(post) < 2:
        raise ValueError("Malformed posting")
    doc_id = int(post[0])
    tf_total = float(post[1])
    tf_title = float(post[2]) if len(post) > 2 else 0.0
    tf_heading = float(post[3]) if len(post) > 3 else 0.0
    tf_bold = float(post[4]) if len(post) > 4 else 0.0
    return doc_id, tf_total, tf_title, tf_heading, tf_bold


def posting_doc_ids(postings: List[list]) -> List[int]:
    """Extract only doc_ids from a postings list.

    Candidate generation uses just doc_id sequences, so this helper strips the
    rest of the posting structure away.
    """
    ids = []
    for p in postings:
        try:
            doc_id, *_ = parse_posting(p)
            ids.append(doc_id)
        except Exception:
            continue
    if len(ids) > 1 and any(ids[i] > ids[i + 1] for i in range(len(ids) - 1)):
        ids.sort()
    return ids


def intersect_sorted_docids(lists_of_docids):
    """Intersect sorted doc_id lists using a two-pointer merge strategy.

    Why sort lists by length first?
    Intersecting the rarest query terms first shrinks the candidate pool early,
    which makes later intersections and ranking cheaper.
    """
    if not lists_of_docids:
        return []

    lists_of_docids.sort(key=len)
    result = lists_of_docids[0]

    for i in range(1, len(lists_of_docids)):
        current_list = lists_of_docids[i]
        new_result = []
        p1 = 0
        p2 = 0

        while p1 < len(result) and p2 < len(current_list):
            if result[p1] == current_list[p2]:
                new_result.append(result[p1])
                p1 += 1
                p2 += 1
            elif result[p1] < current_list[p2]:
                p1 += 1
            else:
                p2 += 1

        result = new_result
        if not result:
            break

    return result


# ---------------------------------------------------------------------------
# Ranking helpers
# ---------------------------------------------------------------------------
def weighted_tf(tf_total, tf_title, tf_heading, tf_bold, w_title, w_heading, w_bold):
    """Compute field-aware term frequency.

    tf_total already counts occurrences from the whole document, so title/
    heading/bold values are used only as *extra* boosts rather than separate
    additive term frequencies.
    """
    return (
        tf_total
        + (w_title - 1.0) * tf_title
        + (w_heading - 1.0) * tf_heading
        + (w_bold - 1.0) * tf_bold
    )


def score_candidates_tfidf(
    query_terms,
    postings_by_term,
    candidate_doc_ids,
    n_docs,
    w_title,
    w_heading,
    w_bold,
    doc_lengths,
    pagerank_scores,
    ranking_mode="pagerank",
):
    """Score candidate documents with tf-idf plus bonus ranking signals.

    Current ranking pipeline:
    1. Sum field-aware tf-idf contributions for each query term.
    2. Normalize by document length.
    3. If PageRank mode is enabled, multiply by a normalized PageRank factor.
    4. Re-rank the strongest candidates with proximity bonuses.
    """
    cand_set = set(candidate_doc_ids)
    base_scores = {doc_id: 0.0 for doc_id in candidate_doc_ids}
    doc_term_positions = {doc_id: {} for doc_id in candidate_doc_ids}

    for term in query_terms:
        postings = postings_by_term.get(term, [])
        df = len(postings)
        if df <= 0:
            continue
        idf = math.log((n_docs + 1.0) / (df + 1.0)) + 1.0

        for p in postings:
            try:
                doc_id = p[0]
                tf_total = p[1]
                tf_title = p[2]
                tf_heading = p[3]
                tf_bold = p[4]
                positions = p[5] if len(p) > 5 else []
            except Exception:
                continue

            if doc_id not in cand_set:
                continue

            doc_term_positions[doc_id][term] = positions
            tfw = weighted_tf(
                tf_total,
                tf_title,
                tf_heading,
                tf_bold,
                w_title=w_title,
                w_heading=w_heading,
                w_bold=w_bold,
            )
            base_scores[doc_id] += (1.0 + math.log(max(tfw, 1.0))) * idf

    # Length normalization and PageRank integration.
    if ranking_mode == "pagerank":
        pr_vals = [pagerank_scores[d] for d in base_scores]
        max_pr = max(pr_vals) if pr_vals else 1.0
        min_pr = min(pr_vals) if pr_vals else 0.0
        pr_range = max_pr - min_pr if max_pr > min_pr else 1.0
        for doc_id in base_scores:
            if doc_lengths[doc_id] > 0:
                base_scores[doc_id] /= doc_lengths[doc_id]
            norm_pr = (pagerank_scores[doc_id] - min_pr) / pr_range
            base_scores[doc_id] *= (1.0 + norm_pr)
    else:
        for doc_id in base_scores:
            if doc_lengths[doc_id] > 0:
                base_scores[doc_id] /= doc_lengths[doc_id]

    # Only keep the strongest candidates for the more expensive proximity step.
    ranked_base = list(base_scores.items())
    ranked_base.sort(key=lambda item: item[1], reverse=True)
    top_candidates = ranked_base[:500]

    final_scores = []
    for doc_id, score in top_candidates:
        unigrams = [t for t in query_terms if " " not in t and t in doc_term_positions[doc_id]]

        # Proximity bonus: reward documents where adjacent query terms appear close together.
        if len(unigrams) > 1:
            min_dist = float("inf")
            for i in range(len(unigrams) - 1):
                term1 = unigrams[i]
                term2 = unigrams[i + 1]

                # Cap position comparisons so common terms do not blow up latency.
                pos1 = doc_term_positions[doc_id].get(term1, [])[:50]
                pos2 = doc_term_positions[doc_id].get(term2, [])[:50]

                for p1 in pos1:
                    for p2 in pos2:
                        dist = abs(p1 - p2)
                        if dist < min_dist:
                            min_dist = dist

            if min_dist == 1:
                score *= 1.5
            elif min_dist <= 3:
                score *= 1.2
            elif min_dist <= 10:
                score *= 1.1

        final_scores.append((doc_id, score))

    final_scores.sort(key=lambda item: item[0])
    final_scores.sort(key=lambda item: item[1], reverse=True)
    return final_scores


# ---------------------------------------------------------------------------
# Search engine object used by CLI, GUI, and Flask
# ---------------------------------------------------------------------------
class SearchEngineM2:
    """Main search engine wrapper.

    The class name remains `SearchEngineM2` because the GUI and web app already
    import it by that name, but the implementation here is the team's final M3
    retrieval engine with PageRank-based ranking.
    """

    def __init__(
        self,
        index_path: str,
        doc_table_path: str,
        postings_cache_size: int = 64,
        w_title: float = 3.0,
        w_heading: float = 2.0,
        w_bold: float = 1.5,
        boolean_only: bool = False,
    ):
        self.stemmer = get_stemmer()
        self.index_reader = FinalIndexReader(index_path=index_path, postings_cache_size=postings_cache_size)
        self.doc_urls, self.doc_lengths, self.doc_pageranks = load_doc_table(doc_table_path)
        self.n_docs = len(self.doc_urls)
        self.w_title = w_title
        self.w_heading = w_heading
        self.w_bold = w_bold
        self.boolean_only = boolean_only
        mode = "boolean AND only" if boolean_only else "AND + tf-idf + PageRank ranking"

        # Warm the small postings cache with very common words to reduce cold-start cost.
        heavy_words = [
            "to", "be", "or", "not", "that", "is", "a", "the", "of", "and",
            "in", "for", "on", "it", "as", "at", "what", "question",
        ]
        for word in heavy_words:
            stemmed = self.stemmer.stem(word)
            self.index_reader.get_postings(stemmed)

        print(f"[startup] Search engine initialized in {mode}, ready with {self.n_docs:,} documents.")

    def search(self, raw_query: str, top_k: int = 5, ranking_mode: str = "pagerank") -> dict:
        """Run one search query and return a structured result payload.

        Search flow:
        1. Normalize the query.
        2. Load unigram postings and fail fast if any required unigram is missing.
        3. Optionally load matching bigram postings for ranking.
        4. Intersect unigram postings to get Boolean AND candidates.
        5. Rank with tf-idf + PageRank + proximity.
        """
        t0 = time.perf_counter()

        unigrams, bigrams = normalize_query(raw_query, self.stemmer)
        all_query_terms = unigrams + bigrams

        if not unigrams:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "query": raw_query,
                "normalized_terms": [],
                "results": [],
                "match_count": 0,
                "elapsed_ms": elapsed_ms,
            }

        postings_by_term: Dict[str, List[list]] = {}

        # Required terms: all normalized unigrams must appear for a document to match.
        for term in unigrams:
            postings = self.index_reader.get_postings(term)
            if not postings:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return {
                    "query": raw_query,
                    "normalized_terms": all_query_terms,
                    "results": [],
                    "match_count": 0,
                    "elapsed_ms": elapsed_ms,
                }
            postings_by_term[term] = postings

        # Bigrams are optional ranking evidence, not required Boolean constraints.
        for term in bigrams:
            postings = self.index_reader.get_postings(term)
            if postings:
                postings_by_term[term] = postings

        # Intersect the rarest unigram postings first to reduce work.
        unigrams.sort(key=lambda t: len(postings_by_term[t]))

        # Skip extremely common terms after we already have enough selective terms.
        filtered_unigrams = []
        for t in unigrams:
            if len(filtered_unigrams) >= 2 and len(postings_by_term[t]) > (self.n_docs * 0.20):
                continue
            filtered_unigrams.append(t)

        docid_lists = [posting_doc_ids(postings_by_term[t]) for t in filtered_unigrams]
        candidate_doc_ids = intersect_sorted_docids(docid_lists)

        if not candidate_doc_ids:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "query": raw_query,
                "normalized_terms": all_query_terms,
                "results": [],
                "match_count": 0,
                "elapsed_ms": elapsed_ms,
            }

        if self.boolean_only:
            ranked_pairs = [(doc_id, 0.0) for doc_id in candidate_doc_ids[:top_k]]
        else:
            scoring_terms = [t for t in all_query_terms if t in postings_by_term]
            ranked_pairs = score_candidates_tfidf(
                query_terms=scoring_terms,
                postings_by_term=postings_by_term,
                candidate_doc_ids=candidate_doc_ids,
                n_docs=self.n_docs,
                w_title=self.w_title,
                w_heading=self.w_heading,
                w_bold=self.w_bold,
                doc_lengths=self.doc_lengths,
                pagerank_scores=self.doc_pageranks,
                ranking_mode=ranking_mode,
            )[:top_k]

        results = []
        for doc_id, score in ranked_pairs:
            url = self.doc_urls[doc_id] if 0 <= doc_id < len(self.doc_urls) else ""
            results.append({"doc_id": doc_id, "url": url, "score": score})

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "query": raw_query,
            "normalized_terms": all_query_terms,
            "results": results,
            "match_count": len(candidate_doc_ids),
            "elapsed_ms": elapsed_ms,
        }

    def print_search(self, raw_query: str, top_k: int = 5):
        """Pretty-print one search result set for terminal demos."""
        out = self.search(raw_query, top_k=top_k)
        print("\n" + "=" * 80)
        print(f"Query: {out['query']}")
        print(f"Normalized terms: {out['normalized_terms']}")
        print(f"Matches (AND): {out['match_count']}")
        print(f"Elapsed: {out['elapsed_ms']:.2f} ms")
        print("-" * 80)
        if not out["results"]:
            print("(no results)")
            return
        for rank, r in enumerate(out["results"], start=1):
            if self.boolean_only:
                print(f"{rank:>2}. {r['url']}  [doc_id={r['doc_id']}]")
            else:
                print(f"{rank:>2}. {r['url']}  [score={r['score']:.4f}, doc_id={r['doc_id']}]")

    def repl(self, top_k: int = 5):
        """Interactive terminal loop used for quick manual testing."""
        print("\nEnter queries (AND semantics). Type 'exit' or press Enter on empty line to quit.")
        while True:
            try:
                q = input("search> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not q or q.lower() in {"exit", "quit"}:
                break
            self.print_search(q, top_k=top_k)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
def main():
    """Parse command-line arguments and run the retrieval engine."""
    ap = argparse.ArgumentParser(description="M3 Search Component (AND retrieval with tf-idf + PageRank ranking)")
    ap.add_argument("--index", required=True, help="Path to final_index.tsv from indexing")
    ap.add_argument("--docs", required=True, help="Path to doc_table.tsv from indexing")
    ap.add_argument("--top-k", type=int, default=5, help="Number of results to display (default: 5)")
    ap.add_argument("--boolean-only", action="store_true", help="Use AND-only retrieval without ranking")
    ap.add_argument("--cache-size", type=int, default=64, help="Small LRU cache for postings lists")
    ap.add_argument("--title-weight", type=float, default=3.0)
    ap.add_argument("--heading-weight", type=float, default=2.0)
    ap.add_argument("--bold-weight", type=float, default=1.5)
    ap.add_argument("--queries", nargs="*", default=None, help="Run these queries non-interactively and print results")
    ap.add_argument("--m2-demo", action="store_true", help="Run four milestone-style sample queries")
    args = ap.parse_args()

    engine = SearchEngineM2(
        index_path=args.index,
        doc_table_path=args.docs,
        postings_cache_size=args.cache_size,
        w_title=args.title_weight,
        w_heading=args.heading_weight,
        w_bold=args.bold_weight,
        boolean_only=args.boolean_only,
    )

    demo_queries = [
        "cristina lopes",
        "machine learning",
        "ACM",
        "master of software engineering",
    ]

    if args.m2_demo:
        for q in demo_queries:
            engine.print_search(q, top_k=args.top_k)
        return

    if args.queries is not None and len(args.queries) > 0:
        for q in args.queries:
            engine.print_search(q, top_k=args.top_k)
        return

    engine.repl(top_k=args.top_k)


if __name__ == "__main__":
    main()
