"""Локальная история. Отдельная серия для каждой выборки и списка ID."""
import collections, csv, json, statistics, math
from .storage import js,h,one,doc,check,rget,qget,uid,get,Path,now
from .metrics import score,details

FIELDS=('model_answer','correctness','completeness','faithfulness','hallucination','critical_error',
        'citation_correctness','error_category','evaluation','retrieved_context','latency','config_id','experiment_id',
        'technical_error','verdict','cited','retrieved','search_s','generation_s','reviewer')
STATIC=('question_id','original_id','question','given','as_of','reference_answer','target','check','split','topic','family','origin','author','evidence','metadata','snapshot','question_type','answerable','logic','sources')
def ratio(a,b):return round(a/b,6) if b else None
def avg(values):
    seq=[x for x in values if x is not None]
    return round(statistics.mean(seq),6) if seq else None
def summarize(rows):
    a=score(rows)
    done=[r for r in rows if r['result']]
    yes=[r for r in done if r['grade'].get('verdict') in ('верно','ошибка')]
    refs=[r for r in done if r['target'] in ('ответ','план') and r['evidence']]
    rec=[];cov=[];prec=[];dcg=[]
    for r in refs:
        gold={e['id'] for e in r['evidence']}
        top=r['result']['top5'][:5]
        rec.append(len(gold & set(top))/len(gold))
        prec.append(len(gold & set(top))/5)
        cov.append(len(gold & set(r['result']['context']))/len(gold))
        dcg.append(sum(1/math.log2(i+2) for i,k in enumerate(top) if k in gold)/
                   sum(1/math.log2(i+2) for i in range(min(len(gold),5))))
    neg=('отказ','вне темы')
    binary=[r for r in done if r['target'] in neg+('ответ','план')]
    predicted=[r for r in binary if r['result']['action'] in neg]
    truth=[r for r in binary if r['target'] in neg]
    tp=sum(r['target'] in neg for r in predicted)
    a.update(recall5=avg(rec),context_coverage=avg(cov),precision5_labeled=avg(prec),
             ndcg5_labeled=avg(dcg),ref_precision=ratio(tp,len(predicted)),ref_recall=ratio(tp,len(truth)),
             ref_f1=ratio(2*tp,len(predicted)+len(truth)),avg_s=avg(r['result']['seconds'] for r in done),
             tech_question_rate=ratio(sum(bool(r['tech']) for r in rows),len(rows)),
             graded_rate=ratio(len(yes),len(rows)),pending=len(rows)-len(yes),
             correct_count=sum(r['grade']['verdict']=='верно' for r in yes),
             disputed=sum(r['grade'].get('verdict')=='спорно' for r in done),
             partial_count=sum(r['grade'].get('correctness')==0.5 for r in yes))
    for k in ('search_seconds','generation_seconds','prompt_tokens','completion_tokens'):
        a[k]=avg(r['result'].get(k) for r in done)
    for k in ('critical_error','correctness','completeness','faithfulness','citation_precision','citation_recall'):
        seq=[r['grade'][k] for r in yes if r['grade'].get(k) is not None]
        a[k]=avg(seq)
        a[k+'_n']=len(seq)
    return a

def series(db,run):
    r=rget(db,run)
    return [rr for (k,) in db.execute('select id from runs where scope=? order by rowid',(r['scope'],))
            if (rr:=rget(db,k))['ids']==r['ids'] and rr['config']['snapshot']==r['config']['snapshot']]

def history(db,run,out=None):
    target=rget(db,run)
    scope=target['scope']
    check(scope in ('dev','val','test','external'),'Черновики не входят в эпохи')
    runs=series(db,run)
    result=[];table={};prev={};baseline={}
    for n,r in enumerate(runs):
        data=details(db,r['id'],light=True)
        current={};cfg=r['config'];version=h(js(cfg))[:16]
        by=collections.defaultdict(list)
        types=collections.defaultdict(list)
        for t in data:
            k=t['id'];g=t['grade'];v=t['result']
            by[t['topic']].append(t)
            types[t['question_type']].append(t)
            if g.get('verdict') in ('верно','ошибка'):current[k]=int(g['verdict']=='верно')
            if out is not None:
                if n==0:
                    b=qget(db,k)['body']
                    table[k]=[k,b.get('original_id',''),t['question'],t['given'],t['as_of'],t['expected'],
                        t['target'],t['check'],scope,t['topic'],t['family'],t['origin'],t['author'],
                        js(t['evidence']),js(b.get('metadata',{})),cfg['snapshot'],t['question_type'],t['answerable'],t['logic'],
                        js([{key:val for key,val in doc(db,e['id']).items() if key!='body'} for e in t['evidence']])]
                table[k].extend([v.get('answer'),g.get('correctness',current.get(k)),g.get('completeness'),
                  g.get('faithfulness'),g.get('hallucination'),g.get('critical_error'),g.get('citation_precision'),
                  g.get('cause'),g.get('reason'),js(v.get('context',[])) if v else None,v.get('seconds'),version,
                  r['id'],t['err'],g.get('verdict'),js(v.get('citations',[])) if v else None,js(v.get('top5',[])) if v else None,
                  v.get('search_seconds'),v.get('generation_seconds'),t['reviewer']])
        if n==0:baseline=current
        pair=current.keys() & prev.keys()
        both=current.keys() & baseline.keys()
        result.append(dict(epoch=n,id=r['id'],created=r['created'],scope=scope,model=cfg['model'],
                 rule=cfg['rule'],config_id=version,metrics=summarize(data),
                 by_type={name:summarize(items) for name,items in types.items()},
                 topics={name:score(items)['accuracy'] for name,items in by.items()},
                 paired=len(pair),fixed=sorted(k for k in pair if current[k]>prev[k]),
                 lost=sorted(k for k in pair if current[k]<prev[k]),repeat=sum(not prev[k] and not current[k] for k in pair),
                 delta_baseline=ratio(sum(current[k]-baseline[k] for k in both),len(both)),baseline_pairs=len(both)))
        prev=current
    if out is not None:
        out=Path(out);out.mkdir(parents=True,exist_ok=False)
        def safe(x):
            if isinstance(x,str) and x.lstrip().startswith(('=','@','+','-')):return "'"+x
            return x
        extra=scope in ('dev','val') and not get(db,'sealed')
        with (out/('history_'+scope+'_PRIVATE.csv')).open('x',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f,delimiter=';')
            w.writerow(list(STATIC)+[f'{k}_{i}' for i in range(len(runs)+int(extra)) for k in FIELDS])
            for row in table.values():
                w.writerow([safe(x) for x in row]+(['']*len(FIELDS) if extra else []))
        (out/'metrics.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        (out/'configs.json').write_text(js([{'id':r['id'],'config':r['config']} for r in runs]),encoding='utf-8')
    return result

def evolution(db,run,qid):
    check(qid in rget(db,run)['ids'],'Нет такого ID')
    out=[]
    for r in series(db,run):
        from .metrics import consensus
        rec=db.execute('select data,err from results where run=? and qid=? order by seq desc limit 1',(r['id'],qid)).fetchone()
        data=json.loads(rec['data']) if rec else {}
        grade=one(db,'select body from decisions where run=? and qid=?',r['id'],qid)
        opinion=json.loads(grade) if grade else consensus({w:json.loads(b) for w,b in db.execute(
            "select who,body from votes where kind='judge' and run=? and qid=?",(r['id'],qid))})
        out.append(dict(id=r['id'],cfg=r['config'],grade=opinion,result=data,error=rec['err'] if rec else '',
            sources=[doc(db,k) for k in data.get('context',[])]))
    return out

def refresh(db,home,run,live=False):
    r=rget(db,run)
    if r['scope']=='pilot':return
    path=Path(home)/'history'/r['scope']/(run+'_'+uid())
    history(db,run,path)
    if live:
        # Only the current derived view is rotated. Raw answers, events and explicit exports stay immutable.
        view=path.parent/(run+'_current')
        view.mkdir(exist_ok=True)
        for f in path.iterdir():f.replace(view/f.name)
        path.rmdir()
        path=view
    return str(path)
