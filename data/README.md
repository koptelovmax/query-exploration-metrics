# Query corpora

This directory contains the 14 query corpora used in the experiments of *Empirical Characterization of Exploratory Workloads* (DOLAP 2027), covering SQL, SPARQL and Cypher.

The corpora were collected from publicly available sources and preprocessed for our experiments. The preprocessing scripts are available in the [`intraquery/`](../intraquery/) directory. The files provided here are the preprocessed versions, not necessarily the original distributions.

## Reproducing the experiments

Copy the corpus files from this directory to the appropriate location (paths relative to the repository root):

- `intraquery/corpusExistant/` -- intra-query and semantic features.
- `interquery/data/corpusExistant/` -- inter-query features and exploratory behavior.

Create the destination directories if necessary, preserve the filenames and any subdirectory structure, and exclude this README. See the [intra-query README](../intraquery/README.md) and [inter-query README](../interquery/README.md) for further instructions.

## Corpus sources and bibliographic references

Please cite the original publications when using these corpora. Consult the original sources for their respective licenses and terms of use.

| Corpus | Query language | Original source / bibliographic reference |
| --- | --- | --- |
| Arenas | SPARQL | TODO |
| ESW | SPARQL | TODO |
| SQLShare | SQL | TODO |
| Crossfilter | SQL | TODO |
| CypherTurn | Cypher | TODO |
| CypherBench | Cypher | TODO |
| GQLBench | Cypher | TODO |
| MindTheQuery | Cypher | TODO |
| SM3 | Cypher | TODO |
| SpCQL | Cypher | TODO |
| SynthCypher | Cypher | TODO |
| Text2Cypher | Cypher | TODO |
| ZOGRASCOPE | Cypher | TODO |
| Graphiti | TODO | TODO |
