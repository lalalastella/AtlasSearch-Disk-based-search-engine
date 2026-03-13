from flask import Flask, render_template_string, request
from retrieval import SearchEngineM2
import os

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(BASE_DIR, "index_out", "final_index.tsv")
DOC_TABLE_PATH = os.path.join(BASE_DIR, "index_out", "doc_table.tsv")

engine = SearchEngineM2(INDEX_PATH, DOC_TABLE_PATH)

HTML_TEMPLATE = """
<!doctype html>
<html>
<head>
    <title>ICS Search Engine</title>
    <style>
        body { font-family: Arial; background:#003262; color:white; padding:30px;}
        input[type=text] { width:60%; padding:10px; font-size:16px;}
        button { padding:10px 20px; font-size:16px; background:#FDB515; border:none;}
        .result { background:white; color:black; padding:10px; margin-top:10px;}
    </style>
</head>
<body>
    <h1>ICS Search Engine</h1>
    <form method="GET">
        <input type="text" name="q" value="{{query}}" placeholder="Enter query">
        <button type="submit">Search</button>
    </form>

    {% if stats %}
        <p>Showing top {{results|length}} of {{stats.match_count}} results in {{stats.elapsed_ms}} ms</p>
    {% endif %}

    {% for r in results %}
        <div class="result">
            <a href="{{r.url}}" target="_blank">{{r.url}}</a><br>
            Score: {{ "%.8f"|format(r.score) }}
        </div>
    {% endfor %}
</body>
</html>
"""

@app.route("/", methods=["GET"])
def home():
    query = request.args.get("q", "")
    results = []
    stats = None

    if query:
        search_out = engine.search(query, top_k=20)
        results = search_out["results"]
        stats = search_out

    return render_template_string(
        HTML_TEMPLATE,
        query=query,
        results=results,
        stats=stats
    )

if __name__ == "__main__":
    app.run(debug=True)
    
