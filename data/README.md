# Query corpora

This directory contains the 14 query corpora used in the experiments of *Empirical Characterization of Exploratory Workloads* (DOLAP 2027), covering SQL, SPARQL and Cypher.

The corpora were collected from publicly available sources and preprocessed for our experiments, including deduplication (removal of identical queries and sessions). The preprocessing scripts are available in the [`intraquery/`](../intraquery/) directory. The files provided here are the preprocessed versions, not necessarily the original distributions.

## Reproducing the experiments

Copy the corpus files from this directory to the appropriate location (paths relative to the repository root):

- `intraquery/corpusExistant/` -- intra-query and semantic features.
- `interquery/data/corpusExistant/` -- inter-query features and exploratory behavior.

Create the destination directories if necessary, preserve the filenames and any subdirectory structure, and exclude this README. See the [intra-query README](../intraquery/README.md) and [inter-query README](../interquery/README.md) for further instructions.

## Corpus sources and bibliographic references

Please cite the original publications when using these corpora. Consult the original sources for their respective licenses and terms of use.

| Corpus | Query language | Original publication(s) |
| --- | --- | --- |
| Arenas | SPARQL | [1] |
| Crossfilter | SQL | [2] |
| CypherBench | Cypher | [5] |
| CypherTurn | Cypher | [14] |
| ESW | SPARQL | [9] |
| GQLBench | Cypher | [12] |
| Graphiti | SQL, Cypher | [7] |
| MindTheQuery | Cypher | [4] |
| SM3 | Cypher | [11] |
| SpCQL | Cypher | [6] |
| SQLShare | SQL | [8] |
| SynthCypher | Cypher | [13] |
| Text2Cypher | Cypher | [10] |
| ZOGRASCOPE | Cypher | [3] |

### Bibliographic references

References are listed alphabetically by the surname of the first author.

**Arenas** — [1] M. Arenas, E. Franconi, J. Hammerer, O. Hartig, K. Hose, L. Koesten, G. Konstantinidis, L. Libkin, W. Martens, Y. Sasaki, S. Scherzinger, K. Thornton, H. Wu. Exploring exploratory querying. *Proceedings of the VLDB Endowment*, 18 (2025), 5731–5739. [Paper](https://www.vldb.org/pvldb/vol18/p5731-konstantinidis.pdf).

**Crossfilter** — [2] L. Battle, P. Eichmann, M. Angelini, T. Catarci, G. Santucci, Y. Zheng, C. Binnig, J. Fekete, D. Moritz. Database benchmarking for supporting real-time interactive querying of large data. *SIGMOD*, 2020, pp. 1571–1587. [DOI](https://doi.org/10.1145/3318464.3389732).

**ZOGRASCOPE** — [3] F. Cazzaro, J. Kleindienst, S. M. Gomez, A. Quattoni. ZOGRASCOPE: A new benchmark for semantic parsing over property graphs. *EMNLP (Findings)*, 2025, pp. 4239–4246. [DOI](https://doi.org/10.18653/v1/2025.findings-emnlp.227).

**MindTheQuery** — [4] V. Chauhan, S. Raj, S. Mujumdar, A. Saha, A. Jain. Mind the query: A benchmark dataset towards text2cypher task. *EMNLP (Industry Track)*, 2025, pp. 1890–1905.

**CypherBench** — [5] Y. Feng, S. Papicchio, S. Rahman. CypherBench: Towards precise retrieval over full-scale modern knowledge graphs in the LLM era. *ACL*, 2025, pp. 8934–8958. [DOI](https://doi.org/10.18653/v1/2025.acl-long.438).

**SpCQL** — [6] A. Guo, X. Li, G. Xiao, Z. Tan, X. Zhao. SpCQL: A semantic parsing dataset for converting natural language into Cypher. *CIKM*, 2022, pp. 3973–3977. [DOI](https://doi.org/10.1145/3511808.3557703).

**Graphiti** — [7] Y. He, R. Fang, I. Dillig, Y. Wang. Graphiti: Bridging graph and relational database queries. *Proceedings of the ACM on Programming Languages*, 9 (2025), 1716–1740. [DOI](https://doi.org/10.1145/3729319).

**SQLShare** — [8] S. Jain, D. Moritz, D. Halperin, B. Howe, E. Lazowska. SQLShare: Results from a multi-year SQL-as-a-service experiment. *SIGMOD*, 2016, pp. 281–293. [DOI](https://doi.org/10.1145/2882903.2882957).

**ESW** — [9] M. Lissandrini, G. Prando, G. Silvello. The ESW of Wikidata: Exploratory search workflows on knowledge graphs. *Journal of Web Semantics*, 85 (2025), 100860. [DOI](https://doi.org/10.1016/j.websem.2024.100860).

**Text2Cypher** — [10] M. G. Ozsoy, L. Messallem, J. Besga, G. Minneci. Text2Cypher: Bridging natural language and graph databases. *COLING Workshops*, 2025, pp. 100–108.

**SM3** — [11] S. Sivasubramaniam, C. Osei-Akoto, Y. Zhang, K. Stockinger, J. Fürst. SM3-text-to-query: Synthetic multi-model medical text-to-query benchmark. *NeurIPS*, 2024.

**GQLBench** — [12] Y. Su, Y. Zhou, Y. Fang, S. Liu, G. Ye, H. Chai. GQLBench: A large-scale cross-domain, cross-dialect benchmark for NL2GQL. *ACL*, 2026, pp. 31989–32014. [DOI](https://doi.org/10.18653/v1/2026.acl-long.1476).

**SynthCypher** — [13] A. Tiwari, S. K. R. Malay, V. Yadav, M. Hashemi, S. T. Madhusudhan. Auto-Cypher: Improving LLMs on Cypher generation via LLM-supervised generation-verification framework. *NAACL (Short Papers)*, 2025, pp. 623–640.

**CypherTurn** — [14] Y. Zhang, W. Zhu, H. Yang, Z. Zhang, X. Xue, M. Chen, Q. Pan, H. Cai. CypherTurn: A multi-turn benchmark for conversational text-to-cypher evaluation and the autonomy divergence. *EMNLP*, 2026, pp. 27173–27207. [Paper](https://aclanthology.org/2026.emnlp-main.1186/).
