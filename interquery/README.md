# Inter-query features and exploratory behavior

Reproduction package for the inter-query experiments of *Empirical Characterization of Exploratory Workloads* (DOLAP 2027). The experiments compare exploratory behavior and inter-query similarity across 14 SQL, SPARQL and Cypher corpora.

## Structure of the code

Jupyter notebooks:

- **workload_analysis.ipynb** -- computation of exploratory behavior indicators: Incremental Query Modification Rate (IQMR), Longest Incremental Modification (LIM), detected sessions, Output-to-Input Continuity (OIC) and Query Extension Rate (QER).
- **interquery_features.ipynb** -- computation of inter-query distances, including Jaccard distances on constants and combined Jaccard distances on constants, attributes and names; hierarchical clustering and computation of Cluster Concentration (CC) and Nontrivial Cluster Proportion (NCP).
- **plot_results.ipynb** -- visualization of the results obtained using exploratory behavior and inter-query similarity descriptors.

Python modules required to run the notebooks:

- **interqueryFeatures.py** -- utility functions for extracting and computing inter-query features.
- **queryGraphExtension.py** -- graph-pattern extraction and extension analysis for Cypher queries.
- **sparqlExtension.py** -- graph-pattern extraction for SPARQL queries.
- **sqlExtension.py** -- graph-pattern extraction for SQL queries.

## Installation

From this directory (`interquery/`), install the Python dependencies:

```bash
python -m pip install -r ../requirements.txt
```

## Data preparation

Copy the 14 preprocessed corpora from the repository's [`data/`](../data/) directory to `data/corpusExistant/` within this directory (i.e., `interquery/data/corpusExistant/` relative to the repository root). Create the destination directory if necessary and preserve the original corpus filenames and any subdirectory structure. Do not copy the data README.

See the [data README](../data/README.md) for corpus sources. The preprocessing scripts are available in [`intraquery/`](../intraquery/).

## To reproduce the experiments

Launch Jupyter Notebook from this directory:

```bash
jupyter notebook
```

Run all cells in the following notebooks, in order:

1. `workload_analysis.ipynb` -- compute exploratory behavior indicators.
2. `interquery_features.ipynb` -- compute inter-query distances and clustering indicators.
3. `plot_results.ipynb` -- visualize the experimental results.

Keep the supporting Python modules in the same directory as the notebooks.
