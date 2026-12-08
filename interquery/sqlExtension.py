import re

import sqlglot
import networkx as nx

from sqlglot.errors import ParseError, TokenError
from sqlglot import exp

from collections import Counter


def is_empty_sql_query(query, dialect="tsql"):
    """
    Check whether a SQL query contains only whitespace,
    comments or statement separators.
    """

    if not query or not query.strip():
        return True

    tokens = sqlglot.tokenize(query, read=dialect)

    return not any(
        token.token_type.name != "SEMICOLON"
        for token in tokens
    )


def repair_concatenated_sql_statements(query, dialect="tsql"):
    """
    Detect missing separators between SQL statements.

    Only insert a semicolon if the preceding fragment
    and the remaining fragment can be parsed independently.
    """

    def is_parseable(text):

        try:
            statements = sqlglot.parse(text, read=dialect)

            return any(stmt is not None for stmt in statements)

        except (ParseError, TokenError):
            return False

    # Do not modify already parseable queries
    if is_parseable(query):
        return query

    tokens = sqlglot.tokenize(query, read=dialect)

    depth = 0

    for token in tokens:

        token_type = token.token_type.name

        if token_type == "L_PAREN":
            depth += 1

        elif token_type == "R_PAREN":
            depth -= 1

        # Ignore SELECT statements inside subqueries
        if depth != 0:
            continue

        if token_type not in {
            "SELECT",
            "UPDATE",
            "INSERT",
            "DELETE"
        }:
            continue

        position = token.start

        left = query[:position].rstrip()
        right = query[position:].lstrip()

        if not left or not right:
            continue

        if left.endswith(";"):
            continue

        # Validate both candidate statements
        if is_parseable(left) and is_parseable(right):

            return left + ";\n" + right

    return query
    

def repair_numeric_sql_aliases(query):
    """
    Repair unquoted table aliases beginning with digits.

    Examples:
        FROM [schema].[table] 1341ls
        FROM [schema].[table] AS 1341ls
        1341ls.column

    The original alias name is preserved.
    """

    aliases = set()

    def replace_declaration(match):

        table = match.group(1)
        alias = match.group(2)

        aliases.add(alias)

        return f"{table} AS [{alias}]"

    # Repair alias declarations following bracketed table names
    query = re.sub(
        r"(\])\s+(?:AS\s+)?"
        r"(\d+[A-Za-z_][A-Za-z0-9_]*)\b"
        r"(?=\s*(?:,|;|$|WHERE\b|JOIN\b|"
        r"INNER\b|LEFT\b|RIGHT\b|FULL\b|"
        r"CROSS\b|ON\b|GROUP\b|ORDER\b|HAVING\b|\)))",
        replace_declaration,
        query,
        flags=re.I
    )

    # Repair references to identified aliases
    for alias in aliases:

        query = re.sub(
            rf"(?<![\w\[]){re.escape(alias)}"
            rf"(?=\s*\.)",
            f"[{alias}]",
            query,
            flags=re.I
        )

    return query

    
def repair_sql_anti_alias(query):
    """
    Repair the ANTI keyword used as a table alias
    and quote its subsequent references.
    """

    query, n_replacements = re.subn(
        r"(\])\s+(?:AS\s+)?(anti)(?=\s+ON\b)",
        r"\1 AS [\2]",
        query,
        flags=re.I
    )

    if n_replacements > 0:

        query = re.sub(
            r"(?<![\w\[])\b(anti)\b(?=\s*\.)",
            r"[\1]",
            query,
            flags=re.I
        )

    return query
    

def normalize_sql_query(query):
    """
    Normalize common SQL syntax issues for T-SQL parsing.
    """

    # 1. Remove leading statement separators
    query = re.sub(
        r"^\s*(?:;\s*)+",
        "",
        query
    )

    # 2. Repair malformed single-line comments
    query = re.sub(
        r"^([ \t]*)-(?=[ \t]*SELECT\b)",
        r"\1--",
        query,
        flags=re.I | re.M
    )

    # 3. Fix unquoted column identifiers beginning with digits
    query = re.sub(
        r"(\b(?:ORDER|GROUP)\s+BY\s+)"
        r"(\d+[A-Za-z_][A-Za-z0-9_]*)\b",
        r"\1[\2]",
        query,
        flags=re.I
    )

    # 4. Fix unquoted table identifiers beginning with digits
    query = re.sub(
        r"(\b(?:FROM|JOIN|UPDATE|INTO)\s+)"
        r"(\d+[A-Za-z_][A-Za-z0-9_]*)\b",
        r"\1[\2]",
        query,
        flags=re.I
    )

    # 5. Repair numeric table aliases
    query = repair_numeric_sql_aliases(query)

    # 6. Replace Oracle-style MINUS with T-SQL EXCEPT
    query = re.sub(
        r"\bMINUS\b(?=\s+SELECT\b)",
        "EXCEPT",
        query,
        flags=re.I
    )

    # 7. Repair potentially anonymized USER_NAME function
    query = re.sub(
        r"\b\d+_name(?=\s*\(\s*(?:grantee|grantor)_principal_id\s*\))",
        "USER_NAME",
        query,
        flags=re.I
    )

    # 8. Repair keyword collisions in table aliases
    query = repair_sql_anti_alias(query)

    # 9. Repair concatenated SQL statements
    query = repair_concatenated_sql_statements(
        query,
        dialect="tsql"
    )

    # # Remove WAITFOR DELAY instructions regardless of their position
    # query = re.sub(
    #     r"\bWAITFOR\s+DELAY\s+'[^']+'\s*;?",
    #     ";",
    #     query,
    #     flags=re.I
    # )

    # Remove WAITFOR DELAY instructions
    query = re.sub(
        r"\bWAITFOR\s+DELAY\s+'[^']+'\s*;?",
        ";",
        query,
        flags=re.I
    )
    
    # Remove leading statement separators
    query = re.sub(
        r"^\s*(?:;\s*)+",
        "",
        query
    )

    # Repair comparison operators containing whitespace
    query = re.sub(
        r"([<>!])\s+([=])",
        r"\1\2",
        query
    )
    
    # Repair the SQL inequality operator
    query = re.sub(
        r"<\s+>",
        "<>",
        query
    )

    return query


def parse_sql_query(query, dialect="tsql"):
    """
    Parse an SQL query, applying syntax normalization
    only if the original query cannot be parsed.
    """

    try:

        return sqlglot.parse_one(
            query,
            read=dialect
        )

    except ParseError:

        normalized_query = normalize_sql_query(query)

        if normalized_query == query:
            raise

        return sqlglot.parse_one(
            normalized_query,
            read=dialect
        )
        

def extract_query_graph_sql(query, dialect=None):
    """
    Extract a table-join graph from an SQL query.

    Parameters
    ----------
    query : str
        SQL query.

    dialect : str or None
        SQL dialect, e.g. "postgres", "tsql", "mysql",
        or None for generic SQL.

    Returns
    -------
    nx.MultiDiGraph
        Graph compatible with query_extension().

    Node attributes:
        labels : frozenset containing the table name.

    Edge attributes:
        types : frozenset containing the join predicate.
        directed : bool.
    """

    graph = nx.MultiDiGraph()

    # Handle empty and comment-only queries
    if is_empty_sql_query(query, dialect=dialect):
        return graph

    parsed = parse_sql_query(query, dialect=dialect)

    # Extract table instances and their aliases
    for table in parsed.find_all(exp.Table):

        table_name = ".".join(
            part.name for part in table.parts
        )

        alias = table.alias_or_name

        graph.add_node(
            alias,
            labels=frozenset({table_name})
        )

    # Supported join comparison operators
    comparison_operators = {
        exp.EQ: "=",
        exp.NEQ: "<>",
        exp.GT: ">",
        exp.GTE: ">=",
        exp.LT: "<",
        exp.LTE: "<="
    }

    inverse_operators = {
        "=": "=",
        "<>": "<>",
        ">": "<",
        ">=": "<=",
        "<": ">",
        "<=": ">="
    }

    # Prevent duplicate join predicates
    seen_edges = set()

    def add_join_predicates(expression):

        if expression is None:
            return

        for comparison in expression.walk():

            operator = comparison_operators.get(
                type(comparison)
            )

            if operator is None:
                continue

            left = comparison.this
            right = comparison.expression

            # Only column-to-column comparisons
            if not (
                isinstance(left, exp.Column)
                and isinstance(right, exp.Column)
            ):
                continue

            left_table = left.table
            right_table = right.table

            # Require identifiable table references
            if not left_table or not right_table:
                continue

            if left_table not in graph or right_table not in graph:
                continue

            # Ignore comparisons within the same table instance
            if left_table == right_table:
                continue

            left_column = left.name
            right_column = right.name

            forward_label = (
                f"{left_column}{operator}{right_column}"
            )

            reverse_label = (
                f"{right_column}"
                f"{inverse_operators[operator]}"
                f"{left_column}"
            )

            edges = [
                (left_table, right_table, forward_label),
                (right_table, left_table, reverse_label)
            ]

            for source, target, label in edges:

                edge_key = (source, target, label)

                if edge_key in seen_edges:
                    continue

                seen_edges.add(edge_key)

                graph.add_edge(
                    source,
                    target,
                    types=frozenset({label}),
                    directed=False
                )

    # Explicit joins: JOIN ... ON
    for join in parsed.find_all(exp.Join):

        add_join_predicates(
            join.args.get("on")
        )

    # Implicit joins: FROM A, B WHERE A.id = B.id
    for where in parsed.find_all(exp.Where):

        add_join_predicates(where.this)

    return graph
    
    
def parse_sql_auto(
    query,
    dialects=("tsql", None, "postgres", "mysql", "sqlite", "oracle")
):
    """
    Try multiple SQL dialects until parsing succeeds.

    Returns
    -------
    parsed : sqlglot.Expression
        Parsed syntax tree.

    dialect : str or None
        Dialect used successfully.
    """

    errors = {}

    for dialect in dialects:

        try:
            parsed = sqlglot.parse_one(query, read=dialect)

            # Reject unsupported generic commands
            if isinstance(parsed, exp.Command):
                continue

            return dialect

        except (ParseError, TokenError) as e:
            errors[dialect] = str(e)

    return 'none'
    
    
def majority_dialect(labels, ignore_unknown=True):
    """
    Return the most frequent SQL dialect in a list of labels.

    Parameters
    ----------
    labels : list or np.ndarray
        SQL dialect labels ('tsql', 'postgres', 'mysql',
        'sqlite', 'oracle', None, 'unknown', etc.).

    ignore_unknown : bool, default=True
        Whether to exclude 'unknown' labels.

    Returns
    -------
    str
        Most frequent SQL dialect, 'generic' for SQLGlot's
        default dialect, or 'unknown' if no valid labels.
    """

    # None corresponds to SQLGlot's generic dialect
    labels = [
        "generic" if label is None else label
        for label in labels
    ]

    if ignore_unknown:
        labels = [
            label for label in labels
            if label != "unknown"
        ]

    if not labels:
        return "unknown"

    return Counter(labels).most_common(1)[0][0]
