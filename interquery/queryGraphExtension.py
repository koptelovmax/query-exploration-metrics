import re
import networkx as nx


def extract_query_graph_cypher(query):
    """
    Extract a directed, labelled multigraph from a Cypher query.

    Node attributes:
        labels: frozenset of node labels

    Edge attributes:
        types: frozenset of relationship types

    Supports basic Cypher MATCH patterns.
    """

    graph = nx.MultiDiGraph()

    match_clauses = re.findall(
        r"\bMATCH\b(.*?)(?="
        r"\bOPTIONAL\s+MATCH\b|"
        r"\bMATCH\b|\bWHERE\b|\bWITH\b|"
        r"\bRETURN\b|\bORDER\s+BY\b|"
        r"\bLIMIT\b|\bUNWIND\b|"
        r"\bCALL\b|\bUNION\b|$)",
        query,
        flags=re.I | re.S
    )

    node_pattern = r"\(([^()]*)\)"

    edge_pattern = (
        r"(<-|-)\s*"
        r"(?:\[([^\]]*)\])?"
        r"\s*(->|-)"
    )

    anonymous_counter = 0

    for clause in match_clauses:

        nodes = list(re.finditer(node_pattern, clause))
        node_ids = []

        for node in nodes:

            content = node.group(1).strip()

            # Ignore inline properties when extracting labels
            content = content.split("{", 1)[0]

            variable = re.match(r"^\s*(\w+)", content)

            labels = frozenset(
                re.findall(r":\s*(\w+)", content)
            )

            if variable:
                node_id = variable.group(1)
            else:
                node_id = f"__anonymous_{anonymous_counter}"
                anonymous_counter += 1

            if node_id in graph:
                # Preserve labels from earlier MATCH clauses
                labels = graph.nodes[node_id]["labels"] | labels

            graph.add_node(node_id, labels=labels)

            node_ids.append(node_id)

        # Extract relationships between consecutive nodes
        for i in range(len(nodes) - 1):

            between = clause[
                nodes[i].end():nodes[i + 1].start()
            ].strip()

            edge = re.fullmatch(edge_pattern, between)

            if not edge:
                continue

            left, content, right = edge.groups()

            content = content or ""
            content = content.split("{", 1)[0]

            relation_types = frozenset(
                re.findall(r"[:|]\s*(\w+)", content)
            )

            source = node_ids[i]
            target = node_ids[i + 1]

            if left == "<-":
                source, target = target, source

            directed = left == "<-" or right == "->"

            graph.add_edge(
                source,
                target,
                types=relation_types,
                directed=directed
            )

            # Represent undirected relationships in both directions
            if not directed:
                graph.add_edge(
                    target,
                    source,
                    types=relation_types,
                    directed=False
                )

    return graph



