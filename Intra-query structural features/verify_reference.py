#!/usr/bin/env python3
"""Recompute both hybrid-score optimizations from the archived feature counts."""
import argparse
import tempfile
from pathlib import Path

import numpy as np
import analyser_gini_corpus as gini
import ensembles_dolap as ens
from fichiers_dolap import digest
from pipeline_dolap import matrices

ROOT = Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--experience', type=Path, default=ROOT / 'reference_results')
    p.add_argument('--corpus-dir', type=Path, default=ROOT / 'corpusExistant')
    args = p.parse_args()
    root = args.experience.resolve()
    meta = ens.metadata(root)
    if meta['critere_score'] != 'hybride':
        raise ValueError('This check expects the hybrid score.')
    from corpus_config import active_specs, locate_corpora
    files = locate_corpora(args.corpus_dir, active_specs(root / 'corpus_config_utilisee.json'))
    for name, path in files.items():
        if digest(path) != meta['extractions'][name]['source']['sha256_fichier']:
            raise ValueError(f'Corpus differs from archived input: {name}')
    print(f'Input hashes verified: {len(files)} corpora.')
    data = gini.read_input(lambda f: (root / 'Donnees' / f).read_text(encoding='utf-8'))
    if list(data.features) != meta['features'] or list(data.names) != meta['corpus']:
        raise ValueError('Archived feature/corpus order mismatch.')
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        fresh, _ = matrices(stage, data)
        for method in ('js', 'gini'):
            _, archived, _, catalog = ens.history(root, method)
            np.testing.assert_allclose(fresh[method], archived, atol=1e-12, rtol=0, equal_nan=True)
            winner = ens.initialize(stage, method, fresh[method], list(data.features),
                                    list(data.names), meta['groupes'], meta['id'], 'hybride')
            regenerated = ens.read_json(stage / ens.METHODS[method] / 'ensembles_evalues.json')
            old = {r['cardinalite']: r for r in catalog['ensembles'] if r['type'] == 'optimum_cardinalite'}
            changed = 0
            for row in regenerated['ensembles']:
                expected = old[row['cardinalite']]
                np.testing.assert_allclose(row['M'], expected['M'], atol=1e-9, rtol=0)
                changed += row['features'] != expected['features']
            if len(old) != len(regenerated['ensembles']):
                raise ValueError('Number of cardinalities differs.')
            print(f'{method}: verified {len(old)} optimal scores; M={winner["M"]:.10f}; '
                  f'features={winner["features"]}; different tied representatives={changed}')
    print('PASS: matrices and hybrid-score optima reproduced from archived counts.')


if __name__ == '__main__':
    main()
