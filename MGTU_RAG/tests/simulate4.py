"""Offline instrumentation only. Uses neither real models nor Dot. Never touches operational data."""
import csv, json, time, sys, tempfile
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from core import engine,storage as st,loop4,exchange4 as ex,ingress
from tests.stress import FakeEngine
from cycle import parse,cli
import ops

def profile_for(p):
    cfg=ops.profile(st.ROOT/'profiles'/'baseline.json')
    cfg.update(model='mock',embedding='mock-embed')
    ex.dump(p/'mock.json',cfg)
    return p/'mock.json'

def init_args(p,data=None,batch=3,epochs=2):
    return parse(['init','--project','demo4','--allow-dot','--profile',str(profile_for(p)),
            '--batch',str(batch),'--epochs',str(epochs),'--documents',str(st.ROOT/'sample'/'corpus'),
            '--data',str(data or st.ROOT/'sample'/'questions.jsonl')])

def steps(p,cmd='step'):
    return cli(parse([cmd,'--project','demo4']),root=p)

def response(req,better=True):
    if req['task']=='improve':
        return dict(packet=req['packet'],**{**ex.CHANGE,'reason':'Учебная проверка версий, оценок и применения.',
            'prompt':req['base_prompt']+' Разделяй подачу и выдачу. Проверяй принадлежность события к группе.',
            'tuning':{'dense_window':350,'dense_overlap':40,'context_k':4,'lex_k':17}})
    items=[]
    for row in req['data']:
        success=bool(better and req['epoch'] and row['id'].endswith('1'))
        items.append(dict(ex.ITEM,id=row['id'],verdict='верно' if success else 'ошибка',
                       correctness=int(success),supported=success,cause='нет' if success else 'поиск',
                       reason='Только тест протокола. Оценка задана программно.'))
    return dict(packet=req['packet'],items=items)

def fake_server():
    fake=FakeEngine()
    def answer(body):
        entry=json.loads(body['prompt'])
        st.check(set(entry)=={'question','given','as_of','documents'},'Утечка разметки')
        st.check('SECRET_GOLD' not in body['prompt']+body['system'],'Обнаружен скрытый эталон')
        return st.js(dict(answer='Имитация '+('B' if 'подачу и выдачу' in body['system'] else 'A'),
                          action='ответ',citations=[d['id'] for d in entry['documents'][:1]]))
    fake.answer=answer
    return fake

def run(n=10000,adaptive=False):
    t0=time.perf_counter()
    print('ИМИТАЦИЯ. Тест хранения, транспорта и возобновления. Веса и облачные модели не используются.',flush=True)
    fake=fake_server()
    with tempfile.TemporaryDirectory() as td,patch('core.engine.api',fake):
        p=Path(td);data=p/'questions.jsonl'
        with data.open('w',encoding='utf-8') as fp:
            for i in range(n):
                fp.write(st.js(dict(question_id=f'X{i:05}',question='Как получить справку в ситуации '+str(i)+'?',
                           reference_answer='SECRET_GOLD '+str(i),question_type='деталь',answerable=True,split='train',
                           evidence=[dict(id='D01',quote='по предъявлении студенческого билета.')]))+'\n')
        args=init_args(p,data,batch=10 if adaptive else 6)
        args.auto_batch=args.focused=adaptive
        cli(args,p)
        home=p/'work'/'demo4';box=p/'exchange'/'demo4'
        with closing(st.connect(home)) as db:
            rid=st.get(db,'cycle4')['rid']
            engine.execute(db,rid,take=min(7,n))
        result=None
        for j in range(2):
            with closing(st.connect(home)) as db:
                while True:
                    if not result:result=loop4.drive(db,home,box)
                    if result['phase']=='done':break
                    req=ex.read(box/'REQUEST.json')
                    reply=response(req)
                    if adaptive and req['task']=='improve':
                        reply['tuning']={}
                    loop4.send(box,reply)
                    result=loop4.drive(db,home,box)
                    if req['task']=='improve':break
            print('Проход',j,'ответов всего',len(fake.calls),'время',round(time.perf_counter()-t0,2),flush=True)
        with closing(st.connect(home)) as db:
            st.check(st.one(db,'select count(*) from results')==len(fake.calls)==2*n,'Нарушена уникальность')
            st.check(st.one(db,'select count(*) from votes')==2*n,'Потеряны оценки')
            st.check(st.one(db,'pragma integrity_check')=='ok','База повреждена')
            st.check(result['phase']=='done' and len(result['records'])==2,'Нет завершения')
            count=st.one(db,'select count(*) from loop_packets where reply is not null')
        with (home/'reports'/'answers_PRIVATE.csv').open(encoding='utf-8-sig',newline='') as fp:
            rows=csv.DictReader(fp,delimiter=';')
            hits=sum(r['model_answer_0']=='Имитация A' and r['model_answer_1']=='Имитация B' and not r['model_answer_2'] for r in rows)
            st.check(hits==n,'Сбой матрицы')
        print(st.js(dict(simulated=True,adaptive=adaptive,check_batches=[r['check_batches'] for r in result['records']],per_epoch=n,epochs=2,answers=len(fake.calls),votes=2*n,packets=count,verified_ids=hits,
                         judge_batches=[r["judge_batches"] for r in result["records"]],max_chars=[r["max_packet_chars"] for r in result["records"]],database_MiB=round((home/'lab.sqlite').stat().st_size/2**20,2),wall_seconds=round(time.perf_counter()-t0,2))))
if __name__=='__main__':run(int(sys.argv[1]) if len(sys.argv)>1 else 10000,'--auto-batch' in sys.argv)
