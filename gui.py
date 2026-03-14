"""Tkinter GUI for the search engine.

This file is intentionally small. It wraps the retrieval engine with a simple
local desktop interface that is easy to demo live.
"""

import tkinter as tk
from retrieval import SearchEngineM2


class SearchGUI:
    """Simple desktop search interface backed by the retrieval engine."""

    def __init__(self, root):
        """Build the window layout and initialize the search engine."""
        self.root = root
        self.root.title("CS121/INF141 Search Engine")
        self.root.geometry("800x600")
        self.root.configure(bg="#003262")

        # The GUI assumes the generated index lives in ./index_out.
        index_path = "index_out/final_index.tsv"
        doc_table_path = "index_out/doc_table.tsv"
        self.engine = SearchEngineM2(index_path, doc_table_path)

        # Top area: query box + search button.
        self.top_frame = tk.Frame(root, bg="#003262", pady=10)
        self.top_frame.pack(fill=tk.X)

        self.query_var = tk.StringVar()
        self.search_entry = tk.Entry(self.top_frame, textvariable=self.query_var, font=("Sans", 14))
        self.search_entry.pack(side=tk.LEFT, padx=10, expand=True, fill=tk.X)
        self.search_entry.bind("<Return>", lambda event: self.perform_search())

        self.search_btn = tk.Button(
            self.top_frame,
            text="Search",
            command=self.perform_search,
            bg="#FDB515",
            fg="black",
            highlightbackground="#003262",
            font=("Sans", 12, "bold"),
        )
        self.search_btn.pack(side=tk.LEFT, padx=10)

        # Status line: show result count and latency.
        self.stats_label = tk.Label(root, text="", font=("Sans", 10), bg="#003262", fg="#FDB515")
        self.stats_label.pack(fill=tk.X, padx=15)

        # Main results area.
        self.text_area = tk.Text(
            root,
            wrap=tk.WORD,
            font=("Sans", 12),
            bg="white",
            fg="#003262",
            highlightthickness=0,
            borderwidth=0,
        )
        self.text_area.pack(expand=True, fill=tk.BOTH, padx=15, pady=10)

    def perform_search(self):
        """Read the query from the input box, run search, and render results."""
        query = self.query_var.get().strip()
        self.text_area.delete("1.0", tk.END)

        if not query:
            self.stats_label.config(text="Please enter a query")
            return

        results = self.engine.search(query, top_k=20)
        match_count = results.get("match_count", 0)
        elapsed = results.get("elapsed_ms", 0.0)
        self.stats_label.config(text=f"Found {match_count} results in {elapsed:.2f} ms")

        items = results.get("results", [])
        if not items:
            self.text_area.insert(tk.END, "Your search did not match any documents.\n")
            return

        for i, res in enumerate(items, 1):
            url = res.get("url", "Unknown URL")
            score = res.get("score", 0.0)
            self.text_area.insert(tk.END, f"{i}. {url}\n")
            self.text_area.insert(tk.END, f"   Score: {score:.4f}\n\n")


if __name__ == "__main__":
    main_window = tk.Tk()
    app = SearchGUI(main_window)
    main_window.mainloop()
