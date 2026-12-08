# Intra-query structural features

Reproduction package for the intra-query experiments of *Empirical characterization of exploratory workloads* (DOLAP 2027). It compares 14 SQL, SPARQL and Cypher corpora using 28 structural and semantic features and the hybrid discrimination score.

## 1. Installation

Use macOS or Linux (or WSL on Windows), with Python 3.14 recommended (the reference run used 3.14.7). Run all commands from this directory.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## 2. Reproduce the experiments

The 14 preprocessed query corpora are available in the repository's data/ directory. Before running the experiments, copy the corpus files from `../data/` to `corpusExistant/`. The configurations used in the paper are included. No database server or LLM is required.

```bash
python lancer_dolap.py --score hybride --jobs 4
python tracer_distribution_text_filtered_attributes.py
```

The pipeline removes exact duplicate query texts within each corpus, extracts 39 primitive features, applies the 11 configured sums (28 resulting features), builds empirical distributions, and optimizes the hybrid score for both Jensen–Shannon and Gini using SciPy/HiGHS. It finds an optimum for every non-empty cardinality, rather than enumerating all subsets.

The first run parses all corpora and may take several minutes; extraction is cached. Use fewer jobs if memory is limited. After changing feature activations or corpus groups, reuse compatible extractions:

```bash
python lancer_dolap.py --score hybride --sans-extraction
```

If the cache is missing or incompatible, run without `--sans-extraction`.

## 3. Inspect and visualize the results

Open `resultats_finale/Rapports_HTML/index.html` in a browser. On macOS:

```bash
open resultats_finale/Rapports_HTML/index.html
```

| Output under `resultats_finale/` | Contents |
| --- | --- |
| `Donnees/` | Query counts, feature coverage, empirical distributions |
| `Jensen_Shannon/`, `Gini/` | Optimal subsets (`ensembles_evalues.csv` / `.json`), global and optimal heatmaps, individual feature matrices and heatmaps (`par_feature/`) |
| `Rapports_HTML/` | Interactive local report and CSV distributions |
| `distribution_text_filtered_attributes.pdf` | Distribution of feature 12 (0, 1, ≥2) for the 14 reference corpora |
| `experience.json` | Run configuration, versions, input hashes and provenance |

`resultats_finale` links to the latest successful run in `experiences_dolap/`.

To regenerate a heatmap for a catalog entry (index 1 is the best singleton):

```bash
python tracer_heatmap_ensemble.py --methode js --index 1
python tracer_heatmap_ensemble.py --methode gini --index 1
```

To evaluate a custom subset, then plot it using the index returned by the command:

```bash
python evaluer_ensemble.py --methode js --features filtered_attributes_by_literal_type.text total_projection_width
# Replace INDEX with the returned integer:
python tracer_heatmap_ensemble.py --methode js --index INDEX
```

Custom heatmaps are saved under `Heatmaps_personnalisees/`. Both tools accept `--experience PATH` to select an archived run.

## 4. Quick verification without re-extracting queries

[`reference_results/`](reference_results/) contains the retained results of the 3 December 2026 experiment. Open its [HTML report](reference_results/Rapports_HTML/index.html), [optimal JS heatmap](reference_results/Jensen_Shannon/heatmap_optimale.pdf), [optimal Gini heatmap](reference_results/Gini/heatmap_optimale.pdf), or [feature distribution](reference_results/distribution_text_filtered_attributes.pdf). The [paper feature-ID table](reference_results/paper_feature_subsets.csv) includes all 28 cardinalities.

```bash
python verify_reference.py
python -m unittest discover -s tests -v
```

The first command verifies corpus hashes and recomputes both distance matrices and all 56 optimal scores from the archived counts; it does not rerun query extraction. To render a heatmap from the reference directly:

```bash
python tracer_heatmap_ensemble.py --experience reference_results --methode js --index 1
python tracer_distribution_text_filtered_attributes.py --csv reference_results/Rapports_HTML/probabilites_js.csv --output figures_generated/distribution.pdf
```

Expected optimal feature for both measures: **12 (Text-filtered attributes)**.

| Measure | Optimal M |
| --- | ---: |
| Jensen–Shannon | 0.3054058960 |
| Gini | 0.0593384986 |

## 5. Configuration and method

- `corpus_config.json`: include/exclude corpora (`inclure`) and set their group (`exploratoire`). At least two corpora per group are required. The supplied configuration has 5 exploratory and 9 other corpora.
- `features_config.json`: enable features and additive merges (`fusions`). See the [paper feature-ID table](reference_results/paper_feature_subsets.csv) for the selected feature IDs.
- `query_features/`: SQL, SPARQL and Cypher extractors. Other Python modules are internal pipeline components; use the entry points above.

For a subset S, B is the mean between-group dissimilarity, and W_E and W_N are the two mean within-group dissimilarities. The hybrid score is `M(S) = B - (W_E + W_N)/4 - max(W_E, W_N)/2`. Optimization uses base-2 JS divergence or the absolute difference of normalized frequency Gini coefficients, averaged across features. JS heatmaps display the square root of that average. Unknown feature values are excluded from each empirical distribution, not counted as zero; coverage is reported separately.
