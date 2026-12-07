"""Contrat v2. Mesure statique des prédicats et liaisons, sans catalogue."""
from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Iterable

class QueryFeatureError(ValueError):
    """Syntaxe invalide, portée invalide ou construct hors périmètre."""

OPERATORS = ("equality","inequality","ordering","membership","text","presence","existence","other")
TYPES = ("text","integer","decimal_float","temporal","boolean")

@dataclass(frozen=True)
class Choice:
    """Une seule liaison par exécution, plusieurs identités statiquement possibles."""
    name: tuple
    options: frozenset = frozenset()
    dynamic_owner: tuple | None = None

@dataclass(frozen=True)
class Operand:
    refs: frozenset = frozenset()
    direct: tuple | Choice | None = None
    kinds: frozenset = frozenset()
    members: frozenset = frozenset()
    unknown_direct: bool = False
    member_directs: frozenset = frozenset()
    member_unknown: bool = False

    @classmethod
    def attribute(cls, key):
        return cls(frozenset([key]),key)

    @classmethod
    def literal(cls, kind):
        return cls(kinds=frozenset([kind])) if kind in TYPES else cls()

EMPTY = Operand()
UNKNOWN = Operand(frozenset([None]),unknown_direct=True)

def expression(parts: Iterable[Operand]) -> Operand:
    return Operand(frozenset().union(*(p.refs for p in parts)))

def collection(parts: Iterable[Operand]) -> Operand:
    items=list(parts)
    return Operand(expression(items).refs,members=frozenset().union(*(p.kinds for p in items)),
                   member_directs=frozenset(v.direct for v in items if v.direct is not None),
                   member_unknown=any(v.unknown_direct for v in items))

def require_text(query):
    if not isinstance(query,str):
        raise TypeError("query doit être une chaîne de caractères")
    if not query.strip():
        raise QueryFeatureError("Requête vide")

def modes(values):
    seen=set(values)
    return next(iter(seen)) if len(seen)==1 else "mixed"

@dataclass
class Output:
    width: int | None
    aggregation: str

@dataclass
class Counts:
    operators: Counter = field(default_factory=Counter)
    post_operators: Counter = field(default_factory=Counter)
    fields: set = field(default_factory=set)
    evidence: dict = field(default_factory=lambda: defaultdict(set))
    possible_types: set = field(default_factory=set)
    groups: Counter = field(default_factory=Counter)
    notes: set = field(default_factory=set)

    def link(self, attr, kinds):
        if attr.direct is not None:
            self.evidence[attr.direct].update(kinds)
        elif attr.unknown_direct:
            self.possible_types.update(kinds)

    def add(self, family, left=EMPTY, right=EMPTY, *, post=False):
        if post:
            self.post_operators[family]+=1
            return
        self.operators[family]+=1
        self.fields.update(left.refs | right.refs)
        if family in {"equality","inequality","ordering","text","membership"}:
            self.link(left, right.members if family=="membership" else right.kinds)
            self.link(right,left.kinds)
            if family=="membership" and left.kinds:
                for key in right.member_directs:
                    self.evidence[key].update(left.kinds)
                if right.member_unknown:
                    self.possible_types.update(left.kinds)

    def tuple_membership(self, columns, rows, *, post=False, partial=False):
        cells=[v for row in rows for v in row]
        self.add("other" if partial else "membership",expression(columns),expression(cells),post=post)
        if not post:
            for row in rows:
                for col,cell in zip(columns,row):
                    self.link(col,cell.kinds)
                    self.link(cell,col.kinds)

    def sizes(self):
        """Cardinalités communes aux affectations compatibles. Cas ordinaire O(|F|)."""
        concrete=self.fields-{None}
        unknown=None in self.fields
        choices=[c for c in concrete if isinstance(c,Choice)]
        def options(key):
            if key.dynamic_owner is None:
                return key.options
            owner=key.dynamic_owner
            fixed={k for k in concrete if isinstance(k,tuple) and k[:-1]==owner and isinstance(k[-1],tuple)}
            # Les clés statiquement inconnues peuvent coïncider ou être distinctes.
            return fixed | {("dynamic",c.name) for c in choices if c.dynamic_owner==owner}
        opts=[options(k) for k in choices]
        count=math.prod(map(len,opts))
        def vector(mapping):
            resolved=defaultdict(set)
            for key in concrete:
                resolved[mapping.get(key,key)].update(self.evidence.get(key,()))
            kinds=Counter(t for ts in resolved.values() for t in ts)
            return (len(resolved), *(kinds[t] for t in TYPES), len(kinds),sum(not ts for ts in resolved.values()))
        if not choices:
            result=list(vector({}))
        elif 0<count<=4096:
            answers={vector(dict(zip(choices,assignment))) for assignment in itertools.product(*opts)}
            result=[next(iter(s)) if len(s)==1 else None for s in map(set,zip(*answers))]
            if any(v is None for v in result):
                self.notes.add("ambiguous_value_identity")
        else:
            self.notes.add("identity_enumeration_limit")
            active=set().union(*self.evidence.values())
            result=[None,*[None if t in active else 0 for t in TYPES],len(active),None]
        if unknown:
            result[0]=result[-1]=None
            definite=set().union(*self.evidence.values())
            if self.possible_types-definite:
                result[-2]=None
            for i,t in enumerate(TYPES,1):
                if t in self.possible_types:
                    result[i]=None
            self.notes.add("unresolved_filter_attribute")
        return result

    def report(self,output):
        sizes=self.sizes()
        if output.width is None and "ask_non_tabular" not in self.notes:
            self.notes.add("projection_width_unavailable")
        return {"filter_count":self.operators.total(),"post_filter_count":self.post_operators.total(),
                "filter_operators":{k:self.operators[k] for k in OPERATORS},
                "post_filter_operators":{k:self.post_operators[k] for k in OPERATORS},
                "filtered_attribute_count":sizes[0],"filtered_attributes_by_literal_type":dict(zip(TYPES,sizes[1:6])),
                "observed_literal_type_count":sizes[-2],"filtered_attributes_without_literal_type":sizes[-1],
                "projection_width":output.width,"aggregation":output.aggregation,
                "aggregation_blocks":{k:self.groups[k] for k in ("global","grouped")},"notes":sorted(self.notes)}

def resolve_function_roles(first, names, replay):
    """Ne suppose pas qu’une fonction externe est scalaire. Partage l’AST analysé."""
    if not names:
        return first
    names=sorted(names)
    if len(names)>4:
        raise QueryFeatureError("Rôle scalaire/agrégat externe : catalogue requis pour " + ", ".join(names))
    variants=[first]
    for size in range(1,len(names)+1):
        for selected in itertools.combinations(names,size):
            try:
                variants.append(replay(frozenset(selected)))
            except QueryFeatureError:
                # This classification would make the written scope invalid.
                continue
    def consensus(values):
        if isinstance(values[0],dict):
            return {k:consensus([v[k] for v in values]) for k in values[0]}
        return values[0] if all(v==values[0] for v in values) else None
    result={k:consensus([v[k] for v in variants]) for k in first if k!='notes'}
    notes=set().union(*(r['notes'] for r in variants))
    notes.update('external_function_role:'+n for n in names)
    result['notes']=sorted(notes)
    return result
