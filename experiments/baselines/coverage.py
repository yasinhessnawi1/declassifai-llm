"""Coverage of the taxonomy by an engine, and recall over the whole taxonomy (unsupported types counted as misses)."""

import mapping
from common import load_gold


def gold_counts(gold_name, ids=None):
    """Distinct gold strings per document and type, summed per 59-type: {type: n}."""
    c = {}
    for d in load_gold(gold_name, ids=ids):
        for t, spans in d["output"].items():
            c[t] = c.get(t, 0) + len(set(spans))
    return c


def scope(engine, comparable, gold_name, ids=None):
    """(n_types, share_of_gold_spans, total_gold_spans) for the groups an engine is scored on."""
    g = mapping.engine_groups(engine)
    cnt = gold_counts(gold_name, ids)
    types = [t for n in comparable for t in g[n]["types"]]
    total = sum(cnt.values())
    return len(types), (sum(cnt.get(t, 0) for t in types) / total if total else 0.0), total


def header(engine, comparable, gold_name, ids=None):
    n, share, _ = scope(engine, comparable, gold_name, ids)
    return f"scored on {n} of 59 types, {100 * share:.0f} % of gold spans"


def whole_recall(res, engine, comparable, gold_name, ids=None):
    """(exact recall, lenient recall) over all gold spans, unsupported types counted as misses.
    res = scorer result on the supported groups only."""
    _, _, total = scope(engine, comparable, gold_name, ids)
    a = res["per_tier"]["ALL"]
    sup = a["support"]
    return a["exact"][1] * sup / total, a["lenient"][1] * sup / total
