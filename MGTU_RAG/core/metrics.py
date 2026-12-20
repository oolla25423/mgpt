"""Проверки, отчёты и экспорт. Оценку ИИ показываем отдельно от решения человека."""
from .storage import *
import math,statistics,collections
LABELS=('верно','ошибка','спорно')
CAUSES=('поиск','контекст','генерация','план','отказ','данные','эталон','другое','нет')
def votes(db,kind,rid=''):
    by=collections.defaultdict(dict)
    for r in db.execute('select * from votes where kind=? and run=?',(kind,rid)):
        by[r['qid']][r['who']]=json.loads(r['body'])
    return by
def consensus(vs):
    if not vs:return {}
    if len({(v['verdict'],v.get('supported'),v.get('hallucination'),v.get('cause'),v.get('critical_error'),v.get('correctness')) for v in vs.values()})>1:
        if 'Dot-check' in vs:
            return dict(verdict='спорно',reason='Вердикты в батче и по одной карточке различаются. Нужна проверка.',
                        critical_error=any(g.get('critical_error') for g in vs.values()))
        return {'verdict':'спорно','reason':'Проверяющие разошлись'}
    return next(iter(vs.values()))
def valid_grade(g):
    check(g.get('verdict') in LABELS,'Укажите вердикт')
    check(g.get('cause') in CAUSES,'Укажите тип ошибки')
    check(str(g.get('reason') or '').strip(),'Нужно обоснование')
    for k in ('supported','hallucination'):
        check(g.get(k) is None or type(g.get(k)) is bool,k+' должно быть true, false или null')
    if g['verdict']=='ошибка':check(g['cause']!='нет','Укажите причину ошибки')
    if g['verdict']=='верно':
        check(g.get('hallucination')!=True and g.get('supported')!=False,'Нельзя зачесть неподтверждённое')
    x={k:g.get(k) for k in ('verdict','cause','supported','hallucination','reason')}
    for k in ('correctness','completeness','faithfulness','citation_precision','citation_recall'):
        if g.get(k) is None:continue
        check(type(g[k]) in (float,int) and 0<=g[k]<=1,'Оценка вне диапазона '+k)
        x[k]=g[k]
    if 'correctness' in x:
        check(x['correctness'] in (0,0.5,1) and (x['verdict']=='верно')==(x['correctness']==1) and x['verdict']!='спорно','Несогласованный балл')
    if g.get('critical_error') is not None:
        check(type(g['critical_error']) is bool,'Нужен логический признак критической ошибки')
        check(not g['critical_error'] or (x['verdict']=='ошибка' and not x.get('correctness')), 'Критическая ошибка должна давать 0')
        x['critical_error']=g['critical_error']
    return x
def decide(db,rid,qid,who,g):
    check(rget(db,rid)['scope']!='pilot','Черновой прогон не оценивается')
    q=qget(db,qid)
    check(norm(who) and norm(who)!=norm(q['author']),'Нужен проверяющий, отличный от автора')
    check(one(db,"select 1 from results where run=? and qid=? and err=''",rid,qid),'Нужен успешный технический прогон')
    grade=valid_grade(g)
    if grade['verdict']=='верно':
        recorded=json.loads(one(db,"select data from results where run=? and qid=? and err=''",rid,qid))
        check(not recorded.get('invalid_refs'),'Есть ссылки вне контекста. Используйте «спорно» либо «ошибка».')
    with db:
        db.execute('insert or replace into decisions values(?,?,?,?,?)',(rid,qid,who,js(grade),now()))
        event(db,'grade',[rid,qid,who,grade])
def details(db,rid,light=False):
    run=rget(db,rid)
    vs=votes(db,'judge',rid)
    decisions={r['qid']:(json.loads(r['body']),r['reviewer']) for r in db.execute('select * from decisions where run=?',(rid,))}
    logs={};errors=collections.Counter()
    for r in db.execute('select * from results where run=? order by seq',(rid,)):
        if light:
            data=json.loads(r['data'])
            data.pop('retrieval',None)
            if data:
                calls=data.get('calls',[])
                for field in ('prompt_tokens','completion_tokens'):
                    vals=[c.get('usage',{}).get(field) for c in calls]
                    data[field]=sum(vals) if vals and all(type(v) is int for v in vals) else None
                data['calls']=[None]*len(calls)
            r=dict(data=data,err=r['err'],qid=r['qid'])
        logs[r['qid']]=r
        if r['err']:errors[r['qid']]+=1
    items=[]
    for k in run['ids']:
        q=qget(db,k)
        d=q['body']
        if run['scope']=='pilot':d={**d,'expected':'','action':'черновик','evidence':[]}
        r=logs.get(k);result=(r['data'] if light else json.loads(r['data'])) if r else {}
        grade,who=decisions.get(k,(consensus(vs[k]),''))
        rel=set(e['id'] for e in d['evidence'])
        rank=next((i for i,v in enumerate(result.get('top5',[])[:5],1) if v in rel),0)
        items.append(dict(id=k,author=q['author'],origin=q['origin'],topic=d['topic'],family=q['family'],question=d['question'],question_type=d.get('question_type',d['topic']),answerable=d.get('answerable',d['action'] in ('ответ','план')),logic=d.get('logic',d['check']),
                          given=d['given'],as_of=d['as_of'],expected=d['expected'],target=d['action'],evidence=d['evidence'],
                          result=result,check=d['check'] if run['scope']!='pilot' else '',err=r['err'] if r else '',tech=errors[k],grade=grade,reviewer=who,opinions=vs[k],rank=rank))
    return items

def frac(a,b):return {'n':a,'d':b,'value':round(a/b,4) if b else None}
def score(items,only_human=False):
    valid=[r for r in items if r['result']]
    gold=[r for r in valid if r['target'] in ('ответ','план') and r['evidence']]
    graded=[r for r in valid if r['grade'].get('verdict') in ('верно','ошибка') and (r['reviewer'] or not only_human)]
    refusals=[r for r in graded if r['target'] in ('отказ','вне темы')]
    answerable=[r for r in graded if r['target'] in ('ответ','план')]
    tm=sorted(r['result']['seconds'] for r in valid)
    def ratio(seq,fn):return frac(sum(1 for r in seq if fn(r)),len(seq))
    def good(r):return r['grade']['verdict']=='верно'
    return dict(total=len(items),done=len(valid),graded=len(graded),reviewed=sum(bool(r['reviewer']) for r in graded),
        tech=sum(r['tech'] for r in items),invalid_refs=sum(bool(r['result']['invalid_refs']) for r in valid),
        second=sum(len(r['result']['calls'])>1 for r in valid),
        hit=ratio(gold,lambda r:r['rank']>0),mrr=frac(round(sum(1/r['rank'] for r in gold if r['rank']),5),len(gold)),
        all_evidence=ratio(gold,lambda r:all(e['id'] in r['result']['context'] for e in r['evidence'])),
        accuracy=ratio(graded,good),correct=ratio(answerable,good),
        support=ratio([r for r in graded if r['grade'].get('supported') is not None],lambda r:r['grade']['supported']),
        hallucination=ratio([r for r in graded if r['grade'].get('hallucination') is not None],lambda r:r['grade']['hallucination']),
        refusals=ratio(refusals,lambda r:good(r) and r['result']['action'] in ('отказ','вне темы')),
        false_refusals=ratio(answerable,lambda r:r['result']['action'] in ('отказ','вне темы')),
        p50=round(statistics.median(tm),3) if tm else None,p95=tm[math.ceil(.95*len(tm))-1] if tm else None,
        errors=dict(collections.Counter(r['grade']['cause'] for r in graded if not good(r))))
def hard(db):
    """Первая попытка в dev по seq. Отбор по всему проекту, один зачёт на семейство."""
    rows=db.execute("""SELECT r.*,q.body,q.family,q.author,q.origin,d.body AS grade,d.reviewer
    FROM results AS r JOIN questions AS q ON q.id=r.qid JOIN runs AS t ON t.id=r.run
    LEFT JOIN decisions AS d ON r.qid=d.qid AND r.run=d.run
    WHERE t.scope='dev' AND q.state='accepted' AND q.id NOT IN (SELECT qid FROM exposed) ORDER BY r.seq""")
    metadata={r['id']:json.loads(r['config']) for r in db.execute('select * from runs')}
    seen=set();families=set();accepted=[];stats={};sources=collections.Counter()
    first=one(db,"select r.run from results r join runs t on t.id=r.run where t.scope='dev' order by r.seq limit 1")
    baseline=metadata.get(first)
    excluded=0
    for r in rows:
        k=r['qid']
        if k in seen:continue
        seen.add(k)
        if metadata[r['run']]!=baseline:
            excluded+=1
            continue
        statskey=(r['author'],r['origin'])
        a=stats.setdefault(statskey,dict(author=r['author'],origin=r['origin'],attempted=0,errors=0,unique=0,pending=0,tech=0))
        a['attempted']+=1
        if r['err']:a['tech']+=1;continue
        if not r['grade']:a['pending']+=1;continue
        g=json.loads(r['grade'])
        if g['verdict']=='спорно':a['pending']+=1;continue
        if g['verdict']!='ошибка' or g['cause'] in ('эталон','данные'):continue
        a['errors']+=1
        if r['family'] in families:continue
        families.add(r['family']);a['unique']+=1
        b=json.loads(r['body'])
        names=sorted({doc(db,x['id'])['source'] for x in b['evidence']})
        sources.update(names or ['Нет прямой опоры'])
        accepted.append(dict(id=k,question=b['question'],given=b['given'],as_of=b['as_of'],author=r['author'],origin=r['origin'],
                             run=r['run'],model=metadata[r['run']]['model'],rule=metadata[r['run']]['rule'],reason=g['reason'],cause=g['cause'],reviewer=r['reviewer'],family=r['family'],sources=names))
    return dict(authors=list(stats.values()),sources=dict(sources),cases=accepted,baseline_run=first,excluded=excluded)
def compare(db,x,y):
    a,b=rget(db,x),rget(db,y)
    check(a['scope']!='pilot' and x!=y and a['scope']==b['scope'] and a['ids']==b['ids'],'Выберите разные прогоны на одинаковых ID и выборке')
    aa,bb=details(db,x,True),details(db,y,True)
    changed=[k for k in a['config'] if a['config'][k]!=b['config'].get(k)]
    fixed=[];lost=[];total=0
    for p,q in zip(aa,bb):
        v,w=p['grade'].get('verdict'),q['grade'].get('verdict')
        if v not in LABELS[:2] or w not in LABELS[:2]:continue
        total+=1
        if v!=w:(fixed if w=='верно' else lost).append(q['id'])
    return dict(ids=len(aa),comparable=total,changed=changed,fixed=fixed,lost=lost,a=score(aa),b=score(bb))

def export_run(db,rid,out):
    r=rget(db,rid);items=details(db,rid)
    out.mkdir(parents=True,exist_ok=False)
    summary={'run':r,'metrics':score(items),'human':score(items,True)}
    for k in ('origin','topic','target'):
        group=collections.defaultdict(list)
        for t in items:group[t[k]].append(t)
        summary['by_'+k]={name:score(rows) for name,rows in group.items()}
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    with (out/'details.jsonl').open('w',encoding='utf-8') as f,(out/'review.csv').open('w',encoding='utf-8-sig',newline='') as cf:
        wr=csv.writer(cf,delimiter=';')
        wr.writerow(['ID','Автор','Тип','Тема','Семейство','Вопрос','Условия','Ожидание','Эталон','Ответ','Решение','Причина','Комментарий','Проверил','Ранг','Время','Источники','Ошибка запуска'])
        for d in items:
            t=d['result'];g=d['grade']
            d['context_text']=[doc(db,k) for k in t.get('context',[])]
            f.write(js(d)+'\n')
            row=[d['id'],d['author'],d['origin'],d['topic'],d['family'],d['question'],d['given'],d['target'],d['expected'],t.get('answer',''),
                 g.get('verdict',''),g.get('cause',''),g.get('reason',''),d['reviewer'] or ('ИИ' if g else ''),d['rank'],t.get('seconds',''),js(d['evidence']),d['err']]
            wr.writerow([("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','-','+','@')) else v) for v in row])
    # This file is for prompt optimization on DEV only. No validation or test keys.
    if r['scope']=='dev':
        with (out/'epoch_dev_PRIVATE.jsonl').open('w',encoding='utf-8') as ef:
            for d in items:
                t=d['result']
                calls=[{'system':c.get('system_prompt'),'user':c.get('user_prompt'),
                        'context_ids':c.get('context',[]),'raw_answer':c.get('raw')}
                       for c in t.get('calls',[]) if not c.get('model_skipped')]
                row=dict(run_id=rid,question_id=d['id'],split='dev',question=d['question'],
                         given=d['given'],as_of=d['as_of'],expected=d['expected'],
                         model_answer=t.get('answer'),observed_action=t.get('action'),
                         citations=t.get('citations',[]),expected_action=d['target'],
                         evidence=d['evidence'],check=d['check'],
                         prompt={'version':r['config']['rule'],'editable_instruction':r['config']['prompt'],
                                 'calls':calls,'exact_calls_available':bool(calls) and all(
                                     c['system'] is not None and c['user'] is not None for c in calls)},
                         model=r['config']['model'],snapshot=r['config']['snapshot'],
                         grade=d['grade'],technical_error=d['err'])
                ef.write(js(row)+'\n')
        from .epochs import history
        history(db,rid,out/'series')
    return str(out)
def export_hard(db,out):
    out.mkdir(parents=True,exist_ok=False)
    result=hard(db)
    (out/'PRIVATE_history.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    with (out/'questions_only.jsonl').open('w',encoding='utf-8') as f:
        for i,r in enumerate(result['cases'],1):
            f.write(js({k:r[k] for k in ('id','question','given','as_of')})+'\n')
    return str(out)
