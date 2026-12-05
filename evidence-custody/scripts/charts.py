"""Draw the evaluation charts used in the report and the slides from results/*.json."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
# Validated two-series palette (lightness band, chroma, CVD and contrast checks pass on white).
PRE, POST = "#B87A30", "#008a7f"
INK, MUTED, GRID = "#203246", "#526476", "#E3E8EE"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": MUTED,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": .8, "axes.axisbelow": True,
    "legend.frameon": False, "text.color": INK,
})


def load(name):
    return json.loads((ROOT / "results" / name).read_text(encoding="utf-8"))


def save(figure, output, name):
    figure.tight_layout()
    figure.savefig(output / f"{name}.png", dpi=200)
    figure.savefig(output / f"{name}.pdf")
    plt.close(figure)


def phases(output):
    # Same instrumented client on both channels, one handoff at a time (the c = 1 level).
    level = load("performance.json")["levels"][0]
    pre, post = ({key: level[release]["latencyMs"][key]["median"] for key in level[release]["latencyMs"]}
                 for release in ("pre", "post"))
    labels = ["Endorse", "Order (submit)", "Commit wait", "Total"]
    keys = ["endorseMs", "orderMs", "commitWaitMs", "commitMs"]
    figure, axis = plt.subplots(figsize=(6.4, 3.0))
    y = range(len(labels))
    height = .36
    for offset, (summary, color, name) in enumerate(((pre, PRE, "Pre-audit (Raft, 1 node)"),
                                                      (post, POST, "Post-audit (SmartBFT, 4 nodes)"))):
        values = [summary.get(key) or 0 for key in keys]
        positions = [i + (offset - .5) * (height + .04) for i in y]
        axis.barh(positions, values, height=height, color=color, label=name)
        for position, value in zip(positions, values):
            if value:
                axis.text(value + 25, position, f"{value:,.0f} ms", va="center", fontsize=8, color=INK)
    axis.set_yticks(list(y), labels)
    axis.invert_yaxis()
    axis.set_xlabel("Median per transaction (ms), one handoff at a time")
    axis.grid(axis="y", visible=False)
    axis.legend(loc="lower center", bbox_to_anchor=(.5, 1.0), ncol=2, fontsize=8)
    axis.set_xlim(right=max(pre["commitMs"], post["commitMs"]) * 1.16)
    save(figure, output, "latency-phases")


def sweep(output):
    levels = load("performance.json")["levels"]
    concurrency = [level["concurrency"] for level in levels]
    for metric, label, name, fmt in (
            (lambda m: m["throughputTps"], "Committed transactions per second", "throughput", "{:.1f}"),
            (lambda m: m["latencyMs"]["commitMs"]["median"] / 1000, "Median commit latency (s)", "latency-load", "{:.2f} s"),
            (lambda m: m["transactionsPerBlock"], "Transactions per block", "block-fill", "{:.1f}")):
        figure, axis = plt.subplots(figsize=(4.6, 3.0))
        for release, color, title in (("pre", PRE, "Pre-audit"), ("post", POST, "Post-audit")):
            values = [metric(level[release]) for level in levels]
            axis.plot(concurrency, values, color=color, linewidth=2, marker="o", markersize=5, label=title)
            axis.annotate(fmt.format(values[-1]), (concurrency[-1], values[-1]), textcoords="offset points",
                          xytext=(6, 0), va="center", fontsize=8, color=INK)
        axis.set_xticks(concurrency)
        axis.set_xlabel("Concurrent handoffs")
        axis.set_ylabel(label)
        axis.set_ylim(bottom=0)
        axis.set_xlim(right=concurrency[-1] * 1.18)
        axis.legend(fontsize=8, loc="upper left")
        if name == "throughput":
            axis.annotate("10+ in flight: blocks reach\nthe 10-transaction cap and\nare cut without the 2 s wait",
                          (1.2, axis.get_ylim()[1] * .40), fontsize=7.5, color=MUTED)
        save(figure, output, name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "charts")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    phases(args.output)
    sweep(args.output)


if __name__ == "__main__":
    main()
