"""Diagnostic of required fragment IDs. Gold is compared only AFTER retrieval and packing."""
from collections import Counter, defaultdict
from statistics import mean
import json
from . import storage as st

FLAGS = ('hit5','all5','recall5','mrr5','all_candidates','all_selected','all_context')
STAGES = ('candidate_gap','ranking_gap','packing_gap','complete','missing_trace')


def observe(qid, question, result, verdict=None):
    if not result or question.get('action') not in ('ответ', 'план') or not question.get('evidence'):
        return None
    gold = {e['id'] for e in question['evidence']}
    traces = result.get('retrieval', [])
    candidates = {cid for t in traces for kind in ('lex','dense') for cid in t.get(kind, [])}
    top = result['top5'][:5]
    first = next((i for i, cid in enumerate(top, 1) if cid in gold), None)
    packed = set(result['context'])
    chosen = set(result.get('selected', []))
    if gold <= packed:
        stage = 'complete'
    elif not traces or 'selected' not in result:
        stage = 'missing_trace'
    elif not gold <= candidates:
        stage = 'candidate_gap'
    elif not gold <= chosen:
        stage = 'ranking_gap'
    else:
        stage = 'packing_gap'
    return dict(id=qid, kind=question.get('question_type', question['topic']), topic=question['topic'],
                evidence_n=len(gold), hit5=int(bool(first)), all5=int(gold <= set(top)),
                recall5=len(gold.intersection(top))/len(gold), mrr5=1/first if first else 0,
                all_candidates=int(gold <= candidates), all_selected=int(gold <= chosen),
                all_context=int(gold <= packed), stage=stage, verdict=verdict,
                routes=[r['id'] for r in result.get('routes', [])],
                searches=len(traces), split_query=any("operand" in t for t in traces), missing_candidates=sorted(gold-candidates),
                missing_selected=sorted(gold-chosen), missing_context=sorted(gold-packed),
                top5=top, selected=result.get('selected'), context=result['context'])


def totals(rows):
    full = [v for v in rows if v['all_context'] and v.get('verdict') in ('верно','ошибка')]
    incomplete = [v for v in rows if not v['all_context'] and v.get('verdict') in ('верно','ошибка')]
    return dict(n=len(rows), split_queries=sum(bool(v.get("split_query")) for v in rows), **{k:round(mean(r[k] for r in rows),6) if rows else None for k in FLAGS},
                **{k:sum(r['stage']==k for r in rows) for k in STAGES},
                graded_complete=len(full), wrong_with_all_evidence=sum(v['verdict']=='ошибка' for v in full),
                graded_incomplete=len(incomplete), wrong_with_missing_evidence=sum(v['verdict']=='ошибка' for v in incomplete))


def report(rows, n):
    def group(key):
        groups=defaultdict(list)
        for row in rows:
            groups[row[key]].append(row)
        return {k:totals(items) for k,items in sorted(groups.items())}
    return dict(selected_questions=n, excluded=n-len(rows), total=totals(rows),
                multi_evidence=totals([r for r in rows if r['evidence_n']>1]),
                by_type=group('kind'), by_topic=group('topic'),
                rules_used=dict(Counter(k for r in rows for k in r['routes'])), details=rows)


def train_report(db, rid, rows):
    run=st.rget(db,rid)
    st.check(run['scope']=='dev' and not st.get(db,'sealed'),'Диагностика только для train до фиксации test')
    cases=[]
    for row in rows:
        result=st.one(db,"SELECT data FROM results WHERE run=? AND qid=? AND err=''",rid,row['id'])
        case=observe(row['id'],dict(row,action=row['target']),json.loads(result) if result else None,
                     row['grade'].get('verdict'))
        if case is not None:
            cases.append(case)
    return dict(run=rid, snapshot=run['config']['snapshot'], split='train', **report(cases,len(rows)))
