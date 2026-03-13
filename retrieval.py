#!/usr/bin/env python3

from __future__ import annotations

import os
import json
import math
import time
import argparse
from collections import OrderedDict
from typing import Dict, List, Tuple


# Porter Stemmer for token stemming 统一词根
def get_stemmer():
    try:
        from nltk.stem import PorterStemmer
    except ImportError as e:
        raise SystemExit(
            "Missing dependency: nltk\n"
            "Install with: pip install nltk\n"
            "Then rerun."
        ) from e
    return PorterStemmer()


# 提取所有的 alphanumeric 序列作为 token
def iter_alnum_tokens(text: str):
    """Spec-compatible tokenizer: maximal consecutive runs where char.isalnum()."""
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

# 处理queries lowercase, stemming, 并提取 unigrams and bigrams
def normalize_query(query: str, stemmer) -> Tuple[List[str], List[str]]:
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
        bi = f"{tokens[i]} {tokens[i+1]}"
        if bi not in seen_bi:
            seen_bi.add(bi)
            bigrams.append(bi)
            
    return unigrams, bigrams


# Disk-backed final index access 
class FinalIndexReader:
    """
    Reads postings from final_index.tsv via a lexicon of byte offsets.
    Does NOT load the whole inverted index in memory.
    """

    def __init__(self, index_path: str, postings_cache_size: int = 64):
        self.index_path = index_path
        self.lexicon: Dict[str, Tuple[int, int]] = {}
        self._cache: OrderedDict[str, List[list]] = OrderedDict()
        self._cache_max = max(1, postings_cache_size)
        self._build_lexicon_offsets()

    # 建立dictionary byte offsets 方便后续快速读取
    def _build_lexicon_offsets(self):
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

    # 根据 term 提取对应的 posting list
    def get_postings(self, term: str) -> List[list]:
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

# Doc table 
# 加载文档表显示 doc_id 到 URL 及其权重信息
def load_doc_table(doc_table_path: str):
    import os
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


# Posting parsing helpers 
# 解析 posting 列表提取词频和位置信息
def parse_posting(post: list):
    """Supports [doc_id, tf] or [doc_id, tf_total, tf_title, tf_heading, tf_bold]."""
    if not isinstance(post, list) or len(post) < 2:
        raise ValueError("Malformed posting")
    doc_id = int(post[0])
    tf_total = float(post[1])
    tf_title = float(post[2]) if len(post) > 2 else 0.0
    tf_heading = float(post[3]) if len(post) > 3 else 0.0
    tf_bold = float(post[4]) if len(post) > 4 else 0.0
    return doc_id, tf_total, tf_title, tf_heading, tf_bold


def posting_doc_ids(postings: List[list]) -> List[int]:
    ids = []
    for p in postings:
        try:
            doc_id, *_ = parse_posting(p)
            ids.append(doc_id)
        except Exception:
            continue
    # Defensive sort if malformed order is encountered
    if len(ids) > 1 and any(ids[i] > ids[i+1] for i in range(len(ids)-1)):
        ids.sort()
    return ids


# Boolean AND intersection
def intersect_sorted_docids(lists_of_docids):
    if not lists_of_docids:
        return []
        
    # OPTIMIZATION: Sort lists by length first. 
    # This guarantees we intersect the rarest words first, drastically reducing the pool.
    lists_of_docids.sort(key=len)
    
    result = lists_of_docids[0]
    
    for i in range(1, len(lists_of_docids)):
        current_list = lists_of_docids[i]
        new_result = []
        p1 = 0
        p2 = 0
        
        # Two pointer intersection for maximum speed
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
        
        # Early exit: If at any point the intersection is empty, stop checking the rest
        if not result:
            break
            
    return result


# Scoring
def weighted_tf(tf_total, tf_title, tf_heading, tf_bold, w_title, w_heading, w_bold):
    # tf_total already includes all regions; add only incremental boosts
    return (
        tf_total
        + (w_title - 1.0) * tf_title
        + (w_heading - 1.0) * tf_heading
        + (w_bold - 1.0) * tf_bold
    )

def score_candidates_tfidf(query_terms, postings_by_term, candidate_doc_ids, n_docs,
                          w_title, w_heading, w_bold, doc_lengths, pagerank_scores,
                          out_links=None, in_links=None, ranking_mode="both"):
    cand_set = set(candidate_doc_ids)
    base_scores = {doc_id: 0.0 for doc_id in candidate_doc_ids}
    doc_term_positions = {doc_id: {} for doc_id in candidate_doc_ids}

    import math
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
            
            tfw = weighted_tf(tf_total, tf_title, tf_heading, tf_bold,
                              w_title=w_title, w_heading=w_heading, w_bold=w_bold)
            base_scores[doc_id] += (1.0 + math.log(max(tfw, 1.0))) * idf

    # PageRank 归一化
    if ranking_mode in ("both", "pagerank"):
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
    

   # 第一步优化 先根据基础得分排序并只保留前500名，减少无效计算
    # This stops the program from doing hard math on thousands of bad pages.
    ranked_base = list(base_scores.items())
    ranked_base.sort(key=lambda item: item[1], reverse=True)
    top_candidates = ranked_base[:500]

    # HITS 只对 top 500 候选跑
    # HITS authority 加分
    if ranking_mode in ("both", "hits"):
        if out_links and in_links and len(top_candidates) > 1:
            top_ids = [doc_id for doc_id, _ in top_candidates]
            hits_auth = compute_hits(top_ids, out_links, in_links, iterations=10)
            top_candidates = [(doc_id, score * (1.0 + 0.5 * hits_auth.get(doc_id, 0.0)))
                              for doc_id, score in top_candidates]
    
    final_scores = []
    
    for doc_id, score in top_candidates:
        unigrams = [t for t in query_terms if " " not in t and t in doc_term_positions[doc_id]]
        
        if len(unigrams) > 1:
            min_dist = float('inf')
            
            # 第二步优化 只比较在查询中相邻的词汇位置
            # we only compare words that are right next to each other in the search box.
            for i in range(len(unigrams) - 1):
                term1 = unigrams[i]
                term2 = unigrams[i+1]
                
                # 第三步优化 限制相同词汇的位置比较次数防止常见词导致卡顿
                # This stops huge slowdowns when a common word appears hundreds of times.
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

def compute_hits(candidate_doc_ids, out_links, in_links, iterations=10):
    """对候选文档子图跑 HITS，返回 authority 分数"""
    cand_set = set(candidate_doc_ids)
    
    # 初始化
    auth = {d: 1.0 for d in candidate_doc_ids}
    hub = {d: 1.0 for d in candidate_doc_ids}
    
    for _ in range(iterations):
        # 更新 authority：被多少候选页面链接到
        new_auth = {d: 0.0 for d in candidate_doc_ids}
        for d in candidate_doc_ids:
            for src in in_links.get(d, []):
                if src in cand_set:
                    new_auth[d] += hub[src]
        
        # 更新 hub：链接到多少候选页面
        new_hub = {d: 0.0 for d in candidate_doc_ids}
        for d in candidate_doc_ids:
            for tgt in out_links.get(d, []):
                if tgt in cand_set:
                    new_hub[d] += new_auth[tgt]
        
        # 归一化
        max_auth = max(new_auth.values()) if new_auth else 1.0
        max_hub = max(new_hub.values()) if new_hub else 1.0
        if max_auth > 0:
            auth = {d: v / max_auth for d, v in new_auth.items()}
        if max_hub > 0:
            hub = {d: v / max_hub for d, v in new_hub.items()}
    
    return auth

# Search engine 
class SearchEngineM2:
    def __init__(self, index_path: str, doc_table_path: str,
                 postings_cache_size: int = 64,
                 w_title: float = 3.0,
                 w_heading: float = 2.0,
                 w_bold: float = 1.5,
                 boolean_only: bool = False):
        self.stemmer = get_stemmer()
        self.index_reader = FinalIndexReader(index_path=index_path, postings_cache_size=postings_cache_size)
        self.doc_urls, self.doc_lengths, self.doc_pageranks = load_doc_table(doc_table_path)
        self.n_docs = len(self.doc_urls)
        self.w_title = w_title
        self.w_heading = w_heading
        self.w_bold = w_bold
        self.boolean_only = boolean_only
        # 加载链接图用于 HITS
        link_graph_path = os.path.join(os.path.dirname(index_path), "link_graph.json")
        if os.path.exists(link_graph_path):
            with open(link_graph_path, "r", encoding="utf8") as f:
                raw = json.load(f)
            self.out_links = {int(k): v for k, v in raw.items()}
            # 构建反向链接图（谁链接到我）
            self.in_links = {}
            for src, targets in self.out_links.items():
                for tgt in targets:
                    if tgt not in self.in_links:
                        self.in_links[tgt] = []
                    self.in_links[tgt].append(src)
            print(f"[startup] Link graph loaded: {len(self.out_links):,} nodes")
        else:
            self.out_links = {}
            self.in_links = {}
            print("[startup] No link graph found, HITS disabled")


        mode = "boolean AND only" if boolean_only else "AND + tf idf ranking"

        # 引擎初始化提前预热缓存 Cache Prewarming 解决冷启动延迟
        heavy_words = ["to", "be", "or", "not", "that", "is", "a", "the", "of", "and", "in", "for", "on", "it", "as", "at", "what", "question"]
        for word in heavy_words:
            stemmed = self.stemmer.stem(word)
            self.index_reader.get_postings(stemmed)
            
        print(f"[startup] Search engine initialized in {mode} mode, ready with {self.n_docs:,} documents.")

    # 核心搜索逻辑处理 query 并合并结果
    def search(self, raw_query: str, top_k: int = 5, ranking_mode: str = "both") -> dict:
        import operator
        import time
        from typing import Dict, List
        t0 = time.perf_counter()
        
        unigrams, bigrams = normalize_query(raw_query, self.stemmer)
        all_query_terms = unigrams + bigrams

        if not unigrams:
            elapsed_ms = round(operator.sub(time.perf_counter(), t0) * 1000.0, 2)
            return {
                "query": raw_query,
                "normalized_terms": [],
                "results": [],
                "match_count": 0,
                "elapsed_ms": elapsed_ms,
            }

        postings_by_term: Dict[str, List[list]] = {}
        
        for term in unigrams:
            postings = self.index_reader.get_postings(term)
            if not postings:
                elapsed_ms = round(operator.sub(time.perf_counter(), t0) * 1000.0, 2)
                return {
                    "query": raw_query,
                    "normalized_terms": all_query_terms,
                    "results": [],
                    "match_count": 0,
                    "elapsed_ms": elapsed_ms,
                }
            postings_by_term[term] = postings

        for term in bigrams:
            postings = self.index_reader.get_postings(term)
            if postings:
                postings_by_term[term] = postings

        # 按稀有度排序，最短的 posting list 放前面
        unigrams.sort(key=lambda t: len(postings_by_term[t]))

        # 过滤高频词（已有2个稀有词后，跳过出现>20%的词）
        filtered_unigrams = []
        for t in unigrams:
            if len(filtered_unigrams) >= 2 and len(postings_by_term[t]) > (self.n_docs * 0.20):
                continue
            filtered_unigrams.append(t)

        docid_lists = [posting_doc_ids(postings_by_term[t]) for t in filtered_unigrams]
        candidate_doc_ids = intersect_sorted_docids(docid_lists)

        if not candidate_doc_ids:
            elapsed_ms = round(operator.sub(time.perf_counter(), t0) * 1000.0, 2)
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
                out_links=self.out_links,
                in_links=self.in_links,
                ranking_mode=ranking_mode
            )[:top_k]

        results = []
        for doc_id, score in ranked_pairs:
            url = self.doc_urls[doc_id] if 0 <= doc_id < len(self.doc_urls) else ""
            results.append({"doc_id": doc_id, "url": url, "score": score})

        elapsed_ms = round(operator.sub(time.perf_counter(), t0) * 1000.0, 2)
        return {
            "query": raw_query,
            "normalized_terms": all_query_terms,
            "results": results,
            "match_count": len(candidate_doc_ids),
            "elapsed_ms": elapsed_ms,
        }

    def print_search(self, raw_query: str, top_k: int = 5):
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


# CLI
def main():
    ap = argparse.ArgumentParser(description="M2 Search Component (AND retrieval, optional tf-idf ranking)")
    ap.add_argument("--index", required=True, help="Path to final_index.tsv from M1")
    ap.add_argument("--docs", required=True, help="Path to doc_table.tsv from M1")
    ap.add_argument("--top-k", type=int, default=5, help="Number of results to display (default: 5)")
    ap.add_argument("--boolean-only", action="store_true",
                    help="Use AND-only retrieval without tf-idf ranking (minimum M2 behavior)")
    ap.add_argument("--cache-size", type=int, default=64,
                    help="Small LRU cache for postings lists (does not load entire index)")
    ap.add_argument("--title-weight", type=float, default=3.0)
    ap.add_argument("--heading-weight", type=float, default=2.0)
    ap.add_argument("--bold-weight", type=float, default=1.5)
    ap.add_argument("--queries", nargs="*", default=None,
                    help="Run these queries non-interactively and print results")
    ap.add_argument("--m2-demo", action="store_true",
                    help="Run the four milestone-2 suggested queries and print top-5 URLs")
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
