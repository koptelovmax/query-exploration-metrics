#!/usr/bin/env python3
"""Compare les corpus actifs déclarés dans corpus_config.json avec les extracteurs de query_features.

Placer ce fichier à côté de main.py. Depuis ce dossier, lancer
    python -m pip install -r requirements.txt matplotlib
    python comparer_corpus_sans_doublons.py

Par défaut, les entrées se trouvent sous corpusExistant/ et chaque exécution
réussie crée un nouveau dossier sous resultats_corpus_sans_doublons/.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations
from pathlib import Path

from query_features import QueryFeatureError, cypher_features, sparql_features, sql_features
from query_features.common import OPERATORS, TYPES
from query_features.structure import ADDITIONS
from corpus_config import (active_specs, locate_corpora as locate_configured_corpora,
                           extraction_fingerprint)


ROOT = Path(__file__).resolve().parent
# Accès de compatibilité des anciens scripts. Le pipeline passe les specs de
# l'expérience explicitement et peut démarrer avec un autre JSON.
from collections.abc import Mapping


class ConfiguredCorpora(Mapping):
    def __init__(self, languages=False):
        self.languages = languages

    def _mapping(self):
        return {s.nom: (s.langage if self.languages else s) for s in active_specs()}

    def __iter__(self):
        return iter(self._mapping())

    def __getitem__(self, key):
        return self._mapping()[key]

    def __len__(self):
        return len(self._mapping())


SPECS = ConfiguredCorpora()
CORPORA = ConfiguredCorpora(languages=True)

FAMILIES = {
    "filter_count": (),
    "post_filter_count": (),
    "filter_operators": OPERATORS,
    "post_filter_operators": OPERATORS,
    "filtered_attribute_count": (),
    "filtered_attributes_by_literal_type": TYPES,
    "observed_literal_type_count": (),
    "filtered_attributes_without_literal_type": (),
    "projection_width": (),
    "aggregation": (),
    "aggregation_blocks": ("global", "grouped"),
    **dict.fromkeys(ADDITIONS, ()),
}
FEATURES = tuple(
    name for parent, children in FAMILIES.items()
    for name in ([f"{parent}.{child}" for child in children] if children else [parent])
)

def locate_corpora(folder):
    """Sélectionne uniquement les corpus inclure=true déclarés dans le JSON."""
    return locate_configured_corpora(folder, list(SPECS.values()))


def read_queries(path, name, spec=None):
    """Retourne (numéro de ligne du marqueur, section, texte de la requête).

    Deux formats actuellement validés : blocs QUERY et une requête par ligne.
    Les regex des séparateurs sont configurables séparément pour chaque corpus.
    """
    spec = spec or SPECS[name]
    with path.open(encoding="utf-8-sig", newline=None) as source:
        if spec.format == "une_par_ligne":
            for number, line in enumerate(source, 1):
                query = line.strip()
                if query:
                    yield number, "", query
            return

        section_re = re.compile(spec.separateur_section_regex)
        header_re = re.compile(spec.separateur_requete_regex)
        meta_re = re.compile(spec.metadonnees_regex)
        start = None
        section = ""
        body = []
        headers = 0
        for number, line in enumerate(source, 1):
            stripped = line.strip()
            group = section_re.fullmatch(stripped)
            header = header_re.fullmatch(stripped)
            if group or header:
                if start is not None:
                    query = "".join(body).strip("\n")
                    if not query.strip():
                        raise ValueError(f"{path.name} : requête vide au marqueur ligne {start}")
                    yield start, section, query
                body = []
                if group:
                    section = group.group(1) if group.lastindex else stripped
                    start = None
                else:
                    start = number
                    headers += 1
            elif start is not None:
                body.append(line)
            elif stripped and not meta_re.match(stripped):
                raise ValueError(f"{path.name}, ligne {number} : texte hors d'un bloc QUERY : {stripped[:100]}")
        if start is not None:
            query = "".join(body).strip("\n")
            if not query.strip():
                raise ValueError(f"{path.name} : requête vide au marqueur ligne {start}")
            yield start, section, query
        if headers == 0:
            raise ValueError(f"{path.name} : aucun séparateur QUERY reconnu; vérifier corpus_config.json")


def flatten(report):
    """Les notes sont des diagnostics. Un groupe indéterminé propage None à ses composantes."""
    for parent, children in FAMILIES.items():
        if parent in ADDITIONS and parent not in report:
            continue
        value = report[parent]
        if children:
            for child in children:
                yield f"{parent}.{child}", None if value is None else value[child]
        else:
            yield parent, value


@dataclass
class Summary:
    counts: dict = field(default_factory=lambda: {name: Counter() for name in FEATURES})
    notes: Counter = field(default_factory=Counter)
    read: int = 0
    duplicates: int = 0
    rejected: int = 0

    @property
    def unique(self):
        return self.read - self.duplicates

    @property
    def accepted(self):
        return self.unique - self.rejected


def extract_corpus(name, source, destination, spec=None):
    """Conserve la première occurrence de chaque texte dans le corpus entier."""
    spec = spec or SPECS[name]
    extractor = {"SQL": sql_features, "SPARQL": sparql_features, "Cypher": cypher_features}[spec.langage]
    options = spec.extraction_options
    summary = Summary()
    # La clé est le texte lui-même. La valeur identifie la première occurrence
    # dans le TXT et le numéro de la ligne unique correspondante dans le JSONL.
    first_seen: dict[str, tuple[int, int]] = {}
    queries = destination / "requetes" / (name + ".jsonl")
    rejects = destination / "_rejets" / (name + ".csv")
    duplicates = destination / "_doublons" / (name + ".csv")
    with (
        queries.open("w", encoding="utf-8") as output,
        rejects.open("w", encoding="utf-8", newline="") as errors_stream,
        duplicates.open("w", encoding="utf-8", newline="") as duplicates_stream,
    ):
        failures = csv.writer(errors_stream)
        repeated = csv.writer(duplicates_stream)
        for line, section, query in read_queries(source, name, spec):
            summary.read += 1
            first = first_seen.get(query)
            if first is not None:
                summary.duplicates += 1
                first_occurrence, unique_number = first
                repeated.writerow([name, summary.read, line, section, first_occurrence, unique_number])
                continue

            unique_number = len(first_seen) + 1
            first_seen[query] = (summary.read, unique_number)
            try:
                report = extractor(query, **options)
            except QueryFeatureError as error:
                report = None
                summary.rejected += 1
                failures.writerow([name, unique_number, summary.read, line, section, str(error)])
            else:
                summary.notes.update(report["notes"])
                for feature, value in flatten(report):
                    if value is not None:
                        summary.counts[feature][value] += 1
            output.write(json.dumps({"query": query, "features": report}, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False) + "\n")
    if summary.read == 0:
        raise ValueError(f"{source.name} : aucune requête trouvée")
    return summary


def extract_all(files, destination, jobs):
    summaries = {}

    def record(name, result):
        summaries[name] = result
        print(f"{name} : {result.read:,} occurrences, {result.duplicates:,} doublons, "
              f"{result.accepted:,}/{result.unique:,} distinctes analysées, "
              f"{result.rejected:,} rejets de l’extracteur.", flush=True)

    order = sorted(files, key=lambda name: files[name].stat().st_size, reverse=True)
    if jobs == 1:
        for name in order:
            record(name, extract_corpus(name, files[name], destination))
    else:
        with ProcessPoolExecutor(max_workers=min(jobs, len(files))) as pool:
            tasks = {pool.submit(extract_corpus, name, files[name], destination): name for name in order}
            for task in as_completed(tasks):
                record(tasks[task], task.result())
    return {name: summaries[name] for name in CORPORA}


def js_distance(p, q):
    """Distance de Jensen–Shannon en base 2 pour deux histogrammes d'effectifs.

    La normalisation est indépendante pour chaque corpus. L'absence de données
    donne None. Un écart d'arrondi près de 0 ou 1 est ramené dans [0, 1].
    """
    total_p, total_q = sum(p.values()), sum(q.values())
    if not total_p or not total_q:
        return None
    terms = []
    for value in sorted(p.keys() | q.keys()):
        a, b = p.get(value, 0) / total_p, q.get(value, 0) / total_q
        m = (a + b) / 2
        if a:
            terms.append(a * math.log2(a / m))
        if b:
            terms.append(b * math.log2(b / m))
    divergence = 0.5 * math.fsum(terms)
    return math.sqrt(max(0.0, min(1.0, divergence)))


def distance_matrices(summaries):
    names = list(summaries)
    matrices = {}
    for feature in FEATURES:
        counts = [summaries[name].counts[feature] for name in names]
        matrix = [[None for _ in names] for _ in names]
        for i, histogram in enumerate(counts):
            matrix[i][i] = 0.0 if histogram else None
        for i, j in combinations(range(len(names)), 2):
            matrix[i][j] = matrix[j][i] = js_distance(counts[i], counts[j])
        matrices[feature] = matrix

    # Uniforme sur les 30 features. Une marginale vide rend la distance
    # générale de cette paire indéfinie, sans modifier les poids entre paires.
    overall = [[None for _ in names] for _ in names]
    for i in range(len(names)):
        for j in range(i + 1):
            distances = [matrices[feature][i][j] for feature in FEATURES]
            if all(d is not None for d in distances):
                overall[i][j] = overall[j][i] = math.sqrt(math.fsum(d * d for d in distances) / len(distances))
    return matrices, overall


def write_tables(destination, summaries):
    with (destination / "distributions.csv").open("w", encoding="utf-8", newline="") as dist, \
            (destination / "couverture.csv").open("w", encoding="utf-8", newline="") as coverage:
        probs, coverage_rows = csv.writer(dist), csv.writer(coverage)
        probs.writerow(["corpus", "feature", "valeur", "effectif", "probabilite"])
        coverage_rows.writerow(["corpus", "feature", "analysables", "valeurs_connues", "indeterminees"])
        for feature in FEATURES:
            support = sorted(set().union(*(s.counts[feature].keys() for s in summaries.values())))
            for name, summary in summaries.items():
                counts = summary.counts[feature]
                n = sum(counts.values())
                coverage_rows.writerow([name, feature, summary.accepted, n, summary.accepted - n])
                for value in support:
                    count = counts[value]
                    probs.writerow([name, feature, value, count, count / n if n else None])

    with (destination / "bilan.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["corpus", "langage", "lues", "doublons", "distinctes", "analysees",
                         "rejetees", "taux_analyse_distinctes"])
        for name, s in summaries.items():
            writer.writerow([name, CORPORA[name], s.read, s.duplicates, s.unique, s.accepted,
                             s.rejected, s.accepted / s.unique])
    with (destination / "diagnostics.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["corpus", "diagnostic_extracteur", "requetes_concernees"])
        for name, summary in summaries.items():
            for note, count in sorted(summary.notes.items()):
                writer.writerow([name, note, count])
    logs = {
        "rejets": ["corpus", "numero_requete", "numero_occurrence", "ligne_source", "section", "erreur"],
        "doublons": ["corpus", "numero_occurrence", "ligne_source", "section",
                     "premiere_occurrence", "numero_requete"],
    }
    for name, header in logs.items():
        folder = destination / ("_" + name)
        with (destination / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerow(header)
            for corpus in summaries:
                with (folder / (corpus + ".csv")).open(encoding="utf-8", newline="") as one:
                    shutil.copyfileobj(one, stream)
        shutil.rmtree(folder)


def write_matrix(path, matrix, names):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["corpus", *names])
        for name, row in zip(names, matrix):
            writer.writerow([name, *row])


def draw_heatmap(path, matrix, names, feature):
    import matplotlib.pyplot as plt

    size = len(names)
    cmap = plt.get_cmap("viridis").copy()
    cmap.set_bad("#d5d9de")
    data = [[float("nan") if val is None else val for val in row] for row in matrix]
    fig, ax = plt.subplots(figsize=(9, 8), layout="constrained")
    try:
        im = ax.imshow(data, cmap=cmap, vmin=0, vmax=1, interpolation="nearest")
        ax.set_xticks(range(size), names, rotation=38, ha="right", rotation_mode="anchor")
        ax.set_yticks(range(size), names)
        ax.tick_params(length=0, pad=7)
        for i, row in enumerate(matrix):
            for j, val in enumerate(row):
                color = "black"
                if val is not None:
                    red, green, blue, _ = cmap(val)
                    if 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.48:
                        color = "white"
                ax.text(j, i, "n.d." if val is None else f"{val:.2f}", color=color,
                        ha="center", va="center", fontsize=9)
        if feature is None:
            title = f"Comparaison globale des {size} corpus"
            subtitle = f"Requêtes distinctes · {len(FEATURES)} distributions à poids égaux"
        else:
            title = feature
            subtitle = "Distributions des requêtes distinctes par corpus"
        ax.set_title(title + "\n" + subtitle, fontsize=14, pad=15)
        fig.colorbar(im, ax=ax, shrink=.72, label="Distance de Jensen–Shannon (base 2)")
        fig.savefig(path, dpi=160, facecolor="white")
    finally:
        plt.close(fig)


METHOD = """Comparaison des corpus Dolap sur requêtes distinctes

Dans chaque corpus, le lecteur parcourt les sessions et partitions dans l'ordre du fichier.
Il compare le texte complet de chaque requête après lecture de l’export (UTF-8, fins de ligne
uniformisées et lignes de séparation retirées). Il conserve la première occurrence de chaque
texte. Casse, espaces internes, commentaires, point-virgule et valeurs littérales participent
à l’égalité. Chaque corpus possède son propre ensemble de textes déjà rencontrés.

requetes/<corpus>.jsonl contient une ligne par texte distinct, dans l'ordre de sa première
apparition. Le champ query conserve le texte et le champ features le résultat de l’extracteur.
La première occurrence d’un texte invalide figure une fois avec features à null.
doublons.csv associe chaque répétition au numéro de sa première occurrence dans le TXT
et au numéro de sa ligne dans le JSONL (numero_requete). rejets.csv donne le motif de rejet
des textes distincts. Les numéros d’occurrence, de requête et de ligne sont basés sur 1.
Pour chaque corpus, lues = distinctes + doublons et distinctes = analysees + rejetees.
Le taux d’analyse utilise les textes distincts comme dénominateur. diagnostics.csv récapitule
les notes des extracteurs sur les requêtes distinctes analysées.

ESW utilise sc = http://schema.org/ comme
préfixe de contexte. Les déclarations dans la requête ont priorité. Les extracteurs travaillent
sur le texte seul. Les références non résolues et les constructions hors périmètre peuvent
réduire la couverture et influencer les comparaisons. RDFLib peut aussi signaler dans le terminal
une date difficile à convertir. Une requête dont l’extracteur renvoie un dictionnaire contribue
aux distributions de ses features connues.

Les compteurs imbriqués sont décomposés en features scalaires. aggregation reste catégorielle.
Les diagnostics du champ notes figurent dans diagnostics.csv. distributions.csv donne l'effectif et la
probabilité de chaque valeur sur un support commun à tous les corpus. Pour une feature,
le dénominateur est le nombre de valeurs connues parmi les requêtes analysées. Les zéros
observés entrent dans la distribution. Les valeurs nulles sont dénombrées dans couverture.csv.
Si aucun corpus n'observe de valeur pour une feature, son support est vide.

matrices/*.csv et heatmaps/*.png utilisent les mêmes noms de features et le même ordre des corpus.
La distance par feature vaut d(P,Q) = sqrt((KL(P || M) + KL(Q || M)) / 2), avec M = (P+Q)/2
et des logarithmes en base 2. Échelle commune de 0 (distributions identiques) à 1 (supports disjoints).
Une case vide dans un CSV, ou n.d. dans une carte, indique une distance indéfinie.
La distance globale est la racine carrée de la moyenne des distances par feature au carré.
C'est la distance JS sur les couples (feature, valeur) en choisissant uniformément la feature,
puis une valeur selon sa distribution dans le corpus. Cette comparaison porte donc sur les
distributions marginales. Si une marginale manque pour un des deux corpus, la distance globale
de cette paire est indéfinie.
"""


def run(input_dir, output_root, jobs):
    if jobs < 1:
        raise ValueError("--jobs doit être supérieur ou égal à 1.")
    if not CORPORA:
        raise ValueError("Aucun corpus avec inclure=true dans corpus_config.json")
    files = locate_corpora(input_dir)
    try:
        import matplotlib
    except ModuleNotFoundError as exc:
        raise SystemExit("Matplotlib est nécessaire. Installer avec : python -m pip install matplotlib") from exc
    matplotlib.use("Agg")
    output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_root, prefix=".analyse-") as temp:
        result = Path(temp) / "resultats"
        for subdir in ("requetes", "_rejets", "_doublons", "matrices", "heatmaps"):
            (result / subdir).mkdir(parents=True)
        summaries = extract_all(files, result, jobs)
        write_tables(result, summaries)
        signature, records = extraction_fingerprint(list(SPECS.values()), files)
        manifest = {"empreinte_extraction": signature, "corpus": records,
                    "groupes_au_moment_de_l_extraction": {name: spec.groupe for name, spec in SPECS.items()},
                    "note": "Les étiquettes E/N peuvent changer sans modifier l'empreinte d'extraction."}
        (result / "configuration_extraction.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        individual, overall = distance_matrices(summaries)
        names = list(summaries)
        for feature, matrix in [*individual.items(), ("globale", overall)]:
            write_matrix(result / "matrices" / (feature + ".csv"), matrix, names)
            draw_heatmap(result / "heatmaps" / (feature + ".png"), matrix, names,
                         None if feature == "globale" else feature)
        (result / "METHODE.txt").write_text(METHOD, encoding="utf-8")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        final = output_root / f"analyse_{stamp}_{os.getpid()}"
        result.rename(final)
    return final


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", type=Path, default=ROOT / "corpusExistant",
                        help="dossier des TXT actifs déclarés dans corpus_config.json")
    parser.add_argument("--sortie", type=Path, default=ROOT / "resultats_corpus_sans_doublons",
                        help="dossier où créer une nouvelle analyse")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1),
                        help="nombre de processus (1 pour le mode séquentiel)")
    args = parser.parse_args()
    try:
        final = run(args.corpus.resolve(), args.sortie.resolve(), args.jobs)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Analyse interrompue : {exc}\n")
    print(f"Résultats : {final}")


if __name__ == "__main__":
    from lancer_dolap import main as lancer_experience
    lancer_experience()
