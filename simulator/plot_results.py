"""Generate report-ready PNG and SVG charts from simulator benchmark results."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

RESULTS_DIR = Path(__file__).resolve().parent / "results"
FIGURES_DIR = RESULTS_DIR / "figures"

# Cohesive accessible scientific color palette
PALETTE = {
    "fcfs": "#dc2626",            # Danger Red
    "static_priority": "#94a3b8", # Slate Gray
    "greedy_ratio": "#f59e0b",    # Amber
    "static_ilp": "#2563eb",      # Blue
    "proposed": "#059669",        # Emerald Green
}

ORDER = ["fcfs", "static_priority", "greedy_ratio", "static_ilp", "proposed"]
SHORT_LABELS = ["FCFS\n(Lab 7)", "Static\nPriority", "Greedy\n(W/p)", "Static\nILP", "Proposed\n(Ours)"]


def _save_both(fig: plt.Figure, stem: str) -> None:
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    for ext in ("png", "svg"):
        fig.savefig(FIGURES_DIR / f"{stem}.{ext}", dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_baseline_metrics(summary: dict) -> None:
    c = summary["scenario_c"]
    colors = [PALETTE[m] for m in ORDER]
    x = np.arange(len(ORDER))

    fig, axes = plt.subplots(2, 3, figsize=(14.5, 8.2))
    fig.suptitle(
        "24-Hour Smart Classroom Evaluation: 5 Baselines × 6 Metrics (1,440 Steps, Budget = 3,000 W)",
        fontsize=13.5,
        fontweight="bold",
        y=0.98,
    )

    panels = [
        ("conflict_rate_pct", "Conflict Rate (%)", "Lower is better (Target: 0%)"),
        ("overload_count", "Power Overload Count (steps)", "Lower is better (Target: 0)"),
        ("state_switching_per_hr", "State Switching (transitions / hr)", "Lower is better (Anti-thrashing)"),
        ("rule_satisfaction_pct", "Rule Satisfaction (%)", "Higher is better"),
        ("resource_utilization_pct", "Utilization During Overload (%)", "Target: <= 100%"),
        ("latency_mean_ms", "Mean Decision Latency (ms)", "Target: < 10 ms"),
    ]

    for ax, (key, title, subtitle) in zip(axes.flat, panels):
        vals = [c[m][key] for m in ORDER]
        bars = ax.bar(x, vals, color=colors, width=0.62, edgecolor="#1e293b", linewidth=0.5)
        ax.set_title(f"{title}\n{subtitle}", fontsize=10.5, fontweight="bold", pad=8)
        ax.set_xticks(x)
        ax.set_xticklabels(SHORT_LABELS, fontsize=8.5)
        ax.grid(axis="y", linestyle="--", alpha=0.35)
        ax.set_axisbelow(True)
        ymax = max(vals) if max(vals) > 0 else 1.0
        ax.set_ylim(0, ymax * 1.24)
        for bar, val in zip(bars, vals):
            fmt = f"{val:.2f}" if isinstance(val, float) and val < 10 else f"{val:.1f}" if isinstance(val, float) else f"{val:d}"
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + ymax * 0.03,
                fmt,
                ha="center",
                va="bottom",
                fontsize=8.3,
                fontweight="bold",
                color="#0f172a",
            )
        if key == "resource_utilization_pct":
            ax.axhline(100.0, color="#dc2626", linestyle="--", linewidth=1.2, label="100% Cap")
            ax.legend(fontsize=8, loc="upper right")
        if key == "latency_mean_ms":
            ax.axhline(10.0, color="#dc2626", linestyle="--", linewidth=1.2, label="10 ms Target")
            ax.legend(fontsize=8, loc="upper right")

    fig.tight_layout(rect=[0, 0, 1, 0.94])
    _save_both(fig, "baseline_metrics_comparison")


def plot_24h_power_trace(trace_data: dict) -> None:
    hours = trace_data["hours"]
    budget = trace_data["power_budget_w"]
    pt = trace_data["power_traces"]

    fig, ax = plt.subplots(figsize=(13.5, 4.8))
    ax.plot(hours, pt["fcfs"], color=PALETTE["fcfs"], linewidth=1.1, alpha=0.75, label="FCFS (Lab 7 — No Power Cap)")
    ax.plot(hours, pt["static_ilp"], color=PALETTE["static_ilp"], linewidth=1.15, alpha=0.72, linestyle="-.", label="Static-Weight ILP")
    ax.plot(hours, pt["proposed"], color=PALETTE["proposed"], linewidth=1.5, alpha=0.92, label="Proposed Method (KCG-ILP + Aging)")
    ax.axhline(budget, color="#b91c1c", linestyle="--", linewidth=1.8, label=f"Power Budget Limit ({budget:,.0f} W)")

    ax.fill_between(hours, budget, np.maximum(pt["fcfs"], budget), color=PALETTE["fcfs"], alpha=0.10, label="FCFS Overload Region")
    ax.set_title("24-Hour Smart Classroom Total Active Power Trace (1-Min Resolution)", fontsize=13, fontweight="bold")
    ax.set_xlabel("Hour of Day (0–24 h)", fontsize=10.5)
    ax.set_ylabel("Total Active Power (W)", fontsize=10.5)
    ax.set_xlim(0, 24)
    ax.set_xticks(range(0, 25, 2))
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="upper left", ncol=3, fontsize=8.8, frameon=True)
    fig.tight_layout()
    _save_both(fig, "classroom_24h_power_trace")


def plot_waiting_time_ablation(summary: dict) -> None:
    c = summary["scenario_c"]
    methods = ["static_priority", "greedy_ratio", "static_ilp", "proposed"]
    labels = ["Static Priority\n+ CG", "Greedy (W/p)\n+ CG", "Static-Weight\nILP (No Aging)", "Proposed Method\n(Adaptive + Queue)"]
    x = np.arange(len(methods))
    w = 0.34

    mean_vals = [c[m]["waiting_time_mean_min"] for m in methods]
    max_vals = [c[m]["waiting_time_max_min"] for m in methods]

    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    b1 = ax.bar(x - w / 2, mean_vals, width=w, color="#3b82f6", edgecolor="#1e293b", linewidth=0.5, label="Mean Waiting Time (min)")
    b2 = ax.bar(x + w / 2, max_vals, width=w, color="#f97316", edgecolor="#1e293b", linewidth=0.5, label="Max Waiting Time (min)")

    ax.set_title("Starvation & Fairness Ablation: Waiting Time of Deferred Rules", fontsize=12.5, fontweight="bold")
    ax.set_ylabel("Waiting Time (minutes)", fontsize=10.5)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9.5)
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    ax.set_axisbelow(True)
    ymax = max(max_vals + mean_vals + [1.0])
    ax.set_ylim(0, ymax * 1.22)
    for bar in list(b1) + list(b2):
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + ymax * 0.02, f"{h:.1f}", ha="center", va="bottom", fontsize=8.8, fontweight="bold")

    ax.legend(fontsize=9.2)
    fig.tight_layout()
    _save_both(fig, "waiting_time_ablation")


def plot_scalability_curve(summary: dict) -> None:
    rows = summary["scenario_d"]
    n_vals = [r["num_rules"] for r in rows]
    p_mean = [r["proposed_mean_ms"] for r in rows]
    p_p95 = [r["proposed_p95_ms"] for r in rows]
    g_mean = [r["greedy_mean_ms"] for r in rows]

    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    ax.plot(n_vals, p_mean, marker="o", linewidth=2.2, color=PALETTE["proposed"], label="Proposed KCG-ILP / Fallback (Mean)")
    ax.plot(n_vals, p_p95, marker="s", linewidth=1.6, linestyle="--", color="#0f766e", label="Proposed KCG-ILP / Fallback (P95)")
    ax.plot(n_vals, g_mean, marker="^", linewidth=1.8, color=PALETTE["greedy_ratio"], label="Greedy (W/p) + CG (Mean)")
    ax.axhline(10.0, color="#dc2626", linestyle=":", linewidth=1.6, label="10 ms Real-Time Target (N <= 30)")
    ax.axvline(100, color="#64748b", linestyle="--", linewidth=1.2, alpha=0.8, label="Fallback Threshold (N > 100)")

    ax.set_title("Scenario D: Decision Latency Scalability (N = 5 to 120 Rules)", fontsize=12.5, fontweight="bold")
    ax.set_xlabel("Number of Triggered Rules (N)", fontsize=10.5)
    ax.set_ylabel("Decision Latency (ms)", fontsize=10.5)
    ax.set_xticks(n_vals)
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(fontsize=8.8, loc="upper left")
    fig.tight_layout()
    _save_both(fig, "scalability_latency_curve")


def generate_all_plots() -> None:
    summary_path = RESULTS_DIR / "benchmark_summary.json"
    trace_path = RESULTS_DIR / "scenario_c_trace.json"
    if not summary_path.exists() or not trace_path.exists():
        raise FileNotFoundError("Run `python -m simulator.runner` first to produce benchmark data.")
    with summary_path.open("r", encoding="utf-8") as fh:
        summary = json.load(fh)
    with trace_path.open("r", encoding="utf-8") as fh:
        trace_data = json.load(fh)

    plot_baseline_metrics(summary)
    plot_24h_power_trace(trace_data)
    plot_waiting_time_ablation(summary)
    plot_scalability_curve(summary)
    print(f"Generated 4 report figures (PNG + SVG) in {FIGURES_DIR}")


if __name__ == "__main__":
    generate_all_plots()
