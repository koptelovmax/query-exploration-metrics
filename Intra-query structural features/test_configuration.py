#!/usr/bin/env python3
"""Tests sans dépendance aux extracteurs : lire les fichiers et vérifier la config.

Usage : python3 test_configuration.py --corpus corpusExistant
"""
import argparse
import re
import sys
import types
from pathlib import Path

from corpus_config import active_specs, locate_corpora, groups_for


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--corpus', type=Path, default=Path(__file__).parent/'corpusExistant')
    args=ap.parse_args()
    specs=active_specs()
    paths=locate_corpora(args.corpus,specs)
    # Lire les requêtes indépendamment des extracteurs et valider les compteurs.
    # Les lignes QUERY sont reconnues par la regex propre à chaque corpus.
    stats=[]
    for s in specs:
        path=paths[s.nom]
        total=0;nonempty=0;headers=0;first=''
        if s.format=='une_par_ligne':
            with path.open(encoding='utf-8-sig') as f:
                for line in f:
                    if line.strip():total+=1
        else:
            hdr=re.compile(s.separateur_requete_regex)
            group=re.compile(s.separateur_section_regex)
            metadata=re.compile(s.metadonnees_regex)
            inside=False;body=[]
            with path.open(encoding='utf-8-sig') as f:
                for line_no,line in enumerate(f,1):
                    st=line.strip()
                    marker=hdr.fullmatch(st)
                    section=group.fullmatch(st)
                    if marker or section:
                        if inside:
                            if not ''.join(body).strip():
                                raise ValueError(f'{s.nom}: requête vide vers ligne {line_no}')
                            nonempty+=1
                        inside=bool(marker)
                        if marker:total+=1; headers+=1
                        body=[]
                    elif inside:
                        body.append(line)
                    elif st and not metadata.match(st):
                        raise ValueError(f'{s.nom}: texte inattendu ligne {line_no}: {st[:70]}')
                if inside:
                    if not ''.join(body).strip():raise ValueError(f'{s.nom}: requête finale vide')
                    nonempty+=1
            if not headers or nonempty!=headers:raise ValueError(f'{s.nom}: comptes incohérents')
        if total==0:raise ValueError(f'{s.nom}: corpus vide')
        stats.append((s.nom,total,s.groupe,s.format,path.name))
    groups=groups_for([s.nom for s in specs])
    assert len(groups)==len(specs)
    e=sum(g=='exploratoire' for g in groups.values())
    n=len(groups)-e
    print(f'CONFIGURATION OK : {len(specs)} corpus, {e} exploratoires, {n} non exploratoires')
    for nom,total,groupe,fmt,filename in stats:
        print(f'  {nom:19s} {total:8d} requêtes | {groupe:16} | {fmt:14} | {filename}')
    if e<2 or n<2:
        print('ATTENTION : l’optimisation requiert au moins 2 corpus par groupe',file=sys.stderr)
    print('LECTURE VALIDÉE : aucun contenu hors bloc ou requête vide dans les corpus activés')


if __name__=='__main__':
    main()
