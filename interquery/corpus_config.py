#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Configuration centralisée des corpus DOLAP.

Le fichier corpus_config.json est la seule source de vérité pour les corpus actifs,
leur langage, leur groupe (exploratoire ou non) et leur format de lecture.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_FILE = ROOT / "corpus_config.json"
VALID_LANGUAGES = {"SQL", "SPARQL", "Cypher"}
VALID_FORMATS = {"blocs", "une_par_ligne"}
DEFAULT_SECTION_REGEX = r"={5,}\s*(?:SESSION|FILE)\s*:\s*(.*?)\s*={5,}"
DEFAULT_QUERY_REGEX = r"-{5,}\s*QUERY\s*:\s*(.*?)\s*-{5,}"
DEFAULT_METADATA_REGEX = r"(?:DATASET|SPLIT|WORKER)\s*:"


@dataclass(frozen=True)
class CorpusSpec:
    nom: str
    fichier: str
    fichiers_alternatifs: tuple[str, ...]
    langage: str
    inclure: bool
    exploratoire: bool
    format: str
    separateur_requete_regex: str
    separateur_section_regex: str
    metadonnees_regex: str
    prefixes: dict[str, str]
    dialect: str | None = None

    @property
    def extraction_options(self):
        return ({"prefixes": self.prefixes} if self.prefixes else {}) | ({"dialect": self.dialect} if self.dialect else {})

    @property
    def groupe(self):
        return "exploratoire" if self.exploratoire else "non_exploratoire"


def _valid_filename(filename, nom):
    if (not isinstance(filename, str) or not filename.strip() or Path(filename).name != filename
            or filename in {".", ".."} or not filename.lower().endswith(".txt")
            or "/" in filename or "\\" in filename):
        raise ValueError(f"{nom}: fichier TXT invalide (nom simple obligatoire) : {filename!r}")


def load_config(path=None):
    path = Path(path or DEFAULT_FILE).expanduser().resolve()
    try:
        content = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Impossible de lire {path}: {exc}") from exc
    if not isinstance(content, dict) or content.get("version") != 1 or not isinstance(content.get("corpus"), list):
        raise ValueError("corpus_config.json: version doit être 1 et corpus doit être une liste")
    specs, seen = [], set()
    for i, raw in enumerate(content["corpus"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"corpus[{i}]: entrée JSON invalide")
        name = raw.get("nom")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name)
                or name.casefold() in seen or name in {"globale", "analyses"}):
            raise ValueError(f"corpus[{i}]: nom vide, dupliqué ou contenant des caractères dangereux : {name!r}")
        seen.add(name.casefold())
        filename = raw.get("fichier")
        _valid_filename(filename, name)
        alternatives = raw.get("fichiers_alternatifs", [])
        if not isinstance(alternatives, list):
            raise ValueError(f"{name}: fichiers_alternatifs doit être une liste")
        for alt in alternatives:
            _valid_filename(alt, name)
        if len({s.casefold() for s in [filename, *alternatives]}) != 1 + len(alternatives):
            raise ValueError(f"{name}: noms de fichiers alternatifs dupliqués")
        language = raw.get("langage")
        if language not in VALID_LANGUAGES:
            raise ValueError(f"{name}: langage attendu parmi {sorted(VALID_LANGUAGES)}")
        if type(raw.get("inclure")) is not bool or type(raw.get("exploratoire")) is not bool:
            raise ValueError(f"{name}: inclure et exploratoire doivent être true ou false (booléens JSON)")
        fmt = raw.get("format")
        if fmt not in VALID_FORMATS:
            raise ValueError(f"{name}: format attendu parmi {sorted(VALID_FORMATS)}")
        pref = raw.get("prefixes", {})
        if not isinstance(pref, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in pref.items()):
            raise ValueError(f"{name}: prefixes doit être un objet de paires chaîne/chaîne")
        if pref and language != "SPARQL":
            raise ValueError(f"{name}: prefixes ne concerne que SPARQL")
        dialect = raw.get("dialect")
        if dialect is not None and (language != "SQL" or not isinstance(dialect, str) or not dialect.strip()):
            raise ValueError(f"{name}: dialect SQL invalide")
        patterns = {}
        for key, default in (("separateur_requete_regex", DEFAULT_QUERY_REGEX),
                             ("separateur_section_regex", DEFAULT_SECTION_REGEX),
                             ("metadonnees_regex", DEFAULT_METADATA_REGEX)):
            val = raw.get(key, default)
            if not isinstance(val, str) or not val:
                raise ValueError(f"{name}: {key} doit être une chaîne regex non vide")
            try:
                re.compile(val)
            except re.error as exc:
                raise ValueError(f"{name}: regex invalide {key}: {exc}") from exc
            patterns[key] = val
        specs.append(CorpusSpec(name, filename, tuple(alternatives), language,
                                 raw["inclure"], raw["exploratoire"], fmt,
                                 patterns["separateur_requete_regex"],
                                 patterns["separateur_section_regex"],
                                 patterns["metadonnees_regex"], pref, dialect))
    if not specs:
        raise ValueError("Aucun corpus configuré")
    return specs


def active_specs(path=None):
    return [s for s in load_config(path) if s.inclure]


def groups_for(names, path=None):
    """Retourne les groupes des corpus actifs, sans exclusion implicite.

    La liste des corpus DOIT être exactement celle qui est activée dans le
    corpus_config.json. Crossfilter n'a aucun statut particulier.
    """
    names = tuple(names)
    active = {spec.nom: spec for spec in active_specs(path)}
    expected, observed = set(active), set(names)
    if len(names) != len(observed):
        raise ValueError("Noms de corpus répétés dans les résultats de l'analyse.")
    if observed != expected:
        raise ValueError(
            "Les corpus des résultats ne correspondent pas à ceux activés dans corpus_config.json. "
            f"Résultats : {sorted(observed)} ; configuration : {sorted(expected)}. "
            "Si 'inclure' a été modifié, relancer l'extraction (sans --sans-extraction)."
        )
    return {name: active[name].groupe for name in names}


def locate_corpora(folder, specs):
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"Dossier corpusExistant introuvable: {folder}")
    # Rechercher les fichiers configurés par nom exact, y compris dans les sous-dossiers.
    # Les ambiguïtés sont interdites pour éviter une analyse silencieusement différente.
    paths = {}
    wanted = {alias.casefold() for s in specs for alias in [s.fichier, *s.fichiers_alternatifs]}
    indexed = {}
    for candidate in folder.rglob("*"):
        if (candidate.is_file() and candidate.suffix.casefold() == ".txt"
                and candidate.name.casefold() in wanted):
            indexed.setdefault(candidate.name.casefold(), []).append(candidate)
    for spec in specs:
        matches = [p for alias in [spec.fichier, *spec.fichiers_alternatifs]
                   for p in indexed.get(alias.casefold(), [])]
        if not matches:
            raise ValueError(f"{spec.nom}: fichier absent sous {folder}; noms acceptés : "
                             + ", ".join([spec.fichier, *spec.fichiers_alternatifs]))
        if len(matches) != 1:
            raise ValueError(f"{spec.nom}: plusieurs fichiers candidats : {', '.join(map(str,matches))}. "
                             "Garder un seul fichier pour ce corpus.")
        paths[spec.nom] = matches[0]
    if len({v.resolve() for v in paths.values()}) != len(paths):
        raise ValueError("Un fichier est attribué à plusieurs corpus distincts")
    return paths


def extraction_fingerprint(specs, paths):
    """Empreinte indépendante des étiquettes E/N, mais dépendante des fichiers et de la lecture."""
    records = []
    for spec in specs:
        p = paths[spec.nom]
        h = hashlib.sha256()
        with p.open("rb") as source:
            for block in iter(lambda: source.read(2**20), b""):
                h.update(block)
        records.append({"nom":spec.nom,"langage":spec.langage,"format":spec.format,
                        "prefixes":spec.prefixes,"dialect":spec.dialect,
                        "separateur_requete_regex":spec.separateur_requete_regex,
                        "separateur_section_regex":spec.separateur_section_regex,
                        "metadonnees_regex":spec.metadonnees_regex,
                        "sha256_fichier":h.hexdigest()})
    payload = json.dumps(records, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest(), records


def check_extraction_fingerprint(analysis_folder, corpus_folder=None, config_file=None):
    specs = active_specs(config_file)
    paths = locate_corpora(corpus_folder or ROOT / "corpusExistant", specs)
    current, _ = extraction_fingerprint(specs, paths)
    manifest = Path(analysis_folder) / "configuration_extraction.json"
    if not manifest.is_file():
        raise ValueError("Analyse sans configuration_extraction.json : impossible de vérifier sa compatibilité. "
                         "Relancer l'extraction.")
    old = json.loads(manifest.read_text(encoding="utf-8"))
    if old.get("empreinte_extraction") != current:
        raise ValueError("Le JSON, la sélection de corpus, les formats, ou les fichiers sources ont changé. "
                         "Relancer sans --sans-extraction.")
    return True
