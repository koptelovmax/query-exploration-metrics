# Query exploration metrics

Code supporting our submission **Empirical Characterization of Exploratory
Workloads** to the DOLAP 2027 workshop.

This repository provides methods for characterizing and comparing
exploratory query workloads across SQL, SPARQL and Cypher.

## Structure of the code

### Intra-query and strucutral features (`intraquery/`)

Implementation of intra-query and semantic descriptors for
characterizing individual queries.

<!-- Detailed file descriptions to be added. -->

### Inter-query features and exploratory behavior (`interquery/`)

Jupyter notebooks:

- **workload_analysis.ipynb** -- computation of exploratory behavior
  indicators: Incremental Query Modification Rate (IQMR),
  Longest Incremental Modification (LIM), detected sessions,
  Output-to-Input Continuity (OIC) and Query Extension Rate (QER).

- **interquery_features.ipynb** -- computation of inter-query distances,
  including Jaccard distances on constants and combined Jaccard
  distances on constants, attributes and names; hierarchical clustering
  and computation of Cluster Concentration (CC) and Nontrivial Cluster
  Proportion (NCP).

- **plot_results.ipynb** -- visualization of the results obtained
  using exploratory behavior and inter-query similarity descriptors.

Python modules required to run the notebooks:

- **interqueryFeatures.py** -- utility functions for extracting
  and computing inter-query features.

- **queryGraphExtension.py** -- graph-pattern extraction and
  extension analysis for Cypher queries.

- **sparqlExtension.py** -- graph-pattern extraction for SPARQL queries.

- **sqlExtension.py** -- graph-pattern extraction for SQL queries.

## Installation

Install the Python dependencies:

`pip install -r requirements.txt`

## To reconstruct the experiments

### Intra-query and semantic features

<!-- Instructions to be added. -->

### Inter-query features and exploratory behavior

Ensure that the input query corpora are available at the paths
specified in the notebooks.

Launch Jupyter Notebook from the `interquery/` directory:

`cd interquery`

`jupyter notebook`

Run all cells in the following notebooks, in order:

1. `workload_analysis.ipynb` -- compute exploratory behavior indicators.

2. `interquery_features.ipynb` -- compute inter-query distances
   and clustering indicators.

3. `plot_results.ipynb` -- visualize the experimental results.

Keep the supporting Python modules in the same directory as the notebooks.
