"""Expérience publiée atomiquement, à partir des deux JSON et du cache vérifié."""
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version
import itertools
import json
import os
from pathlib import Path
import platform
import shutil
import tempfile
import time
import uuid

import numpy as np

import analyser_gini_corpus as gini
from cache_extraction import prepare
from comparer_corpus_sans_doublons import js_distance
from corpus_config import active_specs
import ensembles_dolap as ens
import features_config
from fichiers_dolap import digest, write_json
import rapporter_distributions_features as html

ROOT = Path(__file__).resolve().parent
GINI_COLUMNS = ("feature","corpus","analysees","connues","indeterminees","couverture","taille_support",
                "gini_classique_frequences","gini_normalise_frequences","gini_valeurs_numeriques")


def summarize(folder, stores, plan):
    folder.mkdir()
    coverage, distributions, balance, records = [], [], [], {}
    for name, source in stores.items():
        m = ens.read_json(source/"manifest.json")
        records[name] = {"objet":source.name,"manifest_sha256":digest(source/"manifest.json"),"source":m["source"]}
        histograms = {f: Counter() for f in plan.noms}
        n = rejected = 0
        with (source/"requetes.jsonl").open(encoding="utf-8") as src:
            for line in src:
                report = json.loads(line)["features"]
                if report is None:
                    rejected += 1
                    continue
                n += 1
                row = plan.valeurs(report)
                for feature, value in row.items():
                    if value is not None:
                        histograms[feature][str(value)] += 1
        if rejected != m["rejets"] or n != m["analysees"] or n+m["rejets"] != m["distinctes"] or m["distinctes"]+m["doublons"] != m["lues"]:
            raise ValueError("Comptabilité des requêtes incohérente pour "+name)
        balance.append((name,m["source"]["langage"],m["lues"],m["distinctes"],m["doublons"],n,m["rejets"],m["secondes"]))
        for f,hist in histograms.items():
            known = hist.total()
            coverage.append((name,f,n,known,n-known,known/n if n else None))
            distributions.extend((name,f,v,c,c/known) for v,c in sorted(hist.items()))
    ens.csv_table(folder/"bilan.csv",("corpus","langage","lues","distinctes","doublons","analysees","rejetees","secondes_extraction"),balance)
    ens.csv_table(folder/"couverture.csv",("corpus","feature","analysables","valeurs_connues","indeterminees","couverture"),coverage)
    ens.csv_table(folder/"distributions.csv",("corpus","feature","valeur","effectif","probabilite"),distributions)
    return records


def matrices(stage, data):
    names = list(data.names)
    coeff, coverage, rows, support = gini.coefficients(data,names)
    ens.csv_table(stage/"Gini"/"gini_couverture.csv",GINI_COLUMNS,rows)
    ens.csv_table(stage/"Gini"/"support.csv",("feature","valeur"),support)
    shape = (len(data.features),len(names),len(names))
    js = np.full(shape,np.nan)
    for f,feature in enumerate(data.features):
        for a,b in itertools.combinations_with_replacement(range(len(names)),2):
            d = js_distance(data.counts[names[a],feature],data.counts[names[b],feature])
            if d is not None:
                js[f,a,b] = js[f,b,a] = d*d
    return {"js":js,"gini":np.abs(coeff[:,:,None]-coeff[:,None,:])},coverage


def produce(stage, method, data, rates, features, names, group_map, runid, criterion=ens.DEFAULT_SCORE):
    folder=stage/ens.METHODS[method]
    per=folder/"par_feature"
    per.mkdir(parents=True,exist_ok=True)
    for i,f in enumerate(features):
        display = np.sqrt(data[i]) if method=="js" else data[i]
        ordered,view=ens.draw(per/f,display,names,group_map,f"{ens.METHODS[method].replace('_',' ')} · {f}",coverage=rates[i],scale_label=ens.SCALE_LABELS[method])
        ens.write_matrix(per/(f+".csv"),view,ordered)
    valid=np.isfinite(data).all(axis=(1,2))
    if not valid.any():
        raise ValueError("Aucune feature n’a une distribution définie dans chacun des corpus actifs.")
    matrix=data[valid].mean(axis=0)
    ordered,view=ens.draw(folder/"heatmap_globale",np.sqrt(matrix) if method=="js" else matrix,names,group_map,
                          f"{ens.METHODS[method].replace('_',' ')} · {valid.sum()} features éligibles",scale_label=ens.SCALE_LABELS[method])
    ens.write_matrix(folder/"matrice_globale.csv",view,ordered)
    winner=ens.initialize(stage,method,data,features,names,group_map,runid,criterion)
    ens.render(stage,method,winner["index"],optimal=True)


def report(stage, group_map):
    destination=stage/"Rapports_HTML"
    destination.mkdir(exist_ok=True)
    source=stage/"Donnees"
    data=html.load_data(source)
    html.render_page(data,html.load_gini_source(stage/"Gini"),Path("Donnees"),Path("Gini"),destination,group_map)
    shutil.copyfile(destination/"rapport_corpus_actifs.html",destination/"index.html")


def run(home, raw, cache, corp_cfg, feat_cfg, jobs=4, reuse=False, criterion=ens.DEFAULT_SCORE):
    if criterion not in ens.SCORE_ALPHA: raise ValueError("Critère inconnu : "+str(criterion))
    home=Path(home).resolve()
    history=home/"experiences_dolap"
    history.mkdir(parents=True,exist_ok=True)
    runid=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"_"+uuid.uuid4().hex[:12]
    started=time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".calcul-",dir=history) as tmp:
        stage=Path(tmp)/runid
        stage.mkdir()
        for source, target in ((corp_cfg,"corpus_config_utilisee.json"),(feat_cfg,"features_config_utilisee.json")):
            shutil.copyfile(source,stage/target)
        specs=active_specs(stage/"corpus_config_utilisee.json")
        plan=features_config.load(stage/"features_config_utilisee.json")
        names=[s.nom for s in specs]
        group_map={s.nom:s.groupe for s in specs}
        ens.groups(names,group_map)
        stores=prepare(specs,Path(raw),Path(cache),jobs,reuse)
        records=summarize(stage/"Donnees",stores,plan)
        data=gini.read_input(lambda f:(stage/"Donnees"/f).read_text(encoding="utf-8"))
        features=list(data.features)
        raw_matrices,cv=matrices(stage,data)
        np.savez_compressed(stage/"mesures.npz",**raw_matrices)
        files=("corpus_config_utilisee.json","features_config_utilisee.json","mesures.npz","Donnees/bilan.csv",
               "Donnees/couverture.csv","Donnees/distributions.csv","Gini/gini_couverture.csv","Gini/support.csv")
        scripts=[ROOT/f for f in ("pipeline_dolap.py","lancer_dolap.py","cache_extraction.py",
                                  "corpus_config.py","features_config.py","ensembles_dolap.py","fichiers_dolap.py",
                                  "analyser_gini_corpus.py","comparer_corpus_sans_doublons.py",
                                  "rapporter_distributions_features.py","evaluer_ensemble.py","tracer_heatmap_ensemble.py")]
        scripts += sorted((ROOT/"query_features").rglob("*.py"))
        meta={"version":3,"id":runid,"corpus":names,"groupes":group_map,"features":features,"extractions":records,
              "empreintes":{f:digest(stage/f) for f in files},"code":{p.relative_to(ROOT).as_posix():digest(p) for p in scripts},
              "python":platform.python_version(),"bibliotheques":{p:version(p) for p in ("numpy","scipy","matplotlib","sqlglot","rdflib","pyparsing","antlr4-python3-runtime")},
              "js":"divergence base 2 pour M, racine de la moyenne pour affichage","gini":"fréquences normalisées sur support commun",
              "critere_score":criterion,"score":ens.SCORE_FORMULAS[criterion],"regle_eligibilite":"au moins une valeur connue dans chaque corpus"}
        write_json(stage/"experience.json",meta)
        for method,arr in raw_matrices.items():
            produce(stage,method,arr,cv,features,names,group_map,runid,criterion)
        report(stage,group_map)
        meta["secondes_pipeline"]=time.monotonic()-started
        write_json(stage/"experience.json",meta)
        final=history/runid
        stage.rename(final)
    with ens.locked(home):
        link=home/"resultats_finale"
        if link.exists() and not link.is_symlink():
            link.rename(history/("import_"+uuid.uuid4().hex))
        temp_link=home/(".publication-"+uuid.uuid4().hex)
        temp_link.symlink_to(final.relative_to(home),target_is_directory=True)
        os.replace(temp_link,link)
    return final
