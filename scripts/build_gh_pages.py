"""Build static GitHub Pages bundle into docs/ from Single Source of Truth."""

from __future__ import annotations

import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_SRC = PROJECT_ROOT / "dashboard" / "static"
RESULTS_DIR = PROJECT_ROOT / "simulator" / "results"
FIGURES_SRC = RESULTS_DIR / "figures"
DOCS_OUT = PROJECT_ROOT / "docs"


def build() -> Path:
    if DOCS_OUT.exists():
        shutil.rmtree(DOCS_OUT)
    DOCS_OUT.mkdir(parents=True, exist_ok=True)

    # 1. Copy dashboard static site files (HTML, CSS, JS, vendored Chart.js & Cytoscape.js)
    shutil.copytree(STATIC_SRC, DOCS_OUT, dirs_exist_ok=True)

    # 2. Copy pre-computed benchmark summary JSON for offline/static Benchmark tab
    summary_src = RESULTS_DIR / "benchmark_summary.json"
    if summary_src.exists():
        data_out = DOCS_OUT / "data"
        data_out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(summary_src, data_out / "benchmark_summary.json")

    # 3. Copy generated report SVG/PNG figures
    if FIGURES_SRC.exists():
        fig_out = DOCS_OUT / "figures"
        fig_out.mkdir(parents=True, exist_ok=True)
        for item in FIGURES_SRC.iterdir():
            if item.is_file() and item.suffix.lower() in {".svg", ".png"}:
                shutil.copy2(item, fig_out / item.name)

    # 4. Disable Jekyll processing on GitHub Pages
    (DOCS_OUT / ".nojekyll").write_text("", encoding="utf-8")

    # 5. Strip macOS metadata files if any were copied
    for ds in DOCS_OUT.rglob(".DS_Store"):
        ds.unlink()

    print(f"Built GitHub Pages static bundle at {DOCS_OUT}")
    return DOCS_OUT


if __name__ == "__main__":
    build()
