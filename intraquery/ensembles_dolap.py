"""Catalogue par expérience, optimisation à cardinalité fixe et réouverture historique."""
import csv
from contextlib import contextmanager
import fcntl
import itertools
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np
import analyser_gini_corpus as gi
from fichiers_dolap import content_hash, digest, write_json

METHODS={"js":"Jensen_Shannon","gini":"Gini"}
#SCALE_LABELS={"js":"Racine de la moyenne des divergences JS","gini":"Moyenne des écarts absolus de Gini"}
SCALE_LABELS={"js":"","gini":"Moyenne des écarts absolus de Gini"}

# alpha = fraction of the penalty assigned to the worst group.
SCORE_ALPHA = {"equilibre": 0.0, "hybride": 0.5, "historique": 1.0}
DEFAULT_SCORE = "hybride"
SCORE_FORMULAS = {"equilibre": "B-(W_E+W_N)/2",
                  "hybride": "B-(W_E+W_N)/4-max(W_E,W_N)/2",
                  "historique": "B-max(W_E,W_N)"}


def score_value(b, we, wn, criterion=DEFAULT_SCORE):
    alpha = SCORE_ALPHA[criterion]
    return b - (1-alpha)*(we+wn)/2 - alpha*max(we,wn)


def score_contrasts(blocks, criterion=DEFAULT_SCORE):
    ee, nn, en = blocks
    alpha = SCORE_ALPHA[criterion]
    e, n, b = ee.mean(axis=0), nn.mean(axis=0), en.mean(axis=0)
    common = b - (1-alpha)*(e+n)/2
    return np.stack((common-alpha*e, common-alpha*n))


def csv_table(path, keys, rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix="."+path.name)
    try:
        with os.fdopen(fd,"w",newline="",encoding="utf-8") as stream:
            w=csv.writer(stream);w.writerow(keys);w.writerows(rows)
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def metadata(root):
    root=Path(root)
    if not (root/"experience.json").is_file():
        raise ValueError(f"Expérience DOLAP introuvable sous {root}")
    meta=read_json(root/"experience.json")
    for f,sha in meta["empreintes"].items():
        if digest(root/f)!=sha:raise ValueError(f"Fichier historique incompatible ou altéré : {f}")
    from corpus_config import active_specs
    archived = active_specs(root/"corpus_config_utilisee.json")
    archived_groups = {s.nom:s.groupe for s in archived}
    if meta["corpus"]!=list(archived_groups) or meta["groupes"]!=archived_groups:
        raise ValueError("Classification distincte du JSON archivé")
    return meta


def groups(names,group_map):
    labels=np.array([group_map[n]=="exploratoire" for n in names],dtype=bool)
    if labels.sum()<2 or (~labels).sum()<2:
        raise ValueError("Le score demande au moins deux corpus exploratoires et deux non exploratoires")
    return labels


def distances_and_scores(data, features, available, method, labels, criterion=DEFAULT_SCORE):
    cols=[available.index(f) for f in features]
    if not cols or not np.isfinite(data[cols]).all():
        raise ValueError("Sous-ensemble vide ou distribution indéfinie dans un corpus")
    matrix=data[cols].mean(axis=0)
    a,b=np.triu_indices(len(labels),1)
    ee=labels[a]&labels[b];nn=~labels[a]&~labels[b]
    val=matrix[a,b]
    between=float(val[~(ee|nn)].mean());we=float(val[ee].mean());wn=float(val[nn].mean())
    score={"B":between,"W_E":we,"W_N":wn,"M":score_value(between,we,wn,criterion)}
    return (np.sqrt(matrix) if method=="js" else matrix),score


def optimums(data,features,labels,criterion=DEFAULT_SCORE):
    pairs=list(itertools.combinations(range(len(labels)),2))
    a,b=np.array(pairs).T
    eligible=[i for i in range(len(features)) if np.isfinite(data[i]).all()]
    if not eligible: raise ValueError("Aucune distribution définie dans tous les corpus")
    # Sorting the columns makes the published global tie break independent of JSON order.
    eligible.sort(key=lambda i:features[i])
    blocks=gi.blocks_for(data[eligible][:,a,b].T,pairs,labels)
    contrasts=score_contrasts(blocks,criterion)
    best_by_size=gi.solve_all_sizes(contrasts)
    global_best=gi.winner(contrasts,best_by_size)
    for solution in best_by_size:
        global_rep=len(solution.columns)==len(global_best.columns)
        if global_rep: solution=global_best
        yield sorted(features[eligible[i]] for i in solution.columns),global_rep,solution.upper


def csv_catalog(path, rows):
    keys=("index","methode","type","cardinalite","features","M","B","W_E","W_N","optimum_cardinalite","optimum_global","borne_superieure","representant_global")
    csv_table(path,keys,([(" | ".join(row[k]) if k=="features" else row.get(k)) for k in keys] for row in rows))


def entry(i,method,kind,fs,score,by_size,overall,upper=None):
    return {"index":i,"methode":method,"type":kind,"cardinalite":len(fs),"features":fs,**score,
            "score_moyen":score["M"],"optimum_cardinalite":by_size,"optimum_global":overall,"borne_superieure":upper}


def persist(folder,catalog):
    catalog["empreinte_ensembles"]=content_hash(catalog["ensembles"])
    write_json(folder/"ensembles_evalues.json",catalog)
    csv_catalog(folder/"ensembles_evalues.csv",catalog["ensembles"])


def initialize(root,method,data,features,names,group_map,runid,criterion=DEFAULT_SCORE):
    folder=root/METHODS[method];folder.mkdir(exist_ok=True)
    labels=groups(names,group_map);entries=[];winner=None
    for fs,is_global,upper in optimums(data,features,labels,criterion):
        _,stats=distances_and_scores(data,fs,features,method,labels,criterion)
        row=entry(len(fs),method,"optimum_cardinalite",fs,stats,True,is_global,upper)
        entries.append(row)
        if is_global:winner=row
    for row in entries:
        row["representant_global"] = row["index"] == winner["index"]
        row["optimum_global"] = abs(row["M"]-winner["M"]) <= gi.TOL
    catalog={"version":2,"critere_score":criterion,"formule_score":SCORE_FORMULAS[criterion],"experience":runid,"methode":method,"corpus":names,"groupes":group_map,
             "features_eligibles":sorted(f for f,a in zip(features,data) if np.isfinite(a).all()),
             "index_optimum_global":winner["index"],"ensembles":entries,"tolerance":gi.TOL,
             "convention":"Une solution représentative certifiée par taille. Les indices personnalisés suivent les tailles."}
    persist(folder,catalog)
    write_json(folder/"resume.json",{"critere_score":criterion,"formule_score":SCORE_FORMULAS[criterion],"experience":runid,"methode":method,"corpus":names,"groupes":group_map,
                                    "features_actives":features,"features_eligibles":catalog["features_eligibles"],
                                    "optimum_moyen":winner,"index_optimum_global":winner["index"]})
    return winner


@contextmanager
def locked(folder):
    with (folder/".catalogue.lock").open("a") as stream:
        fcntl.flock(stream.fileno(),fcntl.LOCK_EX)
        try: yield
        finally: fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def history(root,method):
    root=Path(root).resolve();meta=metadata(root)
    if method not in METHODS:raise ValueError("Méthode attendue : js ou gini")
    folder=root/METHODS[method];cat=read_json(folder/"ensembles_evalues.json")
    if cat["experience"]!=meta["id"] or cat["methode"]!=method or cat["empreinte_ensembles"]!=content_hash(cat["ensembles"]):
        raise ValueError("Catalogue incompatible avec l’expérience ou modifié")
    with np.load(root/"mesures.npz",allow_pickle=False) as source:
        data=source[method]
    if cat["corpus"]!=meta["corpus"] or cat["groupes"]!=meta["groupes"]:
        raise ValueError("Classification du catalogue incohérente")
    # Old experiments retain their original score and remain readable.
    criterion=cat.get("critere_score","historique")
    if criterion not in SCORE_ALPHA or criterion!=meta.get("critere_score","historique"):
        raise ValueError("Critère du catalogue incompatible avec l’expérience")
    return meta,data,folder,cat


def evaluate(root,method,features):
    root=Path(root).resolve()
    if method not in METHODS:raise ValueError("Méthode attendue : js ou gini")
    if not (root/METHODS[method]).is_dir():raise ValueError(f"Expérience absente : {root}")
    with locked(root/METHODS[method]):
        meta,data,folder,cat=history(root,method)
        fs=sorted(features)
        if not fs or len(set(fs))!=len(fs):raise ValueError("Indiquer un ensemble de noms distincts non vide")
        unknown=set(fs)-set(cat["features_eligibles"])
        if unknown:raise ValueError(f"Features absentes, désactivées, remplacées ou inéligibles : {sorted(unknown)}")
        rows=cat["ensembles"]
        for r in rows:
            if r["features"]==fs:
                csv_catalog(folder/"ensembles_evalues.csv",rows)
                return r
        _,s=distances_and_scores(data,fs,meta["features"],method,groups(meta["corpus"],meta["groupes"]),cat.get("critere_score","historique"))
        within=next(r for r in rows if r["type"]=="optimum_cardinalite" and r["cardinalite"]==len(fs))
        best=next(r for r in rows if r["index"]==cat["index_optimum_global"])
        row=entry(max(r["index"] for r in rows)+1,method,"personnalise",fs,s,
                  abs(s["M"]-within["M"])<=gi.TOL,abs(s["M"]-best["M"])<=gi.TOL)
        row["representant_global"] = False
        rows.append(row);persist(folder,cat)
        return row


def draw(path, matrix, names, group_map, title, pdf=False, coverage=None, scale_label=None):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    labels=groups(names,group_map)
    order=np.r_[np.flatnonzero(labels),np.flatnonzero(~labels)]
    view=matrix[np.ix_(order,order)]
    ordered=[names[int(i)] for i in order]
    ticks=[("E" if labels[i] else "N")+" · "+names[i] for i in order]
    yticks=ticks  # Coverage is retained in CSV/JSON, not in heatmap labels.
    size=max(5.0,.54*len(names)+2.5)
    fig,ax=plt.subplots(figsize=(size+1,size),layout="constrained")
    try:
        cmap=plt.get_cmap("viridis").copy();cmap.set_bad("#e5e7eb")
        im=ax.imshow(view,vmin=0,vmax=1,cmap=cmap)
        ax.set_xticks(range(len(names)), ticks, rotation=48, ha="right", fontsize=17)
        ax.set_yticks(range(len(names)), yticks, fontsize=17)
        for i,j in itertools.product(range(len(names)),repeat=2):
            v=view[i,j]
            ax.text(j,i,f"{v:.2f}" if np.isfinite(v) else "n.d.",ha="center",va="center",
                    fontsize=11,color="white" if np.isfinite(v) and v<.64 else "#161b21")
        boundary=int(labels.sum())-.5
        ax.axvline(boundary,color="white",lw=1.5);ax.axhline(boundary,color="white",lw=1.5)
        #ax.set_title(title,fontsize=10,wrap=True)
        bar=fig.colorbar(im,ax=ax,shrink=.7)
        bar.ax.tick_params(labelsize=12)
        if scale_label:bar.set_label(scale_label,fontsize=9)
        fig.savefig(path.with_suffix(".png") if not path.suffix else Path(str(path)+".png"),dpi=120)
        if pdf:fig.savefig(Path(str(path)+".pdf"))
    finally:plt.close(fig)
    return ordered,view


def write_matrix(path,matrix,names):
    csv_table(path,["corpus",*names],([name,*[float(x) if np.isfinite(x) else "" for x in row]]
                                     for name,row in zip(names,matrix)))


def render(root,method,index,optimal=False):
    root=Path(root).resolve()
    meta,data,folder,cat=history(root,method)
    row=next((r for r in cat["ensembles"] if r["index"]==index),None)
    if row is None:raise ValueError(f"Index {index} introuvable pour {method} dans {meta['id']}")
    names=meta["corpus"];matrix,s=distances_and_scores(data,row["features"],meta["features"],method,groups(names,meta["groupes"]),cat.get("critere_score","historique"))
    if any(abs(s[k]-row[k])>1e-10 for k in s):raise ValueError("Les scores du catalogue ne correspondent pas aux matrices")
    target=folder if optimal else root/"Heatmaps_personnalisees"/method/f"ensemble_{index:04d}"
    target.mkdir(parents=True,exist_ok=True)
    stem="heatmap_optimale" if optimal else "heatmap"
    with (root/"Donnees"/"couverture.csv").open(encoding="utf-8") as file:
        rates={f:{} for f in row["features"]}
        for stat in csv.DictReader(file):
            f=stat["feature"]
            if f in rates:
                value=stat["couverture"]
                rates[f][stat["corpus"]] = float(value) if value else None
    title=("Jensen–Shannon" if method=="js" else "Gini") + f" · ensemble {index} · M ({cat.get('critere_score','historique')}) = {s['M']:.4f}"
    only=row["features"][0] if len(row["features"])==1 else None
    title+="\n"+(only or f"{len(row['features'])} features")
    coverage=[rates[only][n] for n in names] if only else None
    names,matrix=draw(target/stem,matrix,names,meta["groupes"],title,True,coverage,SCALE_LABELS[method])
    write_matrix(target/("matrice_optimale.csv" if optimal else "matrice.csv"),matrix,names)
    write_json(target/"ensemble.json",{"experience":meta["id"],"ordre_heatmap":names,"groupes":meta["groupes"],"couverture_par_feature_et_corpus":rates,"critere_score":cat.get("critere_score","historique"),**row})
    return target
