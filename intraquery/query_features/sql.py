"""SQL scopes come from SQLGlot. No optimization or execution is performed."""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.scope import Scope, traverse_scope

from .pattern_length import sql_pattern_lengths
from .structure import parse_sql, sql_counts
from .common import (
    Choice,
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


def _unwrap(node):
    while isinstance(node, (exp.Paren, exp.Alias)):
        node = node.this
    return node


def _kind(node):
    if isinstance(node, exp.Literal):
        if node.is_string:
            return "text"
        return "integer" if node.is_int else "decimal_float"
    if isinstance(node, exp.Boolean):
        return "boolean"
    if isinstance(node, exp.Neg):
        return _kind(node.this)
    if isinstance(node, exp.Cast) and _kind(node.this):
        target = node.to.this.name
        if target.startswith(("DATE", "TIME", "INTERVAL")):
            return "temporal"
        if target in ("FLOAT", "DOUBLE", "DECIMAL", "BIGDECIMAL", "REAL"):
            return "decimal_float"
        if "INT" in target:
            return "integer"
        if target in ("TEXT", "VARCHAR", "CHAR", "NCHAR", "NVARCHAR"):
            return "text"
        if target == "BOOLEAN":
            return "boolean"
        return "other"
    return None


def _aggregate_mode(select, external, unknown):
    group = select.args.get("group")
    if group is not None:
        if group.expressions or any(group.args.get(k) for k in ("cube", "rollup", "grouping_sets")):
            if not (
                len(group.expressions) == 1
                and isinstance(group.expressions[0], exp.Tuple)
                and not group.expressions[0].expressions
            ):
                return "grouped"
        return "global"
    if select.args.get("having"):
        return "global"
    # An aggregate immediately under OVER is a window operation. Inner group
    # aggregates such as SUM(SUM(x)) OVER () still aggregate the input rows.
    for root in [*select.expressions, select.args.get("order")]:
        if root is None:
            continue
        for n in root.walk(prune=lambda x: isinstance(x, (exp.Query, exp.Subquery))):
            custom=False
            if isinstance(n,exp.Anonymous):
                name=n.name.casefold()
                if isinstance(n.parent,exp.Dot):
                    name=n.parent.this.sql().casefold()+"."+name
                unknown.add(name)
                custom=name in external
            if isinstance(n, exp.AggFunc) or custom:
                parent = n.parent
                while isinstance(parent, (exp.Filter, exp.WithinGroup)):
                    parent = parent.parent
                if not isinstance(parent, exp.Window):
                    return "global"
    return "detail"


class _SQL:
    def __init__(self, tree, external=frozenset()):
        self.external=external
        self.unknown=set()
        self.stats = Counts()
        self.scopes = traverse_scope(tree)
        self.ids = {id(s): i for i, s in enumerate(self.scopes)}
        self.outputs = {}
        self.by_expression = {id(s.expression): s for s in self.scopes}
        self.lineage = {}
        self.star_origin = {}

    def source_output(self, source):
        # SQLGlot uses a separate scope object for a recursive reference.
        scope = self.by_expression.get(id(source.expression), source)
        return self.outputs.get(id(scope), Output(None, "detail"))

    def from_source(self, scope, name, field):
        source = scope.selected_sources[name][1]
        if isinstance(source, Scope):
            source = self.by_expression.get(id(source.expression), source)
            mapping = self.lineage.get(id(source), {})
            if field in mapping:
                value = mapping[field]
                # A self-join of a CTE creates two independent range variables.
                same = sum(isinstance(src, Scope) and src.expression is source.expression
                           for _, src in scope.selected_sources.values())
                if same > 1 and value.refs:
                    def tag(k):
                        return (self.ids[id(scope)], name, k) if k is not None else None
                    return Operand(frozenset(tag(k) for k in value.refs),
                                   tag(value.direct), value.kinds, value.members, value.unknown_direct,
                                   frozenset(tag(k) for k in value.member_directs),value.member_unknown)
                return value
            if id(source) in self.star_origin:
                return self.from_source(source,self.star_origin[id(source)],field)
            if id(source) in self.lineage:
                raise QueryFeatureError(f"SQL : colonne absente de la source projetée {name}.{field}")
        return Operand.attribute((self.ids[id(scope)], name, field))

    def column(self, node, scope):
        alias, field = node.table, node.name
        current = scope
        while current is not None:
            names = current.selected_sources
            if alias and alias in names:
                return self.from_source(current, alias, field)
            if not alias and names:
                possible = []
                for name, (_, src) in names.items():
                    if not isinstance(src, Scope) or id(src) not in self.lineage or field in self.lineage[id(src)]:
                        possible.append(name)
                if len(possible) == 1:
                    return self.from_source(current, possible[0], field)
                if len(possible) > 1:
                    candidates = [self.from_source(current,name,field) for name in possible]
                    if all(x.direct is not None for x in candidates):
                        opts = frozenset(x.direct for x in candidates)
                        if len(opts) == 1:
                            return Operand.attribute(next(iter(opts)))
                        return Operand.attribute(Choice((self.ids[id(current)],field),opts))
                    self.stats.notes.add("sql_ambiguous_derived_expression")
                    return UNKNOWN
            # CTE definitions and non-lateral subqueries do not import outer tables.
            if current is not scope and current.is_cte:
                break
            current = current.parent if getattr(current,"can_be_correlated", False) else None
        if alias:
            raise QueryFeatureError(f"SQL : liaison de table hors portée {alias}")
        self.stats.notes.add("sql_column_without_visible_source")
        return UNKNOWN

    def operand(self, node, scope):
        node = _unwrap(node)
        if node is None or isinstance(node, (exp.Query, exp.Subquery)):
            return EMPTY
        if isinstance(node, exp.Column):
            return self.column(node, scope)
        kind = _kind(node)
        if kind:
            return Operand.literal(kind)
        if isinstance(node, (exp.Array, exp.Tuple)):
            return collection(self.operand(x, scope) for x in node.expressions)
        return expression(self.operand(x, scope) for x in node.iter_expressions())

    def condition(self, node, scope, post=False, negated=False):
        node = _unwrap(node)
        if isinstance(node, (exp.And, exp.Or, exp.Xor)):
            for child in (node.this, node.expression):
                self.condition(child, scope, post, negated)
            return
        if isinstance(node, exp.Escape):
            self.condition(node.this, scope, post, negated)
            return
        if isinstance(node, exp.Not):
            self.condition(node.this, scope, post, not negated)
            return

        def op(x):
            return self.operand(x, scope)

        left = op(node.args.get("this"))
        right = op(node.args.get("expression"))
        if isinstance(node, exp.Between):
            for key in ("low", "high"):
                self.stats.add("ordering", left, op(node.args[key]), post=post)
            return
        if isinstance(node, exp.In):
            if isinstance(node.this, exp.Tuple):
                columns = [op(c) for c in node.this.expressions]
                rows = [
                    [op(c) for c in item.expressions]
                    for item in node.expressions
                    if isinstance(item, exp.Tuple)
                ]
                self.stats.tuple_membership(columns, rows, post=post)
                return
            family = "membership"
            right = collection(op(x) for x in node.expressions)
            if node.args.get("unnest"):
                right = op(node.args["unnest"])
        elif isinstance(node, (exp.EQ, exp.NEQ, exp.NullSafeEQ, exp.NullSafeNEQ)):
            unequal = isinstance(node, (exp.NEQ, exp.NullSafeNEQ)) ^ negated
            family = "inequality" if unequal else "equality"
            quantifier=node.expression
            if isinstance(quantifier,(exp.Any,exp.All)):
                if (isinstance(quantifier,exp.Any) and isinstance(node,exp.EQ)) or (isinstance(quantifier,exp.All) and isinstance(node,exp.NEQ)):
                    family="membership"
                    right=op(quantifier.this)
        elif isinstance(node, (exp.LT, exp.LTE, exp.GT, exp.GTE)):
            family = "ordering"
        elif isinstance(node, (exp.Like, exp.ILike, exp.RegexpLike, exp.SimilarTo)):
            family = "text"
        elif isinstance(node, exp.Is):
            family = "presence" if isinstance(node.expression, exp.Null) else ("inequality" if negated else "equality")
        elif isinstance(node, exp.Exists):
            family = "existence"
        else:
            family, left, right = "other", op(node), EMPTY
        self.stats.add(family, left, right, post=post)

    def width(self, select, scope):
        sources = scope.selected_sources
        total = 0
        for item in select.expressions:
            if not item.is_star:
                total += 1
                continue
            star = item.this if isinstance(item, exp.Column) else item
            if not isinstance(star, exp.Star) or any(star.args.values()):
                return None
            qualifier = item.table if isinstance(item, exp.Column) else ""
            targets = [qualifier] if qualifier else list(sources)
            if not targets:
                return None
            for name in targets:
                pair = sources.get(name)
                if not pair or not isinstance(pair[1], Scope):
                    return None
                width = self.source_output(pair[1]).width
                if width is None:
                    return None
                total += width
            if not qualifier:
                left_names = None
                first = sources.get(next(iter(sources)))
                if first and isinstance(first[1],Scope):
                    left_names = self.lineage.get(id(first[1]))
                    left_names = set(left_names) if left_names is not None else None
                for j in select.args.get("joins", []):
                    right = sources.get(j.this.alias_or_name)
                    right_names = self.lineage.get(id(right[1])) if right else None
                    if j.args.get("method") == "NATURAL":
                        if left_names is None or right_names is None:
                            return None
                        total -= len(left_names.intersection(right_names))
                    else:
                        total -= len(j.args.get("using") or [])
                    left_names = left_names.union(right_names) if left_names is not None and right_names is not None else None
        return total

    def run(self):
        for scope in self.scopes:
            select = scope.expression
            if isinstance(select, exp.SetOperation):
                children = [self.outputs[id(s)] for s in scope.set_operation_scopes]
                widths = {s.width for s in children}
                if len(widths - {None}) > 1 and not select.args.get("by_name"):
                    raise QueryFeatureError(
                        "SQL : largeurs incompatibles dans une opération ensembliste"
                    )
                width = (
                    next(iter(widths)) if len(widths) == 1 and not select.args.get("by_name") else None
                )
                self.outputs[id(scope)] = Output(width, modes(s.aggregation for s in children))
                continue
            if isinstance(select, exp.Values):
                width = len(select.expressions[0].expressions) if select.expressions else 0
                self.outputs[id(scope)] = Output(width, "detail")
                continue
            if not isinstance(select, exp.Select):
                raise QueryFeatureError(f"Source SQL non prise en charge : {select.key}")
            if not select.expressions:
                raise QueryFeatureError("SQL : projection vide")
            sources = [source for _, source in scope.selected_sources.values()]
            for modifier in ("match", "connect", "laterals", "pivots", "prewhere"):
                if select.args.get(modifier):
                    raise QueryFeatureError(f"SQL : clause hors contrat ({modifier})")
            inherited = "detail"
            if len(sources) == 1 and isinstance(sources[0], Scope):
                inherited = self.source_output(sources[0]).aggregation
            local_mode = _aggregate_mode(select,self.external,self.unknown)
            if local_mode != "detail":
                self.stats.groups[local_mode] += 1
            for j in select.args.get("joins", []):
                if j.args.get("on") is not None:
                    self.condition(j.args["on"], scope)
            for clause in ("where", "having", "qualify"):
                value = select.args.get(clause)
                if value is not None:
                    self.condition(value.this, scope, post=(clause != "where" or inherited != "detail"))
            if all(not item.is_star for item in select.expressions):
                mapping = {}
                for index, item in enumerate(select.expressions):
                    name = (
                        scope.outer_columns[index]
                        if index < len(scope.outer_columns)
                        else item.output_name
                    )
                    if name:
                        mapping[name] = UNKNOWN if name in mapping else self.operand(item, scope)
                self.lineage[id(scope)] = mapping
            elif len(sources) == 1 and len(select.expressions) == 1 and isinstance(sources[0],Scope):
                item = select.expressions[0]
                if item.is_star and not any((item.this if isinstance(item,exp.Column) else item).args.values()):
                    if id(sources[0]) in self.lineage:
                        self.lineage[id(scope)] = dict(self.lineage[id(sources[0])])
            if len(sources)==1 and len(select.expressions)==1:
                item=select.expressions[0]
                if item.is_star and not any((item.this if isinstance(item,exp.Column) else item).args.values()):
                    name=next(iter(scope.selected_sources))
                    # Keep known lineage of named references through a simple star,
                    # including when the total width is unknown without a schema.
                    if not any(isinstance(n,exp.With) and n.args.get("recursive") for n in select.root().walk()):
                        self.star_origin[id(scope)]=name
            self.outputs[id(scope)] = Output(
                self.width(select, scope), local_mode if local_mode != "detail" else inherited
            )
        if not self.scopes:
            raise QueryFeatureError("SQL : requête SELECT attendue")
        return self.stats.report(self.outputs[id(self.scopes[-1])])


def sql_features(query: str, *, dialect: str | None = None) -> dict:
    """Analyze one SQL SELECT, optionally giving a SQLGlot dialect, e.g. 'postgres'."""
    require_text(query)
    try:
        parsed, tokens, spans = parse_sql(query, dialect)
        statements = [
            n
            for n in parsed
            if n is not None and not isinstance(n, exp.Semicolon)
        ]
        if len(statements) != 1:
            raise QueryFeatureError("SQL : une seule requête est attendue")
        tree = statements[0]
        while isinstance(tree, exp.Subquery):
            tree = tree.this
        if not isinstance(tree, (exp.Select, exp.SetOperation)):
            raise QueryFeatureError("SQL : requête de lecture SELECT attendue")
        if any(isinstance(n, (exp.DML, exp.DDL, exp.Into, exp.Lock)) for n in tree.walk()):
            raise QueryFeatureError("SQL : écriture ou verrou explicite hors périmètre")
        normalize_identifiers(tree, dialect=dialect)
        analysis=_SQL(tree)
        first=analysis.run()
        result = resolve_function_roles(first,analysis.unknown,lambda roles:_SQL(tree,roles).run())
        widths = [analysis.outputs[id(s)].width for s in analysis.scopes if isinstance(s.expression, exp.Select)]
        notes = set(result["notes"])
        lengths = sql_pattern_lengths(analysis.scopes, notes=notes)
        return result | sql_counts(tree, tokens, spans, query, widths) | lengths | {"notes": sorted(notes)}
    except QueryFeatureError:
        raise
    except (SqlglotError, ValueError, RecursionError) as exc:
        raise QueryFeatureError(f"SQL : {exc}") from exc
