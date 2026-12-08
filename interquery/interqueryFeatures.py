import re
import numpy as np

from rapidfuzz.distance import Levenshtein
from collections import Counter

OPERATIONS = {
    "cypher": [
        "OPTIONAL MATCH", "DETACH DELETE", "ORDER BY",
        "LOAD CSV", "MATCH", "WHERE", "RETURN", "WITH",
        "UNWIND", "CALL", "CREATE", "MERGE", "DELETE",
        "SET", "REMOVE", "LIMIT", "SKIP", "FOREACH",
        "UNION", "UNION ALL", "DISTINCT", "USE",
        "SHOW", "YIELD", "FINISH", "LET", "FILTER"
    ],

    "sql": [
        "SELECT", "FROM", "WHERE", "JOIN", "INNER JOIN",
        "LEFT JOIN", "RIGHT JOIN", "FULL JOIN",
        "CROSS JOIN", "GROUP BY", "ORDER BY",
        "HAVING", "LIMIT", "OFFSET", "DISTINCT",
        "UNION", "UNION ALL", "INTERSECT", "EXCEPT",
        "WITH", "INSERT INTO", "UPDATE", "DELETE FROM",
        "CREATE TABLE", "DROP TABLE", "ALTER TABLE",
        "EXISTS", "IN", "BETWEEN", "LIKE"
    ],

    "sparql": [
        "SELECT", "WHERE", "ASK", "CONSTRUCT", "DESCRIBE",
        "FILTER", "OPTIONAL", "UNION", "MINUS",
        "BIND", "VALUES", "GRAPH", "SERVICE",
        "GROUP BY", "ORDER BY", "HAVING",
        "LIMIT", "OFFSET", "DISTINCT",
        "REDUCED", "EXISTS", "NOT EXISTS",
        "FROM", "FROM NAMED"
    ]
}

def detect_query_language(query):
    """
    Detect whether a query is written in Cypher, SQL, or SPARQL.

    Returns
    -------
    str
        'cypher', 'sql', 'sparql', or 'unknown'.
    """
    query = query.strip()

    # SPARQL-specific constructs
    if re.search(
        r'\b(PREFIX|BASE)\b|'
        r'\b(SELECT|ASK|CONSTRUCT|DESCRIBE)\b[\s\S]*?\bWHERE\s*\{',
        query,
        re.IGNORECASE
    ):
        return "sparql"

    # Cypher-specific constructs
    if re.search(
        r'\b(OPTIONAL\s+MATCH|MATCH|MERGE|UNWIND|DETACH\s+DELETE)\b'
        r'|\bRETURN\b',
        query,
        re.IGNORECASE
    ):
        return "cypher"

    # SQL-specific constructs
    if re.search(
        r'\b(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)\b'
        r'|\bFROM\b[\s\S]*?\bWHERE\b',
        query,
        re.IGNORECASE
    ):
        return "sql"

    return "unknown"


def majority_language(labels, ignore_unknown=True):
    """
    Return the most frequent language in a list of labels.

    Parameters
    ----------
    labels : list or np.ndarray
        Language labels ('cypher', 'sql', 'sparql', 'unknown').

    ignore_unknown : bool, default=True
        Whether to exclude 'unknown' labels.

    Returns
    -------
    str
        Most frequent language, or 'unknown' if no valid labels.
    """
    if ignore_unknown:
        labels = [label for label in labels if label != "unknown"]

    if not labels:
        return "unknown"

    return Counter(labels).most_common(1)[0][0]


def normalize_attribute(attribute):
    """
    Normalize attributes for comparison.

    Examples:
        e.name       -> name
        o.name       -> name
        ?company     -> ?company
        name         -> name
    """
    attribute = str(attribute).strip().strip("`\"")

    if attribute.startswith("?"):
        return attribute.lower()

    return attribute.split(".")[-1].lower()


def extract_projected_attributes(query, language="cypher"):
    """
    Extract attributes explicitly projected by a query.

    Supports basic Cypher RETURN, SQL SELECT,
    and SPARQL SELECT clauses.

    Returns
    -------
    set[str]
    """

    if language == "cypher":
        pattern = (
            r"\bRETURN\b(.*?)"
            r"(?=\bORDER\s+BY\b|\bSKIP\b|\bLIMIT\b|$)"
        )

    elif language == "sql":
        pattern = (
            r"\bSELECT\b(.*?)"
            r"(?=\bFROM\b|$)"
        )

    elif language == "sparql":
        pattern = (
            r"\bSELECT\b(.*?)"
            r"(?=\bWHERE\b|\{|$)"
        )

    else:
        return set()

    match = re.search(
        pattern,
        query,
        flags=re.IGNORECASE | re.DOTALL
    )

    if not match:
        return set()

    projection = match.group(1)

    projection = re.sub(
        r"^\s*(DISTINCT|ALL)\b",
        "",
        projection,
        flags=re.IGNORECASE
    )

    attributes = set()

    if language == "sparql":
        # Basic variable projections, e.g. SELECT ?person ?company
        attributes.update(
            normalize_attribute(var)
            for var in re.findall(r"\?[A-Za-z_]\w*", projection)
        )

    else:
        for item in projection.split(","):

            # Remove aliases
            item = re.split(
                r"\s+AS\s+",
                item,
                flags=re.IGNORECASE
            )[0].strip()

            # Accept simple attribute projections only
            if re.fullmatch(
                r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?",
                item
            ):
                attributes.add(normalize_attribute(item))

    return attributes
    

def extract_query_operations(query, language="cypher", use_counts=False):
    """
    Extract query operations from Cypher, SQL, or SPARQL.

    Parameters
    ----------
    query : str
        Query text.

    language : str
        One of: 'cypher', 'sql', 'sparql'.

    use_counts : bool
        If True, return operation occurrence counts.
        If False, return a set of operations.

    Returns
    -------
    Counter or set
        Extracted operations.
    """

    language = language.lower()

    if language not in OPERATIONS:
        raise ValueError(f"Unsupported language: {language}")

    # Match longer operations first to avoid overlaps.
    operations = sorted(
        OPERATIONS[language],
        key=len,
        reverse=True
    )

    # Match multiword operations as a single unit.
    patterns = [
        (
            op,
            r"\b" + r"\s+".join(map(re.escape, op.split())) + r"\b"
        )
        for op in operations
    ]

    combined = "|".join(
        f"(?P<OP{i}>{pattern})"
        for i, (_, pattern) in enumerate(patterns)
    )

    counts = Counter()

    for match in re.finditer(combined, query, re.IGNORECASE):
        for i, (op, _) in enumerate(patterns):
            if match.group(f"OP{i}") is not None:
                counts[op] += 1
                break

    return counts if use_counts else set(counts)


SPARQL_VAR = r"\?[A-Za-z_]\w*"

STRING = r"""(?:'(?:''|\\.|[^'\\])*'|"(?:\\.|[^"\\])*")"""
NUMBER = r"-?\d+(?:\.\d+)?"
BOOLEAN = r"TRUE|FALSE|NULL"

IDENTIFIER = r"[A-Za-z_]\w*"

VALUE = r"""
(?:
    '(?:\\.|[^'\\])*'
    |
    "(?:\\.|[^"\\])*"
    |
    -?\d+(?:\.\d+)?(?![\w.])
    |
    (?:true|false|null)\b
)
"""

# Explicit property comparisons
PROPERTY_COMPARISON = re.compile(
    rf"""
    \b(?:{IDENTIFIER}\.)?
    (?P<attribute>{IDENTIFIER})
    \s*
    (?P<operator><=|>=|<>|!=|=|<|>)
    \s*
    (?P<value>{VALUE})
    """,
    re.IGNORECASE | re.VERBOSE
)

# Property keys and values inside Cypher maps
MAP_PROPERTY = re.compile(
    rf"""
    (?:^|,)
    \s*
    (?P<attribute>{IDENTIFIER})
    \s*:\s*
    (?P<value>{VALUE})
    """,
    re.IGNORECASE | re.VERBOSE
)


def extract_selections(query, language="cypher"):
    """
    Extract selection predicates as tuples of
    (attribute, operator, value).

    For Cypher, supports:
    - Explicit comparisons (WHERE, inline WHERE)
    - Property maps in MATCH node/relationship patterns

    Parameters
    ----------
    query : str
        Input query.

    language : str, default="cypher"
        Query language ('cypher', 'sql', 'sparql').

    Returns
    -------
    set[tuple[str, str, str]]
        Selection predicates represented as
        (attribute, operator, value).
    """

    language = language.lower()

    if language not in {"cypher", "sql", "sparql"}:
        raise ValueError(f"Unsupported language: {language}")

    selections = set()

    # 1. Extract explicit comparisons
    for match in PROPERTY_COMPARISON.finditer(query):

        selections.add((
            match.group("attribute"),
            match.group("operator"),
            match.group("value")
        ))

    # 2. Extract property maps in MATCH patterns (Cypher only)
    if language == "cypher":

        # Extract MATCH clause up to next major clause
        match_blocks = re.findall(
            r"\b(?:OPTIONAL\s+)?MATCH\b(.*?)"
            r"(?=\bWHERE\b|\bRETURN\b|\bWITH\b|"
            r"\bCREATE\b|\bMERGE\b|\bSET\b|\bDELETE\b|$)",
            query,
            flags=re.IGNORECASE | re.DOTALL
        )

        for block in match_blocks:

            # Find property maps
            property_maps = re.findall(
                r"\{([^{}]*)\}",
                block
            )

            for property_map in property_maps:

                for match in MAP_PROPERTY.finditer(property_map):

                    selections.add((
                        match.group("attribute"),
                        "=",
                        match.group("value")
                    ))

    return selections
    

def compute_levenshtein_matrix(rows, normalize=True):
    """
    Compute the pairwise Levenshtein distance matrix
    between query texts stored in rows[i][2].

    Parameters
    ----------
    rows : list
        Corpus rows, where rows[i][2] contains the query text.

    normalize : bool, default=True
        If True, compute normalized Levenshtein distance [0, 1].
        If False, compute raw Levenshtein edit distance.

    Returns
    -------
    np.ndarray
        Symmetric NxN distance matrix.
    """

    queries = [str(row[2]) for row in rows]
    n = len(queries)

    matrix = np.zeros((n, n), dtype=float if normalize else int)

    for i in range(n):
        for j in range(i + 1, n):

            if normalize:
                distance = Levenshtein.normalized_distance(
                    queries[i], queries[j]
                )
            else:
                distance = Levenshtein.distance(
                    queries[i], queries[j]
                )

            matrix[i, j] = distance
            matrix[j, i] = distance

    return matrix
    

def compute_jaccard_matrix(
    rows,
    language="cypher",
    use_counts=False
):
    """
    Compute pairwise Jaccard distance matrix between query operations.

    Parameters
    ----------
    rows : list
        Corpus rows where rows[i][2] contains query text.

    language : str
        Query language: 'cypher', 'sql', or 'sparql'.

    use_counts : bool
        If False, use standard set-based Jaccard distance.
        If True, use multiset Jaccard distance.

    Returns
    -------
    np.ndarray
        Symmetric NxN distance matrix in [0, 1].
    """

    queries = [str(row[2]) for row in rows]

    features = [
        extract_query_operations(
            query,
            language=language,
            use_counts=use_counts
        )
        for query in queries
    ]

    n = len(features)
    matrix = np.zeros((n, n), dtype=float)

    for i in range(n):
        for j in range(i + 1, n):

            a = features[i]
            b = features[j]

            if use_counts:
                intersection = sum((a & b).values())
                union = sum((a | b).values())
            else:
                intersection = len(a & b)
                union = len(a | b)

            distance = (
                1 - intersection / union
                if union else 0.0
            )

            matrix[i, j] = distance
            matrix[j, i] = distance

    return matrix


def selection_jaccard_distance(selections_a, selections_b, mode="exact"):
    """
    Compute Jaccard distance between sets of selection predicates.

    Each predicate is represented as:
        (attribute, operator, constant)

    Parameters
    ----------
    selections_a, selections_b : iterable
        Collections of selection predicates.

    mode : str
        'exact', 'structure', or 'attributes'.

    Returns
    -------
    float
        Jaccard distance in [0, 1].
    """

    def transform(selections):
        if mode == "exact":
            return set(selections)

        elif mode == "structure":
            return {
                (attr, op)
                for attr, op, value in selections
            }

        elif mode == "attributes":
            return {
                attr
                for attr, op, value in selections
            }

        else:
            raise ValueError(f"Unknown mode: {mode}")

    a = transform(selections_a)
    b = transform(selections_b)

    union = a | b

    if not union:
        return 0.0

    return 1 - len(a & b) / len(union)
    

def compute_selection_jaccard_matrix(rows, extract_selections, mode="exact"):
    """
    Compute pairwise Jaccard distances between selection predicates.

    Parameters
    ----------
    rows : list
        Corpus rows where rows[i][2] contains the query.

    extract_selections : callable
        Function that extracts selection predicates from a query.
        Must return an iterable of (attribute, operator, constant) tuples.

    mode : str
        'exact'      : Compare attributes, operators, and constants.
        'structure'  : Compare attributes and operators.
        'attributes' : Compare attributes only.

    Returns
    -------
    np.ndarray
        Symmetric NxN distance matrix in [0, 1].
    """

    selections = [
        extract_selections(str(row[2]))
        for row in rows
    ]

    n = len(selections)
    matrix = np.zeros((n, n), dtype=float)

    for i in range(n):
        for j in range(i + 1, n):
            distance = selection_jaccard_distance(
                selections[i],
                selections[j],
                mode=mode
            )

            matrix[i, j] = distance
            matrix[j, i] = distance

    return matrix
    
    

def cluster_concentration(labels):
    """
    Compute cluster concentration: 1 - K/N.

    Parameters
    ----------
    labels : array-like
        Cluster labels obtained from clustering.

    Returns
    -------
    float
        Cluster concentration in [0, 1).
    """
    labels = np.asarray(labels)

    N = len(labels)
    if N == 0:
        raise ValueError("Labels cannot be empty.")

    K = len(np.unique(labels))

    return 1 - K / N
    

def nontrivial_cluster_proportion(labels, min_cluster_size=3):
    """
    Compute the proportion of queries belonging to nontrivial clusters.

    E2(C) = sum(|C_k| for |C_k| >= m) / N

    Parameters
    ----------
    labels : array-like
        Cluster labels assigned to each query.

    min_cluster_size : int, default=3
        Minimum cluster size for a cluster to be considered nontrivial.

    Returns
    -------
    float
        Proportion of queries belonging to clusters of size >= m.
        Value in [0, 1].
    """
    labels = np.asarray(labels)

    if labels.size == 0:
        raise ValueError("Labels cannot be empty.")

    if min_cluster_size < 1:
        raise ValueError("min_cluster_size must be >= 1.")

    _, counts = np.unique(labels, return_counts=True)

    nontrivial_queries = counts[counts >= min_cluster_size].sum()

    return float(nontrivial_queries / len(labels))
    

def extract_query_constants(query):
    """
    Extract string and numeric constants from a query.

    Returns
    -------
    set
        Set of constants found in the query.
    """
    pattern = (
        r"'(?:''|\\.|[^'\\])*'"       # Single-quoted strings
        r'|"(?:\\.|[^"\\])*"'       # Double-quoted strings
        r'|(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])'  # Numeric constants
    )

    return set(re.findall(pattern, query))


def compute_constants_jaccard_matrix(rows):
    """
    Compute pairwise Jaccard distances between sets of
    constants in queries stored in rows[i][2].

    Parameters
    ----------
    rows : list
        Corpus rows containing query text at index 2.

    Returns
    -------
    np.ndarray
        Symmetric NxN Jaccard distance matrix in [0, 1].
    """
    constants = [
        extract_query_constants(str(row[2]))
        for row in rows
    ]

    n = len(constants)
    matrix = np.zeros((n, n), dtype=float)

    for i in range(n):
        for j in range(i + 1, n):
            a, b = constants[i], constants[j]

            intersection = len(a & b)
            union = len(a | b)

            distance = 1 - intersection / union if union else 0.0

            matrix[i, j] = distance
            matrix[j, i] = distance

    return matrix
    

def extract_query_attributes(query, language="cypher"):
    """
    Extract attributes referenced in a SQL, SPARQL, or Cypher query.

    Parameters
    ----------
    query : str
        Query text.

    language : str
        'cypher', 'sql', or 'sparql'.

    Returns
    -------
    set
        Set of extracted attributes.
    """
    language = language.lower()

    if language == "cypher":
        # Property accesses: n.name, e.jurisdiction, etc.
        attributes = re.findall(
            r'\b\w+\.(\w+)\b',
            query
        )

    elif language == "sql":
        # Qualified columns: table.column or alias.column
        attributes = re.findall(
            r'\b\w+\.(\w+)\b',
            query
        )

        # Unqualified columns in SELECT clauses
        select_matches = re.findall(
            r'\bSELECT\s+(.*?)\s+FROM\b',
            query,
            re.IGNORECASE | re.DOTALL
        )

        for select_clause in select_matches:
            columns = select_clause.split(",")

            for column in columns:
                column = column.strip()

                # Remove aliases
                column = re.split(
                    r'\s+AS\s+',
                    column,
                    flags=re.IGNORECASE
                )[0].strip()

                if re.fullmatch(r'\w+', column):
                    attributes.append(column)

    elif language == "sparql":
        # Predicates in triple patterns
        attributes = re.findall(
            r'\?\w+\s+([\w:]+)\s+',
            query
        )

    else:
        raise ValueError(f"Unsupported language: {language}")

    return set(attributes)


def compute_attributes_jaccard_matrix(rows, language="cypher"):
    """
    Compute pairwise Jaccard distances between sets of
    query attributes.

    Parameters
    ----------
    rows : list
        Corpus rows where rows[i][2] contains query text.

    language : str
        'cypher', 'sql', or 'sparql'.

    Returns
    -------
    np.ndarray
        Symmetric NxN Jaccard distance matrix in [0, 1].
    """

    attributes = [
        extract_query_attributes(str(row[2]), language)
        for row in rows
    ]

    n = len(attributes)
    matrix = np.zeros((n, n), dtype=float)

    for i in range(n):
        for j in range(i + 1, n):

            a, b = attributes[i], attributes[j]

            intersection = len(a & b)
            union = len(a | b)

            distance = (
                1 - intersection / union
                if union else 0.0
            )

            matrix[i, j] = distance
            matrix[j, i] = distance

    return matrix
    

def extract_query_names(query, language="cypher"):
    """
    Extract names of database structures from a query.

    Parameters
    ----------
    query : str
        Query text.

    language : str
        'cypher', 'sql', or 'sparql'.

    Returns
    -------
    set
        Set of extracted names.
    """
    language = language.lower()

    if language == "cypher":
        # Node labels and relationship types
        names = re.findall(
            r':([A-Za-z_]\w*)',
            query
        )

    elif language == "sql":
        # Table names following FROM or JOIN
        names = re.findall(
            r'\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)',
            query,
            re.IGNORECASE
        )

    elif language == "sparql":
        # Prefixed names and IRIs
        prefixed = re.findall(
            r'\b[A-Za-z_]\w*:[A-Za-z_]\w*',
            query
        )

        iris = re.findall(
            r'<([^>]+)>',
            query
        )

        names = prefixed + iris

    else:
        raise ValueError(f"Unsupported language: {language}")

    return set(names)


def compute_names_jaccard_matrix(rows, language="cypher"):
    """
    Compute pairwise Jaccard distances between sets of
    names extracted from queries stored in rows[i][2].

    Parameters
    ----------
    rows : list
        Corpus rows containing query text at index 2.

    language : str
        'cypher', 'sql', or 'sparql'.

    Returns
    -------
    np.ndarray
        Symmetric NxN distance matrix in [0, 1].
    """

    names = [
        extract_query_names(str(row[2]), language)
        for row in rows
    ]

    n = len(names)
    matrix = np.zeros((n, n), dtype=float)

    for i in range(n):
        for j in range(i + 1, n):

            a, b = names[i], names[j]

            intersection = len(a & b)
            union = len(a | b)

            distance = (
                1 - intersection / union
                if union else 0.0
            )

            matrix[i, j] = distance
            matrix[j, i] = distance

    return matrix
    

def jaccard_distance(a, b):
    """
    Compute Jaccard distance between two sets.
    """
    a, b = set(a), set(b)

    union = a | b

    if not union:
        return 0.0

    return 1 - len(a & b) / len(union)


def progressive_discovery_distance(
    query_a,
    query_b,
    language="cypher",
    weights=(1/3, 1/3, 1/3),
    return_details=False
):
    """
    Compute a combined Jaccard distance based on
    constants, attributes, and schema names.

    Parameters
    ----------
    query_a, query_b : str
        Queries to compare.

    language : str
        'cypher', 'sql', or 'sparql'.

    weights : tuple
        Weights for constants, attributes, and names.

    return_details : bool
        Whether to return individual distances.

    Returns
    -------
    float or dict
        Combined distance, optionally with details.
    """

    if len(weights) != 3:
        raise ValueError("weights must contain three values.")

    weights = np.asarray(weights, dtype=float)

    if np.any(weights < 0) or weights.sum() <= 0:
        raise ValueError("Weights must be nonnegative and sum to a positive value.")

    weights = weights / weights.sum()

    constants_a = extract_query_constants(query_a)
    constants_b = extract_query_constants(query_b)

    attributes_a = extract_query_attributes(query_a, language)
    attributes_b = extract_query_attributes(query_b, language)

    names_a = extract_query_names(query_a, language)
    names_b = extract_query_names(query_b, language)

    d_constants = jaccard_distance(constants_a, constants_b)
    d_attributes = jaccard_distance(attributes_a, attributes_b)
    d_names = jaccard_distance(names_a, names_b)

    distances = np.array([
        d_constants,
        d_attributes,
        d_names
    ])

    combined = float(np.dot(weights, distances))

    if return_details:
        return {
            "combined": combined,
            "constants": d_constants,
            "attributes": d_attributes,
            "names": d_names
        }

    return combined
    

def compute_progressive_discovery_matrix(
    rows,
    language="cypher",
    weights=(1/3, 1/3, 1/3)
):
    """
    Compute pairwise progressive discovery distances.

    Parameters
    ----------
    rows : list
        Corpus rows where rows[i][2] contains query text.

    language : str
        Query language.

    weights : tuple
        Weights for constants, attributes, and names.

    Returns
    -------
    np.ndarray
        Symmetric NxN distance matrix.
    """

    queries = [str(row[2]) for row in rows]

    n = len(queries)
    matrix = np.zeros((n, n), dtype=float)

    for i in range(n):
        for j in range(i + 1, n):

            d = progressive_discovery_distance(
                queries[i],
                queries[j],
                language=language,
                weights=weights
            )

            matrix[i, j] = matrix[j, i] = d

    return matrix
