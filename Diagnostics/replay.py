"""Read-only MGPT 4.x TRAIN trace diagnostics and first-stage RRF simulations.
No model imports. No HTTP, no user text in the output, no access to val/test rows.
"""
from pathlib import Path
from collections import Counter, defaultdict
from contextlib import closing
import argparse, json, sqlite3, math, statistics

def readonly(path):
    conn=sqlite3.connect(path.resolve(strict=True).as_uri()+'?mode=ro',uri=True)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA trusted_schema=OFF")
    conn.execute("BEGIN")
    return conn

def train(db,run):
    sql="SELECT id,config,ids FROM runs WHERE scope='dev'"
    row=db.execute(sql+' AND id=?',(run,)).fetchone() if run else db.execute(sql+' ORDER BY rowid DESC LIMIT 1').fetchone()
    if not row:raise ValueError('Нужен существующий train-прогон MGPT 4.x.')
    rid,cfg,ids=row[0],json.loads(row[1]),json.loads(row[2])
    if not ids:raise ValueError('В прогоне нет вопросов.')
    snapshot=json.loads(db.execute("SELECT v FROM meta WHERE k='snapshot'").fetchone()[0])
    if cfg.get('snapshot')!=snapshot:raise ValueError('Снимок прогона и документов не совпадает.')
    return rid,cfg,ids

def entries(db,rid,ids):
    for qid in ids:
        q=db.execute("SELECT body,family FROM questions WHERE id=? AND split='dev' AND state='accepted'", (qid,)).fetchone()
        if not q:raise ValueError('Найден посторонний ID. Проверьте разделение данных.')
        result=db.execute("SELECT data,err FROM results WHERE run=? AND qid=? ORDER BY seq DESC LIMIT 1",(rid,qid)).fetchone()
        data=json.loads(result[0]) if result and not result[1] else {}
        review=db.execute("SELECT body FROM decisions WHERE run=? AND qid=?",(rid,qid)).fetchone()
        if review:grade=json.loads(review[0])
        else:
            votes=[json.loads(r[0]) for r in db.execute("SELECT body FROM votes WHERE run=? AND qid=? AND kind='judge'",(rid,qid))]
            keys=('verdict','cause','hallucination','critical_error','correctness','supported')
            grade={} if not votes else votes[0] if len({tuple(v.get(k) for k in keys) for v in votes})==1 else {'verdict':'спорно'}
        yield qid,json.loads(q[0]),q[1],data,grade,('technical' if result else 'pending')

def mix(lex,dense,wl,wd,k):
    total=defaultdict(float)
    for ids,w in ((lex,wl),(dense,wd)):
        if not w:continue
        for position,key in enumerate(ids,1):total[key]+=w/(k+position)
    return sorted(total,key=lambda key:(-total[key],key))

def analyze(path,run=None):
    with closing(readonly(path)) as db:
        rid,cfg,ids=train(db,run)
        counts=Counter(requested=len(ids));timings=[]; families=set()
        by_topic=defaultdict(Counter);by_type=defaultdict(Counter)
        grid=defaultdict(Counter);probes=defaultdict(list)
        for qid,q,family,data,grade,missing in entries(db,rid,ids):
            topic=str((q.get('metadata') or {}).get('topic_id') or q.get('topic','?'))
            typ=q.get('question_type','?')
            def tick(key):
                for counter in (counts,by_topic[topic],by_type[typ]):counter[key]+=1
            if not data:
                tick(missing);continue
            families.add(family);tick('answered')
            if isinstance(data.get('seconds'),(int,float)):timings.append(data['seconds'])
            known=grade.get('verdict','ungraded')
            tick({'ошибка':'wrong','верно':'correct','спорно':'disputed'}.get(known,'ungraded'))
            if grade.get('critical_error'):tick('critical')
            if grade.get('hallucination'):tick('hallucination')
            if data.get('invalid_refs'):tick('invalid_citation_ids')
            if data.get('action')!=q['action']:tick('action_mismatch')
            if q['action'] not in ('план','ответ'):
                tick('other_action_cases')
                if q['action']=='уточнение':tick('clarification_needed')
                if q['action'] in ('уточнение','отказ','вне темы') and data.get('action') in ('ответ','план'):
                    tick('unexpected_full_answer')
                continue
            gold={r['id'] for r in q.get('evidence',[])}
            if not gold:tick('missing_labels');continue
            tick('full_questions')
            traces=data.get('retrieval',[])
            final=set(data.get('context',[]))
            top=set(data.get('top5',[]))
            if top&gold:tick('any5')
            if gold<=top:tick('all5')
            if gold<=final:tick('all_packed')
            if len(traces)>1:tick('multi_search')
            pair=any('operand' in tr for tr in traces)
            if pair:tick('split_comparison')
            if gold<=final:
                stage='context_complete'
                if known=='ошибка':tick('wrong_with_all_evidence')
            elif not traces:stage='missing_trace'
            else:
                union={k for tr in traces for field in ('lex','dense') for k in tr.get(field,[])}
                pre=set(data.get('selected',traces[0].get('reranked',[])[:cfg['tuning']['context_k']]))
                if not gold<=union:stage='candidate_gap'
                elif len(traces)>1 and 'selected' not in data:stage='multi_search_drop'
                elif not gold<=pre:stage='ranking_gap'
                else:stage='packing_gap'
            tick(stage)
            if len(probes[stage])<8:probes[stage].append(qid)
            if not traces or pair:continue
            lex,dense=traces[0].get('lex',[]),traces[0].get('dense',[])
            if not (cfg.get('embedding') and cfg['tuning']['dense_k'] and cfg['tuning']['lex_k']
                    and cfg['tuning']['lex_weight'] and cfg['tuning']['dense_weight']):continue
            for wl,wd,k in [(1,0,60),(0,1,60)]+[(l,d,k) for k in [10,60] for l,d in [(2,1),(1,1),(1,2)]]:
                first=mix(lex,dense,wl,wd,k)[:5]
                stats=grid[f'lex{wl}_dense{wd}_k{k}']
                stats['n']+=1;stats['all5']+=int(gold<=set(first))
                stats['any5']+=int(bool(gold&set(first)))
        if timings:
            timings.sort()
            perf={'mean_s':round(statistics.mean(timings),3),'p95_s':timings[math.ceil(.95*len(timings))-1],
                  'n':len(timings)}
        else:perf=None
        return dict(run=rid,snapshot=cfg['snapshot'],scope='train',counts=counts,answered_families=len(families),
              by_topic=dict(by_topic),by_type=dict(by_type),timings=perf,diagnostic_ids=dict(probes),
              first_pass_raw_rrf=dict(grid),note='Candidate simulations only. Single-query first search only, logged lists, before group promotion and reranker. Zero counters can be absent. Gold IDs are an incomplete proxy for supporting evidence.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('db',type=Path)
    p.add_argument('--run');p.add_argument('--out',type=Path)
    a=p.parse_args()
    res=analyze(a.db,a.run)
    text=json.dumps(res,ensure_ascii=False,indent=2)
    if a.out:
        with a.out.open('x',encoding='utf-8') as f:f.write(text+'\n')
    print(text)

