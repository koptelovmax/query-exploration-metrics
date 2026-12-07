"""Sélection des marginales et sommes sur les mesures d'une même requête."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

from comparer_corpus_sans_doublons import FEATURES, flatten

DEFAULT_FILE = Path(__file__).resolve().with_name("features_config.json")


def unique_object(pairs):
    obj = {}
    for k,v in pairs:
        if k in obj: raise ValueError(f"Clé JSON répétée : {k}")
        obj[k] = v
    return obj


@dataclass(frozen=True)
class Plan:
    individuelles: tuple
    sommes: tuple

    @property
    def noms(self):
        return self.individuelles + tuple(name for name,_ in self.sommes)

    def valeurs(self, report):
        data = dict(flatten(report))
        if data.keys() != set(FEATURES):
            missing = sorted(set(FEATURES) - data.keys())
            raise ValueError("Extraction incomplète, features manquantes : " + ", ".join(missing))
        result = {f:data[f] for f in self.individuelles}
        for name, members in self.sommes:
            values = [data[f] for f in members]
            if any(v is not None and (type(v) is not int or v < 0) for v in values):
                raise ValueError(f"Valeur non entière pour {name}")
            result[name] = None if None in values else sum(values)
        return result


def configure(obj):
    if not isinstance(obj,dict) or set(obj)-{"version","features","fusions"} or type(obj.get("version")) is not int or obj["version"]!=1:
        raise ValueError("features_config : version ou clés invalides")
    flags = obj.get("features")
    if not isinstance(flags,dict) or flags.keys()!=set(FEATURES):
        diff = set(FEATURES).symmetric_difference(flags if isinstance(flags,dict) else ())
        raise ValueError("Inventaire des features incompatible : "+", ".join(sorted(diff)))
    if any(type(v) is not bool for v in flags.values()):
        raise ValueError("Chaque activation de feature doit être un booléen JSON")
    fused = obj.get("fusions", [])
    if not isinstance(fused,list):raise ValueError("fusions doit être une liste")
    names=set(f.casefold() for f in FEATURES); used=set(); active=[]
    for x in fused:
        if not isinstance(x,dict) or set(x)!={"nom","membres","operation","activer"}:
            raise ValueError("Une fusion attend nom, membres, operation et activer")
        name=x["nom"];members=x["membres"]
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,95}",name) or name.casefold() in names:
            raise ValueError(f"Nom de fusion invalide ou déjà utilisé : {name}")
        names.add(name.casefold())
        if type(x["activer"]) is not bool or x["operation"]!="sum":
            raise ValueError(f"{name} : opération sum et activation booléenne attendues")
        if not isinstance(members,list) or len(members)<2 or not all(isinstance(m,str) for m in members):
            raise ValueError(f"{name} : au moins deux membres primitifs attendus")
        if len(set(members))!=len(members) or set(members)-set(FEATURES) or "aggregation" in members:
            raise ValueError(f"{name} : membre répété, inconnu, fusion imbriquée ou feature catégorielle")
        if x["activer"]:
            conflict=used.intersection(members)
            if conflict:raise ValueError(f"Fusions actives en chevauchement : {sorted(conflict)}")
            active.append((name,tuple(members)));used.update(members)
    plan=Plan(tuple(k for k in FEATURES if flags[k] and k not in used),tuple(active))
    if not plan.noms: raise ValueError("Aucune feature d’analyse active")
    return plan


def load(path=DEFAULT_FILE):
    obj=json.loads(Path(path).read_text(encoding="utf-8-sig"),object_pairs_hook=unique_object)
    return configure(obj)
