"""Нагрузочный тест очереди. Веса и реальные студенческие данные не нужны."""
from core.service import Service
from core.engine import config, create_run, execute
from core.storage import js, connect, one, qget, rget, approve, freeze, ROOT
from core.packets import make_packets, import_reply
from core.metrics import score, details, hard, decide, export_run
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import json,time
from contextlib import closing

class FakeEngine:
    def __init__(self):self.calls=[];self.embed=[];self.answer=None;self.digest='fixed'
    def __call__(self,port,route,body=None,timeout=None):
        if route=='/api/tags':return {'models':[{'name':x,'digest':self.digest} for x in ('mock','mock-embed','mock-author','mock-check')]}
        if route=='/v1/models':return {'data':[{'id':'gguf'}]}
        if route=='/api/embed':
            self.embed+=body['input']
            return dict(embeddings=[[1,1 if 'окно' in s else 0,1.5 if 'справк' in s else 0] for s in body['input']])
        if route=='/api/generate':
            self.calls.append(body)
            if self.answer:return {'response':self.answer(body)}
            entry=json.loads(body['prompt'])
            if set(entry)!={'question','as_of','given','documents'}:raise AssertionError('Утечка полей эталона')
            return {'response':js(dict(answer='Имитация ответа',action='ответ',citations=['D01']))}
        if route=='/v1/chat/completions':
            return dict(choices=[dict(message=dict(content=js({'answer':'Демо','citations':[1]})))])
        raise AssertionError(route)

def require(cond):
    if not cond:raise AssertionError('Сбой проверки нагрузки')

def run():
    t0=time.perf_counter()
    print('ИМИТАЦИЯ. Проверяем код очереди, исключаем реальные вызовы LLM.')
    fake=FakeEngine()
    with TemporaryDirectory() as td,patch('core.engine.api',fake):
        p=Path(td)
        s=Service(p/'run',p/'documents',p/'inbox')
        (s.folder/'data.jsonl').write_bytes((ROOT/'examples'/'chunks.jsonl').read_bytes())
        with closing(connect(s.home)) as db:
            s.action(db,{'cmd':'index'})
            ids=make_packets(db,'generate',count=1,n=25)
            total=0
            for i in range(5):
                for pid in ids:
                    cid=json.loads(one(db,'select ids from packets where id=?',pid))[0]
                    quote=one(db,'select body from docs where id=?',cid)
                    rows=[]
                    for j in range(25):
                        total+=1
                        rows.append(dict(question='Где получить справку, сценарий '+str(total)+'?',expected='Эталон-секрет '+str(total),
                             family='семья '+str(total),evidence=[dict(id=cid,quote=quote)]))
                    import_reply(db,'Генератор '+str(i),dict(packet=pid,items=rows))
            require(total==1000)
            for pid in make_packets(db,'verify',count=16,budget=30000):
                keys=json.loads(one(db,'select ids from packets where id=?',pid))
                import_reply(db,'Независимый проверяющий',dict(packet=pid,items=[dict(id=k,verdict='верно',reason='тест') for k in keys]))
                s.action(db,dict(cmd='batch_review',who='Оператор',ids=keys))
            sizes=freeze(db,dev_only=True)
            require(sizes['dev']==1000)
            cfg=config(db,'mock','mock-embed',1)
            rid=create_run(db,cfg,'dev')
            print(execute(db,rid,take=37))
            require(len(fake.calls)==37)
        with closing(connect(s.home)) as db:
            print(execute(db,rid))
            print(execute(db,rid))
            require(len(fake.calls)==1000 and not any('Эталон-секрет' in x['prompt'] for x in fake.calls))
            print('Обработано 1000 различных ID, пропусков и дублей нет.')
            judge=make_packets(db,'judge',rid,count=8,budget=24000)
            grade=dict(verdict='ошибка',cause='генерация',reason='Только проверка кода',supported=False,hallucination=False)
            for pid in judge:
                keys=json.loads(one(db,'select ids from packets where id=?',pid))
                import_reply(db,'Рецензент',dict(packet=pid,items=[dict(id=k,**grade) for k in keys]))
            require(score(details(db,rid))['graded']==1000 and not hard(db)['cases'])
            for k in rget(db,rid)['ids'][:20]:
                decide(db,rid,k,'Ручная проверка',grade)
            require(len(hard(db)['cases'])==20)
            edit=make_packets(db,'improve',rid,count=10,budget=30000)
            import_reply(db,'Редактор',dict(packet=edit[0],prompt='Демонстрационная редакция начального правила.',reason='Тест обмена'))
            export_run(db,rid,p/'export')
            require(len((p/'export'/'details.jsonl').read_text(encoding='utf-8').splitlines())==1000)
            print('Проверено 1000 оценок. Пакетов для судьи',len(judge),'для изменения правила',len(edit))
    print('OK. Длительность проверки инфраструктуры',round(time.perf_counter()-t0,2),'с. Время работы реальных моделей измеряется отдельно.')
if __name__=='__main__':run()
