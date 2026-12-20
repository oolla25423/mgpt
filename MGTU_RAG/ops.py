"""Non-interactive local entry points for the deployment agent. Never posts to a chat."""
import argparse, importlib.util, re, platform, sys, json, sqlite3, shutil, time
from pathlib import Path
from contextlib import closing
from core import engine, epochs, storage as st
from core.service import Service
from core.packets import make_packets,folder_export,import_reply
from core.metrics import export_run, compare, details
from core.planner import schedule

def profile(path):
    data=json.loads(st.readtext(Path(path)))
    st.check(set(data)=={'model','embedding','rule','agent','ctx','tuning'},'Ожидается полный файл профиля')
    st.check(type(data['model']) is str and data['model'].strip() and type(data['embedding']) is str,'Проверьте имена моделей')
    st.check(type(data['rule']) is int and type(data['agent']) is bool and data['ctx'] in (4096,8192,16384),'Проверьте rule, agent, ctx')
    data['tuning']=engine.strategy.options(data['tuning'])
    return data

def doctor():
    with closing(sqlite3.connect(':memory:')) as db:db.execute('create virtual table t using fts5(x)')
    return dict(python=sys.version,os=platform.system(),sqlite=sqlite3.sqlite_version,fts5=True,
      optional={k:bool(importlib.util.find_spec(k)) for k in ('numpy','pypdf','ortools','vk_api','sentence_transformers')},
      local_ollama=engine.models(),source=engine.strategy.revision(),free_gib=round(shutil.disk_usage(st.ROOT).free/2**30,1),
      projects=[p.parent.name for p in (st.ROOT/'work').glob('*/lab.sqlite')])

def gate(db,x,y):
    a=st.rget(db,x);b=st.rget(db,y)
    st.check(a['scope']==b['scope']=='val' and a['config']['snapshot']==b['config']['snapshot'],'Нужна одна контрольная выборка val')
    c=compare(db,x,y)
    rows=[details(db,k) for k in (x,y)]
    st.check(c['comparable']==c['ids'] and all(t['reviewer'] and t['grade'].get('critical_error') is not None for side in rows for t in side),'Нужны решения людей и признак критичности по каждому ID')
    new=[t['id'] for s,t in zip(*rows) if t['grade']['critical_error'] and not s['grade']['critical_error']]
    gain=len(c['fixed'])-len(c['lost'])
    return dict(paired=c['ids'],net=gain,new_critical_count=len(new),candidate=gain>0 and not new,
                delta=round(gain/c['ids'],6),manual_release_required=True)

def main(a):
    op=a.op
    st.check(re.fullmatch(r'[A-Za-z0-9_-]{1,48}',a.project) and a.project.lower()!='demo','Нужно отдельное имя проекта')
    if op=='doctor':return doctor()
    if op=='plan':return schedule(json.loads(st.readtext(Path(a.file))))
    if op in ('validate','smoke','run'):
        args=profile(a.profile)
        if op=='validate':return args
        if op=='smoke':
            from check_models import smoke
            st.check(args['embedding'] and args['rule']==1 and args['ctx']==4096 and not args['agent'] and args['tuning']==engine.strategy.DEFAULTS,'Для smoke используйте настройки baseline и выбранные модели')
            r=smoke(args['model'],args['embedding'])
            d=st.ROOT/'work'/'diagnostics';d.mkdir(parents=True,exist_ok=True)
            out=d/('smoke_'+st.uid()+'.json');out.write_text(st.js(r),encoding='utf-8')
            return {'file':str(out),'requests':len(r['rows']),'invalid_refs':sum(bool(t['result']['invalid_refs']) for t in r['rows']),'check_answers_manually':True}
    home=st.ROOT/'work'/a.project
    if op!='index':st.check((home/'lab.sqlite').exists(),'Нет проекта. Сначала index или панель.')
    s=Service(home,st.ROOT/'documents',st.ROOT/'inbox')
    with closing(st.connect(home)) as db:
        if st.get(db,'cycle4'):st.check(op in ('status','backup','gate','export'),'Серия Dot управляется через cycle.py')
        if op=='status':
            return dict(snapshot=st.get(db,'snapshot'),corpus=st.get(db,'corpus'),sealed=st.get(db,'sealed'),
                questions=dict(db.execute("select case when split='' then state else split end,count(*) from questions group by 1")),
                runs=[list(t) for t in db.execute('select id,scope,created from runs order by rowid')])
        if op=='index':
            folder=Path(a.file) if a.file else s.folder
            st.check(folder.is_dir() and folder.resolve() not in (st.ROOT.resolve(),s.box.resolve(),home.resolve()),'Нужен отдельный каталог корпуса')
            msg=st.ingest(db,folder,size=a.chunk)
            return dict(message=msg,snapshot=st.get(db,'snapshot'),corpus=st.get(db,'corpus'),warnings=st.get(db,'warnings')[:20])
        if op=='import':
            return st.import_cases(db,st.readtext(Path(a.file)),a.who,a.origin)
        if op=='newrule':
            return s.action(db,dict(cmd='newrule',parent=a.parent,text=st.readtext(Path(a.file)),why=a.why))
        if op=='backup':return s.action(db,dict(cmd='backup'))
        if op=='gate':return gate(db,a.before,a.run)
        if op=='pack':
            st.check(st.rget(db,a.run)['scope']=='dev','Передавать оптимизатору можно только dev')
            ids=make_packets(db,a.kind,a.run,count=4,budget=24000,compact=a.kind=='improve')
            return folder_export(db,ids,s.output(a.kind))
        if op=='reply':
            raw=st.parse_json(st.readtext(Path(a.file)))
            pid=raw['packet'];row=db.execute('select run,kind from packets where id=?',(pid,)).fetchone()
            st.check(row and row['kind'] in ('judge','improve') and st.rget(db,row['run'])['scope']=='dev','Проверьте пакет dev')
            msg=import_reply(db,a.who,raw)
            return dict(message=msg,history=epochs.refresh(db,home,row['run'],live=True))
        if op=='export':
            return export_run(db,a.run,s.output(a.run))
        if op in ('run','resume'):
            if op=='run':
                st.check(a.scope in ('dev','val'),'Только dev или val. Финальный test открывается в панели.')
                st.check(a.scope=='dev' or a.limit==0,'Val выполняется полностью')
                cfg=engine.config(db,**args)
                rid=engine.create_run(db,cfg,a.scope,a.limit)
            else:rid=a.run
            print('run_id =',rid,flush=True)
            start=time.monotonic()
            try:msg=engine.execute(db,rid)
            finally:out=epochs.refresh(db,home,rid)
            n=st.one(db,"select count(*) from results where run=? and err=''",rid)
            st.check(n==len(st.rget(db,rid)['ids']),f'Незавершённый прогон {rid}, проверьте ошибки и выполните resume')
            return dict(message=msg,history=out,wall_s=round(time.monotonic()-start,2))
        raise ValueError('Неизвестный режим')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('op',choices='doctor validate smoke index import status newrule run resume pack reply export backup plan gate'.split())
    p.add_argument('--profile',default=str(st.ROOT/'profiles'/'baseline.json'))
    p.add_argument('--file',default='');p.add_argument('--project',default='main')
    p.add_argument('--run',default='');p.add_argument('--before',default='')
    p.add_argument('--scope',default='dev');p.add_argument('--limit',type=int,default=0)
    p.add_argument('--chunk',type=int,choices=range(300,4001),metavar='300..4000',default=1050)
    p.add_argument('--who',default='');p.add_argument('--why',default='');p.add_argument('--parent',type=int,default=1)
    p.add_argument('--origin',choices=['ai','human','external'],default='ai')
    p.add_argument('--kind',choices=['judge','improve'],default='judge')
    try:print(json.dumps(main(p.parse_args()),ensure_ascii=False,indent=2))
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error) as e:
        print('Ошибка:',str(e),file=sys.stderr);raise SystemExit(1)
