"""SPARQL 1.1, using RDFLib's syntax tree. SERVICE is never evaluated."""

from __future__ import annotations

import re
from collections import defaultdict
from functools import partial
from itertools import count
from pyparsing import ParseBaseException, ParseResults
from rdflib import Literal, RDF, URIRef, Variable, XSD
from rdflib.plugins.sparql.algebra import translatePath, translatePName, translatePrologue, traverse
from rdflib.plugins.sparql.operators import simplify
from rdflib.plugins.sparql.sparql import Prologue
from rdflib.plugins.sparql.parser import parseQuery
from rdflib.plugins.sparql.parserutils import CompValue

from .pattern_length import rdf_pattern_lengths
from .structure import rdf_counts, attach
from .common import (
    Counts,
    resolve_function_roles,
    EMPTY,
    UNKNOWN,
    Operand,
    Output,
    QueryFeatureError,
    collection,
    expression,
    modes,
    require_text,
)

_SEQ = (list, tuple, ParseResults)
_EXISTS = {"Builtin_EXISTS", "Builtin_NOTEXISTS"}
_TEXT = {"Builtin_REGEX", "Builtin_CONTAINS", "Builtin_STRSTARTS", "Builtin_STRENDS"}
_INTEGER = set(
    """integer int long short byte nonNegativeInteger positiveInteger negativeInteger
nonPositiveInteger unsignedInt unsignedLong unsignedShort unsignedByte""".split()
)
_TEMPORAL = set(
    "date dateTime dateTimeStamp time duration dayTimeDuration yearMonthDuration gYear gYearMonth gMonth gDay gMonthDay".split()
)
_STRINGS = set("string normalizedString token language Name NCName NMTOKEN".split())


# RDFLib 7.6 requires property-path postfixes to touch their primary. Some
# WDQS log serializers put a space there. Only retry after a parse failure.
# Match complete SPARQL strings, comments and IRI tokens before inspecting
# intervening whitespace. A variable such as ?name or a signed literal stays intact.
_TOKEN = re.compile(
    r"""(?P<string>'''(?:\\[\s\S]|(?!''')[^\\])*'''|"""
    r"\"\"\"(?:\\[\s\S]|(?!\"\"\")[^\\])*\"\"\"|"
    r"""'(?:\\[\s\S]|[^'\\\r\n])*'|"(?:\\[\s\S]|[^"\\\r\n])*")"""
    r"|(?P<comment>\#[^\r\n]*)|(?P<iri><[^<>\x00-\x20{}|^`\\]*>)"
    r"|(?P<close>\))|(?P<space>\s+)|(?P<mod>[*+?](?![\w.]))|(?P<other>.)",
    re.DOTALL,
)
_WDQS = {
    "wd": "http://www.wikidata.org/entity/",
    "wdt": "http://www.wikidata.org/prop/direct/",
    "p": "http://www.wikidata.org/prop/",
    "ps": "http://www.wikidata.org/prop/statement/",
    "psv": "http://www.wikidata.org/prop/statement/value/",
    "pq": "http://www.wikidata.org/prop/qualifier/",
    "pqv": "http://www.wikidata.org/prop/qualifier/value/",
    "wdv": "http://www.wikidata.org/value/",
    "wds": "http://www.wikidata.org/entity/statement/",
    "pr": "http://www.wikidata.org/prop/reference/",
    "wikibase": "http://wikiba.se/ontology#",
    "bd": "http://www.bigdata.com/rdf#",
    "schema": "http://schema.org/",
    "hint": "http://www.bigdata.com/queryHints#",
}


class _Prefixes(Prologue):
    """Keep all declared aliases even when several prefixes expand to one IRI."""

    def __init__(self):
        super().__init__()
        self.declared = {}

    def bind(self, prefix, uri):
        self.declared[prefix or ""] = str(uri)

    def resolvePName(self, prefix, localname):
        if (prefix or "") in self.declared:
            return URIRef(self.declared[prefix or ""] + (localname or ""))
        return super().resolvePName(prefix, localname)


def _parse(query):
    try:
        return parseQuery(query)
    except ParseBaseException:
        tokens = list(_TOKEN.finditer(query))
        joined = "".join(
            t.group()
            for i, t in enumerate(tokens)
            if not (
                t.lastgroup == "space"
                and 0 < i < len(tokens) - 1
                and tokens[i - 1].lastgroup in {"iri", "close"}
                and tokens[i + 1].lastgroup == "mod"
            )
        )
        if joined == query:
            raise
        return parseQuery(joined)


def _datatype(dtype):
    if dtype is None or dtype == RDF.langString:
        return "text"
    if not str(dtype).startswith(str(XSD)):
        return "other"
    name = str(dtype)[len(str(XSD)) :]
    if name in _INTEGER:
        return "integer"
    if name in {"decimal", "double", "float"}:
        return "decimal_float"
    if name in _TEMPORAL:
        return "temporal"
    if name in _STRINGS:
        return "text"
    return "boolean" if name == "boolean" else "other"


def _walk(n, stop=()):
    yield n
    if isinstance(n, CompValue):
        if n.name in stop:
            return
        for child in n.values():
            yield from _walk(child, stop)
    elif isinstance(n, _SEQ):
        for child in n:
            yield from _walk(child, stop)


def _operand(n, env):
    if isinstance(n, Variable):
        return env.get(n, EMPTY)
    if isinstance(n, Literal):
        return Operand.literal(_datatype(n.datatype))
    if isinstance(n, URIRef):
        return EMPTY  # An IRI is an RDF term, not a literal.
    if isinstance(n, _SEQ):
        return collection(_operand(x, env) for x in n)
    if not isinstance(n, CompValue) or n.name in _EXISTS:
        return EMPTY
    if n.name in ("UnaryMinus", "UnaryPlus"):
        part = _operand(n.expr, env)
        return Operand(part.refs, kinds=part.kinds)
    if n.name == "Function" and str(n.iri).startswith(str(XSD)):
        args = n.expr or []
        if len(args) == 1 and _operand(args[0], env).kinds:
            return Operand.literal(_datatype(n.iri))
    return expression(_operand(x, env) for k, x in n.items() if k not in ("graph", "iri"))


class _SPARQL:
    def __init__(self,external=frozenset()):
        self.widths = {}
        self.external=external
        self.unknown=set()
        self.stats = Counts()
        self.serial = count()

    def embedded(self, expr, env):
        for node in _walk(expr, stop=_EXISTS):
            if isinstance(node, CompValue) and node.name in _EXISTS:
                self.group(node.graph, env, next(self.serial))

    def condition(self, n, env, post=False, negated=False):
        if isinstance(n, CompValue):
            if n.name in ("ConditionalAndExpression", "ConditionalOrExpression"):
                for part in [n.expr, *n.other]:
                    self.condition(part, env, post, negated)
                return
            if n.name == "UnaryNot":
                self.condition(n.expr, env, post, not negated)
                return
            if n.name == "RelationalExpression":
                if n.op in ("=", "!="):
                    family = "inequality" if ((n.op == "!=") ^ negated) else "equality"
                else:
                    family = "membership" if n.op in ("IN", "NOT IN") else "ordering"
                self.embedded([n.expr, n.other], env)
                a, b = _operand(n.expr, env), _operand(n.other, env)
                self.stats.add(family, a, b, post=post)
                return
            if n.name in _EXISTS:
                self.stats.add("existence", post=post)
                self.group(n.graph, env, next(self.serial))
                return
            if n.name in _TEXT:
                first = n.text if n.name == "Builtin_REGEX" else n.arg1
                second = n.pattern if n.name == "Builtin_REGEX" else n.arg2
                self.embedded([first,second],env)
                self.stats.add("text", _operand(first, env), _operand(second, env), post=post)
                return
            if n.name == "Builtin_sameTerm":
                self.embedded([n.arg1, n.arg2], env)
                self.stats.add("inequality" if negated else "equality",_operand(n.arg1,env),_operand(n.arg2,env),post=post)
                return
            if n.name == "Builtin_BOUND":
                self.stats.add("presence", _operand(n.arg, env), post=post)
                return
        self.embedded(n, env)
        self.stats.add("other", _operand(n, env), post=post)

    def group(self, graph, outer, sid, trailing=None, label_service=False, trailing_post=False):
        """Collect bindings before FILTER, whose scope is the whole group."""
        if graph.name == "SubSelect":
            return self.select(graph)[1:]
        env = dict(outer)
        visible = set()
        candidates = defaultdict(set)
        filters, binds, values, deferred = [], [], [], []
        structural_modes = []
        parts = list(graph.part or []) + ([trailing] if trailing is not None else [])

        def binding(name):
            return outer.get(name, Operand.attribute((sid,"rdf_variable",str(name))))

        def introduce(name, value=None):
            if isinstance(name, Variable):
                visible.add(name)
                candidates[name].add(binding(name) if value is None else value)

        for part in parts:
            kind = part.name
            if kind == "TriplesBlock":
                structural_modes.append("detail")
                for line in part.triples:
                    for i in range(0, len(line), 3):
                        subject, predicate, obj = line[i : i + 3]
                        if label_service and subject == URIRef(_WDQS["bd"] + "serviceParam"):
                            continue
                        introduce(subject)
                        introduce(predicate)
                        direct = Operand.attribute((sid, subject, predicate))
                        if isinstance(obj, Variable):
                            introduce(obj)
                        elif isinstance(obj, (URIRef, Literal)) and predicate != RDF.type:
                            self.stats.add("equality", direct, _operand(obj, {}))
            elif kind == "Bind":
                if part.var in visible:
                    raise QueryFeatureError(f"SPARQL : BIND redéfinit une variable en portée {part.var}")
                binds.append(part)
                visible.add(part.var)
                env[part.var] = _operand(part.expr, env)
            elif kind == "Filter":
                filters.append(part.expr)
            elif kind in ("InlineData", "ValuesClause"):
                values.append(part)
            elif kind == "MinusGraphPattern":
                deferred.append(part.graph)
            elif kind == "GroupOrUnionGraphPattern":
                branch_modes = []
                for g in part.graph:
                    mappings, mode = self.group(g, env, sid)
                    for name, value in mappings.items():
                        introduce(name, value)
                    branch_modes.append(mode)
                structural_modes.append(modes(branch_modes))
            elif kind in ("OptionalGraphPattern", "GraphGraphPattern", "ServiceGraphPattern"):
                introduce(part.term)
                # The WDQS label service accepts language configuration triples.
                if kind == "ServiceGraphPattern" and str(part.term) == "http://wikiba.se/ontology#label":
                    self.stats.notes.add("wikibase_label_service")
                    mappings, mode = self.group(part.graph, env, sid, label_service=True)
                else:
                    mappings, mode = self.group(part.graph, env, sid)
                for name, value in mappings.items():
                    introduce(name, value)
                structural_modes.append(mode)
            else:
                raise QueryFeatureError(f"SPARQL : motif non pris en charge ({kind})")
            # Variables already introduced are available for correlation in later groups.
            for name in visible:
                vals = candidates.get(name, set())
                if vals:
                    env[name] = next(iter(vals)) if len(vals) == 1 else binding(name)
                else:
                    env.setdefault(name, EMPTY)

        for b in binds:
            self.embedded(b.expr, env)
            visible.add(b.var)
        mode = structural_modes[0] if len(structural_modes) == 1 else "detail"
        for v in values:
            variables = list(v.var or [])
            shared = [x for x in variables if x in env]
            if shared:
                rows = []
                partial = False
                for row in v.value or []:
                    cells = list(row) if isinstance(row, _SEQ) else [row]
                    by_variable = dict(zip(variables, cells))
                    selected = [by_variable.get(var, "UNDEF") for var in shared]
                    partial |= any(cell == "UNDEF" for cell in selected)
                    rows.append([_operand(cell, env) for cell in selected])
                self.stats.tuple_membership([env[var] for var in shared], rows, partial=partial, post=(mode!="detail" or (v is trailing and trailing_post)))
                if partial:
                    self.stats.notes.add("values_with_undef")
            for name in variables:
                visible.add(name)
                env.setdefault(name, binding(name))
        mode = structural_modes[0] if len(structural_modes) == 1 else "detail"
        for f in filters:
            if any(isinstance(v,Variable) and v not in env for v in _walk(f,stop=_EXISTS)):
                self.stats.notes.add("filter_variable_outside_pattern")
            self.condition(f, env, post=(mode != "detail"))
        for g in deferred:
            self.group(g, {}, next(self.serial))
        return {name: env[name] for name in visible}, mode

    def select(self, query):
        projection = query.projection
        having = query.having
        agg=False
        for n in _walk([projection,having,query.orderby],stop=_EXISTS):
            if not isinstance(n,CompValue):
                continue
            if n.name.startswith("Aggregate_"):
                agg=True
            if n.name=="Function" and not str(n.iri).startswith(str(XSD)):
                iri=str(n.iri)
                self.unknown.add(iri)
                agg |= iri in self.external
        local = "grouped" if query.groupby else ("global" if agg or having else "detail")
        env, inherited = self.group(query.where, {}, next(self.serial), query.valuesClause, trailing_post=(local!="detail"))
        for n in having.condition if having else []:
            self.condition(n, env, post=True)
        self.embedded([projection, query.groupby, query.orderby], env)
        if local != "detail":
            self.stats.groups[local] += 1
        out = {}
        if query.name=="SelectQuery" and not projection and query.groupby:
            raise QueryFeatureError("SPARQL : SELECT * interdit avec agrégation ou GROUP BY")
        if local != "detail" and projection:
            # Le corpus contient aussi des textes SPARQL projetant un nom libre après
            # regroupement. Les compteurs décrivent le texte ; signaler sa portabilité.
            group_names = set()
            for key in query.groupby.condition if query.groupby else ():
                if isinstance(key, Variable):
                    group_names.add(key)
                elif isinstance(key, CompValue) and key.name == "GroupAs":
                    name = key.var if key.var is not None else key.expr
                    if isinstance(name, Variable):
                        group_names.add(name)
            for item in projection:
                if item.var is not None and item.var not in group_names:
                    self.stats.notes.add("ungrouped_projected_variable:" + str(item.var))
        if projection:
            for item in projection:
                name = item.var or item.evar
                if item.expr is not None:
                    group_vars=set(x for x in (query.groupby.condition if query.groupby else []) if isinstance(x,Variable))
                    if name in out or (name in env if local=="detail" else name in group_vars):
                        raise QueryFeatureError(f"SPARQL : collision d’alias de projection {name}")
                elif name in out:
                    self.stats.notes.add("repeated_projected_variable")
                    continue
                out[name] = _operand(item.expr if item.expr is not None else item.var, env)
            width = len(out)
        else:
            out, width = env, len(env)
        if query.name == "AskQuery":
            width = None
            self.stats.notes.add("ask_non_tabular")
        if query.name in ("SelectQuery", "SubSelect"):
            self.widths[id(query)] = width
        mode = local if local != "detail" else inherited
        return Output(width, mode), out, mode


def sparql_features(query: str, *, prefixes: dict | None = None) -> dict:
    """Analyze a SPARQL SELECT/ASK. Optional prefixes are a local IRI expansion map."""
    require_text(query)
    try:
        declarations, root = _parse(query)
        if root.name not in ("SelectQuery", "AskQuery"):
            raise QueryFeatureError(f"SPARQL : forme hors périmètre ({root.name})")
        prologue = translatePrologue(declarations, None, _WDQS | (prefixes or {}), prologue=_Prefixes())
        structure = rdf_counts(root, prologue, _datatype)
        root = traverse(root, visitPost=partial(translatePName, prologue=prologue))
        root = traverse(root, visitPost=simplify)
        root = traverse(root, visitPost=translatePath)
    except QueryFeatureError:
        raise
    except Exception as exc:  # RDFLib also raises plain Exception for unknown prefixes.
        raise QueryFeatureError(f"SPARQL : {exc}") from exc
    analysis = _SPARQL()
    try:
        output, _, _ = analysis.select(root)
    except RecursionError as exc:
        raise QueryFeatureError("SPARQL : profondeur trop importante") from exc
    first=analysis.stats.report(output)
    def replay(roles):
        another=_SPARQL(roles)
        out,_,_=another.select(root)
        return another.stats.report(out)
    return resolve_function_roles(first,analysis.unknown,replay) | attach(structure, list(analysis.widths.values())) | rdf_pattern_lengths(root)
