#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rapport DOLAP des corpus actifs : probabilités JS, concentrations Gini et couvertures.

A placer a cote de main.py (aucune dependance Python supplementaire).

A lancer APRES :
  python3 comparer_corpus_sans_doublons.py --corpus corpusExistant --sortie resultats_corpus_v2
  python3 analyser_gini_corpus.py --resultats resultats_corpus_v2 --sortie resultats_gini_v2

Puis :
  python3 rapporter_distributions_features.py

Ou avec chemins explicites :
  python3 rapporter_distributions_features.py \\
      --resultats resultats_corpus_v2 --gini resultats_gini_v2 \\
      --sortie rapports_distributions_v2

Sorties : index.html, rapport_corpus_actifs.html et trois CSV exhaustifs
(probabilites, concentrations ordonnées, couverture & Gini).
Le script ne re-analyse PAS les requetes et ne modifie PAS les anciens resultats.
Il verifie la coherence des CSV et recoupe les coefficients avec les sorties Gini.
"""

from __future__ import annotations

import argparse
import csv
import html
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional
from corpus_config import groups_for, active_specs

ROOT = Path(__file__).resolve().parent
COLORS = ["#0b7c91", "#2463b5", "#a75215", "#7b46a8", "#218050", "#b33762", "#76541b", "#495d70"]
OP_NAMES = {
    "equality": "Egalites", "inequality": "Inegalites", "ordering": "Comparaisons d'ordre",
    "membership": "Appartenances", "text": "Tests textuels", "presence": "Presence de valeur",
    "existence": "Tests d'existence", "other": "Autres predicats",
}
TYPE_NAMES = {
    "text": "Texte", "integer": "Entiers", "decimal_float": "Decimaux et flottants",
    "temporal": "Valeurs temporelles", "boolean": "Booleens",
}


def label_feature(name: str) -> str:
    defaults = {
        "filter_count": "Nombre de predicats avant agregation",
        "post_filter_count": "Nombre de predicats apres agregation",
        "filtered_attribute_count": "Attributs filtres distincts",
        "filtered_attributes_without_literal_type": "Attributs filtres sans type de litteral reconnu",
        "observed_literal_type_count": "Nombre de familles de litteraux observees",
        "projection_width": "Largeur de projection finale",
        "aggregation": "Type d'agregation",
        "aggregation_blocks.global": "Blocs d'agregation globale",
        "aggregation_blocks.grouped": "Blocs d'agregation groupee",
    }
    if name in defaults:
        return defaults[name]
    for prefix, text in (("filter_operators.", "Filtres avant agregation : "),
                         ("post_filter_operators.", "Filtres apres agregation : ")):
        if name.startswith(prefix):
            return text + OP_NAMES.get(name[len(prefix):], name[len(prefix):])
    prefix = "filtered_attributes_by_literal_type."
    if name.startswith(prefix):
        return "Attributs compares a : " + TYPE_NAMES.get(name[len(prefix):], name[len(prefix):])
    return name


def h(value: object) -> str:
    return html.escape(str(value), quote=True)


def pct(value: Optional[float], digits: int = 2) -> str:
    return "n.d." if value is None else f"{value * 100:.{digits}f} %".replace(".", ",")


def dec(value: Optional[float], digits: int = 4) -> str:
    return "n.d." if value is None else f"{value:.{digits}f}".replace(".", ",")


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise ValueError(f"Fichier introuvable : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames:
            raise ValueError(f"CSV vide : {path}")
        return list(reader)


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in columns})


def select_run(path: Path, pattern: str, required: str) -> Path:
    """Accepte le dossier precis ou le dossier parent contenant des runs horodates."""
    path = path.expanduser().resolve()
    if (path / required).is_file():
        return path
    runs = [p for p in path.glob(pattern) if p.is_dir() and (p / required).is_file()]
    if not runs:
        raise ValueError(f"Impossible de trouver {required} dans {path} ou ses dossiers {pattern}.")
    return max(runs, key=lambda p: (p.stat().st_mtime_ns, p.name))


def default_root(preferred: str, fallback: str) -> Path:
    a = ROOT / preferred
    return a if a.exists() else ROOT / fallback


@dataclass
class Data:
    names: list[str]
    features: list[str]
    analyzed: dict[str, int]
    known: dict[tuple[str, str], int]
    counts: dict[tuple[str, str], dict[str, int]]


def load_data(folder: Path) -> Data:
    bilan = read_csv(folder / "bilan.csv")
    cov_rows = read_csv(folder / "couverture.csv")
    dist_rows = read_csv(folder / "distributions.csv")
    names, analyzed = [], {}
    for row in bilan:
        name = row["corpus"]
        if not name or name in analyzed:
            raise ValueError(f"Nom de corpus vide ou repete : {name!r}")
        distinct, ok, reject = int(row["distinctes"]), int(row["analysees"]), int(row["rejetees"])
        if min(distinct, ok, reject) < 0 or distinct != ok + reject:
            raise ValueError(f"Bilan invalide pour {name}.")
        names.append(name)
        analyzed[name] = ok
    features, known = [], {}
    for row in cov_rows:
        key = (row["corpus"], row["feature"])
        if key in known or key[0] not in analyzed or not key[1]:
            raise ValueError(f"Ligne de couverture invalide : {key}")
        total, n, missing = map(int, (row["analysables"], row["valeurs_connues"], row["indeterminees"]))
        if total != analyzed[key[0]] or min(n, missing) < 0 or n + missing != total:
            raise ValueError(f"Couverture incoherente : {key}")
        known[key] = n
        if key[1] not in features:
            features.append(key[1])
    expected = {(n, f) for n in names for f in features}
    if expected != set(known):
        raise ValueError("Le fichier couverture.csv ne contient pas toutes les paires (corpus, feature).")
    counts = {key: {} for key in expected}
    for row in dist_rows:
        key, value = (row["corpus"], row["feature"]), row["valeur"]
        if key not in counts or value == "" or value in counts[key]:
            raise ValueError(f"Doublon ou valeur manquante dans distributions.csv : {key}, {value!r}")
        count = int(row["effectif"])
        if count < 0:
            raise ValueError(f"Effectif negatif : {key}, {value!r}")
        counts[key][value] = count
        n = known[key]
        if n:
            p = float(row["probabilite"])
            if not math.isclose(p, count / n, rel_tol=0, abs_tol=1e-10):
                raise ValueError(f"Probabilite incoherente pour {key}, {value!r}")
        elif row["probabilite"].strip():
            raise ValueError(f"Probabilite renseignee alors que N=0 : {key}")
    for key, histogram in counts.items():
        if sum(histogram.values()) != known[key]:
            raise ValueError(f"Effectifs incompatibles avec la couverture pour {key}")
    return Data(names, features, analyzed, known, counts)


def concentration(counts: list[int]) -> tuple[Optional[float], Optional[float]]:
    """Exactement la formule du script analyser_gini_corpus.py."""
    ordered = sorted(counts)
    k, n = len(ordered), sum(ordered)
    if not n:
        return None, None
    if k == 1:
        return 0.0, 0.0
    diff = sum((2 * i - k - 1) * value for i, value in enumerate(ordered, 1))
    return diff / (k * n), diff / ((k - 1) * n)


def support_for(data: Data, names: list[str], feature: str) -> list[str]:
    return sorted({v for n in names for v, count in data.counts[n, feature].items() if count > 0},
                  key=sort_value)


def sort_value(raw: str):
    try:
        return (0, float(raw), raw)
    except (ValueError, OverflowError):
        return (1, raw.casefold(), raw)


def load_gini_source(folder: Path) -> dict[tuple[str, str], dict[str, str]]:
    source = folder / "gini_couverture.csv"
    rows = read_csv(source)
    found = {}
    for row in rows:
        key = (row["feature"], row["corpus"])
        if key in found:
            raise ValueError(f"Double coefficient Gini dans {source} : {key}")
        found[key] = row
    return found


def compare_gini(reference: dict[tuple[str, str], dict], feature: str, corpus: str,
                 gini: Optional[float], k: int, known: int, analyzed: int) -> None:
    key = (feature, corpus)
    if key not in reference:
        raise ValueError(f"Gini absent pour {feature} / {corpus}. Entrées V1/V2 peut-etre melangees.")
    row = reference[key]
    if (int(row["connues"]) != known or int(row["analysees"]) != analyzed
            or int(row["taille_support"]) != k):
        raise ValueError(f"Couverture/support divergent pour {feature} / {corpus}. "
                         "Les resultats Jensen-Shannon et Gini ne correspondent pas au meme calcul.")
    saved = row["gini_normalise_frequences"].strip()
    real = None if not saved else float(saved)
    if (gini is None) != (real is None) or (gini is not None and not math.isclose(gini, real, abs_tol=1e-9, rel_tol=0)):
        raise ValueError(f"Gini divergent pour {feature} / {corpus} : recalcule={gini}, fichier={real}.")


def lorenz_svg(sorted_ascending: list[int], color: str, width: int = 290, height: int = 155) -> str:
    """Courbe de Lorenz des effectifs des K modalites (pas du Gini numerique)."""
    k, total = len(sorted_ascending), sum(sorted_ascending)
    if not k or not total:
        return '<span class="muted">Courbe non definie : aucune valeur connue.</span>'
    left, top, pw, ph = 36, 12, width - 49, height - 39
    coords = [(0.0, 0.0)]
    cum = 0
    for i, value in enumerate(sorted_ascending, 1):
        cum += value
        coords.append((i / k, cum / total))
    def position(x, y):
        return f"{left + x * pw:.1f},{top + (1-y) * ph:.1f}"
    points = " ".join(position(x, y) for x, y in coords)
    baseline = f"{position(0,0)} {position(1,1)}"
    return (f'<svg class="lorenz" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="Courbe de Lorenz des fréquences triees">'
            f'<rect x="{left}" y="{top}" width="{pw}" height="{ph}" fill="#f8fafc"/>'
            f'<polyline points="{baseline}" fill="none" stroke="#9ca3af" stroke-width="1.5" stroke-dasharray="4 3"/>'
            f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2.4" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
            f'<text x="{left}" y="{height-7}" class="axis">0 % des modalites</text>'
            f'<text x="{left+pw}" y="{height-7}" class="axis" text-anchor="end">100 %</text>'
            f'<text x="4" y="{top+4}" class="axis">100 %</text>'
            f'<text x="16" y="{top+ph}" class="axis">0</text></svg>')


def badge_group(name: str, display_groups: dict) -> str:
    return '<span class="group">' + h(display_groups.get(name, "Groupe non renseigne")) + '</span>'


def render_page(data: Data, ref: dict, js_source: Path, gini_source: Path,
                dest: Path, group_map=None) -> dict[str, int]:
    group_map = groups_for(data.names) if group_map is None else group_map
    display_groups = {n: ("Exploratoire" if g == "exploratoire" else "Non exploratoire") for n,g in group_map.items()}
    names = list(data.names)
    label = f"Corpus actifs ({len(names)} corpus)"
    summary_rows, probability_rows, concentration_rows = [], [], []
    sections = []
    toc = []
    issues = []
    for idx, feature in enumerate(data.features, 1):
        k_values = support_for(data, names, feature)
        k = len(k_values)
        entry = f"f{idx:02d}"
        toc.append(f'<a href="#{entry}" class="toc-item"><span class="number">{idx:02d}</span>'
                   f'<span><strong>{h(label_feature(feature))}</strong><small>{h(feature)}</small></span></a>')
        header_rows, corpus_blocks = [], []
        mean_coverage, mean_gini = [], []
        for n_i, corpus in enumerate(names):
            N = data.known[corpus, feature]
            analyzed = data.analyzed[corpus]
            hist = data.counts[corpus, feature]
            freq = [hist.get(v, 0) for v in k_values]
            classic, gini = concentration(freq)
            compare_gini(ref, feature, corpus, gini, k, N, analyzed)
            cover = N / analyzed if analyzed else None
            nonzero = sum(x > 0 for x in freq)
            top_sorted = sorted(((v, hist.get(v, 0)) for v in k_values), key=lambda x: (-x[1], sort_value(x[0])))
            top1 = top_sorted[0][1] / N if N else None
            top3 = sum(count for _, count in top_sorted[:3]) / N if N else None
            if cover is not None:
                mean_coverage.append(cover)
            if gini is not None:
                mean_gini.append(gini)
            summary_rows.append({
                "feature": feature, "corpus": corpus,
                "groupe": display_groups.get(corpus, ""), "requetes_analysees": analyzed,
                "valeurs_connues": N, "indeterminees": analyzed-N,
                "couverture": cover if cover is not None else "", "modalites_support_commun": k,
                "modalites_observees": nonzero,
                "gini_classique": classic if classic is not None else "",
                "gini_normalise": gini if gini is not None else "",
                "part_modalite_dominante": top1 if top1 is not None else "",
                "part_top3_modalites": top3 if top3 is not None else "",
            })
            header_rows.append(f'<tr><td><strong>{h(corpus)}</strong><div>{badge_group(corpus,display_groups)}</div></td>'
                               f'<td class="num">{N:,} / {analyzed:,}</td>'
                               f'<td class="num">{pct(cover)}</td><td class="num">{analyzed-N:,}</td>'
                               f'<td class="num">{nonzero} / {k}</td><td class="num">{dec(gini)}</td>'
                               f'<td class="num">{pct(top1)}</td><td class="num">{pct(top3)}</td></tr>')
            for v in k_values:
                count = hist.get(v, 0)
                probability_rows.append({
                    "feature": feature, "corpus": corpus,
                    "valeur": v, "effectif": count,
                    "probabilite": (count/N if N else ""),
                })
            if N:
                asc_freq = sorted(freq)
                svg = lorenz_svg(asc_freq, COLORS[n_i % len(COLORS)])
                rank_rows = []
                cum = 0
                for rank, (value, count) in enumerate(top_sorted, 1):
                    cum += count
                    p = count / N
                    concentration_rows.append({
                        "feature": feature, "corpus": corpus,
                        "rang_decroissant": rank, "valeur": value, "effectif": count,
                        "probabilite": p, "part_cumulee_modalites_dominantes": cum/N,
                        "support_commun": k,
                    })
                    rank_rows.append(f'<tr><td class="num">{rank}</td><td><code>{h(value)}</code></td>'
                                     f'<td class="num">{count:,}</td><td class="num">{pct(p)}</td>'
                                     f'<td class="num">{pct(cum/N)}</td></tr>')
                ranked_table = (f'<details class="small-detail"><summary>Voir les {k} modalites classees '
                                f'par concentration</summary><div class="table-scroll"><table>'
                                '<thead><tr><th>Rang</th><th>Valeur</th><th>Effectif</th><th>Proportion</th>'
                                '<th>Part cumulee</th></tr></thead><tbody>' + ''.join(rank_rows) + '</tbody></table></div></details>')
                bars = ''.join(f'<div class="bar-row"><span class="bar-name">{h(value)}</span>'
                               f'<span class="bar-bg"><i style="width:{100*count/N:.3f}%;background:{COLORS[n_i % len(COLORS)]}"></i></span>'
                               f'<span class="bar-value">{pct(count/N, 1)}</span></div>'
                               for value, count in top_sorted[:7] if count > 0)
                if nonzero > 7:
                    bars += '<p class="muted">Autres modalites dans le tableau complet.</p>'
            else:
                svg = lorenz_svg([], COLORS[n_i % len(COLORS)])
                ranked_table = '<p class="muted">Aucune distribution : toutes les valeurs sont indeterminees.</p>'
                bars = '<p class="muted">Aucune valeur connue.</p>'
            corpus_blocks.append(f'<div class="corpus-card"><h4><span class="color-dot" '
                                 f'style="background:{COLORS[n_i % len(COLORS)]}"></span>{h(corpus)}</h4>'
                                 f'<div class="metrics">Gini normalise : <strong>{dec(gini)}</strong> '
                                 f'· Couverture : <strong>{pct(cover)}</strong></div>'
                                 f'<div class="card-grid"><div><p class="mini-title">Valeurs les plus frequentes</p>{bars}</div>'
                                 f'<div><p class="mini-title">Lorenz des effectifs par modalite</p>{svg}</div></div>'
                                 f'{ranked_table}</div>')
        # Tableau de probabilites sur support commun, matrice complete des corpus.
        prob_table_rows = []
        for value in k_values:
            cells = []
            for corpus in names:
                count = data.counts[corpus, feature].get(value, 0)
                N = data.known[corpus, feature]
                cells.append('<td class="num">' + (f'{pct(count/N)} <span class="muted small">(n={count})</span>'
                             if N else '<span class="muted">n.d.</span>') + '</td>')
            prob_table_rows.append('<tr><td class="sticky"><code>' + h(value) + '</code></td>' + ''.join(cells) + '</tr>')
        ptable = (f'<details class="small-detail"><summary>Afficher la distribution complete P(valeur) : '
                  f'{k} modalites et {len(names)} corpus</summary><div class="table-scroll"><table class="p-table"><thead>'
                  '<tr><th class="sticky">Valeur</th>' + ''.join('<th>' + h(n) + '</th>' for n in names) + '</tr>'
                  '</thead><tbody>' + ''.join(prob_table_rows) + '</tbody></table></div></details>')
        if not k:
            ptable = '<p class="muted">Aucune modalite observee : pas de distribution calculable.</p>'
        sections.append(f'<details id="{entry}" class="feature-block"><summary class="feature-summary">'
                        f'<span class="number">{idx:02d}</span><span class="feature-name">'
                        f'<strong>{h(label_feature(feature))}</strong><small>{h(feature)}</small></span>'
                        f'<span class="feature-stat">Couverture moyenne {pct(sum(mean_coverage)/len(mean_coverage) if mean_coverage else None,1)}'
                        f'<br>Gini moyen {dec(sum(mean_gini)/len(mean_gini) if mean_gini else None,3)}</span></summary>'
                        f'<div class="feature-content"><p><strong>Support commun Gini :</strong> {k} modalites '\
                        f'avec au moins une observation positive dans les corpus actifs. '
                        'Le Gini est celui des <em>effectifs par modalite</em>, normalise sur ce support. '
                        'Les probabilites JS sont <em>effectif / valeurs connues</em>.</p>'
                        '<h3>Couverture et indices de concentration</h3><div class="table-scroll">'
                        '<table><thead><tr><th>Corpus</th><th>Valeurs connues</th><th>Couverture</th>'
                        '<th>Null</th><th>Modalites actives / K</th><th>Gini G*</th>'
                        '<th>Top 1</th><th>Top 3</th></tr></thead><tbody>' + ''.join(header_rows) +
                        '</tbody></table></div>'
                        '<h3>Distribution de probabilite utilisee par Jensen-Shannon</h3>' + ptable +
                        '<h3>Distribution de concentration utilisee par Gini</h3>'
                        '<p class="muted">Dans chaque carte : a gauche, les modalites les plus frequentes ; '
                        'a droite, la courbe de Lorenz des effectifs ordonnes sur les K modalites communes. '
                        'Le tableau classe les frequences par ordre decroissant et inclut les zeros du support.</p>'
                        '<div class="corpus-grid">' + ''.join(corpus_blocks) + '</div>'
                        '</div></details>')
    write_csv(dest / "couverture_gini.csv",
              ["feature", "corpus", "groupe", "requetes_analysees", "valeurs_connues",
               "indeterminees", "couverture", "modalites_support_commun", "modalites_observees",
               "gini_classique", "gini_normalise", "part_modalite_dominante", "part_top3_modalites"], summary_rows)
    write_csv(dest / "probabilites_js.csv",
              ["feature", "corpus", "valeur", "effectif", "probabilite"], probability_rows)
    write_csv(dest / "concentrations_gini.csv",
              ["feature", "corpus", "rang_decroissant", "valeur", "effectif",
               "probabilite", "part_cumulee_modalites_dominantes", "support_commun"], concentration_rows)
    overview = ''.join(f'<tr><td><a href="#f{i+1:02d}">{i+1:02d}. {h(label_feature(f))}</a>'
                       f'<div class="muted small">{h(f)}</div></td>' + ''.join(
                           '<td class="num">' + pct(data.known[n,f]/data.analyzed[n] if data.analyzed[n] else None,1)
                           + '</td>' for n in names) + '</tr>' for i, f in enumerate(data.features))
    names_th = ''.join('<th>'+h(n)+'</th>' for n in names)
    css = """
    :root{font-family:ui-sans-serif,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#203044;background:#f5f7fa}
    *{box-sizing:border-box}body{margin:0;font-size:14px;line-height:1.5}
    .wrap{max-width:1350px;margin:auto;padding:26px 24px 65px}h1{font-size:28px;margin:0 0 7px}
    h2{font-size:19px;margin:23px 0 12px}h3{font-size:16px;margin:25px 0 9px}h4{font-size:15px;margin:0 0 7px}
    p{margin:8px 0 13px}.muted{color:#68788a}.small,small{font-size:11px}.intro{max-width:970px;color:#4e6075}
    .top{background:white;border-bottom:1px solid #dce3eb}.tag{display:inline-block;color:#165b71;background:#e9f5f7;border-radius:15px;padding:3px 10px;font-size:12px}
    .meta{display:flex;flex-wrap:wrap;gap:10px;margin:15px 0}.meta>span{padding:9px 13px;background:#edf3f9;border-radius:8px}
    .toc{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:7px}
    .toc-item{display:flex;text-decoration:none;color:inherit;background:#fff;border:1px solid #dce4ec;border-radius:8px;padding:9px;gap:11px}
    .toc-item:hover{border-color:#539ab2}.toc-item strong,.toc-item small{display:block}.toc-item small{color:#667a89}
    .number{color:#1b718d;font-weight:750;font-variant-numeric:tabular-nums;min-width:28px}
    table{border-collapse:separate;border-spacing:0;width:100%;font-size:12px}th,td{padding:7px 9px;text-align:left;border-bottom:1px solid #e9edf2;vertical-align:top}
    th{background:#eaf0f6;font-weight:700;white-space:nowrap;position:sticky;top:0;z-index:1}
    td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.table-scroll{overflow:auto;border:1px solid #e4e8ee;border-radius:8px;max-height:500px}
    td.sticky,th.sticky{position:sticky;left:0;background:#fff;z-index:2}th.sticky{background:#eaf0f6;z-index:3}
    code{font-size:11px;overflow-wrap:anywhere}.group{font-size:10px;color:#67798a}
    .feature-block{border:1px solid #dae4ed;border-radius:10px;background:#fff;margin-top:13px;scroll-margin-top:12px}
    .feature-summary{cursor:pointer;display:flex;align-items:center;gap:12px;padding:15px;list-style-position:inside}
    .feature-summary:hover{background:#f4faff}.feature-name{flex:1}.feature-name strong,.feature-name small{display:block}
    .feature-name small{color:#667b8d;font-weight:400}.feature-stat{text-align:right;font-size:12px;color:#5a6d7a;min-width:160px}
    .feature-content{padding:4px 18px 20px;border-top:1px solid #edf1f4}
    .small-detail{border:1px solid #e1e8ef;border-radius:7px;margin:10px 0;padding:8px 10px;background:#fbfcfe}
    .small-detail summary{cursor:pointer;color:#176b85;font-weight:650;padding:3px 0}
    .corpus-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(390px,1fr));gap:12px}
    .corpus-card{border:1px solid #e2eaf2;border-radius:8px;padding:14px;min-width:0}
    .color-dot{display:inline-block;height:10px;width:10px;border-radius:50%;margin-right:8px}
    .metrics{font-size:12px;color:#47596c}.card-grid{display:grid;grid-template-columns:minmax(130px,1fr) minmax(180px,1fr);gap:10px}
    .mini-title{font-size:12px;font-weight:700;color:#52677a;margin:9px 0}
    .bar-row{display:flex;align-items:center;gap:6px;margin:5px 0;font-size:11px}
    .bar-name{max-width:85px;min-width:54px;text-overflow:ellipsis;white-space:nowrap;overflow:hidden}
    .bar-bg{height:8px;background:#e6edf3;flex:1;border-radius:6px;overflow:hidden}.bar-bg i{display:block;height:100%;border-radius:6px}
    .bar-value{width:52px;text-align:right;font-variant-numeric:tabular-nums;font-size:10px}
    .lorenz{max-width:100%;height:auto}.lorenz .axis{font:9px sans-serif;fill:#63758a}
    a{color:#146f90}a:hover{text-decoration:underline}.explain{background:white;border:1px solid #e2e8f0;border-radius:9px;padding:15px}
    footer{color:#637487;margin-top:35px;font-size:12px} @media(max-width:610px){.wrap{padding:12px 9px}.feature-stat{display:none}.corpus-grid{grid-template-columns:1fr}.card-grid{grid-template-columns:1fr}}
    @media print{.feature-block,.small-detail{break-inside:avoid}body{background:white}.toc{display:none}.table-scroll{max-height:none}.wrap{max-width:none}}
    """
    page = f'''<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Rapport DOLAP - {h(label)}</title><style>{css}</style></head><body>
    <div class="top"><div class="wrap"><p class="tag">Projet DOLAP · Distributions et couverture</p>
    <h1>{h(label)}</h1><p class="intro">Rapport produit a partir des sorties existantes du pipeline V2.
    Une requete distincte compte une fois par corpus. Une valeur <code>null</code> est exclue du denominateur ; un zero observe est conserve.
    Les valeurs de Gini sont recalculees, puis controlees contre <code>gini_couverture.csv</code>.</p>
    <div class="meta"><span><b>{len(names)}</b> corpus</span><span><b>{len(data.features)}</b> features</span>
    <span><b>{len(probability_rows):,}</b> lignes de probabilite</span>
    <span><b>{len(concentration_rows):,}</b> lignes de concentration</span></div>
    <p class="muted small">Jensen-Shannon : {h(js_source.name)} · Gini : {h(gini_source.name)}</p></div></div>
    <main class="wrap"><h2>Lecture du rapport</h2><div class="explain">
    <p><strong>Probabilites (Jensen-Shannon).</strong> Pour la feature f et le corpus c, P(v) = nombre de requetes connues de valeur v / nombre de requetes connues pour f. Les lignes a effectif nul comptent pour 0 si la distribution est definie.</p>
    <p><strong>Concentration (Gini).</strong> On prend les effectifs des K modalites observees dans au moins un corpus actif. Ils sont classes par taille ; le Gini normalise est G* = somme des differences absolues sur les paires de modalites / ((K-1) × N). Il vaut 0 si K=1 et N&gt;0, et est indefini si N=0.</p>
    <p><strong>Courbe de Lorenz.</strong> Les K effectifs sont tries du plus petit au plus grand ; l'axe horizontal est la part cumulee des modalites, l'axe vertical la part cumulee des requetes. La diagonale signifie une repartition uniforme des effectifs. Les modalites absentes d'un corpus sont gardees avec un effectif de zero.</p>
    <p><strong>Couverture.</strong> Valeurs connues / requetes distinctes analysees avec succes. Les rejets syntaxiques sont exclus de ce denominateur. La couverture influence la comparabilite des resultats.</p>
    <p><strong>Important.</strong> Le Gini normalise ne donne pas la meme information que Jensen-Shannon : deux modalites dominantes differentes peuvent avoir la meme concentration.</p>
    </div><h2>Tableau general des couvertures</h2><div class="table-scroll"><table><thead><tr><th>Feature</th>{names_th}</tr></thead><tbody>{overview}</tbody></table></div>
    <h2>Acces direct aux {len(data.features)} features</h2><div class="toc">{''.join(toc)}</div>
    <h2>Rapports detailles par feature</h2>{''.join(sections)}
    <footer>Document autonome, consultable hors connexion. Les CSV generes a cote contiennent tous les effectifs et proportions sans arrondi. Genere le {h(datetime.now().strftime('%d/%m/%Y %H:%M'))}.</footer>
    </main></body></html>'''
    (dest / "rapport_corpus_actifs.html").write_text(page, encoding="utf-8")
    return {"probabilites": len(probability_rows), "concentrations": len(concentration_rows), "features": len(data.features)}


def run(args) -> None:
    source_js = Path(args.resultats) if args.resultats else default_root("resultats_corpus_v2", "resultats_corpus_sans_doublons")
    source_gini = Path(args.gini) if args.gini else default_root("resultats_gini_v2", "resultats_gini")
    js = select_run(source_js, "analyse_*", "distributions.csv")
    gini = select_run(source_gini, "gini_*", "gini_couverture.csv")
    data = load_data(js)
    groups_for(data.names)  # Exige les mêmes corpus actifs que dans le JSON.
    ref = load_gini_source(gini)
    out = Path(args.sortie or ROOT / "rapports_distributions_v2").expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    print(f"Source Jensen-Shannon : {js}")
    print(f"Source Gini           : {gini}")
    result = render_page(data, ref, js, gini, out)
    print(f"Rapport unique vérifié : {result['features']} features, {len(data.names)} corpus actifs.")
    (out / "index.html").write_text("""<!doctype html><html lang="fr"><head><meta charset="utf-8">
    <title>DOLAP - Distributions des corpus actifs</title><style>
    body{font-family:system-ui,sans-serif;max-width:880px;margin:48px auto;padding:18px;line-height:1.7;color:#25334a}
    a{color:#126989}li{margin:22px 0;background:#f5f8fb;padding:18px;border-radius:12px}
    </style></head><body><h1>DOLAP - Distributions des corpus actifs</h1>
    <p>Un seul scénario, défini par corpus_config.json. Probabilités Jensen–Shannon, concentrations Gini,
    couvertures et courbes de Lorenz. Les contrôles de cohérence des coefficients Gini ont réussi.</p>
    <ul><li><a href="rapport_corpus_actifs.html"><strong>Rapport détaillé</strong></a> —
    <a href="probabilites_js.csv">CSV probabilités</a> ·
    <a href="concentrations_gini.csv">CSV concentrations</a> ·
    <a href="couverture_gini.csv">CSV couvertures et Gini</a>.</li></ul>
    </body></html>""", encoding="utf-8")
    print(f"Rapports : {out / 'index.html'}")
    print(f"Sur Mac : open '{out / 'index.html'}'")


def main():
    from ensembles_dolap import metadata
    from pipeline_dolap import report
    p=argparse.ArgumentParser(description="Recréer le rapport avec les métadonnées archivées")
    p.add_argument("--experience",type=Path,default=ROOT/"resultats_finale")
    args=p.parse_args()
    try:
        meta=metadata(args.experience)
        report(args.experience,meta["groupes"])
        print(args.experience/"Rapports_HTML"/"index.html")
    except (OSError,ValueError) as exc:p.exit(2,str(exc)+"\n")


if __name__=="__main__":main()
