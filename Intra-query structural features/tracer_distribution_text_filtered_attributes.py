"""Plot the empirical distribution of feature 12 from the DOLAP report."""
import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent
FEATURE = "filtered_attributes_by_literal_type.text"
EXPLORATORY = ["Arenas", "ESW", "Crossfilter", "SQLshare", "CypherTurn"]
NON_EXPLORATORY = [
    "CypherBench", "GQLBench", "Graphiti", "MindTheQuery", "SM3",
    "SpCQL", "SynthCypher", "Text2Cypher_2024", "zograscope",
]
CORPORA = EXPLORATORY + NON_EXPLORATORY


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    candidates = [
        ROOT / "resultats_finale" / "Rapports_HTML" / "probabilites_js.csv",
        ROOT / "Rapports_HTML" / "probabilites_js.csv",
    ]
    source = args.csv or next((p for p in candidates if p.is_file()), None)
    if source is None or not source.is_file():
        parser.error("CSV introuvable. Indiquer --csv chemin/probabilites_js.csv")
    output = args.output or (ROOT / "resultats_finale" /
                             "distribution_text_filtered_attributes.pdf")
    output.parent.mkdir(parents=True, exist_ok=True)

    # Count the queries with 0, 1, or at least 2 text-filtered attributes.
    counts = {name: [0, 0, 0] for name in CORPORA}
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["feature"] != FEATURE or row["corpus"] not in counts:
                continue
            value = int(row["valeur"])
            count = int(row["effectif"])
            if value < 0 or count < 0:
                raise ValueError(f"Invalid distribution row: {row}")
            counts[row["corpus"]][min(value, 2)] += count

    data = np.array([counts[name] for name in CORPORA], dtype=float)
    totals = data.sum(axis=1)
    if np.any(totals == 0):
        missing = [name for name, n in zip(CORPORA, totals) if n == 0]
        raise ValueError(f"Missing feature distribution: {missing}")
    percentages = 100 * data / totals[:, None]

    # A compact, vector figure suitable for inclusion in the paper.
    fig, ax = plt.subplots(figsize=(7.0, 5.0))
    y = np.arange(len(CORPORA), dtype=float) * 1.15
    y[len(EXPLORATORY):] += 0.55
    left = np.zeros(len(CORPORA))
    for i, label in enumerate(["0", "1", r"$\geq 2$"]):
        ax.barh(y, percentages[:, i], left=left, height=0.76,
                label=label, edgecolor="white", linewidth=0.45)
        left += percentages[:, i]

    labels = [("E" if name in EXPLORATORY else "N") + " · " + name
              for name in CORPORA]
    ax.set_yticks(y, labels, fontsize=15)
    ax.invert_yaxis()
    ax.axhline((y[len(EXPLORATORY)-1] + y[len(EXPLORATORY)]) / 2,
               color="0.45", linestyle="--", linewidth=0.8)
    ax.set_xlim(0, 100)
    ax.set_xticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.tick_params(axis="x", labelsize=11)
    ax.tick_params(axis="y", length=0)
    ax.set_xlabel("Proportion of queries", fontsize=16)
    ax.legend(title="Number of text-filtered attributes", ncol=3,
              loc="lower center", bbox_to_anchor=(0.5, 1.01),
              frameon=False, fontsize=16, title_fontsize=16)
    ax.spines[["top", "right", "left"]].set_visible(False)
    fig.tight_layout(pad=0.4)
    fig.savefig(output, bbox_inches="tight", pad_inches=0.035)
    plt.close(fig)

    print(f"{'Corpus':22s} {'0':>8s} {'1':>8s} {'>=2':>8s} {'Queries':>9s}")
    for name, p, n in zip(CORPORA, percentages, totals):
        print(f"{name:22s} {p[0]:7.2f}% {p[1]:7.2f}% {p[2]:7.2f}% {int(n):9d}")
    print(f"\nFigure: {output.resolve()}")


if __name__ == "__main__":
    main()
