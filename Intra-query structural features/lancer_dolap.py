#!/usr/bin/env python3
"""Lance une expérience DOLAP et publie ses résultats sous resultats_finale."""
from argparse import ArgumentParser
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("action",nargs="?",default="executer",choices=("executer","collecter"))
    p.add_argument("--sans-extraction",action="store_true",help="Exige un cache conforme aux sources et aux extracteurs")
    p.add_argument("--jobs",type=int,default=4)
    p.add_argument("--racine",type=Path,default=ROOT,help="Dossier des expériences et du lien resultats_finale")
    p.add_argument("--corpus-dir",type=Path,default=ROOT/"corpusExistant")
    p.add_argument("--cache",type=Path,help="Défaut : cache_extractions sous --racine")
    p.add_argument("--corpus-config",type=Path,default=ROOT/"corpus_config.json")
    p.add_argument("--features-config",type=Path,default=ROOT/"features_config.json")
    p.add_argument("--score",choices=("hybride","equilibre","historique"),default="hybride",help="Critère de séparation ; hybride par défaut")
    a=p.parse_args()
    try:
        if a.action=="collecter":
            from ensembles_dolap import metadata
            location=(a.racine/"resultats_finale").resolve()
            metadata(location)
        else:
            from pipeline_dolap import run
            location=run(a.racine,a.corpus_dir,a.cache or a.racine/"cache_extractions",a.corpus_config,a.features_config,a.jobs,a.sans_extraction,a.score)
        print(location)
    except (OSError,ValueError,RuntimeError) as exc: p.exit(2,str(exc)+"\n")


if __name__=="__main__": main()
