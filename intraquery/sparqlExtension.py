import re
import networkx as nx

from rdflib import Variable, URIRef, Literal, BNode
from rdflib.namespace import RDF
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parserutils import CompValue

SPARQL_NAMESPACES = {
    # Wikidata namespaces
    "wd": "http://www.wikidata.org/entity/",
    "wdt": "http://www.wikidata.org/prop/direct/",
    "wds": "http://www.wikidata.org/entity/statement/",
    "wdv": "http://www.wikidata.org/value/",
    "wdno": "http://www.wikidata.org/prop/novalue/",
    "p": "http://www.wikidata.org/prop/",
    "ps": "http://www.wikidata.org/prop/statement/",
    "psv": "http://www.wikidata.org/prop/statement/value/",
    "psn": "http://www.wikidata.org/prop/statement/value-normalized/",
    "pq": "http://www.wikidata.org/prop/qualifier/",
    "pqv": "http://www.wikidata.org/prop/qualifier/value/",
    "pqn": "http://www.wikidata.org/prop/qualifier/value-normalized/",
    "pr": "http://www.wikidata.org/prop/reference/",
    "prv": "http://www.wikidata.org/prop/reference/value/",
    "prn": "http://www.wikidata.org/prop/reference/value-normalized/",
    "sc": "http://schema.org/",
    "wdtn": "http://www.wikidata.org/prop/direct-normalized/",
    "wikibase": "http://wikiba.se/ontology#",
    "bd": "http://www.bigdata.com/rdf#",
    "wdata": "http://www.wikidata.org/wiki/Special:EntityData/",

    # Standard RDF namespaces
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    #"schema": "http://schema.org/",
    "prov": "http://www.w3.org/ns/prov#",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "dct": "http://purl.org/dc/terms/",
    "geo": "http://www.opengis.net/ont/geosparql#"
}

def normalize_sparql_query(query):
    """
    Normalize common SPARQL formatting and syntax issues
    that can cause RDFLib parsing errors.
    """

    # Fix Markdown-formatted IRIs
    query = re.sub(
        r"<\[([^\]]+)\]\(([^)]+)\)>",
        r"<\2>",
        query
    )

    # Fix escaped property path modifiers
    query = re.sub(
        r"(<[^<>\s]+>)\s*\\([*+?])",
        r"\1\2",
        query
    )

    # Remove whitespace before property path modifiers
    query = re.sub(
        r"(<[^<>\s]+>)\s+([*+])",
        r"\1\2",
        query
    )

    # Expand fixed-length property paths:
    # wdt:P527{2} -> (wdt:P527/wdt:P527)
    def expand_fixed_path(match):

        predicate = match.group(1)
        repetitions = int(match.group(2))

        if repetitions < 1:
            return match.group(0)

        return "(" + "/".join(
            [predicate] * repetitions
        ) + ")"

    query = re.sub(
        r"(<[^<>\s]+>|[\w-]+:[\w.-]+)\s*\{(\d+)\}",
        expand_fixed_path,
        query
    )

    # Fix simple unparenthesized aggregate expressions
    # COUNT(DISTINCT ?x) AS ?count
    # -> (COUNT(DISTINCT ?x) AS ?count)
    query = re.sub(
        r"(\bSELECT\s+(?:DISTINCT\s+|REDUCED\s+)?|"
        r"\?\w+\s+)"
        r"((?:COUNT|SUM|AVG|MIN|MAX|SAMPLE|GROUP_CONCAT)"
        r"\s*\([^()]*\)\s+AS\s+\?\w+)",
        r"\1(\2)",
        query,
        flags=re.I
    )

    # Fix parenthesized LIMIT and OFFSET arguments
    query = re.sub(
        r"\b(LIMIT|OFFSET)\s*\(\s*(\d+)\s*\)",
        r"\1 \2",
        query,
        flags=re.I
    )

    # Separate prefixed IRIs from adjacent variables
    query = re.sub(
        r"(\b[\w-]+:[\w.-]+)(\?[A-Za-z_]\w*)",
        r"\1 \2",
        query
    )

    # Bounded repetition of a single predicate
    query = re.sub(
        r"\bwdt:P279\{0,2\}",
        "(wdt:P279?/wdt:P279?)",
        query
    )

    # Fixed repetition of a compound path
    query = re.sub(
        r"\(\^wdt:P161\s*/\s*wdt:P161\)\{2\}",
        "((^wdt:P161/wdt:P161)/(^wdt:P161/wdt:P161))",
        query
    )

    # Normalize decimal numbers ending with a dot before arithmetic operators
    query = re.sub(
        r"(?<![\w.])(\d+)\.(?=\s*[/+*-])",
        r"\1.0",
        query
    )

    return query


def normalize_sparql_logical_operators(query):
    """
    Replace SQL-style AND and OR with SPARQL logical
    operators, preserving strings, IRIs, comments,
    variables and prefixed names.
    """

    pattern = re.compile(
        r'"""(?:\\.|(?!""").)*"""'
        r"|'''(?:\\.|(?!''').)*'''"
        r'|"(?:\\.|[^"\\])*"'
        r"|'(?:\\.|[^'\\])*'"
        r"|<[^<>\s]*>"
        r"|#[^\n]*"
        r"|(?<![\w:?.$-])(?:AND|OR)(?![\w:.-])",
        flags=re.I | re.S
    )

    replacements = {
        "AND": "&&",
        "OR": "||"
    }

    return pattern.sub(
        lambda match: replacements.get(
            match.group(0).upper(),
            match.group(0)
        ),
        query
    )
    
SPARQL_TOKEN_PATTERN = re.compile(
    r'"""(?:\\.|(?!""").)*"""'
    r"|'''(?:\\.|(?!''').)*'''"
    r'|"(?:\\.|[^"\\])*"'
    r"|'(?:\\.|[^'\\])*'"
    r"|<[^<>\s]*>"
    r"|#[^\n]*"
    r"|[?$]\w+"
    r"|(?:[\w-]+)?:[\w.-]*"
    r"|[A-Za-z_]\w*"
    r"|[^\s]",
    flags=re.S
)

def normalize_projections(query):
    """
    Repair common SPARQL SELECT projection syntax.

    Supports:
        - Missing aggregate parentheses
        - Missing aliases
        - Nested function expressions
        - Misplaced aliases
        - Comma-separated projections
        - Projected constants
        - Parenthesized variables
        - Nested SELECT queries
    """

    tokens = [
        m for m in SPARQL_TOKEN_PATTERN.finditer(query)
        if not m.group().startswith("#")
    ]

    values = [m.group() for m in tokens]

    used_variables = {
        s[1:]
        for s in values
        if s.startswith(("?", "$"))
    }

    edits = []
    counter = 0

    def generate_alias():

        nonlocal counter

        while True:

            counter += 1
            name = f"__projection_{counter}"

            if name not in used_variables:
                used_variables.add(name)
                return "?" + name

    def find_closing_parenthesis(i):

        depth = 0

        for j in range(i, len(values)):

            depth += (
                (values[j] == "(")
                - (values[j] == ")")
            )

            if depth == 0:
                return j

        return None

    def find_top_level_as(i, j):

        depth = 0

        for k in range(i, j):

            if values[k] == "(":
                depth += 1

            elif values[k] == ")":
                depth -= 1

            elif depth == 0 and values[k].upper() == "AS":
                return k

        return None

    def get_text(i, j):

        return query[
            tokens[i].start():tokens[j - 1].end()
        ]

    def is_variable(value):

        return value.startswith(("?", "$"))

    # Process every SELECT clause, including subqueries
    for k, token in enumerate(values):

        if token.upper() != "SELECT":
            continue

        i = k + 1

        while (
            i < len(values)
            and values[i].upper() not in {"WHERE", "FROM"}
            and values[i] != "{"
        ):

            start = i
            token = values[i]

            alias = None
            changed = False

            # Preserve SELECT modifiers
            if token.upper() in {"DISTINCT", "REDUCED"} or token == "*":
                i += 1
                continue

            # Remove comma-separated projections
            if token == ",":

                edits.append(
                    (tokens[i].start(), tokens[i].end(), " ")
                )

                i += 1
                continue

            # Handle parenthesized expressions
            if token == "(":

                j = find_closing_parenthesis(i)

                if j is None:
                    break

                # Already correctly formatted expression
                if find_top_level_as(i + 1, j) is not None:
                    i = j + 1
                    continue

                expression = (
                    get_text(i + 1, j)
                    if j > i + 1
                    else ""
                )

                i = j + 1
                changed = True

            # Handle function calls and aggregate expressions
            elif (
                i + 1 < len(values)
                and values[i + 1] == "("
                and (
                    re.match(r"^[A-Za-z_]", token)
                    or token.startswith("<")
                )
            ):

                j = find_closing_parenthesis(i + 1)

                if j is None:
                    break

                # Detect aliases incorrectly placed inside functions
                alias_index = find_top_level_as(i + 2, j)

                if (
                    alias_index is not None
                    and alias_index + 2 == j
                    and is_variable(values[alias_index + 1])
                ):

                    expression = get_text(i, alias_index) + ")"
                    alias = values[alias_index + 1]

                else:

                    expression = get_text(i, j + 1)

                i = j + 1
                changed = True

            # Handle variables, IRIs and string constants
            elif (
                is_variable(token)
                or ":" in token
                or token.startswith(("<", '"', "'"))
            ):

                expression = token
                i += 1

                changed = not is_variable(token)

            else:

                i += 1
                continue

            # Detect an alias following the expression
            if (
                i + 1 < len(values)
                and values[i].upper() == "AS"
                and is_variable(values[i + 1])
            ):

                alias = values[i + 1]
                i += 2
                changed = True

            # Construct the corrected projection
            if changed:

                if (
                    alias is None
                    and re.fullmatch(r"[?$]\w+", expression)
                ):

                    replacement = expression

                else:

                    replacement = (
                        f"({expression} AS "
                        f"{alias or generate_alias()})"
                    )

                edits.append(
                    (
                        tokens[start].start(),
                        tokens[i - 1].end(),
                        replacement
                    )
                )

    # Apply corrections from right to left
    for start, end, replacement in sorted(edits, reverse=True):

        query = (
            query[:start]
            + replacement
            + query[end:]
        )

    return query
    

def repair_remaining_sparql_errors(query):
    """
    Apply targeted SPARQL syntax repairs identified
    during corpus analysis.

    Repairs:
        - Missing whitespace between sc:name and variables
        - Malformed SELECT projections
        - Bounded property paths
        - Fixed-length compound property paths
    """

    # Fix missing whitespace between predicates and variables
    # sc:name?name -> sc:name ?name
    query = re.sub(
        r"(\bsc:name)(\?\w+)",
        r"\1 \2",
        query
    )

    # Normalize SELECT projections
    query = normalize_projections(query)

    # Fix bounded property paths
    # wdt:P279{0,2} -> (wdt:P279?/wdt:P279?)
    query = re.sub(
        r"(?<![\w:])wdt:P279\{0,2\}",
        "(wdt:P279?/wdt:P279?)",
        query
    )

    # Fix repeated compound property paths
    # (^wdt:P161/wdt:P161){2}
    query = re.sub(
        r"\(\^wdt:P161\s*/\s*wdt:P161\)\{2\}",
        "((^wdt:P161/wdt:P161)/(^wdt:P161/wdt:P161))",
        query
    )

    return query
    

def repair_additional_sparql_errors(query):
    """
    Repair additional SPARQL syntax errors identified
    during the second corpus analysis.
    """

    # Remove incorrectly placed COUNT aliases in HAVING
    query = re.sub(
        r"(\bHAVING\s*\(\s*\(?\s*COUNT\s*\([^()]*\))"
        r"\s+AS\s+\?\w+",
        r"\1",
        query,
        flags=re.I
    )

    # Restore newline after a flattened leading comment
    query = re.sub(
        r"^(#[^\n]*?)\s+(?=SELECT\b)",
        r"\1\n",
        query,
        flags=re.I
    )

    # Remove extraneous text before PREFIX
    query = re.sub(
        r"^dd\s+(?=PREFIX\b)",
        "",
        query,
        flags=re.I
    )

    return query
    

def normalize_bounded_arbitrary_paths(query):
    """
    Replace bounded arbitrary property paths with
    sequences of optional property paths.
    """

    def replace_path(match):

        repetitions = int(match.group(1))

        path = "(<>|!<>)?"

        return "(" + "/".join(
            [path] * repetitions
        ) + ")"

    return re.sub(
        r"\(<>\|!<>\)\{,([123])\}",
        replace_path,
        query
    )
    

def repair_final_sparql_errors(query):
    """
    Repair remaining SPARQL parsing errors identified
    in the corpus.

    Some corrections are corpus-specific and involve
    assumptions about the intended query.
    """

    # 1. Bounded arbitrary property paths
    query = normalize_bounded_arbitrary_paths(query)

    # 2. Missing triple separators
    query = query.replace(
        "wdt:P108 ?job sc:name",
        "wdt:P108 ?job . ?job sc:name"
    )

    query = query.replace(
        "?summerolympics ?marathon",
        "?summerolympics . ?marathon"
    )

    query = query.replace(
        "?athletics ?athlete",
        "?athletics . ?athlete"
    )

    # 3. Invalid aggregate aliases
    query = query.replace(
        "(YEAR(MIN(?dt)) AS ?min)-(YEAR(?de) AS ?date)",
        "YEAR(MIN(?dt))-YEAR(?de)"
    )

    query = query.replace(
        "GROUP BY ?min ?de ?date",
        "GROUP BY ?de"
    )

    # 4. Unexpected variable before a subquery
    query = query.replace(
        "?sculptures { SELECT",
        "{ SELECT"
    )

    # 5. Natural language inside a graph pattern
    query = query.replace(
        "Get the educational institution ",
        ""
    )

    # 6. Missing variable prefix
    query = query.replace(
        "wdt:P57 dir;",
        "wdt:P57 ?dir;"
    )

    # 7. Malformed triple
    query = query.replace(
        "wd:Q2066131 ?recordTypes <http://schema.org/name>",
        "?recordTypes <http://schema.org/name>"
    )

    # 8. Missing projection
    query = query.replace(
        "SELECT DISTINCT WHERE { wd:Q147235",
        "SELECT DISTINCT ?actor ?actorName "
        "(COUNT(?film) AS ?numfilm) "
        "WHERE { wd:Q147235"
    )

    # 9. Alternative object values
    query = query.replace(
        "wdt:P31 (wd:Q159821|wd:Q82414) .",
        "wdt:P31 ?editionType . "
        "VALUES ?editionType { wd:Q159821 wd:Q82414 }"
    )

    # 10. Some more problematic queries:
    query = query.replace(
        "?obj (marathon winner) ?runner",
        "?obj wdt:P1346 ?runner"
    )

    query = query.replace(
        "(MAX(COUNT(DISTINCT (?athlete)) AS ?golds) as ?max_golds)",
        "(COUNT(DISTINCT ?athlete) AS ?max_golds)"
    )

    return query
    

def extract_query_graph_sparql(
    query,
    rdf_type_as_label=True,
    preserve_constants=True
):
    """
    Extract a directed, labelled multigraph from a SPARQL query.

    Parameters
    ----------
    query : str
        SPARQL query.

    rdf_type_as_label : bool, default=True
        Convert rdf:type triples into node labels instead
        of representing them as edges.

    preserve_constants : bool, default=True
        Preserve the identity of constant IRIs and literals
        during graph matching.

    Returns
    -------
    nx.MultiDiGraph
        Graph compatible with query_extension().

    Node attributes:
        labels : frozenset

    Edge attributes:
        types : frozenset
        directed : bool
    """

    graph = nx.MultiDiGraph()

    # Normalize SPARQL syntax
    query = normalize_sparql_query(query)

    # Fix SQL-style logical operators
    query = normalize_sparql_logical_operators(query)
    
    # # Normalize SPARQL aggregates
    # query = normalize_sparql_aggregates(query)

    # Fix projections and additional property path problems
    query = repair_remaining_sparql_errors(query)

    # Fix HAVING, comments and extraneous prefix text
    query = repair_additional_sparql_errors(query)

    # Final corrections
    query = repair_final_sparql_errors(query)
    
    # Parse SPARQL query and resolve prefixes
    algebra = prepareQuery(query, initNs=SPARQL_NAMESPACES).algebra

    def extract_triples(element):
        """Recursively extract triples from SPARQL algebra."""

        if isinstance(element, CompValue):

            if element.name == "BGP":
                yield from element["triples"]
            else:
                for value in element.values():
                    yield from extract_triples(value)

        elif isinstance(element, (list, tuple)):

            for item in element:
                yield from extract_triples(item)

    def add_node(term):
        """Add a variable or constant as a graph node."""

        labels = set()

        if isinstance(term, (Variable, BNode)):
            pass

        elif isinstance(term, URIRef):
            labels.add("__IRI__")

            if preserve_constants:
                labels.add(term.n3())

        elif isinstance(term, Literal):
            labels.add("__LITERAL__")

            if preserve_constants:
                labels.add(term.n3())

        if term in graph:
            labels.update(graph.nodes[term]["labels"])

        graph.add_node(
            term,
            labels=frozenset(labels)
        )

    # Extract all unique triples
    triples = dict.fromkeys(extract_triples(algebra))

    for subject, predicate, obj in triples:

        add_node(subject)

        # Convert rdf:type triples into node labels
        if (
            rdf_type_as_label
            and predicate == RDF.type
            and isinstance(obj, URIRef)
        ):
            labels = graph.nodes[subject]["labels"]

            graph.nodes[subject]["labels"] = (
                labels | frozenset({str(obj)})
            )

            continue

        add_node(obj)

        # Abstract predicate variable names
        if isinstance(predicate, Variable):
            relation_type = "__VARIABLE_PREDICATE__"

        elif isinstance(predicate, URIRef):
            relation_type = str(predicate)

        else:
            # SPARQL property paths
            relation_type = predicate.n3()

        graph.add_edge(
            subject,
            obj,
            types=frozenset({relation_type}),
            directed=True
        )

    return graph
