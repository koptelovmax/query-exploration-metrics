#!/usr/bin/env python3
"""Trace un index du catalogue avec les matrices et classifications archivées."""
import argparse
from pathlib import Path
from ensembles_dolap import render


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--experience",type=Path,default=Path(__file__).resolve().with_name("resultats_finale"))
    p.add_argument("--methode",required=True,choices=("js","gini"))
    p.add_argument("--index",required=True,type=int)
    a=p.parse_args()
    try: print(render(a.experience,a.methode,a.index))
    except (OSError,ValueError) as exc: p.exit(2,str(exc)+"\n")


if __name__=="__main__": main()
