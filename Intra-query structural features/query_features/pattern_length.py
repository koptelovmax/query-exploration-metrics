"""Static, schema-free connection graph measures."""
from collections import defaultdict
from itertools import product
from sqlglot import exp
from rdflib import Literal, RDF
from rdflib.paths import SequencePath, AlternativePath, InvPath, MulPath, NegatedPath
from rdflib.plugins.sparql.parserutils import CompValue
from pyparsing import ParseResults

KEYS = ('max_pattern_path_length', 'total_pattern_length')


class Connections:
    def __init__(self):
        self.edges = []
        self.unknown = False

    def add(self, a, b, weight=1):
        if weight is None:
            self.unknown = True
        elif weight > 0:
            self.edges.append((a, b, weight))

    def measure(self):
        if self.unknown:
            return None, None
        total = sum(w for _, _, w in self.edges)
        graph = defaultdict(dict)
        for a,b,w in self.edges:
            if a != b:
                graph[a][b] = graph[b][a] = max(graph[a].get(b,0),w)
        # Exact longest simple path, with a linear tree fast path. For large
        # cyclic graphs, never silently approximate: report unknown if budget hit.
        best = 0
        unseen = set(graph)
        budget = 200_000
        while unseen:
            start = next(iter(unseen)); stack=[start]; comp={start}
            while stack:
                for v in graph[stack.pop()]:
                    if v not in comp: comp.add(v); stack.append(v)
            unseen.difference_update(comp)
            if sum(len(graph[v]) for v in comp)==2*(len(comp)-1):
                def far(root):
                    farthest=(0,root); todo=[(root,None,0)]
                    while todo:
                        v,p,d=todo.pop()
                        if d>farthest[0]: farthest=(d,v)
                        todo.extend((u,v,d+w) for u,w in graph[v].items() if u!=p)
                    return farthest
                best=max(best,far(far(start)[1])[0]); continue
            for root in comp:
                todo=[(root,frozenset((root,)),0)]
                while todo:
                    budget-=1
                    if budget<0: return None,total
                    v,seen,d=todo.pop(); best=max(best,d)
                    todo.extend((u,seen|{u},d+w) for u,w in graph[v].items() if u not in seen)
        return best,total


def combine(graphs):
    pairs=[g.measure() for g in graphs]
    return dict(zip(KEYS,(None if any(a is None for a,b in pairs) else max((a for a,b in pairs),default=0),
                          None if any(b is None for a,b in pairs) else sum(b for a,b in pairs))))


SQL_FALLBACK_NOTE = "sql_pattern_length_ambiguous_chain"


def sql_pattern_lengths(scopes, *, notes=None):
    graphs=[]
    for scope in scopes:
        select=scope.expression
        if not isinstance(select,exp.Select): continue
        g=Connections(); graphs.append(g); pairs=set()
        local=set(scope.selected_sources)
        def owner(col):
            if col.table:
                s=scope
                while s is not None:
                    if col.table in s.selected_sources: return (id(s),col.table)
                    s=s.parent if scope.can_be_correlated else None
                return None
            if len(local)==1 and not scope.can_be_correlated:
                return (id(scope),next(iter(local)))
            # Known output columns from derived relations can disambiguate only
            # if every candidate has known output columns (no base schema).
            candidates=[]
            for name,(_,src) in scope.selected_sources.items():
                names=getattr(getattr(src,'expression',None),'named_selects',None)
                if not names or '*' in names: return None
                if col.name in names: candidates.append(name)
            if len(candidates)==1: return (id(scope),candidates[0])
            return None
        def pair(a,b):
            if a!=b: pairs.add(frozenset((a,b)))
        def inspect(node):
            if node is None: return
            if isinstance(node,(exp.And,exp.Or)):
                inspect(node.this);inspect(node.expression);return
            if isinstance(node,(exp.Paren,exp.Not)):
                inspect(node.this);return
            cols=[x for x in node.walk(prune=lambda x:isinstance(x,(exp.Query,exp.Subquery))) if isinstance(x,exp.Column) and not x.is_star]
            owners={owner(c) for c in cols}; unresolved=None in owners;owners.discard(None)
            if len(owners)==2:
                pair(*owners)
                if unresolved and (len(local)>2 or scope.can_be_correlated): g.unknown=True
            elif len(owners)>2:
                # A genuinely n-ary predicate does not specify binary edges.
                g.unknown=True
            elif unresolved and len(cols)>=2 and (len(local)>1 or scope.can_be_correlated):
                g.unknown=True
        previous=[]
        frm=select.args.get('from_')
        if frm is not None: previous.append(frm.this.alias_or_name)
        for j in select.args.get('joins',[]):
            right=j.this.alias_or_name
            if j.args.get('method')=='NATURAL':
                # Natural joins depend on the schemas: even two sources may
                # have no common attribute. Do not infer a connection blindly.
                if len(previous)==1 and previous[0] in local and right in local:
                    def names(alias):
                        src=scope.selected_sources[alias][1]
                        fields=getattr(getattr(src,'expression',None),'named_selects',None)
                        return set(fields) if fields and '*' not in fields else None
                    left_fields,right_fields=names(previous[0]),names(right)
                    if left_fields is None or right_fields is None:g.unknown=True
                    elif left_fields & right_fields:pair((id(scope),previous[0]),(id(scope),right))
                else:g.unknown=True
            elif j.args.get('using'):
                if len(previous)==1 and previous[0] in local and right in local:
                    pair((id(scope),previous[0]),(id(scope),right))
                else:g.unknown=True
            else:inspect(j.args.get('on'))
            previous.append(right)
        where=select.args.get('where')
        if where is not None:inspect(where.this)
        if g.unknown:
            # Replace only the ambiguous block with a chain of local sources.
            # Mixing guessed and known edges would invent cycles and counts.
            g.unknown = False
            sources = [(id(scope), name) for name in scope.selected_sources]
            for a, b in zip(sources, sources[1:]):
                g.add(a, b)
            if notes is not None:
                notes.add(SQL_FALLBACK_NOTE)
        else:
            for a,b in pairs:g.add(a,b)
    return combine(graphs)


def rdf_weight(p):
    if isinstance(p,SequencePath):
        ws=[rdf_weight(x) for x in p.args];return None if None in ws else sum(ws)
    if isinstance(p,AlternativePath):
        ws=[rdf_weight(x) for x in p.args];return None if None in ws else max(ws)
    if isinstance(p,InvPath):return rdf_weight(p.arg)
    if isinstance(p,MulPath):return rdf_weight(p.path) if p.mod=='?' else None
    if isinstance(p,NegatedPath):return 1
    return 1


class _RDFConnections(Connections):
    """Count written edges once, but disallow paths mixing UNION arms."""
    def __init__(self):
        super().__init__()
        self.tags=[]
        self.arities=[]

    def tagged_add(self,a,b,w,tag):
        before=len(self.edges)
        self.add(a,b,w)
        if len(self.edges)>before:self.tags.append(tag)

    def measure(self):
        if self.unknown or not self.arities:return super().measure()
        from math import prod
        total=sum(w for _,_,w in self.edges)
        if prod(self.arities)>256:return None,total
        best=0
        for chosen in product(*(range(n) for n in self.arities)):
            graph=Connections()
            graph.edges=[edge for edge,tag in zip(self.edges,self.tags,strict=True)
                         if all(chosen[i]==arm for i,arm in tag)]
            value,_=graph.measure()
            if value is None:return None,total
            best=max(best,value)
        return best,total


def rdf_pattern_lengths(root):
    graphs=[]
    def fresh():
        g=_RDFConnections();graphs.append(g);return g
    def visit(n,g,tag=()):
        if isinstance(n,(list,tuple,ParseResults)):
            for x in n:visit(x,g,tag)
        elif isinstance(n,CompValue):
            kind=n.name
            if kind=='TriplesBlock':
                for line in n.triples:
                    for i in range(0,len(line),3):
                        s,p,o=line[i:i+3]
                        if p==RDF.type:continue
                        w=rdf_weight(p)
                        if isinstance(o,Literal):
                            # A literal is not an entity endpoint. A compound
                            # path can still traverse preceding intermediate nodes.
                            if w is not None:w=max(0,w-1)
                            o=('literal_endpoint',id(line),i)
                        g.tagged_add(s,o,w,tag)
                return
            if kind=='GroupOrUnionGraphPattern' and len(n.graph)>1:
                uid=len(g.arities);g.arities.append(len(n.graph))
                for i,arm in enumerate(n.graph):visit(arm,g,tag+((uid,i),))
                return
            if kind in {'SubSelect','Builtin_EXISTS','Builtin_NOTEXISTS','MinusGraphPattern','ServiceGraphPattern'}:
                g=fresh();tag=()
            for k,x in n.items():
                if k!='service_string':visit(x,g,tag)
    visit(root,fresh());return combine(graphs)


def cypher_pattern_lengths(root):
    from .cypher import _rule,_children,_one,_name,_unwrap
    graphs=[]
    def fresh():
        g=Connections();graphs.append(g);return g
    def quant(n):
        if n is None:return 1
        if getattr(n,'single',None) is not None:return int(n.single.text)
        if getattr(n,'to',None) is not None:return int(n.to.text)
        text=n.getText()
        if text.startswith('{') and text[1:-1].isdigit():return int(text[1:-1])
        return None
    def pattern(n,g,env):
        kind=_rule(n)
        if kind in {'patternElement','pathPatternNonEmpty'}:
            first=last=None; rel=None; weight=1
            for child in _children(n):
                k=_rule(child)
                if k=='relationshipPattern':
                    rel=child;weight=quant(_one(child,'pathLength'))
                elif k=='quantifier':
                    v=quant(child);weight=None if v is None or weight is None else weight*v
                elif k in {'nodePattern','parenthesizedPath'}:
                    if k=='nodePattern':
                        var=_one(child,'variable');key=('node',child.start.tokenIndex)
                        a=b=env.setdefault(_name(var),key) if var else key
                    else:
                        q=quant(_one(child,'quantifier'))
                        if q!=1:g.unknown=True
                        a,b=pattern(_one(child,'pattern'),g,env)
                    if first is None:first=a
                    if last is not None:
                        if rel is not None:g.add(last,a,weight)
                        elif last!=a:
                            # Adjacent path factors share a boundary; unsupported
                            # alias constraints must not invent an extra edge.
                            g.unknown=True
                    last=b;rel=None
            return first,last
        for child in _children(n):
            if _rule(child) in {'pattern','anonymousPattern','shortestPathPattern','patternElement','pathPatternNonEmpty'}:
                return pattern(child,g,env)
        return None,None
    def project(cl,env):
        items=_one(_one(cl,'returnBody'),'returnItems')
        out=dict(env) if items.getChild(0).getText()=='*' else {}
        for it in _children(items,'returnItem'):
            ex=_one(it,'expression');base=_unwrap(ex);alias=_one(it,'variable')
            if _rule(base)=='variable':
                nm=_name(base)
                out[_name(alias) if alias else nm]=env.get(nm,('node',base.start.tokenIndex))
            elif alias:out[_name(alias)]=('node',alias.start.tokenIndex)
        return out

    def visit(n,g,env,pinned=(),legacy=None):
        k=_rule(n)
        if k=='regularQuery':
            outputs=[]
            for arm in _children(n,'singleQuery'):
                local=dict(env)
                if legacy is not None:
                    head=_children(_children(arm,'clause')[0])[0]
                    local=dict(legacy) if _rule(head)=='withClause' else {}
                outputs.append(visit(arm,fresh(),local,pinned))
            if not outputs:return {}
            return {name: key if all(x.get(name)==key for x in outputs) else ('union',n.start.tokenIndex,name)
                    for name,key in outputs[0].items()}
        if k=='singleQuery':
            imports={name:env[name] for name in pinned if name in env}
            output={}
            for wrapper in _children(n,'clause'):
                cl=_children(wrapper)[0];kind=_rule(cl)
                visit(cl,g,env)
                if kind=='withClause':
                    out=project(cl,env)
                    env.clear();env.update(imports);env.update(out)
                elif kind=='returnClause':
                    output=project(cl,env)
                elif kind=='unwindClause':
                    var=_one(cl,'variable')
                    env[_name(var)]=('node',var.start.tokenIndex)
                elif kind=='callClause':
                    for item in _children(cl,'procedureResultItem'):
                        var=_one(item,'variable') or _one(item,'symbolicNameString')
                        if var is not None:env[_name(var)]=('node',var.start.tokenIndex)
            return output
        if k=='subqueryClause':
            scope=_one(n,'subqueryScope'); inner=_one(n,'regularQuery')
            if scope is None:
                outputs=visit(inner,g,{},legacy=env)
            else:
                names=list(env) if any(c.getText()=='*' for c in scope.getChildren()) else [_name(x) for x in _children(scope,'variable')]
                local={x:env[x] for x in names if x in env}
                outputs=visit(inner,g,local,tuple(local))
            env.update(outputs)
            return
        if k in {'existsExpression','countExpression','collectExpression','patternComprehension','patternExpression','shortestPathExpression'}:
            g=fresh();env=dict(env)
        if k in {'patternElement','pathPatternNonEmpty'}:
            pattern(n,g,env)
            # Visit only embedded expressions, never recount nested path factors.
            def expressions(x):
                for c in _children(x):
                    if _rule(c)=='expression':visit(c,g,env)
                    else:expressions(c)
            expressions(n);return
        for c in _children(n):visit(c,g,env)
    visit(root,fresh(),{});return combine(graphs)
