"""MGPT 4. Local controller for the analyst and the operator. Run from MGTU_RAG."""
import argparse, csv, json, os, re, sqlite3, sys, time
from pathlib import Path
from contextlib import closing, nullcontext
from core import engine, ingress, exchange4 as ex, storage as st, loop4, metrics, continuity
from core.storage import check, get, one, js, now, setv, rget
import ops

def validate_set(db,a):
    check(not get(db,'sealed'),'Финальное тестирование уже начато')
    s=get(db,'cycle4')
    check(s and s['phase']=='done','Дождитесь завершения train')
    rid=a.run or s['best']
    check(rid in s['runs'],'Выберите существующий train-прогон')
    cfg=rget(db,rid)['config']
    check(cfg['code_hash']==engine.strategy.revision(),'Изменился исходный код')
    val=get(db,'validation4',{})
    if rid not in val:
        with db:
            val[rid]=engine.create_run(db,cfg,'val',transaction=False)
            setv(db,'validation4',val)
    return run_holdout(db,val[rid],a.home)

def run_holdout(db,rid,home):
    r=rget(db,rid)
    print('run_id =',rid,flush=True)
    engine.execute(db,rid,progress=progress)
    check(one(db,"select count(*) from results where run=? and err=''",rid)==len(r['ids']),'Неполный контрольный прогон. Повторите команду.')
    path=home/'local_review'/rid
    path.mkdir(parents=True,exist_ok=True)
    with (path/'answers_PRIVATE.jsonl').open('w',encoding='utf-8') as fp:
        for t in metrics.details(db,rid,True):
            t['context']=[st.doc(db,k) for k in t['result']['context']]
            fp.write(js(t)+'\n')
    tpl=path/'to_grade.jsonl'
    if not tpl.exists():
        with tpl.open('x',encoding='utf-8') as fp:
            for k in r['ids']:
                fp.write(js(dict(run=rid,id=k,verdict=None,correctness=None,cause=None,critical_error=None,
                         hallucination=None,supported=None,reason=''))+'\n')
    return dict(run=rid,scope=r['scope'],n=len(r['ids']),local_only=str(path))

def grade_local(db,a):
    r=rget(db,a.run)
    check(r['scope'] in ('val','test'),'Только локальная контрольная оценка')
    check(a.who.strip() and a.who.strip().casefold() not in ('dot','синтетика'),'Нужен независимый проверяющий')
    rows=[ingress.strict_json(l) for l in a.file.read_text(encoding='utf-8-sig').splitlines() if l.strip()]
    check(len(rows)==len(r['ids']) and {x['id'] for x in rows}==set(r['ids']),'Проверьте все ID без повторов')
    with db:
        for t in rows:
            check(t.get('run')==a.run and type(t.get('critical_error')) is bool and t.get('correctness') is not None,'Укажите run, correctness и critical_error')
            g=metrics.valid_grade(t)
            check(g['verdict'] in ('верно','ошибка'),'Для сравнения нужна определённая оценка')
            data=one(db,"select data from results where run=? and qid=? and err=''",a.run,t['id'])
            check(data and (g['verdict']!='верно' or not json.loads(data)['invalid_refs']),'Сбой или фиктивная ссылка')
            db.execute('insert into decisions values(?,?,?,?,?)',(a.run,t['id'],a.who,js(g),now()))
        st.event(db,'independent_review',dict(run=a.run,reviewer=a.who,n=len(rows)))
    from core import epochs
    return dict(run=a.run,metrics=epochs.summarize(metrics.details(db,a.run,True)),path=epochs.refresh(db,a.home,a.run))

def test_set(db,a):
    check(a.finalize,'Финальный test требует флага --finalize')
    s=get(db,'cycle4')
    check(s and s['phase']=='done' and a.run in s['runs'],'Укажите зафиксированный train run')
    rid=get(db,'sealed')
    if rid:
        check(get(db,'selected4')==a.run,'Итоговый профиль уже зафиксирован')
        return run_holdout(db,rid,a.home)
    val=get(db,'validation4',{})
    baseline=s['runs'][0]
    check(baseline in val and a.run in val,'Сначала validation для baseline и выбранного профиля')
    if baseline!=a.run:
        check(ops.gate(db,val[baseline],val[a.run])['candidate'],'Кандидат не прошёл контроль')
    else:
        entries=metrics.details(db,val[baseline],True)
        check(all(t['reviewer'] and t['grade'].get('verdict') in ('верно','ошибка') and type(t['grade'].get('critical_error')) is bool for t in entries),'Нет полной независимой оценки baseline')
    cfg=rget(db,a.run)['config']
    check(cfg['code_hash']==engine.strategy.revision() and cfg['model_ver']==engine.fingerprint(cfg['model'])
          and cfg['embed_ver']==engine.embedding_version(cfg['embedding']),'Перед фиксацией восстановите код и веса')
    with db:
        setv(db,'selected4',a.run)
        rid=engine.create_run(db,cfg,'test',transaction=False)
        st.event(db,'final_lock',dict(train=a.run,val=val[a.run],test=rid))
    return run_holdout(db,rid,a.home)

def progress(n,total,label):
    if n<3 or n%50==0 or n+1==total:print(f'[{n}/{total}] {label}',flush=True)

def setup(db,a):
    check(a.data.is_file(),'Нет файла вопросов')
    check(a.documents.is_dir(),'Проверьте каталог документов')
    folder=a.documents.resolve()
    check(folder not in a.data.resolve().parents and folder not in a.home.resolve().parents and
          folder not in a.box.resolve().parents and folder!=st.ROOT.resolve(),'Разделите документы, базу, обмен и датасет')
    check(300<=a.chunk<=4000 and (a.overlap is None or 0<=a.overlap<=a.chunk//3),'Проверьте размер фрагментов')
    if getattr(a,'short_source',None) and not get(db,'snapshot'):
        with loop4.lock(a.short_source/'.loop.lock'):
            continuity.seed(db,a.short_source,folder,a.data)
    if not get(db,'snapshot'):
        print(st.ingest(db,folder,size=a.chunk,overlap=a.overlap),file=sys.stderr,flush=True)
        with db:setv(db,'input_folder4',str(folder))
    else:
        check(get(db,'input_folder4')==str(folder),'В этом проекте уже был другой корпус. Создайте новый проект.')
        index=get(db,'index_options')
        check(index['chunk_chars']==a.chunk and index['overlap_chars']==(min(110,a.chunk//6) if a.overlap is None else a.overlap),'Уже существует иной индекс. Выберите новый проект.')
    warnings=get(db,'warnings',[])
    report={'snapshot':get(db,'snapshot'),'corpus':get(db,'corpus'),'warnings':warnings[:20],'warning_count':len(warnings)}
    if warnings and not a.accept_gaps:
        ex.dump(a.home/'index_warnings.json',warnings)
        raise ValueError('Есть пропуски извлечения. Проверьте index_warnings.json. Для того же снимка возможен --accept-gaps, для исправленного нужен новый проект.')
    if get(db,'dataset4'):
        check(get(db,'dataset4')['sha256']==st.h(a.data.read_bytes()),'Изменился датасет. Используйте новое имя проекта.')
    report['dataset']=ingress.load_dataset(db,a.data)
    if a.op=='init':
        check(a.allow_dot,'Для разрешённого набора добавьте --allow-dot. Без него доступна локальная команда check.')
        preflight=get(db,'preflight4')
        if preflight:
            ids=ingress.sample_ids(db,a.limit,report['dataset']['seed'])
            check(preflight['code']==engine.strategy.revision() and preflight['snapshot']==get(db,'snapshot') and
                  preflight['id_hash']==st.h(js(ids)),'Изменились код, снимок или ID после проверки поиска. Повторите проверку.')
            report['same_preflight_ids']=True
        s=loop4.start(db,ops.profile(a.profile),a.allow_dot,a.epochs,a.limit,a.batch,a.chars,a.patience,a.allow_embedding,a.allow_ctx,a.reuse_identical,a.auto_batch,a.focused,a.check_every)
        report['series']=loop4.summary(db,s)
    return report

def cli(a,root=st.ROOT):
    check(re.fullmatch(r'[A-Za-z0-9_-]{1,48}',a.project) and a.project.lower() not in ('demo','con','aux','prn','nul'),'Нужно отдельное имя проекта латиницей')
    a.home=root/'work'/a.project
    a.box=root/'exchange'/a.project
    if a.op=='send':
        value=ingress.strict_json(sys.stdin.read()) if a.file is None else ex.read(a.file)
        return loop4.send(a.box,value)
    if a.op=='check':
        # Rehearse on an isolated DB. No real project is opened or changed.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a.home=Path(tmp)
            st.init(a.home)
            with closing(st.connect(a.home)) as db:
                if not a.accept_gaps:a.accept_gaps=True
                return setup(db,a)
    if a.op!='init':check((a.home/'lab.sqlite').exists(),'Нет проекта. Запустите init.')
    with (loop4.lock(a.home/'.loop.lock') if a.op!='status' else nullcontext()):
        if a.op=='init':
            check(a.allow_dot,'Для разрешённого набора добавьте --allow-dot. Без него доступна локальная команда check.')
            st.init(a.home)
        with closing(st.connect(a.home)) as db:
            if a.op=='init':return setup(db,a)
            if a.op=='resize':return loop4.resize(db,a.box,a.chars,a.batch)
            if a.op=='status':return loop4.summary(db)
            if a.op=='report':return {'path':loop4.export(db,a.home)}
            if a.op=='val':return validate_set(db,a)
            if a.op=='grade':return grade_local(db,a)
            if a.op=='final':return test_set(db,a)
            if a.op=='gate':
                s=get(db,'cycle4');v=get(db,'validation4',{})
                return ops.gate(db,v[s['runs'][0]],v[a.run or s['best']])
            if a.op in ('watch','step'):
                print('Папка Dot',a.box,flush=True)
                return loop4.drive(db,a.home,a.box,watch=a.op=='watch',poll=a.poll,progress=progress)
    raise ValueError('Неизвестный режим')

def parse(args=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='op',required=True)
    for k in ('check','init','step','watch','status','send','report','val','grade','gate','final','resize'):
        cmd=sub.add_parser(k)
        cmd.add_argument('--project',default='main')
        if k in ('check','init'):
            cmd.add_argument('--documents',type=Path,default=st.ROOT/'documents')
            cmd.add_argument('--data',type=Path,default=st.ROOT/'inbox'/'questions.jsonl')
            cmd.add_argument('--chunk',type=int,default=1050)
            cmd.add_argument('--overlap',type=int)
            cmd.add_argument('--accept-gaps',action='store_true')
        if k=='init':
            cmd.add_argument('--profile',type=Path,default=st.ROOT/'profiles'/'baseline.json')
            cmd.add_argument('--reuse-identical',action='store_true')
            cmd.add_argument('--check-every',type=int,default=10,help='Повтор по одной карточке через N групповых пакетов автооценки. 0 отключает')
            cmd.add_argument('--auto-batch',action='store_true',help='Подбор размера judge по длительности и объёму')
            cmd.add_argument('--focused',action='store_true',help='Одна правка поиска, маршрутизации или общего промпта за раз')
            cmd.add_argument('--allow-dot',action='store_true')
            cmd.add_argument('--allow-embedding',action='append',default=[])
            cmd.add_argument('--allow-ctx',type=int,action='append',default=[])
            for name,d in [('epochs',3),('limit',0),('patience',2),('batch',6),('chars',26000)]:
                cmd.add_argument('--'+name,type=int,default=d)
        if k=='resize':
            cmd.add_argument('--batch',type=int,required=True)
            cmd.add_argument('--chars',type=int,required=True)
        if k in ('step','watch'):cmd.add_argument('--poll',type=float,default=4)
        if k in ('val','grade','gate','final'):cmd.add_argument('--run',default='',required=k in ('grade','final'))
        if k in ('send','grade'):cmd.add_argument('--file',type=Path,required=k=='grade')
        if k=='grade':cmd.add_argument('--who',required=True)
        if k=='final':cmd.add_argument('--finalize',action='store_true')
    return p.parse_args(args)
if __name__=='__main__':
    try:
        result=cli(parse())
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if 'rejected' in result:raise SystemExit(2)
    except KeyboardInterrupt:
        print('Остановлено. Принятые ответы сохранены. Для продолжения запустите watch.');raise SystemExit(130)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error) as e:
        print('Ошибка:',str(e),file=sys.stderr);raise SystemExit(1)
