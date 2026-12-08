"""Cache de JSONL par corpus, adressé par les données, les règles et le code."""
import csv
import hashlib
from importlib import metadata
import inspect
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

from corpus_config import extraction_fingerprint, locate_corpora
import comparer_corpus_sans_doublons as reader

ROOT = Path(__file__).resolve().parent
PARSE_PACKAGES = ("sqlglot", "rdflib", "pyparsing", "antlr4-python3-runtime")


from fichiers_dolap import digest, content_hash, write_json


def signature():
    code = {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted((ROOT/"query_features").rglob("*.py"))}
    code["lecture"] = content_hash([inspect.getsource(reader.read_queries), inspect.getsource(reader.extract_corpus),
                                   inspect.getsource(extraction_fingerprint), list(reader.FEATURES)])
    return {"code":code,"parseurs":{p:metadata.version(p) for p in PARSE_PACKAGES},
            "python":list(sys.version_info[:2]),"format":3}


def extract(spec, path, store, record, version):
    started=time.monotonic()
    logging.getLogger("rdflib.term").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory(dir=store.parent,prefix=".extraction-") as temp:
        stage=Path(temp)/"objet";stage.mkdir()
        for folder in ("requetes","_rejets","_doublons"):
            (stage/folder).mkdir()
        s=reader.extract_corpus(spec.nom,path,stage,spec)
        for folder,kind in (("requetes","jsonl"),("_rejets","csv"),("_doublons","csv")):
            src=stage/folder/(spec.nom+"."+kind)
            src.rename(stage/(folder.lstrip("_")+"."+kind)); (stage/folder).rmdir()
        if digest(path)!=record["sha256_fichier"]:
            raise ValueError("Le fichier source a changé pendant l’extraction : "+spec.nom)
        manifest={"source":record,"version":version,"lues":s.read,"distinctes":s.unique,"analysees":s.accepted,
                  "rejets":s.rejected,"doublons":s.duplicates,"diagnostics":s.notes,"secondes":time.monotonic()-started,
                  "features":reader.FEATURES,"fichiers":{f.name:digest(f) for f in stage.iterdir()}}
        write_json(stage/"manifest.json",manifest)
        try:
            stage.rename(store)
        except OSError:
            if not store.is_dir():raise
            validate(store,record,version)
        return store


def validate(store,record,version):
    if not (store/"manifest.json").is_file():
        raise ValueError(f"Extraction absente ou obsolète pour {record['nom']}. Relancer sans --sans-extraction.")
    m=json.loads((store/"manifest.json").read_text())
    if (m["source"]!=record or m["version"]!=version or m["features"]!=list(reader.FEATURES)
            or set(m["fichiers"])!={"requetes.jsonl","rejets.csv","doublons.csv"}):
        raise ValueError(f"Cache incompatible pour {record['nom']}.")
    for f,sha in m["fichiers"].items():
        if digest(store/f)!=sha:raise ValueError(f"Cache altéré : {store/f}")
    return m


def prepare(specs,raw,cache,jobs=4,reuse=False):
    if jobs<1:raise ValueError("Le nombre de processus doit être positif.")
    files=locate_corpora(raw,specs);cache.mkdir(parents=True,exist_ok=True)
    version=signature();_,records=extraction_fingerprint(specs,files)
    stores={};todo=[]
    for spec,record in zip(specs,records,strict=True):
        key=content_hash([record,version]);store=cache/key;stores[spec.nom]=store
        if reuse or store.exists():validate(store,record,version)
        else:todo.append((spec,files[spec.nom],store,record,version))
    if todo:
        with ProcessPoolExecutor(max_workers=min(len(todo),jobs)) as pool:
            futures=[pool.submit(extract,*task) for task in sorted(todo,key=lambda x:-x[1].stat().st_size)]
            for future in as_completed(futures):
                path=future.result();m=json.loads((path/"manifest.json").read_text())
                print(f"{m['source']['nom']} : {m['analysees']}/{m['distinctes']} analysées ({m['secondes']:.1f} s)",flush=True)
    return stores
