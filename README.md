# Query exploration metrics

Code supporting our submission **Empirical Characterization of Exploratory Workloads** to the DOLAP 2027 workshop.

This repository provides methods for characterizing and comparing exploratory query workloads across SQL, SPARQL and Cypher.

## Structure of the repository

### Intra-query and semantic features (`intraquery/`)

Implementation of 28 structural and semantic descriptors for characterizing individual queries, and comparison of corpora using Jensen–Shannon divergence, Gini coefficients and a hybrid discrimination score.

See the [intra-query README](intraquery/README.md) for installation and instructions to reproduce the experiments.

### Inter-query features and exploratory behavior (`interquery/`)

Implementation of indicators describing exploratory behavior, inter-query similarity and corpus-level clustering properties.

See the [inter-query README](interquery/README.md) for the code structure, installation and instructions to reproduce the experiments.

### Data (`data/`)

The `data/` directory contains the 14 query corpora used in our experiments, collected from publicly available sources and preprocessed for our analysis. The preprocessing scripts are available in `intraquery/`.

See the [data README](data/README.md) for the original sources and bibliographic references.

## To reproduce the experiments

Copy the corpus files from `data/` to the corresponding input directory:

| Experiments | Destination |
| --- | --- |
| Intra-query and semantic features | `intraquery/corpusExistant/` |
| Inter-query features and exploratory behavior | `interquery/data/corpusExistant/` |

Create the destination directories if necessary. Preserve the corpus filenames and any subdirectory structure. Copy only the corpus data, not `data/README.md`.

Then follow the instructions in the [intraquery/](intraquery/README.md) and [interquery/](interquery/README.md) READMEs. Each part can be run independently.
