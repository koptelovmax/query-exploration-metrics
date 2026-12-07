#!/usr/bin/env python3
"""Évalue et enregistre un ensemble dans le catalogue historique choisi."""
import argparse
import json
from pathlib import Path
from ensembles_dolap import evaluate


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--experience",type=Path,default=Path(__file__).resolve().with_name("resultats_finale"))
    p.add_argument("--methode",required=True,choices=("js","gini"))
    p.add_argument("--features",nargs="+",required=True)
    a=p.parse_args()
    try: print(json.dumps(evaluate(a.experience,a.methode,a.features),ensure_ascii=False,indent=2))
    except (OSError,ValueError) as exc: p.exit(2,str(exc)+"\n")


if __name__=="__main__": main()
