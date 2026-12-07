"""Static Cypher 5 visitor using the Neo4j grammar shipped with this package."""

from __future__ import annotations

from dataclasses import dataclass
from antlr4 import CommonTokenStream, InputStream, ParserRuleContext
from antlr4.error.ErrorListener import ErrorListener

from ._grammar.Cypher5Lexer import Cypher5Lexer
from ._grammar.Cypher5Parser import Cypher5Parser
from .pattern_length import cypher_pattern_lengths
from .structure import cypher_counts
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

_AGG = {
    "avg",
    "collect",
    "count",
    "max",
    "min",
    "percentilecont",
    "percentiledisc",
    "stdev",
    "stdevp",
    "sum",
}
_TIME = {"date", "time", "datetime", "localtime", "localdatetime", "duration"}
_WRAPPERS = {"expression", *(f"expression{i}" for i in range(1, 12)), "functionArgument"}
_INNER = {"existsExpression", "countExpression", "collectExpression"}


def _rule(n):
    return Cypher5Parser.ruleNames[n.getRuleIndex()]


def _children(n, kind=None):
    return [
        c
        for c in n.getChildren()
        if isinstance(c, ParserRuleContext) and (kind is None or _rule(c) == kind)
    ]


def _one(n, kind):
    return next((c for c in _children(n, kind)), None)


def _walk(n, stop=()):
    yield n
    if _rule(n) not in stop:
        for child in _children(n):
            yield from _walk(child, stop)


def _unwrap(n):
    while True:
        kind = _rule(n)
        if kind == "parenthesizedExpression":
            n = _one(n, "expression")
        elif (
            kind in _WRAPPERS and n.getChildCount() == 1 and isinstance(n.getChild(0), ParserRuleContext)
        ):
            n = n.getChild(0)
        else:
            return n


def _name(n):
    s = n.getText()
    return s[1:-1].replace("``", "`") if s.startswith("`") else s


@dataclass(frozen=True)
class _Binding:
    value: Operand = EMPTY
    owner: tuple | None = None
    map_fields: tuple | None = None


_SCALAR=set("""abs acos all any asin atan atan2 ceil ceiling char_length character_length
coalesce coll.distinct coll.flatten coll.indexof coll.insert coll.max coll.min coll.remove
coll.sort cos cot date date.realtime date.statement date.transaction date.truncate
datetime datetime.fromepoch datetime.fromepochmillis datetime.realtime datetime.statement
datetime.transaction datetime.truncate degrees duration duration.between duration.indays
duration.inmonths duration.inseconds e elementid endnode exists exp floor graph.byname
haversin head id isempty isshortest keys labels last left length linenumber localdatetime
localdatetime.realtime localdatetime.statement localdatetime.transaction localdatetime.truncate
localtime localtime.realtime localtime.statement localtime.transaction localtime.truncate log
log10 lower ltrim nodes normalize nullif pi point point.distance point.withinbbox properties
radians rand randomuuid range reduce relationships replace reverse right round rtrim
sign shortestpath singleshortestpath sin size split sqrt startnode substring tail tan
time time.realtime time.statement time.transaction time.truncate timestamp toboolean
tobooleanlist tobooleanornull tofloat tofloatlist tofloatornull tointeger tointegerlist
tointegerornull tolower tostring tostringlist tostringornull toupper trim type upper
valuetype vector.similarity.cosine vector.similarity.euclidean withinbbox distance
allshortestpaths""".split())

def _aggregate(n,external,unknown):
    for t in _walk(n, stop=_INNER):
        if _rule(t) == "countStar":
            return True
        if _rule(t) == "functionInvocation":
            name=_one(t,"functionName").getText().casefold()
            if name in _AGG:
                return True
            if name not in _SCALAR:
                unknown.add(name)
                if name in external:
                    return True
    return False


def _constant_map(node):
    m=_unwrap(node)
    if _rule(m)!="map":
        if _rule(m)!="literal" or _one(m,"map") is None:
            return False
        m=_one(m,"map")
    values=_children(m,"expression")
    return bool(values) and all(_rule(_unwrap(x))=="literal" for x in values)

def _value(n, env):
    if n is None:
        return EMPTY
    n = _unwrap(n)
    kind = _rule(n)
    if kind == "variable":
        name = _name(n)
        if name not in env:
            raise QueryFeatureError(f"Cypher : variable hors portée {name}")
        return env[name].value
    if kind == "expression2":
        base = _unwrap(_one(n, "expression1"))
        postfix = _children(n, "postFix")
        if _rule(base) == "variable":
            name = _name(base)
            if name not in env:
                raise QueryFeatureError(f"Cypher : variable hors portée {name}")
            binding = env[name]
            owner = binding.owner
            keys = []
            for pos, p in enumerate(postfix):
                prop = _one(p, "property")
                if prop:
                    keys.append(_name(_one(prop, "propertyKeyName")))
                elif _one(p, "labelExpression"):
                    continue
                else:
                    index = _one(p,"expression")
                    if index is None or p.getChildCount()!=3:
                        return expression([binding.value,*[_value(x,env) for x in _children(p,"expression")]])
                    token = _unwrap(index)
                    string = _one(token,"stringLiteral") if _rule(token)=="literal" else None
                    if string is not None and chr(92) not in string.getText():
                        keys.append(string.getText()[1:-1])
                        continue
                    # Indexing a sequence is a transformation; dynamic property access on
                    # a matched entity is one value slot with an unresolved property name.
                    if owner is None or keys or pos != len(postfix)-1:
                        return expression([binding.value,_value(index,env)])
                    slot = Choice((owner,token.getText()),dynamic_owner=owner)
                    return Operand(frozenset([slot]) | _value(index,env).refs,slot)
            if keys:
                if binding.map_fields is not None:
                    first=dict(binding.map_fields).get(keys[0],EMPTY)
                    if len(keys)==1:
                        return first
                    if isinstance(first.direct,tuple) and isinstance(first.direct[-1],tuple):
                        return Operand.attribute((*first.direct[:-1], first.direct[-1]+tuple(keys[1:])))
                    return expression([first])
                if owner is None:
                    if isinstance(binding.value.direct,tuple) and isinstance(binding.value.direct[-1],tuple):
                        ref=binding.value.direct
                        return Operand.attribute((*ref[:-1], ref[-1]+tuple(keys)))
                    if binding.value.direct is not None:
                        owner=("projection",binding.value.direct)
                    elif not binding.value.refs:
                        return EMPTY
                    else:
                        return expression([binding.value])
                return Operand.attribute((*owner,tuple(keys)))
            return expression([binding.value])
        return expression(_value(c, env) for c in _children(n))
    if kind == "literal":
        literal_map=_one(n,"map")
        if literal_map is not None:
            return expression(_value(x,env) for x in _children(literal_map,"expression"))
        if _one(n, "numberLiteral"):
            num = _one(n, "numberLiteral")
            t = num.stop.type
            return Operand.literal("decimal_float" if t == Cypher5Lexer.DECIMAL_DOUBLE else "integer")
        if _one(n, "stringLiteral"):
            return Operand.literal("text")
        if n.getText().lower() in {"true", "false"}:
            return Operand.literal("boolean")
        return EMPTY
    if kind == "expression3" and n.getChild(0).getText() in ("-", "+"):
        o = _value(_children(n)[0], env)
        return Operand(o.refs, kinds=o.kinds)
    if kind == "listLiteral":
        return collection(_value(c, env) for c in _children(n, "expression"))
    if kind in {"listComprehension","listItemsPredicate","reduceExpression"}:
        vars_=_children(n,"variable")
        exps=_children(n,"expression")
        split=2 if kind=="reduceExpression" else 1
        source=[_value(v,env) for v in exps[:split]]
        inner=dict(env)
        for v in vars_:
            owner=("local",v.start.tokenIndex)
            inner[_name(v)]=_Binding(Operand.attribute((*owner,"value")),owner)
        # Local iteration values do not add external data slots.
        value=expression(_value(v,inner) for v in exps[split:])
        outer_refs=frozenset(k for k in value.refs if not (isinstance(k,tuple) and k[:1]==("local",)))
        return expression([*source,Operand(outer_refs)])
    if kind=="patternComprehension":
        # The inner MATCH produces a collection. Only explicitly captured inputs
        # contribute to the enclosing computed operand.
        return expression(env[_name(v)].value for v in _walk(n) if _rule(v)=="variable" and _name(v) in env)
    if kind == "functionInvocation":
        name = _one(n, "functionName").getText().lower()
        args = [_value(c, env) for c in _children(n, "functionArgument")]
        if name in _TIME and len(args) == 1 and (args[0].kinds or _constant_map(_one(n,"functionArgument"))):
            return Operand.literal("temporal")
        return expression(args)
    if kind in _INNER or kind in {"parameter", "symbolicNameString", "propertyKeyName"}:
        return EMPTY
    return expression(_value(c, env) for c in _children(n))


class _Errors(ErrorListener):
    def syntaxError(self, recognizer, offendingSymbol, line, column, msg, e):
        raise QueryFeatureError(f"Cypher, ligne {line}, colonne {column + 1} : {msg}")


class _Cypher:
    def __init__(self,external=frozenset()):
        self.widths = {}
        self.external=external
        self.unknown=set()
        self.stats = Counts()

    def condition(self, n, env, post=False, negated=False):
        n = _unwrap(n)
        kind = _rule(n)
        children = _children(n)
        if kind in {"expression", "expression10", "expression11"}:
            for child in children:
                self.condition(child, env, post, negated)
        elif kind == "expression9":
            flips = sum(n.getChild(i).getText().upper() == "NOT" for i in range(n.getChildCount() - 1))
            self.condition(children[0], env, post, negated ^ bool(flips % 2))
        elif kind == "expression8":
            for i, (left, right) in enumerate(zip(children, children[1:])):
                sign = n.getChild(2 * i + 1).getText()
                family = "ordering"
                if sign in {"=", "<>", "!="}:
                    family = "inequality" if ((sign != "=") ^ negated) else "equality"
                self.stats.add(family, _value(left, env), _value(right, env), post=post)
        elif kind == "expression7":
            left, comparison = children
            token = comparison.getChild(0).getText().upper()
            if token == "IN":
                family = "membership"
            elif token in {"=~", "CONTAINS", "STARTS", "ENDS"}:
                family = "text"
            elif comparison.getChild(comparison.getChildCount() - 1).getText().upper() == "NULL":
                family = "presence"
            else:
                family = "other"
            right = _one(comparison, "expression6")
            self.stats.add(family, _value(left, env), _value(right, env), post=post)
        elif kind == "functionInvocation" and _one(n, "functionName").getText().lower() == "exists":
            argument=_one(n,"functionArgument")
            if _rule(_unwrap(argument))=="patternExpression":
                self.stats.add("existence",post=post)
            else:
                self.stats.add("presence", _value(argument, env), post=post)
        elif kind in {"existsExpression", "patternExpression"}:
            self.stats.add("existence", post=post)
        else:
            self.stats.add("other", _value(n, env), post=post)

    def pattern(self, root, env):
        # Pattern variables are visible throughout this pattern and in its WHERE.
        nodes = [
            n
            for n in _walk(root, stop={"expression", "properties"})
            if _rule(n) in {"nodePattern", "relationshipPattern", "pattern", "parenthesizedPath"}
        ]
        for n in nodes:
            var = _one(n, "variable")
            if var:
                owner=("binding",var.start.tokenIndex)
                env.setdefault(_name(var), _Binding(Operand.attribute((*owner,"entity")),owner))
        for n in nodes:
            var = _one(n, "variable")
            owner = env[_name(var)].owner if var else ("anonymous", n.start.tokenIndex)
            if owner is None and var:
                owner = ("var", _name(var))
            props = _one(n, "properties")
            if props:
                literal_map = _one(props, "map")
                if not literal_map:
                    raise QueryFeatureError("Cypher : le nombre de clés du motif paramétré est inconnu")
                for k, val in zip(
                    _children(literal_map, "propertyKeyName"), _children(literal_map, "expression")
                ):
                    self.stats.add(
                        "equality", Operand.attribute((*owner, (_name(k),))), _value(val, env)
                    )
            pred = _one(n, "expression")
            if pred:
                self.condition(pred, env)

    def embedded(self, root, env):
        for sub in _walk(root, stop=_INNER | {"subqueryClause","patternExpression","patternComprehension"}):
            if _rule(sub)=="patternExpression":
                self.pattern(sub,dict(env))
                continue
            if _rule(sub) not in _INNER:
                continue
            regular = _one(sub, "regularQuery")
            if regular:
                self.regular(regular, env, require_return=False)
            else:
                pats = _one(sub, "patternList")
                inside = dict(env)
                self.pattern(pats, inside)
                wh = _one(sub, "whereClause")
                if wh:
                    self.condition(_one(wh, "expression"), inside)
                for child in _children(sub):
                    self.embedded(child, inside)

    def project(self, clause, env, dynamic, prior):
        body = _one(clause, "returnBody")
        items = _one(body, "returnItems")
        star = items.getChild(0).getText() == "*"
        out = dict(env) if star else {}
        aggregate = False
        key = star and bool(env)
        for item in _children(items, "returnItem"):
            expr = _one(item, "expression")
            alias = _one(item, "variable")
            base = _unwrap(expr)
            name = (
                _name(alias) if alias else (_name(base) if _rule(base) == "variable" else expr.getText())
            )
            if name in out:
                raise QueryFeatureError(f"Cypher : sortie dupliquée {name}")
            binding = env.get(_name(base)) if _rule(base) == "variable" else None
            literal_map=base if _rule(base)=="map" else (_one(base,"map") if _rule(base)=="literal" else None)
            map_fields=None
            if literal_map is not None:
                map_fields=tuple((_name(k),_value(x,env)) for k,x in zip(_children(literal_map,"propertyKeyName"),_children(literal_map,"expression")))
            out[name] = binding or _Binding(_value(expr, env),map_fields=map_fields)
            if _aggregate(expr,self.external,self.unknown):
                aggregate = True
            elif any(_rule(c) == "variable" for c in _walk(expr, stop=_INNER)):
                key = True
        mode = prior
        if aggregate:
            mode = "grouped" if key else "global"
            self.stats.groups[mode] += 1
        self.widths[clause.start.tokenIndex] = None if star and dynamic else len(out)
        return out, star and dynamic, mode

    def branch(self, single, initial, require_return, imports):
        env = dict(initial)
        dynamic = False
        mode = "detail"
        result = None
        for wrapper in _children(single, "clause"):
            clause = _children(wrapper)[0]
            kind = _rule(clause)
            if result is not None and kind != "orderBySkipLimitClause":
                raise QueryFeatureError("Cypher : clause après RETURN")
            if kind == "matchClause":
                mode = "detail"
                self.pattern(_one(clause, "patternList"), env)
                self.embedded(clause, env)
                wh = _one(clause, "whereClause")
                if wh:
                    self.condition(_one(wh, "expression"), env)
            elif kind in {"withClause", "returnClause"}:
                self.embedded(clause, env)
                old = env
                blocks_before=sum(self.stats.groups.values())
                env, dynamic, mode = self.project(clause, env, dynamic, mode)
                wh = _one(clause, "whereClause")
                if wh:
                    body=_one(clause,"returnBody")
                    restricted=(sum(self.stats.groups.values())>blocks_before or body.getChild(0).getText().upper()=="DISTINCT")
                    active=({n:initial[n] for n in imports} | env) if restricted else (old | env)
                    self.condition(_one(wh, "expression"),active, post=(mode != "detail"))
                if kind=="withClause":
                    for name in imports:
                        env.setdefault(name,initial[name])
                if kind == "returnClause":
                    if not env and not dynamic:
                        raise QueryFeatureError("Cypher : RETURN * sans variable en portée")
                    result = Output(None if dynamic else len(env), mode)
            elif kind == "unwindClause":
                self.embedded(clause, env)
                var = _one(clause, "variable")
                owner=("unwind",var.start.tokenIndex)
                env[_name(var)] = _Binding(Operand.attribute((*owner,"value")))
                mode = "detail"
            elif kind == "subqueryClause":
                scope = _one(clause, "subqueryScope")
                inner_query=_one(clause,"regularQuery")
                imported={}
                if scope is not None:
                    requested=list(env) if "*" in [t.getText() for t in scope.getChildren()] else [_name(v) for v in _children(scope,"variable")]
                    for name in requested:
                        if name not in env:
                            raise QueryFeatureError(f"Cypher : import hors portée {name}")
                        imported[name]=env[name]
                out, exported = self.regular(inner_query, imported, imports=tuple(imported),
                                             legacy_caller=env if scope is None else None)
                if not env:
                    mode = out.aggregation
                else:
                    mode = "detail"
                env.update(exported)
                dynamic |= out.width is None
            elif kind == "callClause":
                self.stats.notes.add("procedure_signature_unchecked")
                self.embedded(clause, env)
                for item in _children(clause, "procedureResultItem"):
                    name = _one(item, "variable") or _one(item, "symbolicNameString")
                    owner=("yield",name.start.tokenIndex)
                    env[_name(name)] = _Binding(Operand.attribute((*owner,"value")))
                if any(token.getText() == "*" for token in clause.getChildren()):
                    raise QueryFeatureError("Cypher : YIELD * réservé à un CALL autonome")
                wh = _one(clause, "whereClause")
                if wh:
                    self.condition(_one(wh, "expression"), env)
                mode = "detail"
            elif kind in {"useClause", "orderBySkipLimitClause"}:
                self.embedded(clause, env)
            else:
                raise QueryFeatureError(f"Cypher : clause hors périmètre ({kind})")
        if result is None and require_return:
            raise QueryFeatureError("Cypher : RETURN final attendu")
        return result or Output(None, mode), env

    def regular(self, regular, env, require_return=True, imports=(), legacy_caller=None):
        branches=[]
        for arm in _children(regular,"singleQuery"):
            local=env
            if legacy_caller is not None:
                local={}
                head=_children(_children(arm,"clause")[0])[0]
                if _rule(head)=="withClause":
                    items=_one(_one(head,"returnBody"),"returnItems")
                    if any(t.getText()=="*" for t in items.getChildren()):
                        local=dict(legacy_caller)
                    else:
                        local={_name(v):legacy_caller[_name(v)] for v in _walk(items)
                               if _rule(v)=="variable" and _name(v) in legacy_caller}
            branches.append(self.branch(arm,local,require_return,imports))
        output, first = branches[0]
        for other, mapping in branches[1:]:
            if output.width is not None and other.width is not None and set(mapping) != set(first):
                raise QueryFeatureError("Cypher : sorties incompatibles pour UNION")
        width = output.width if all(b.width is not None for b, _ in branches) else None
        exported = {
            name: value if all(m.get(name) == value for _, m in branches) else _Binding(Operand.attribute(("union",regular.start.tokenIndex,name)))
            for name, value in first.items()
        }
        return Output(width, modes(b.aggregation for b, _ in branches)), exported


def cypher_features(query: str) -> dict:
    """Analyze one read-only Cypher 5 statement with an explicit RETURN."""
    require_text(query)
    try:
        errors = _Errors()
        lexer = Cypher5Lexer(InputStream(query))
        lexer.removeErrorListeners()
        lexer.addErrorListener(errors)
        parser = Cypher5Parser(CommonTokenStream(lexer))
        parser.removeErrorListeners()
        parser.addErrorListener(errors)
        tree = parser.statements()
        statements = _children(tree, "statement")
        if len(statements) != 1 or (regular := _one(statements[0], "regularQuery")) is None:
            raise QueryFeatureError("Cypher : une seule requête de lecture est attendue")
        analysis = _Cypher()
        out, _ = analysis.regular(regular, {})
        first=analysis.stats.report(out)
        def replay(roles):
            another=_Cypher(roles)
            result,_=another.regular(regular,{})
            return another.stats.report(result)
        return resolve_function_roles(first,analysis.unknown,replay) | cypher_counts(regular, analysis.widths.values()) | cypher_pattern_lengths(regular)
    except RecursionError as exc:
        raise QueryFeatureError("Cypher : profondeur trop importante") from exc
