#!/usr/bin/env python3
"""Analyse Gini DOLAP : UN scénario (tous les corpus actifs du JSON).

    python3 analyser_gini_corpus.py --resultats resultats_corpus_v2 \
        --sortie resultats_gini_v2

Les comparaisons utilisent les requêtes textuellement distinctes déjà extraites.
Un seul optimum MOYEN, sans optimum strict, seuil de couverture ni permutation.
La couverture reste rapportée pour faciliter le contrôle scientifique.
"""
from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import math
import os
import random
import tempfile
import zipfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from corpus_config import active_specs, groups_for

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

ROOT = Path(__file__).resolve().parent
E, N = "exploratoire", "non_exploratoire"

TOL = 1e-9
SCALE = 1e6


def table(path, headers, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(headers)
        writer.writerows(rows)


def read_groups(file):
    if file is None:
        return {s.nom: s.groupe for s in active_specs()}
    groups = {}
    with Path(file).open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            name, group = row["corpus"], row["groupe"].strip()
            if not name or name in groups or group not in {E, N}:
                raise ValueError(f"Entrée de groupe invalide ou répétée : {name!r}.")
            groups[name] = group
    return groups


@contextmanager
def source(path=None):
    if path is None:
        path = ROOT / "resultats_corpus_v2"
        if not path.is_dir():
            path = ROOT / "resultats_corpus_sans_doublons"
        if not path.is_dir():
            path = path.with_suffix(".zip")
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        for folder in (path, path / "resultats_corpus_sans_doublons"):
            candidates = [folder, *sorted(folder.glob("analyse_*"), reverse=True)]
            for run in candidates:
                if (run / "distributions.csv").is_file():
                    yield lambda f: (run / f).read_text(encoding="utf-8-sig")
                    return
    elif path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            roots = [PurePosixPath(n).parent for n in archive.namelist()
                     if PurePosixPath(n).name == "distributions.csv"]
            if len(roots) != 1:
                raise ValueError("Le ZIP doit contenir une seule analyse de distributions.")
            yield lambda f: archive.read(str(roots[0] / f)).decode("utf-8-sig")
            return
    raise ValueError(f"Distributions introuvables dans {path}. Préciser --resultats.")


@dataclass
class Inputs:
    names: tuple
    features: tuple
    analyzed: dict
    known: dict
    counts: dict


def read_input(read):
    def rows(file):
        return csv.DictReader(io.StringIO(read(file), newline=""))
    analyzed = {}
    for row in rows("bilan.csv"):
        name = row["corpus"]
        unique, ok, rejected = (int(row[k]) for k in ("distinctes", "analysees", "rejetees"))
        if not name or name in analyzed or min(ok, rejected) < 0 or unique != ok + rejected:
            raise ValueError(f"Bilan de requêtes distinctes invalide pour {name!r}.")
        analyzed[name] = ok
    known = {}
    for row in rows("couverture.csv"):
        name, feature = row["corpus"], row["feature"]
        pair = (name, feature)
        n, tot, missing = (int(row[k]) for k in ("valeurs_connues", "analysables", "indeterminees"))
        if (not feature or "/" in feature or "\\" in feature or feature in {".",".."}
                or name not in analyzed or pair in known or tot != analyzed[name]
                or min(n, missing) < 0 or n + missing != tot):
            raise ValueError(f"Couverture invalide pour {pair}.")
        known[pair] = n
    features = tuple(sorted({f for _, f in known}))
    if not features or set(known) != set(itertools.product(analyzed, features)):
        raise ValueError("Couverture incomplète pour les corpus et les features.")
    counts = {key: {} for key in known}
    for row in rows("distributions.csv"):
        key, value = (row["corpus"], row["feature"]), row["valeur"]
        count = int(row["effectif"])
        if key not in counts or value == "" or value in counts[key] or count < 0:
            raise ValueError(f"Ligne de distribution invalide ou répétée pour {key}, {value!r}.")
        counts[key][value] = count
    for key, histogram in counts.items():
        if sum(histogram.values()) != known[key]:
            raise ValueError(f"La somme des effectifs diffère de la couverture pour {key}.")
    return Inputs(tuple(analyzed), features, analyzed, known, counts)


def frequency_ginis(counts):
    """(Gini empirique classique, Gini ramené au maximum du support fini)."""
    ordered = sorted(counts)
    k, n = len(ordered), sum(ordered)
    if not n:
        return None, None
    if k == 1:
        return 0.0, 0.0
    # Somme des différences absolues sur les paires non ordonnées.
    total_diff = sum((2 * i - k - 1) * c for i, c in enumerate(ordered, 1))
    return total_diff / (k*n), total_diff / ((k-1)*n)


def numeric_gini(histogram):
    """Gini empirique des valeurs numériques elles-mêmes, fourni à titre distinct."""
    bins = Counter()
    for value, count in histogram.items():
        if count:
            try:
                x = int(value)
            except ValueError:
                return None
            if x < 0:
                return None
            bins[x] += count
    population = sum(bins.values())
    total = sum(x * n for x, n in bins.items())
    if not total:
        return None
    lower_count = lower_sum = diff = 0
    for x, n in sorted(bins.items()):
        diff += n * (x * lower_count - lower_sum)
        lower_count += n
        lower_sum += n*x
    return diff / (population * total)


def coefficients(data, names):
    shape = len(data.features), len(names)
    g = np.full(shape, np.nan)
    r = np.full(shape, np.nan)
    rows, supports = [], []
    for j, f in enumerate(data.features):
        # Les lignes explicites de fréquence zéro de l'export peuvent provenir
        # du corpus exclu. Seules les observations positives fixent le support.
        values = sorted({v for n in names for v, count in data.counts[n, f].items() if count > 0})
        supports.extend((f, v) for v in values)
        for i, n in enumerate(names):
            histogram = data.counts[n, f]
            raw, norm = frequency_ginis(histogram.get(v, 0) for v in values)
            if norm is not None:
                g[j, i] = norm
            ok, known = data.analyzed[n], data.known[n, f]
            rate = known/ok if ok else None
            if rate is not None:
                r[j, i] = rate
            rows.append((f, n, ok, known, ok-known, rate, len(values), raw, norm,
                         numeric_gini(histogram)))
    return g, r, rows, supports


@dataclass
class Solution:
    columns: tuple
    score: float
    upper: float  # borne supérieure du solveur, dans l'unité du score


def evaluate(contr, chosen):
    return float(contr[:, chosen].mean(axis=1).min())


def solve_all_sizes(contr):
    """Pour chaque taille k, maximise la plus petite somme de contrastes / k."""
    nr, p = contr.shape
    if p == 0 or nr == 0 or not np.isfinite(contr).all():
        raise ValueError("L'optimisation requiert au moins une feature et des contrastes finis.")
    # Variable z = borne inférieure des sommes mises à l'échelle. A x - z >= 0.
    A = np.vstack((np.column_stack((SCALE * contr, -np.ones(nr))), np.r_[np.ones(p), 0]))
    c = np.r_[np.zeros(p), -1.0]
    integer = np.r_[np.ones(p), 0]
    bounds = Bounds(np.r_[np.zeros(p), -p*SCALE], np.r_[np.ones(p), p*SCALE])
    results = []
    one = contr.min(axis=0)
    for k in range(1, p+1):
        if k == 1 or k == p:
            chosen = (int(np.argmax(one)),) if k == 1 else tuple(range(p))
            score = evaluate(contr, chosen)
            results.append(Solution(chosen, score, score))
            continue
        limits = LinearConstraint(A, np.r_[np.zeros(nr), k], np.r_[np.full(nr, np.inf), k])
        opt = milp(c, integrality=integer, bounds=bounds, constraints=limits, options={"mip_rel_gap": 0.0})
        if opt.status != 0:
            raise RuntimeError(f"Optimum non certifié pour k={k} : {opt.message}")
        chosen = tuple(map(int, np.flatnonzero(opt.x[:p] > .5)))
        if len(chosen) != k:
            raise RuntimeError(f"Solution de cardinalité incorrecte pour k={k}.")
        score = evaluate(contr, chosen)
        upper = -float(opt.mip_dual_bound) / (SCALE*k)
        if not math.isfinite(upper) or abs(upper - score) > TOL:
            raise RuntimeError(f"Écart de certification pour k={k} : {upper-score:.3g}.")
        results.append(Solution(chosen, score, max(upper, score)))
    return results


def winner(contr, solutions, canonical=True):
    # Les tailles arrivent en ordre croissant. Un écart <= TOL est une égalité numérique.
    upper = max(s.upper for s in solutions)
    best = next(s for s in solutions if s.score >= upper - TOL)
    if not canonical or len(best.columns) == contr.shape[1]:
        return best
    p, k = contr.shape[1], len(best.columns)
    if k == 1:
        col = next(i for i, s in enumerate(contr.min(axis=0)) if s >= upper - TOL)
        return Solution((col,), evaluate(contr, (col,)), upper)
    # Parmi les ex aequo de la taille retenue, choix alphabétique reproductible.
    # Les blocs de 12 bits évitent des coefficients exponentiels de grande amplitude.
    lower, higher = np.zeros(p), np.ones(p)
    target = SCALE*k*(upper-TOL)
    limits = LinearConstraint(np.vstack((SCALE*contr, np.ones(p))),
                              np.r_[np.full(len(contr), target), k], np.r_[np.full(len(contr), np.inf), k])
    for start in range(0, p, 12):
        stop = min(start + 12, p)
        c = np.zeros(p)
        c[start:stop] = -np.exp2(np.arange(stop-start-1, -1, -1))
        opt = milp(c, integrality=np.ones(p), bounds=Bounds(lower, higher), constraints=limits,
                   options={"mip_rel_gap": 0.0})
        if opt.status != 0:
            raise RuntimeError(f"Départage non résolu : {opt.message}")
        lower[start:stop] = higher[start:stop] = np.rint(opt.x[start:stop])
    chosen = tuple(map(int, np.flatnonzero(lower)))
    score = evaluate(contr, chosen)
    if len(chosen) != k or upper - score > TOL + 1e-12:
        raise RuntimeError("Le sous-ensemble départagé ne satisfait pas la borne annoncée.")
    return Solution(chosen, score, upper)


def blocks_for(gap, pairs, labels):
    a, b = np.asarray(pairs).T
    ee = labels[a] & labels[b]
    nn = ~labels[a] & ~labels[b]
    return gap[ee], gap[nn], gap[~(ee | nn)]


def contrasts(blocks):
    """Contrastes du seul critère moyen ; pas de critère strict."""
    ee, nn, between = blocks
    return between.mean(axis=0) - np.stack((ee.mean(axis=0), nn.mean(axis=0)))


def scores(blocks, chosen):
    """Le seul critère scientifique utilisé : M = inter - max(intra_E,intra_N)."""
    ee, nn, between = [rows[:, chosen].mean(axis=1) for rows in blocks]
    e, n, b = (float(np.mean(x)) for x in (ee, nn, between))
    return dict(intra_E=e, intra_N=n, inter=b, score_moyen=b-max(e,n))


def save_matrix(folder, file, matrix, names):
    rows = ([n, *[float(v) if np.isfinite(v) else None for v in row]]
            for n, row in zip(names, matrix))
    table(folder/(file+".csv"), ["corpus", *names], rows)


def draw(path, matrix, names, labels, fs, coverage, title):
    """Carte des écarts et tableau de couverture aligné sur les lignes des corpus."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter
    nc, nf = len(names), len(fs)
    height = max(5.8, .53*nc+1.8)
    # Garder ensemble le numéro de colonne et le nom de la feature.
    lines, current = [], ""
    for idx, f in enumerate(fs, 1):
        entry = f"F{idx}  {f}"
        joined = (current + "     ·     " + entry) if current else entry
        if current and len(joined)>max(86,nf*4):
            lines.append(current)
            current = entry
        else:
            current = joined
    lines.append(current)
    footer = .21 + .024*(len(lines)-1)
    width = max(8.6,.56*nc+3.8) + .63*nf
    with plt.rc_context({"font.family":"DejaVu Sans", "pdf.fonttype":42}):
        fig = plt.figure(figsize=(width, height + .25*len(lines)), facecolor="white")
        try:
            grid = fig.add_gridspec(1,3,width_ratios=[nc, max(1.7,nf*1.3),.30],
                                    left=.145, right=.93, bottom=footer, top=.78, wspace=.22)
            ax, cv, bar = [fig.add_subplot(grid[0,i]) for i in range(3)]
            cmap = plt.get_cmap("viridis").copy()
            cmap.set_bad("#e3e7e9")
            im = ax.imshow(matrix,cmap=cmap,vmin=0,vmax=1,aspect="auto",interpolation="nearest")
            ax.set_xticks(range(nc),names,rotation=38,ha="right",rotation_mode="anchor")
            ax.set_yticks(range(nc),names)
            ax.tick_params(length=0,labelsize=9,pad=5)
            split = int(labels.sum())
            for start,stop,label in ((0,split,"Exploratoires"),(split,nc,"Non exploratoires")):
                ax.text((start+stop)/(2*nc),1.026,label,transform=ax.transAxes,
                        ha="center",va="bottom",fontsize=9,color="#354e58")
            ax.axhline(split-.5,color="white",lw=2)
            ax.axvline(split-.5,color="white",lw=2)
            for i, j in itertools.product(range(nc), repeat=2):
                val = matrix[i,j]
                if np.isfinite(val):
                    digits = format(val, ".2g") if 0 < val < .005 else f"{val:.2f}"
                    red, green, blue = cmap(val)[:3]
                    def linear(x):
                        return x/12.92 if x <= .04045 else ((x+.055)/1.055)**2.4
                    lum = .2126*linear(red)+.7152*linear(green)+.0722*linear(blue)
                    color = "white" if lum < .179 else "black"
                    text = digits.replace(".",",")
                else:
                    text, color = "n.d.", "#556773"
                ax.text(j,i,text,ha="center",va="center",fontsize=8.3,color=color)
            cv.set(xlim=(-.5,nf-.5),ylim=(nc-.5,-.5))
            cv.set_xticks(range(nf),[f"F{i+1}" for i in range(nf)])
            cv.xaxis.tick_top()
            cv.tick_params(length=0,labelsize=8,pad=3)
            cv.set_yticks([])
            cv.set_title("Couverture (%)",fontsize=9,pad=15)
            for i in range(nc):
                if i % 2 == 0:
                    cv.axhspan(i-.5,i+.5,color="#eaf2f2",zorder=0)
                for j in range(nf):
                    r = coverage[j,i]
                    text = f"{100*r:.2f}".replace(".",",") if np.isfinite(r) else "n.d."
                    cv.text(j,i,text,va="center",ha="center",fontsize=8.4,color="#213d47")
            cv.axhline(split-.5,color="#9caaaf",lw=1)
            for axes in (ax,cv):
                for sp in axes.spines.values():
                    sp.set_visible(False)
            cb=fig.colorbar(im,cax=bar,ticks=np.linspace(0,1,6))
            cb.outline.set_visible(False)
            cb.ax.yaxis.set_major_formatter(FuncFormatter(lambda v,_: f"{v:.1f}".replace(".",",")))
            cb.ax.tick_params(labelsize=8,length=0)
            cb.set_label("Écart absolu de Gini",fontsize=9)
            fig.text(.055,.95,title,fontsize=15,fontweight="semibold",ha="left",color="#142e39")
            subtitle = fs[0] if nf == 1 else f"{nf} features"
            fig.text(.055,.895,f"{nc} corpus actifs  ·  {subtitle}",
                     fontsize=10,color="#365a62")
            for i,line in enumerate(lines):
                fig.text(.055,.03+.027*(len(lines)-1-i),line,fontsize=8,color="#294a51")
            fig.savefig(path,dpi=160,facecolor="white")
        finally:
            plt.close(fig)


def select_and_write(folder, data, names, group_map, g, rates):
    """Optimise exclusivement la séparation MOYENNE, pour tous les corpus actifs."""
    pool = np.flatnonzero(np.isfinite(g).all(axis=1))
    if len(pool) == 0:
        raise ValueError("Gini : aucune feature ayant un Gini défini dans tous les corpus actifs.")
    features = [data.features[i] for i in pool]
    labels = np.array([group_map[n] == E for n in names])
    if min(int(labels.sum()), int((~labels).sum())) < 2:
        raise ValueError("Gini : au moins deux corpus exploratoires et deux non exploratoires sont requis.")
    pairs = list(itertools.combinations(range(len(names)), 2))
    a, b = np.asarray(pairs).T
    gap = np.abs(g[pool][:, a] - g[pool][:, b]).T
    blocks = blocks_for(gap, pairs, labels)
    objective = contrasts(blocks)
    per_size = solve_all_sizes(objective)
    best = winner(objective, per_size)
    chosen = list(best.columns)
    selected = [features[j] for j in chosen]
    optimum_dir = folder / "optimum_moyen"
    optimum_dir.mkdir()
    result = scores(blocks, chosen)
    report = {
        "etat": "ok", "critere": "optimum_moyen_uniquement", "corpus": names,
        "groupes": {n: group_map[n] for n in names},
        "features_total": len(data.features), "features_eligibles": len(pool),
        "optimum_moyen": {"features": selected, **result,
                           "borne_superieure": max(s.upper for s in per_size)},
        "toutes_features": scores(blocks, tuple(range(len(pool)))),
        "seuil_couverture": "aucun", "tolerance": TOL,
    }
    table(optimum_dir / "scores_individuels.csv",
          ["feature", "intra_E", "intra_N", "inter", "score_moyen", "gini_moyen_E", "gini_moyen_N"],
          ([f, *stats.values(), float(g[i, labels].mean()), float(g[i, ~labels].mean())]
           for i, f, stats in ((i, data.features[i], scores(blocks, (j,)))
                               for j, i in enumerate(pool))))
    profiles = []
    for solution in per_size:
        item = best if len(solution.columns) == len(best.columns) else solution
        profiles.append((len(item.columns), item.score, solution.upper,
                         " | ".join(features[j] for j in item.columns)))
    table(optimum_dir / "optima_par_taille.csv",
          ["nombre_features", "score_moyen", "borne_superieure", "features"], profiles)
    indices = pool[chosen]
    matrix = np.abs(g[indices, :, None] - g[indices, None, :]).mean(axis=0)
    save_matrix(optimum_dir, "matrice_optimum_moyen", matrix, names)
    draw(optimum_dir / "heatmap_optimum_moyen.png", matrix, names, labels,
         selected, rates[indices], "Séparation moyenne — optimum des corpus actifs")
    (optimum_dir / "resume.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    # Carte globale sur toutes les features à distributions définies, sans optimisation.
    global_matrix = np.abs(g[pool, :, None] - g[pool, None, :]).mean(axis=0)
    save_matrix(folder, "matrice_globale", global_matrix, names)
    draw(folder / "heatmap_globale.png", global_matrix, names, labels, features,
         rates[pool], "Toutes les features définies")
    print(f"  Gini : {len(names)} corpus actifs, optimum moyen : {selected} | M={result['score_moyen']:.6f}", flush=True)
    return report


def run(input_path=None, output=None):
    """Exécution autonome : un seul scénario déterminé par corpus_config.json."""
    with source(input_path) as read:
        data = read_input(read)
    group_map = groups_for(data.names)
    names = [n for label in (E, N) for n in data.names if group_map[n] == label]
    labels = np.array([group_map[n] == E for n in names])
    if min(int(labels.sum()), int((~labels).sum())) < 2:
        raise ValueError("Il faut au moins deux corpus actifs dans chaque groupe pour calculer le critère moyen.")
    parent = Path(output or ROOT / "resultats_gini_v2").expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".gini-") as tmp:
        stage = Path(tmp) / "resultats"
        stage.mkdir()
        g, rates, coverage_rows, supports = coefficients(data, names)
        table(stage / "gini_couverture.csv",
              ["feature", "corpus", "analysees", "connues", "indeterminees", "couverture",
               "taille_support", "gini_classique_frequences", "gini_normalise_frequences",
               "gini_valeurs_numeriques"], coverage_rows)
        table(stage / "support.csv", ["feature", "valeur"], supports)
        per_feature = stage / "par_feature"
        per_feature.mkdir()
        for i, feature in enumerate(data.features):
            matrix = np.abs(g[i, :, None] - g[i, None, :])
            save_matrix(per_feature, feature, matrix, names)
            draw(per_feature / (feature + ".png"), matrix, names, labels,
                 [feature], rates[i:i+1], "Concentration des valeurs")
        select_and_write(stage, data, names, group_map, g, rates)
        final = parent / f"gini_{datetime.now():%Y%m%d-%H%M%S-%f}_{os.getpid()}"
        stage.rename(final)
    print(f"Résultats Gini : {final}")
    return final


def main():
    from ensemble_entrees import optimal
    optimal('gini', figure=False)


if __name__=="__main__": main()
