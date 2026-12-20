"""Finite train loop. The database is authoritative. Files are replaceable transport views."""
import csv, json, os, shutil, time
from pathlib import Path
from contextlib import contextmanager
from . import engine, storage as st, epochs, metrics, ingress, exchange4 as ex, autobatch, search_audit, learning_report
from .storage import get, setv, one, js, h, check, now, rget

@contextmanager
def lock(path):
    """The OS releases the lock even after a crash. Always use a local directory."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as f:
        if path.stat().st_size==0:f.write(b'0');f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as err:
            raise ValueError('Уже есть процесс для этого проекта') from err
        yield

def compact(m):
    return {k:m[k] for k in ('total','done','graded','accuracy','correctness','critical_error','hallucination',
                            'ref_f1','context_coverage','recall5','p95','disputed','errors')}

def record(db,state,home=None):
    rid=state['rid']
    rows=metrics.details(db,rid,True)
    check(all(t['result'] and t['grade'] for t in rows),'Неполный прогон или не все оценки получены')
    by={}
    for t in rows:by.setdefault(t['question_type'],[]).append(t)
    info=epochs.summarize(rows)
    cost=db.execute("select count(*),coalesce(sum(length(request)+1),0),coalesce(max(length(request)+1),0) from loop_packets where run=? and kind in ('judge','check') and reply is not null",(rid,)).fetchone()
    out=dict(run=rid,reused=state['reused'],judge_batches=cost[0],input_chars=cost[1],max_packet_chars=cost[2],epoch=len(state['runs'])-1,metrics=compact(info),
             by_type={tag:compact(epochs.summarize(batch)) for tag,batch in by.items()})
    out['check_batches']=one(db,"select count(*) from loop_packets where run=? and kind='check' and reply is not null",rid)
    search=search_audit.train_report(db,rid,rows)
    out['search']=search['total']
    learning=learning_report.analyze(rows,search)
    out['weak_topics']=learning_report.highlights(learning)
    out['prompt_chars']=len(rget(db,rid)['config']['prompt'])
    out['budget']=learning_report.estimate(rows,get(db,'dataset4')['counts']['dev'],state.get('wait',{}),
                                           state['reused'],state['epochs'])
    if home is not None:
        ex.dump(Path(home)/'reports'/('search_'+rid+'_PRIVATE.json'),search)
        ex.dump(Path(home)/'reports'/('analysis_'+rid+'_PRIVATE.json'),
                dict(run=rid,split='train',snapshot=state['snapshot'],budget=out['budget'],**learning))
        if state.get('auto'):
            ex.dump(Path(home)/'reports'/('batches_'+rid+'.json'),autobatch.status(state['auto']))
    if not state['best']:
        state.update(best=rid,failures=0)
        out['decision']='baseline'
    else:
        prev=metrics.details(db,state['best'],True)
        check([t['id'] for t in rows]==[t['id'] for t in prev],'Несопоставимые прогоны')
        pairs=[(p['grade'],t['grade']) for p,t in zip(prev,rows)
               if p['grade']['verdict'] in metrics.LABELS[:2] and t['grade']['verdict'] in metrics.LABELS[:2]]
        fixed=sum(a['verdict']=='ошибка' and b['verdict']=='верно' for a,b in pairs)
        lost=sum(a['verdict']=='верно' and b['verdict']=='ошибка' for a,b in pairs)
        all_pairs=[(p['grade'],t['grade']) for p,t in zip(prev,rows)]
        danger=sum(bool(b.get('critical_error') and not a.get('critical_error')) for a,b in all_pairs)
        halluc=sum(int(b.get('hallucination') is True)-int(a.get('hallucination') is True) for a,b in all_pairs)
        unknown=sum(int(b.get('hallucination') is None and a.get('hallucination') is not None) for a,b in all_pairs)
        # Worst-case gain: unresolved former scores count as correct and new ones as wrong.
        lower=sum(int(b['verdict']=='верно')-int(a['verdict']!='ошибка') for a,b in all_pairs)
        ok=lower>0 and not danger and halluc<=0 and not unknown
        out.update(compared_to=state['best'],pairs=len(pairs),fixed=fixed,lost=lost,
                   worst_case_gain=lower,unresolved_pairs=len(rows)-len(pairs),
                   new_critical=danger,delta_hallucinations=halluc,missing_hallucination_labels=unknown,
                   decision='keep_candidate' if ok else 'keep_previous')
        if ok:state.update(best=rid,failures=0)
        else:state['failures']+=1
    state['records'].append(out)
    state['phase']='improve'
    if len(state['runs'])>=state['epochs']:state.update(phase='done',reason='Лимит эпох')
    elif state['failures']>=state['patience']:state.update(phase='done',reason='Нет подтверждённого улучшения на train')
    with db:
        setv(db,'cycle4',state)
        st.event(db,'train_summary',out)

def start(db,profile,approved,epochs_count=3,limit=0,batch=6,chars=26000,patience=2,embeddings=(),contexts=(),reuse=False,auto_batch=False,focused=False,check_every=10):
    check(not get(db,'sealed') and not get(db,'cycle4') and not one(db,'select 1 from runs'),'Проект уже запущен. Для продолжения используйте watch.')
    check(approved is True,'Проект должен содержать разрешённые для Dot данные')
    dataset=get(db,'dataset4')
    check(dataset and dataset['snapshot']==get(db,'snapshot'),'Нет проверенного датасета')
    check(1<=epochs_count<=100 and 1<=patience<=100 and 0<=limit and 1<=batch<=50 and 3000<=chars<=200000,'Проверьте лимиты серии')
    check(type(check_every) is int and 0<=check_every<=10000,'Проверьте check_every')
    check(type(auto_batch) is bool and type(focused) is bool,'Неверный режим')
    check(not profile['model'].startswith('occ:'),'Для цикла нужна модель с системным промптом')
    cfg=engine.config(db,**profile)
    ids=ingress.sample_ids(db,limit,dataset['seed'])
    embeds=sorted(set([cfg['embedding'],*embeddings]))
    ctxs=sorted(set([cfg['ctx'],*contexts]))
    check(set(ctxs)<={4096,8192,16384},'Укажите допустимое окно контекста')
    versions={k:engine.embedding_version(k) for k in embeds}
    db.execute('''CREATE TABLE IF NOT EXISTS loop_packets(
            id TEXT PRIMARY KEY, run TEXT REFERENCES runs(id), kind TEXT, request TEXT, reply TEXT, created TEXT, received TEXT)''')
    db.execute('create table if not exists reused_votes(run text,qid text,from_run text,primary key(run,qid))')
    with db:
        rid=engine.create_run(db,cfg,'dev',ordered_ids=ids,transaction=False)
        state=dict(check_every=check_every,auto=autobatch.initial(batch) if auto_batch else None,focused=focused,
            phase='run',rid=rid,runs=[rid],best='',records=[],failures=0,reason='',epochs=epochs_count,
            total=len(ids),cursor=0,batch=batch,chars=chars,patience=patience,dataset=dataset['sha256'],
            approved=True,reuse=reuse,reused=0,embeddings=embeds,contexts=ctxs,versions=versions,packet='',created=now(),
            snapshot=cfg['snapshot'],code=cfg['code_hash'],model_version=cfg['model_ver'])
        setv(db,'cycle4',state)
        st.event(db,'cycle_begin',state)
    return state

def resize(db,box,chars,batch):
    s=get(db,'cycle4')
    check(s and s['phase'] in ('judge','improve') and not get(db,'sealed'),'Нужен незакрытый этап оценивания')
    check(not (box/'REPLY.json').exists(),'Сначала разберите уже полученный ответ')
    check(3000<=chars<=200000 and 1<=batch<=50,'Проверьте размеры')
    with db:
        if s['packet']:
            db.execute('delete from loop_packets where id=? and reply is null',(s['packet'],))
        s.update(packet='',batch=batch,chars=chars,revision=s.get('revision',0)+1)
        if s.get('auto'):
            s['auto']=autobatch.initial(batch)
        setv(db,'cycle4',s)
        st.event(db,'resize',dict(run=s['rid'],cursor=s['cursor'],chars=chars,batch=batch))
    (box/'REQUEST.json').unlink(missing_ok=True)
    (box/'ERROR.json').unlink(missing_ok=True)
    return summary(db,s)

def summary(db,state=None):
    s=state or get(db,'cycle4')
    if not s:return {'phase':'empty'}
    return dict(auto_batch=autobatch.status(s.get('auto')),focused=s.get('focused',False),
        phase=s['phase'],epoch=len(s['runs'])-1,epochs=s['epochs'],run=s['rid'],best=s['best'],
        reason=s['reason'],batch=s['batch'],chars=s['chars'],reused=s['reused'],snapshot=s['snapshot'],n=s['total'],graded=s['cursor'],packet=s['packet'],
        answered=one(db,"select count(*) from results where run=? and err=''",s['rid']),
        records=[{k:v for k,v in m.items() if k!='by_type'} for m in s['records']])

def export(db,home):
    state=get(db,'cycle4')
    check(state,'Нет серии')
    rid=state['rid']
    out=Path(home)/'reports'
    tmp=out/('.tmp_'+st.uid())
    tmp.mkdir(parents=True,exist_ok=False)
    try:
        # Store a readable compact table and the detailed private epoch history.
        series=epochs.history(db,rid,tmp/'series')
        check([r['id'] for r in series]==state['runs'],'В проект добавлен посторонний train-прогон')
        src=tmp/'series'/'history_dev_PRIVATE.csv'
        with src.open(encoding='utf-8-sig',newline='') as inp,(tmp/'answers_PRIVATE.csv').open('w',encoding='utf-8-sig',newline='') as fp:
            rd=csv.DictReader(inp,delimiter=';')
            fields=['question_id','question','topic','question_type','family','split','reference_answer','answerable','target','logic','sources','evidence','snapshot']
            fields+=[k for k in rd.fieldnames if k.startswith(('model_answer_','correctness_','critical_error_','config_id_'))]
            wr=csv.DictWriter(fp,fields,delimiter=';',extrasaction='ignore')
            wr.writeheader()
            for row in rd:wr.writerow(row)
        with (tmp/'review_PRIVATE.jsonl').open('w',encoding='utf-8') as fp:
            for run in state['runs']:
                for t in metrics.details(db,run,True):
                    g=t['grade']
                    if g.get('critical_error') or g.get('verdict')=='спорно' or g.get('cause')=='эталон':
                        fp.write(js(dict(run=run,question_id=t['id'],grade=g))+'\n')
        ex.dump(tmp/'summary.json',summary(db))
        for run in state['runs']:
            cfg=rget(db,run)['config']
            ex.dump(tmp/(run+'.json'),ex.profile(cfg))
        if state['best']:
            ex.dump(tmp/'best_train.json',ex.profile(rget(db,state['best'])['config']))
        # Preserve committed history in SQLite. Replace derived files last.
        for f in sorted(tmp.rglob('*')):
            if f.is_file():
                dest=out/f.relative_to(tmp)
                dest.parent.mkdir(parents=True,exist_ok=True)
                os.replace(f,dest)
        ex.dump(out/'ready.json',dict(run=rid,count=len(series),at=now(),phase=state['phase']))
    finally:shutil.rmtree(tmp,ignore_errors=True)
    return str(out)

def publish(db,s,box):
    if s['packet']:
        req=json.loads(one(db,'select request from loop_packets where id=?',s['packet']))
    else:
        req=ex.packet(db,s)
        s['packet']=req['packet']
        s['published_at']=time.time()
        s['invalid_count']=0
        with db:
            db.execute("insert into loop_packets values(?,?,?,?,NULL,?,NULL)",(s['packet'],s['rid'],'check' if s.get('probe') else s['phase'],js(req),now()))
            setv(db,'cycle4',s)
    f=box/'REQUEST.json'
    try:old=ex.read(f) if f.exists() else None
    except (ValueError,OSError):old=None
    if old!=req:ex.dump(f,req,compact=True)
    return req

def split_current(db,s,req,raw,reason):
    # A previous envelope is retired, never counted as a grade. Keep all ungraded IDs.
    check(s['phase']=='judge' and s.get('auto') and req['packet']==s['packet']
          and req['run']==s['rid'],'Нельзя разделить этот пакет')
    with db:
        autobatch.shrink(s['auto'],len(req['data']),reason)
        result=db.execute("update loop_packets set kind='split',reply=?,received=? where id=? and reply is null",
                          (js(raw) if raw else None,now(),s['packet']))
        check(result.rowcount==1,'Пакет уже закрыт')
        st.event(db,'judge_split',dict(packet=s['packet'],reason=reason,cursor=s['cursor'],
                                     ceiling=s['auto']['ceiling']))
        s['packet']=''
        setv(db,'cycle4',s)

def accept_verdicts(db,s,result):
    ctrl=s.get('auto')
    probe=s.pop('probe',None)
    wait=s.setdefault('wait',{})
    seconds=time.time()-s['published_at']
    if 0.1<=seconds<=autobatch.MAX_DELAY:
        wait['seconds']=wait.get('seconds',0)+seconds
        if not probe:wait['accepted']=wait.get('accepted',0)+len(result)
    else:
        wait['unmeasured']=True
    if probe:
        # The previous grade is never part of the second request.
        previous=json.loads(one(db,"select body from votes where kind='judge' and run=? and qid=? and who='Dot'",s['rid'],probe['id']))
        current=result[probe['id']]
        changed=any(previous.get(key)!=current.get(key) for key in
                    ('verdict','correctness','critical_error','supported','hallucination'))
        ctrl['checked']+=1
        ctrl['current']=None
        if changed:
            ctrl['disagreements']+=1
            autobatch.shrink(ctrl,probe['n'],'disagreement')
            # Keep both observations, count the question once and suppress automatic reuse.
            db.execute("insert into votes values('judge',?,?,?,?,?)",
                       (s['rid'],probe['id'],'Dot-check',js(current),now()))
        st.event(db,'judge_check',dict(run=s['rid'],probe=probe,changed=changed))
    else:
        db.executemany("insert into votes values('judge',?,?,?, ?,?)",
                       [(s['rid'],k,'Dot',js(g),now()) for k,g in result.items()])
        if ctrl:
            autobatch.observe(ctrl,len(result),seconds)
            if len(result)>1:
                ctrl['multi']+=1
                every=s.get('check_every',0)
                if every and ctrl['multi']%every==0:
                    key=min(result,key=lambda k:h(s['packet']+k))
                    s['probe']=dict(id=key,n=len(result))
        s['cursor']+=len(result)
    if s['cursor']==s['total'] and not s.get('probe'):
        s['phase']='report'

def consume(db,s,req,raw):
    if (s.get('auto') and s['phase']=='judge'
            and raw==dict(packet=req['packet'],retry='smaller')):
        split_current(db,s,req,raw,'dot')
        return s
    result=ex.validate(db,s,raw,req)
    with db:
        # One DB transaction covers the grade batch or the whole new run.
        guard=db.execute('update loop_packets set reply=?,received=? where id=? and reply is null',(js(raw),now(),s['packet']))
        check(guard.rowcount==1,'Пакет уже принят')
        if s['phase']=='judge':
            accept_verdicts(db,s,result)
        elif result is None:
            s.update(phase='done',reason='Dot завершил подбор. '+raw['reason'])
        else:
            prompt=raw['prompt'].strip()
            if prompt:
                rule=one(db,'select id from rules where body=?',prompt)
                if rule is None:
                    rule=db.execute('insert into rules(parent,body,why,created) values(?,?,?,?)',
                                  (result['rule'],prompt,raw['reason'],now())).lastrowid
                result['rule']=rule
            cfg=engine.config(db,**result)
            check(cfg['model_ver']==s['model_version'] and cfg['embed_ver']==s['versions'][cfg['embedding']],
                  'Изменилась модель. Восстановите зафиксированную версию')
            ids=rget(db,s['runs'][0])['ids']
            rid=engine.create_run(db,cfg,'dev',ordered_ids=ids,transaction=False)
            s['runs'].append(rid)
            s.update(rid=rid,phase='run',cursor=0,reused=0,wait={})
        st.event(db,'received4',dict(packet=s['packet'],next=s['phase']))
        s['packet']=''
        setv(db,'cycle4',s)
        if s['phase']=='report' or s['phase']=='done':setv(db,'export_due4',True)
    return s

def send(box,raw):
    """Producer may operate while watch holds the project lock. Never overwrite another reply."""
    box=Path(box)
    with lock(box/'.send.lock'):
        req=ex.read(box/'REQUEST.json')
        check(type(raw) is dict and raw.get('packet')==req['packet'],'Не совпадает packet')
        file=box/'REPLY.json'
        check(not file.exists(),'Ответ уже в очереди')
        ex.dump(file,raw)
        return {'queued':raw['packet']}

def prepare_judge(db,s):
    """Reuse only unambiguous verdicts with an identical judge input and a frozen rubric."""
    rid=s['rid']
    ids=rget(db,rid)['ids']
    todo=[]
    with db:
        if s['reuse'] and len(s['runs'])>1:
            previous=s['runs'][-2]
            for k in ids:
                grade=one(db,"select body from votes where kind='judge' and run=? and qid=? and who='Dot'",previous,k)
                g=json.loads(grade) if grade else {}
                if (g.get('verdict') in ('верно','ошибка') and not g.get('critical_error')
                    and not one(db,"select 1 from votes where kind='judge' and run=? and qid=? and who='Dot-check'",previous,k)
                    and ex.item(db,rid,k)==ex.item(db,previous,k)):
                    db.execute("insert into votes values('judge',?,?,?,?,?)",(rid,k,'Dot',grade,now()))
                    db.execute("insert into reused_votes values(?,?,?)",(rid,k,previous))
                else:todo.append(k)
        else:todo=ids
        reused=len(ids)-len(todo)
        setv(db,'to_judge4',todo)
        s.update(phase='judge' if todo else 'report',cursor=reused,reused=reused)
        setv(db,'cycle4',s)
        setv(db,'export_due4',True)
        st.event(db,'prepare_judge',dict(run=rid,reused=reused,remaining=len(todo)))

def drive(db,home,box,watch=False,poll=4,progress=engine.noop):
    """Run until a missing reply, clean stop, Ctrl+C or technical error. Caller holds the lock."""
    box=Path(box);box.mkdir(exist_ok=True,parents=True)
    check(poll>=0.1,'Слишком частая проверка')
    while True:
        s=get(db,'cycle4')
        check(s,'Сначала init')
        check(s['code']==engine.strategy.revision() and get(db,'snapshot')==s['snapshot'],'Нужна прежняя версия кода и базы')
        check(not get(db,'sealed') or s['phase']=='done','После test подбор закрыт')
        if s['phase']=='report':
            record(db,s,home)
            continue
        if get(db,'export_due4'):
            export(db,home)
            with db:setv(db,'export_due4',False)
        if s['phase']=='run':
            ex.dump(box/'STATUS.json',summary(db,s))
            mark=[-1.0]
            def live(n,total,label):
                progress(n,total,label)
                if time.monotonic()-mark[0]>=8:
                    ex.dump(box/'STATUS.json',dict(summary(db,s),observed=now()))
                    mark[0]=time.monotonic()
            engine.execute(db,s['rid'],progress=live)
            check(summary(db,s)['answered']==s['total'],'Сбой модели. Исправьте причину и повторите watch. Ответы сохранены.')
            prepare_judge(db,s)
            continue
        if s['phase']=='done':
            (box/'REQUEST.json').unlink(missing_ok=True)
            ex.dump(box/'STATUS.json',summary(db,s))
            return summary(db,s)
        req=publish(db,s,box)
        ex.dump(box/'STATUS.json',summary(db,s))
        reply=box/'REPLY.json'
        if watch:
            while not reply.exists():time.sleep(poll)
        if not reply.exists():return summary(db,s)
        raw=None
        try:
            raw=ex.read(reply)
            # If the process died after committing, consume only an identical receipt.
            if isinstance(raw,dict) and isinstance(raw.get('packet'),str) and raw['packet']!=s['packet']:
                accepted=one(db,'select reply from loop_packets where id=?',raw['packet'])
                if accepted and accepted==js(raw):
                    reply.unlink(missing_ok=True)
                    continue
            consume(db,s,req,raw)
        except (ValueError,TypeError,KeyError,AttributeError) as err:
            dest='rejected_'+st.uid()+'.json'
            os.replace(reply,box/dest)
            # Never change the current job on receipt of a stale or unrelated message.
            s=get(db,'cycle4')
            if (s.get('auto') and s['phase']=='judge' and isinstance(raw,dict)
                    and raw.get('packet')==s['packet'] and len(req['data'])>1):
                s['invalid_count']=s.get('invalid_count',0)+1
                s['auto']['malformed']+=1
                if s['invalid_count']>=2:
                    split_current(db,s,req,None,'invalid_replies')
                    (box/'ERROR.json').unlink(missing_ok=True)
                    continue
                with db:setv(db,'cycle4',s)
            ex.dump(box/'ERROR.json',dict(packet=s['packet'],error=str(err),file=dest))
            if not watch:return dict(summary(db),rejected=dest,error=str(err))
            continue
        reply.unlink(missing_ok=True)
        (box/'ERROR.json').unlink(missing_ok=True)
        (box/'REQUEST.json').unlink(missing_ok=True)
