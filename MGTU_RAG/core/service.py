"""Сервис для одного локального оператора. Параллельных запусков моделей нет."""
from .engine import *
from .packets import *
from . import epochs,planner
import tempfile,threading,traceback,subprocess,sys
def seed_demo(home):
    init(home)
    db=connect(home)
    if get(db,'demo'):
        db.close();return
    check(not get(db,'snapshot'),'Для демо нужна отдельная пустая папка')
    with tempfile.TemporaryDirectory() as td:
        (Path(td)/'demo.jsonl').write_bytes((ROOT/'examples'/'chunks.jsonl').read_bytes())
        ingest(db,td)
    with db:
        for i,d in enumerate(read_cases(readtext(ROOT/'examples'/'cards.txt'))):
            qid=add_case(db,d,('Разметчик А','Разметчик Б','Разметчик В')[i%3],'demo')
            approve(db,qid,'Учебный пример')
            db.execute("update questions set split=? where id=?",(d['Выборка'],qid))
        ids=[r[0] for r in db.execute("select id from questions where split='dev' order by rowid")]
        cfg=dict(model='ИМИТАЦИЯ',rule=1,prompt=one(db,'select body from rules'),snapshot=get(db,'snapshot'),aliases=[],agent=False,embedding='',ctx=4096)
        db.execute('insert into runs values(?,?,?,?,?)',('R-demo','dev',js(cfg),js(ids),now()))
        for i,k in enumerate(ids):
            b=qget(db,k)['body']
            ids1=[d['id'] for d in b['evidence']]
            example=['В окне 3.','22 декабря в 16:00. Защиту обязательно примут.','Для какой группы?','На вторник назначьте обе встречи.','Данных о дате выплаты нет.','Помогаю по вопросам МГТУ.'][i]
            fail=i in (0,1,3)
            t=dict(top5=ids1,context=ids1,answer=example,action=b['action'],citations=ids1,invalid_refs=[],seconds=0,calls=[])
            db.execute("insert into results(run,qid,data,err,created) values('R-demo',?,?,'',?)",(k,js(t),now()))
            g=dict(verdict='ошибка' if fail else 'верно',reason='Учебная имитация. '+b['trap'] if fail else 'Смысл соответствует ключу',
                   cause=('план' if i==3 else 'генерация') if fail else 'нет',hallucination=fail,supported=not fail if ids1 else None)
            db.execute("insert into decisions values('R-demo',?,?,?,?)",(k,'Демо',js(g),now()))
        setv(db,'demo',True)
    db.close()

class Service:
    def __init__(self,home,folder,box,demo=False):
        self.home=Path(home);self.folder=Path(folder);self.box=Path(box)
        self.out=self.home/'exports'
        for p in (self.home,self.folder,self.box,self.out):p.mkdir(parents=True,exist_ok=True)
        if demo:seed_demo(self.home)
        else:init(self.home)
        self.job={'busy':False}
        self.lock=threading.Lock();self.cancel=threading.Event()
    def progress(self,n,total,label):
        if self.cancel.is_set():raise InterruptedError('Приостановлено. Прогресс SQLite сохранён.')
        self.job.update(n=n,total=total,label=label)
    def start(self,a):
        if a['cmd']=='pause':
            self.cancel.set();return 'Остановка после текущего шага'
        with self.lock:
            check(not self.job['busy'],'Дождитесь окончания операции')
            self.cancel.clear()
            self.job={'busy':True,'label':'Подготовка','n':0,'total':0,'cmd':a['cmd'],'id':uid()}
            threading.Thread(target=self.worker,args=(a,),daemon=True).start()
            return self.job['id']
    def worker(self,a):
        db=connect(self.home)
        try:
            oldrun=one(db,'select coalesce(max(rowid),0) from runs')
            oldvote=one(db,'select coalesce(max(rowid),0) from votes')
            v=self.action(db,a)
            db.commit()
            if a['cmd'] in ('run','resume','decision','import','folder_import','pack','retry_packets'):
                # Track only the cohorts touched by the current action.
                affected=set()
                for row in db.execute('select id from runs where rowid>?',(oldrun,)):affected.add(row[0])
                for row in db.execute("select distinct run from votes where rowid>? and kind='judge'",(oldvote,)):affected.add(row[0])
                if a['cmd'] in ('resume','decision'):affected.add(a['run'])
                for run in affected:epochs.refresh(db,self.home,run,live=a['cmd'] not in ('run','resume'))
            self.job.update(message=v,success=True)
        except Exception as e:
            db.rollback()
            self.job.update(message=str(e) or type(e).__name__,success=False)
            if not isinstance(e,(ValueError,InterruptedError)):traceback.print_exc()
        finally:
            db.close();self.job['busy']=False
    def output(self,prefix):return self.out/(prefix+'_'+uid())
    def action(self,db,a):
        c=a['cmd'];who=a.get('who','').strip();rid=a.get('run','')
        check(not get(db,'sealed') or c not in ('freeze','newrule'),'Тест уже открыт. Новую версию готовьте в отдельном проекте.')
        if get(db,'cycle4'):
            check(c in ('plan','history','folder','backup','export','ask'),'Серия Dot управляется через cycle.py. Ручное изменение данных отключено.')
        if c=='plan':return planner.schedule(a['payload'])
        if c=='history':return epochs.refresh(db,self.home,rid)
        if c=='folder':
            p={'documents':self.folder,'inbox':self.box,'exports':self.out,'project':self.home}[a['which']]
            if os.name=='nt':os.startfile(str(p))
            return str(p.resolve())
        if c=='index':return ingest(db,self.folder,self.progress)
        if c=='docs_export':
            f=self.output('fragments').with_suffix('.jsonl')
            with f.open('x',encoding='utf-8') as fp:
                for d in db.execute('select * from docs'):
                    fp.write(js(dict(id=d['id'],text=d['body'],source=d['source'],location=d['place'],snapshot=get(db,'snapshot')))+'\n')
            return str(f)
        if c=='candidates':
            drafts=[qget(db,r[0]) for r in db.execute("select id from questions where origin='ai' and state='pending' order by rowid")]
            check(drafts,'Нет ожидающих синтетических карточек')
            f=self.output('candidates').with_suffix('.jsonl')
            with f.open('x',encoding='utf-8') as out:
                for q in drafts:
                    out.write(js(dict(**q['body'],id=q['id'],author=q['author'],origin='ai',snapshot=get(db,'snapshot')))+'\n')
            return f'Кандидатов {len(drafts)}. Передайте только координатору проверки. {f}'
        if c=='gaps':
            linked=set()
            for row in db.execute("select body from questions where state='accepted'"):
                linked.update(t['id'] for t in json.loads(row['body'])['evidence'])
            f=self.output('no_approved_cases').with_suffix('.jsonl')
            count=0
            with f.open('x',encoding='utf-8') as fp:
                for d in db.execute('select * from docs'):
                    if d['id'] not in linked:
                        fp.write(js(dict(id=d['id'],text=d['body'],source=d['source'],location=d['place']))+'\n')
                        count+=1
            return str(count)+' фрагментов без подтверждённых опор. '+str(f)
        if c=='import':
            check(get(db,'snapshot'),'Нет снимка базы')
            if a['mode']=='reply':return import_reply(db,who,a['text'])
            return import_cases(db,a['text'],who,a['origin'])
        if c=='folder_import':
            check(get(db,'snapshot'),'Нет снимка базы')
            return merge_folder(db,self.box,who,a['mode'],a['origin'])
        if c=='review':
            with db:approve(db,a['qid'],who,a['accept'],a.get('change'),a.get('notes',''))
            return 'Карточка сохранена'
        if c=='batch_review':
            approved=votes(db,'verify')
            with db:
                for k in a['ids']:
                    q=qget(db,k);vs=approved[k]
                    check(q['state']=='pending' and consensus(vs).get('verdict')=='верно' and q['body']['action'] not in ('отказ','частичный ответ','план','конфликт','уточнение') and
                          any(norm(person)!=norm(q['author']) for person in vs),'Нет независимого согласия по '+k)
                    approve(db,k,who,True)
            return f"Принято {len(a['ids'])}"
        if c=='freeze':return freeze(db,dev_only=a.get('all_dev',False),human_dev=a.get('human_dev',False))
        if c=='pack':
            if a['kind']=='judge' and rget(db,rid)['scope']!='dev':
                check(a.get('local'), 'Val, test и external проверяйте локально или вручную')
            local=a['local']
            ids=make_packets(db,a['kind'],rid,a['count'],a['budget'],a['n'],local,a.get('compact',False),a.get('dispute',False),a.get('focus',''),a.get('style','any'))
            folder=self.output(a['kind'])
            with db:setv(db,'series_'+a['kind'],ids)
            if local:return local_packets(db,ids,a['model'],self.home,self.progress,a['ctx'])
            return folder_export(db,ids,folder)
        if c=='retry_packets':
            ids=get(db,'series_'+a['kind'])
            check(ids,'Сначала создайте серию этого типа')
            if a.get('save') and a['kind']=='judge':
                check(all(rget(db,one(db,'select run from packets where id=?',k))['scope']=='dev' for k in ids),'Контрольные пакеты остаются локально')
            if a.get('save'):return folder_export(db,ids,self.output('copy'))
            return local_packets(db,ids,a['model'],self.home,self.progress,a['ctx'])
        if c in ('ask','run','vectors'):
            series=get(db,'cycle4') if c=='ask' else None
            if series:
                rid=get(db,'selected4') or series['best'] or series['runs'][0]
                cfg=rget(db,rid)['config']
                check(cfg['snapshot']==get(db,'snapshot') and cfg['code_hash']==strategy.revision()
                      and cfg['model_ver']==fingerprint(cfg['model']) and cfg['embed_ver']==embedding_version(cfg['embedding']),
                      'Не совпадают код, снимок или версия модели выбранного прогона')
            else:
                cfg=config(db,**a['settings'])
            if c=='run':
                rid=create_run(db,cfg,a['scope'],a.get('limit',0))
                return execute(db,rid,self.progress)
            idx=Index(db,cfg,self.progress)
            if c=='vectors':return 'Готово. Фрагментов '+str(len(idx.ids))
            check(a['question'].strip(),'Введите вопрос')
            inp={'question':a['question'],'given':a.get('given',''),'as_of':a.get('as_of','') or ('' if series else datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5))).isoformat(timespec='minutes'))}
            data=idx.answer(inp)
            data['documents']=[idx.docs[k] for k in data['context']]
            if series:
                data['source_run']=rid
                data['config_id']=h(js(cfg))[:16]
            return data
        if c=='resume':return execute(db,rid,self.progress)
        if c=='decision':
            decide(db,rid,a['qid'],who,a['grade'])
            return 'Решение сохранено'
        if c=='export':return export_run(db,rid,self.output(rid))
        if c=='hard':return export_hard(db,self.output('challenge'))
        if c=='newrule':
            text=a['text'].strip()
            check(15<=len(text)<=5000 and a['why'].strip(),'Укажите текст (15–5000 знаков) и причину')
            check(one(db,'select count(*) from rules where id=?',a['parent']),'Нужен родитель')
            check(not one(db,'select 1 from rules where body=?',text),'Такая инструкция уже существует')
            with db:rid=db.execute("insert into rules(parent,body,why,created) values(?,?,?,?)",(a['parent'],text,a['why'],now())).lastrowid
            return f'Создана версия {rid}. Выберите её в настройках запуска.'
        if c=='backup':
            target=self.output('backup').with_suffix('.sqlite')
            copy=sqlite3.connect(target)
            try:db.backup(copy)
            finally:copy.close()
            return 'Содержит ключи. '+str(target)
        raise ValueError('Неизвестная команда')
    def data(self,db,q):
        page=q.get('page','main');rid=q.get('run','')
        if page=='cycle':
            from .loop4 import summary
            return summary(db)
        if page=='job':return self.job.copy()
        if page=='models':
            m=list(models())
            try:cpp=[x['id'] for x in api(8080,'/v1/models',timeout=2)['data']]
            except Exception:cpp=[]
            return dict(tags=m,cpp=cpp)
        if page=='epochs':
            r=rget(db,rid)
            return dict(rows=epochs.history(db,rid),questions=[[k,qget(db,k)['body']['question']] for k in r['ids']])
        if page=='evolution':return epochs.evolution(db,rid,q['id'])
        if page=='main':
            qcounts={r[0]:r[1] for r in db.execute("select case when split='' then state else split end,count(*) from questions group by 1")}
            runs=[]
            for row in db.execute('select id from runs order by rowid desc'):
                r=rget(db,row[0]);cfg=r['config']
                runs.append(dict(id=r['id'],n=len(r['ids']),done=one(db,"select count(*) from results where run=? and err=''",r['id']),
                                 model=cfg['model'],rule=cfg['rule'],scope=r['scope'],created=r['created'],
                                 settings=dict(model=cfg['model'],embedding=cfg['embedding'],ctx=cfg['ctx'],rule=cfg['rule'],
                                     agent=cfg['agent'],alias=False,tuning=cfg.get('tuning',strategy.DEFAULTS))))
            linked=set();accepted=set()
            for row in db.execute("select state,body from questions where state!='rejected'"):
                for e in json.loads(row['body'])['evidence']:
                    linked.add(e['id'])
                    if row['state']=='accepted':accepted.add(e['id'])
            series=get(db,'cycle4')
            chosen=(get(db,'selected4') or series['best'] or series['runs'][0]) if series else None
            return dict(managed=bool(series),ask_run=chosen,tuning=strategy.DEFAULTS,example_plan=readtext(ROOT/'examples'/'plan.json'),linked=len(linked),covered=len(accepted),project=self.home.name,snapshot=get(db,'snapshot',''),corpus=get(db,'corpus',{}),counts=qcounts,runs=runs,
                   demo=get(db,'demo',False),sealed=get(db,'sealed'),warnings=get(db,'warnings',[])[:60],
                   rules=[dict(x) for x in db.execute('select * from rules order by id desc')],
                   packets=one(db,'select count(*) from packets'),replies=one(db,'select count(*) from deliveries'),
                   suggestions=[dict(id=r['packet'],model=r['who'],run=r['run'],body=json.loads(r['raw'])) for r in db.execute("select d.*,p.run from deliveries d join packets p on d.packet=p.id where p.kind='improve' order by d.rowid desc limit 60")],
                   directory=str(self.home.resolve()),docs=str(self.folder.resolve()),inbox=str(self.box.resolve()))
        if page=='series':
            ids=get(db,'series_'+q['kind'],[])
            if not ids:return {}
            ready=collections.Counter()
            sent=0
            for k in ids:
                vs=db.execute('select who from deliveries where packet=?',(k,)).fetchall()
                if vs:sent+=1
                ready.update([r[0] for r in vs])
            return dict(total=len(ids),answered=sent,by_model=dict(ready),run=one(db,'select run from packets where id=?',ids[0]))
        if page=='find':
            s=q.get('q','').strip()
            if s and match(s):
                ids=[r[0] for r in db.execute('select id from ft where ft match ? order by bm25(ft),id limit 24',(match(s),))]
                if one(db,'select id from docs where id=?',s):ids.insert(0,s)
            else:ids=[r[0] for r in db.execute('select id from docs limit 24')]
            return [doc(db,k) for k in dict.fromkeys(ids)]
        if page=='cards':
            vs=votes(db,'verify');independent=votes(db,'solve');state=q.get('state','pending');offset=int(q.get('offset',0))
            results=[]
            for r in db.execute('select id from questions where state=? order by rowid limit 30 offset ?',(state,offset)):
                t=qget(db,r[0]);v=vs[t['id']]
                t.update(solutions=independent[t['id']],opinions=v,verdict=consensus(v).get('verdict',''),sources=[doc(db,e['id']) for e in t['body']['evidence']])
                results.append(t)
            return dict(rows=results,total=one(db,'select count(*) from questions where state=?',state))
        if page=='progress':return hard(db)
        if page=='report':
            items=details(db,rid)
            stats=score(items);confirmed=score(items,True)
            for it in items:
                it['result'].pop('calls',None)
            return dict(summary=stats,human=confirmed,rows=items)
        if page=='context':
            t=one(db,"select data from results where run=? and qid=? and err=''",rid,q['id'])
            if not t:return []
            return [doc(db,k) for k in json.loads(t)['context']]
        if page=='compare':return compare(db,q['a'],q['b'])
        raise ValueError('Нет страницы')
