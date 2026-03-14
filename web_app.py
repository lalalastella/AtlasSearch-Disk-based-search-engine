"""Flask web interface for the search engine.

This front end keeps the UX simple on purpose: one query box, one fixed ranking
mode, and a clean list of ranked URLs. The final version intentionally exposes
only the PageRank-enhanced ranking path to match the rubric cleanly.
"""

from flask import Flask, render_template_string, request
from retrieval import SearchEngineM2
import os

app = Flask(__name__)

# Resolve index files relative to this script so the app can be launched locally
# without additional configuration.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(BASE_DIR, "index_out", "final_index.tsv")
DOC_TABLE_PATH = os.path.join(BASE_DIR, "index_out", "doc_table.tsv")

# Create one shared engine instance when the Flask app starts.
engine = SearchEngineM2(INDEX_PATH, DOC_TABLE_PATH)

# Inline HTML template used by Flask.
HTML_TEMPLATE = """
<!doctype html>
<html>
<head>
    <title>ICS Search Engine</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
    <style>
        :root {
            --navy: #003262;
            --gold: #FDB515;
            --gold-hover: #FFD04D;
            --dark: #0a1628;
            --card-bg: rgba(255,255,255,0.06);
            --card-border: rgba(255,255,255,0.1);
            --text-dim: rgba(255,255,255,0.55);
            --text-mid: rgba(255,255,255,0.75);
        }

        * { margin:0; padding:0; box-sizing:border-box; }

        body {
            font-family: 'DM Sans', sans-serif;
            background: linear-gradient(145deg, #0a1628 0%, #003262 50%, #0a1628 100%);
            color: white;
            min-height: 100vh;
        }

        .container {
            max-width: 860px;
            margin: 0 auto;
            padding: 60px 24px 40px;
        }

        .logo {
            display: flex;
            align-items: center;
            gap: 14px;
            margin-bottom: 36px;
        }
        .logo-icon {
            width: 44px; height: 44px;
            background: var(--gold);
            border-radius: 10px;
            display: flex; align-items: center; justify-content: center;
            font-size: 22px; font-weight: 700; color: var(--navy);
        }
        .logo-text {
            font-size: 22px;
            font-weight: 700;
            letter-spacing: -0.5px;
        }
        .logo-text span { color: var(--gold); }

        .search-box {
            display: flex;
            gap: 0;
            margin-bottom: 16px;
            border-radius: 14px;
            overflow: hidden;
            box-shadow: 0 4px 24px rgba(0,0,0,0.3);
        }
        .search-box input[type=text] {
            flex: 1;
            padding: 16px 22px;
            font-size: 17px;
            font-family: 'DM Sans', sans-serif;
            border: 2px solid var(--card-border);
            border-right: none;
            background: rgba(255,255,255,0.08);
            color: white;
            outline: none;
            border-radius: 14px 0 0 14px;
            transition: border-color 0.2s;
        }
        .search-box input[type=text]::placeholder { color: var(--text-dim); }
        .search-box input[type=text]:focus { border-color: var(--gold); }
        .search-box button {
            padding: 16px 32px;
            font-size: 16px;
            font-weight: 600;
            font-family: 'DM Sans', sans-serif;
            background: var(--gold);
            color: var(--navy);
            border: none;
            cursor: pointer;
            border-radius: 0 14px 14px 0;
            transition: background 0.2s;
            letter-spacing: 0.3px;
        }
        .search-box button:hover { background: var(--gold-hover); }

        .stats {
            font-size: 14px;
            color: var(--text-dim);
            margin-bottom: 20px;
            padding-bottom: 16px;
            border-bottom: 1px solid var(--card-border);
        }
        .stats strong { color: var(--gold); font-weight: 600; }

        .result {
            background: var(--card-bg);
            border: 1px solid var(--card-border);
            border-radius: 12px;
            padding: 18px 22px;
            margin-bottom: 12px;
            transition: border-color 0.2s, transform 0.15s;
        }
        .result:hover {
            border-color: rgba(253, 181, 21, 0.35);
            transform: translateY(-1px);
        }
        .result-rank {
            font-family: 'JetBrains Mono', monospace;
            font-size: 12px;
            color: var(--gold);
            font-weight: 500;
            margin-bottom: 6px;
        }
        .result a {
            color: #6cb4ee;
            text-decoration: none;
            font-size: 15px;
            word-break: break-all;
            line-height: 1.5;
        }
        .result a:hover { text-decoration: underline; }
        .result-meta {
            font-family: 'JetBrains Mono', monospace;
            font-size: 12px;
            color: var(--text-dim);
            margin-top: 6px;
        }

        .no-results {
            text-align: center;
            padding: 48px 0;
            color: var(--text-dim);
            font-size: 15px;
        }

        .footer {
            margin-top: 48px;
            padding-top: 20px;
            border-top: 1px solid var(--card-border);
            font-size: 12px;
            color: var(--text-dim);
            text-align: center;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="logo">
            <div class="logo-icon">S</div>
            <div class="logo-text">ICS <span>Search Engine</span></div>
        </div>

        <form method="GET">
            <div class="search-box">
                <input type="text" name="q" value="{{query}}" placeholder="Search ICS web pages..." autofocus>
                <button type="submit">Search</button>
            </div>
        </form>

        {% if stats %}
            <div class="stats">
                Found <strong>{{stats.match_count}}</strong> results in <strong>{{stats.elapsed_ms}} ms</strong>
                &nbsp;&middot;&nbsp; Mode: <strong>{{mode_label}}</strong>
            </div>
        {% endif %}

        {% if stats and not results %}
            <div class="no-results">Your search did not match any documents.</div>
        {% endif %}

        {% for r in results %}
            <div class="result">
                <div class="result-rank">#{{loop.index}}</div>
                <a href="{{r.url}}" target="_blank">{{r.url}}</a>
                <div class="result-meta">score: {{ "%.6f"|format(r.score) }} &nbsp;&middot;&nbsp; doc_id: {{r.doc_id}}</div>
            </div>
        {% endfor %}

        <div class="footer">
            CS121 / INF141 Search Engine &middot; Developer Track &middot; {{doc_count}} documents indexed
        </div>
    </div>
</body>
</html>
"""

MODE_LABELS = {"pagerank": "TF-IDF + PageRank"}


@app.route("/", methods=["GET"])
def home():
    """Render the home page and, if present, execute the user's query."""
    query = request.args.get("q", "")
    mode = "pagerank"

    results = []
    stats = None
    if query:
        search_out = engine.search(query, top_k=20, ranking_mode="pagerank")
        results = search_out["results"]
        stats = search_out

    return render_template_string(
        HTML_TEMPLATE,
        query=query,
        results=results,
        stats=stats,
        mode=mode,
        mode_label=MODE_LABELS[mode],
        doc_count=f"{engine.n_docs:,}",
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
