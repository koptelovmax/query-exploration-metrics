"""Measurements on written scopes. No query execution or schema inference."""
from __future__ import annotations

from functools import lru_cache
from sqlglot import Dialect, exp
from rdflib import Literal, Variable
from rdflib.plugins.sparql.parserutils import CompValue
from pyparsing import ParseResults

ADDITIONS = ("string_literal_count", "explicit_filter_block_count", "total_projection_width",
             "projection_block_count", "projection_literal_count", "filter_literal_count",
             "projection_reference_count", "max_pattern_path_length", "total_pattern_length")


def attach(counts, widths):
    counts["projection_block_count"] = len(widths)
    counts["total_projection_width"] = None if None in widths else sum(widths)
    return counts


@lru_cache(maxsize=None)
def marked_parser(base):
    """Retain source intervals before SQLGlot normalizes literals and expressions."""
    class MeasuredParser(base):
        def _parse_projections(self, *args, **kwargs):
            start = self._curr.start
            result = super()._parse_projections(*args, **kwargs)
            if result[0]:
                result[0][0].meta["projection_interval"] = (start, self._prev.end)
            return result

        def _parse_select_query(self, *args, **kwargs):
            start = self._curr.start
            node = super()._parse_select_query(*args, **kwargs)
            if node is not None:
                self.query_intervals.add((start, self._prev.end))
            return node

        def _parse_where(self, *args, **kwargs):
            start = self._curr.start
            node = super()._parse_where(*args, **kwargs)
            if node is not None:
                node.meta["condition_interval"] = (start, self._prev.end)
            return node

        def _parse_having(self, *args, **kwargs):
            start = self._curr.start
            node = super()._parse_having(*args, **kwargs)
            if node is not None:
                node.meta["condition_interval"] = (start, self._prev.end)
            return node
    return MeasuredParser


def parse_sql(query, dialect):
    dialect = Dialect.get_or_raise(dialect)
    tokens = dialect.tokenize(query)
    parser = marked_parser(dialect.parser_class)(dialect=dialect)
    parser.query_intervals = set()
    return parser.parse(tokens, query), tokens, parser.query_intervals


_TEXT_TOKENS = {"STRING", "NATIONAL_STRING", "RAW_STRING", "HEREDOC_STRING", "UNICODE_STRING"}
_TYPED = {"DATE", "DATETIME", "TIME", "TIMETZ", "TIMESTAMP", "TIMESTAMPTZ", "TIMESTAMPLTZ", "INTERVAL",
          "JSON", "JSONB", "UUID", "BINARY", "VARBINARY"}


def sql_counts(tree, tokens, scopes, query, widths):
    sections = [(a, b, "") for a, b in scopes]
    result = dict.fromkeys(ADDITIONS, 0)
    names = {n.meta.get("start") for n in tree.find_all(exp.Identifier)}
    type_sizes = {n.meta.get("start") for spec in tree.find_all(exp.DataType) for n in spec.find_all(exp.Literal)}
    for select in tree.find_all(exp.Select):
        if not select.expressions:
            continue
        span = select.expressions[0].meta.get("projection_interval")
        if span is not None:
            sections.append((*span, "projection"))
        for term in select.expressions:
            for node in term.walk(prune=lambda x: isinstance(x, (exp.Select, exp.SetOperation, exp.Subquery))):
                if isinstance(node, exp.Column) and not node.is_star:
                    result["projection_reference_count"] += 1
        for key in ("where", "having"):
            clause = select.args.get(key)
            if clause is not None:
                result["explicit_filter_block_count"] += 1
                span = clause.meta.get("condition_interval")
                if span is not None:
                    sections.append((*span, "filter"))
    # Shortest enclosing syntactic range owns a literal. A nested SELECT shields
    # its LIMIT, ORDER BY and other clauses from the enclosing projection/filter.
    sections.sort(key=lambda s: (s[1]-s[0], not bool(s[2])))
    previous = ""
    for t in tokens:
        typ = t.token_type.name
        raw = query[t.start:t.end+1]
        value_string = t.start not in names and (typ in _TEXT_TOKENS or (typ == "BYTE_STRING" and raw[:1].lower() == "e"))
        if value_string and previous not in _TYPED:
            result["string_literal_count"] += 1
        scalar = value_string or typ in {"NUMBER","TRUE","FALSE","BIT_STRING","HEX_STRING","BYTE_STRING"}
        if scalar and t.start not in type_sizes and previous not in {"PARAMETER","PLACEHOLDER","DOLLAR"}:
            owner = next((role for a,b,role in sections if a <= t.start <= b), "")
            if owner:
                result[owner + "_literal_count"] += 1
        previous = typ
    return attach(result, widths)


def rdf_counts(root, prologue, datatype):
    """The raw RDFLib tree shares literal nodes when it expands Turtle abbreviations."""
    result = dict.fromkeys(ADDITIONS, 0)
    visited_literals = set()
    def visit(node, role="", top=False):
        if isinstance(node, (tuple,list,ParseResults)):
            for item in node:
                visit(item,role)
            return
        if isinstance(node, Variable):
            if role == "projection": result["projection_reference_count"] += 1
            return
        term = isinstance(node,Literal)
        if isinstance(node,CompValue) and node.name=="literal":
            dtype = prologue.absolutize(node.datatype) if node.datatype else None
            term = True
        elif term:
            dtype = node.datatype
        if term:
            if id(node) in visited_literals: return
            visited_literals.add(id(node))
            if datatype(dtype) == "text": result["string_literal_count"] += 1
            if role: result[role+"_literal_count"] += 1
            return
        if not isinstance(node,CompValue): return
        kind = node.name
        if kind in ("SelectQuery","SubSelect","AskQuery"):
            for k,x in node.items():
                if k=="projection":
                    for item in x:
                        visit(item.expr if item.expr is not None else item.var,"projection")
                else:
                    visit(x)
            return
        if kind in ("Filter","HavingClause"):
            result["explicit_filter_block_count"] += 1
            role = "filter"
        if kind in ("Builtin_EXISTS", "Builtin_NOTEXISTS", "GroupGraphPatternSub"):
            role = ""
        for key,x in node.items():
            if key not in ("service_string","iri"):
                visit(x,role)
    visit(root)
    return result


def cypher_counts(tree, widths):
    from .cypher import _rule, _children
    result = dict.fromkeys(ADDITIONS, 0)
    def walk(n,role="",parent=""):
        kind = _rule(n)
        if kind in {"regularQuery","countExpression","existsExpression","collectExpression"}:
            role = ""
        elif kind == "returnItem":
            for child in _children(n,"expression"):
                walk(child,"projection",kind)
            return
        elif kind == "whereClause":
            role = "filter"
            result["explicit_filter_block_count"] += 1
        elif kind == "stringLiteral":
            result["string_literal_count"] += 1
            if role: result[role+"_literal_count"] += 1
            return
        elif kind in {"numberLiteral","literal"}:
            if kind=="numberLiteral" or n.getChildCount()==1 and n.getChild(0).getText().upper() in {"FALSE","TRUE","NAN","INF","INFINITY"} and not _children(n):
                if role: result[role+"_literal_count"] += 1
                return
        elif kind == "variable":
            if role=="projection" and parent not in {"listComprehension","listItemsPredicate","patternComprehension",
                                                      "reduceExpression","nodePattern","relationshipPattern","pattern","parenthesizedPath"}:
                result["projection_reference_count"] += 1
            return
        for child in _children(n):
            walk(child,role,kind)
    walk(tree)
    return attach(result, list(widths))
