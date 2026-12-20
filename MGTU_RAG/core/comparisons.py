"""Plan retrieval from the public input only. Never return answers or route by gold topics."""
import re
from itertools import zip_longest
from .storage import norm

_TITLE = r'«([^«»\n]{2,210})»'
_PAIR = re.compile(
    r'(?:на сколько часов отличается самостоятельная работа|сравни (?:часы|объем) самостоятельной работы) '
    r'по (?:курсам )?' + _TITLE + ' и ' + _TITLE, re.I)


def workload_queries(entry):
    # A query containing extra conditions must not lose them to a rewrite.
    if entry.get('given','').strip() or entry.get('as_of','').strip():
        return ()
    text=' '.join(entry['question'].strip().rstrip('?.!').casefold().replace('ё','е').split())
    pair=_PAIR.fullmatch(text)
    if not pair or not all(norm(x) for x in pair.groups()) or norm(pair[1])==norm(pair[2]):
        return ()
    return tuple(f'Сколько часов самостоятельной работы по дисциплине «{x}»?' for x in pair.groups())


def alternate(rankings, k):
    chosen=[]
    for group in zip_longest(*rankings):
        for cid in group:
            if cid is not None and cid not in chosen:
                chosen.append(cid)
                if len(chosen)==k:
                    return chosen
    return chosen
