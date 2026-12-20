"""Integration checks with MGPT 4.3 sample and fake server. No web, GPU, Dot or real model."""
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from tempfile import TemporaryDirectory
import hashlib, json, sys, argparse
from benchmark import prepare
from hours import Workload, split_search
import replay, contrast, score

def check(root):
    root=prepare(root)
    from core import engine,storage as st
    from tests.simulate4 import init_args,fake_server
    import cycle
    if not __debug__:raise ValueError('Run without -O')
    def row(source,key,value):
        return dict(id=key,source=source,place='1',body='Общая трудоёмкость\n– самостоятельная работа – '+value+' акад. часов;')
    docs=[row('a','1','10,2'),row('b','2','25,1')]
    mapping={'a':'Анализ','b':'Теория'}
    q='На сколько часов отличается самостоятельная работа по «Анализ» и «Теория»?'
    assert Workload(docs,mapping).try_question(q) is None
    tool=Workload(docs,mapping,scoped=True)
    assert '14,9' in tool.try_question(q)['answer']
    assert tool.try_question(q,as_of='2026') is None
    assert tool.try_question(q,given='заочно') is None
    assert tool.try_question('Сколько часов самостоятельной работы по дисциплине «Неизвестный курс»?') is None
    assert tool.try_question(q+' Когда пересдача?') is None
    assert Workload(docs+[row('a','3','11')],mapping,scoped=True).try_question(q) is None
    assert Workload(docs,dict(mapping,c='Анализ'),scoped=True).try_question(q)['action']=='уточнение'
    assert split_search(q,lambda s:['a','b'] if 'анализ' in s else ['b','c'])==['a','b','c']
    assert replay.mix(['1','2'],['2','1'],2,1,60)==['1','2']
    assert replay.mix(['1','2'],['2','1'],1,2,60)==['2','1']
    fake=fake_server()
    with TemporaryDirectory() as td,patch('core.engine.api',fake):
        p=Path(td);args=init_args(p)
        cycle.cli(args,p)
        home=p/'work'/'demo4';path=home/'lab.sqlite'
        with closing(st.connect(home)) as db:
            rid=st.get(db,'cycle4')['rid']
            engine.execute(db,rid)
            assert len(fake.calls)==4
        before=hashlib.sha256(path.read_bytes()).digest()
        report=replay.analyze(path,rid)
        assert report['counts']['answered']==4 and report['counts']['full_questions']==3 and report['counts']['other_action_cases']==1
        assert len(report['first_pass_raw_rrf'])==8
        try:replay.analyze(path,'BAD')
        except ValueError:pass
        else:raise AssertionError
        with closing(replay.readonly(path)) as db:
            try:db.execute("DELETE FROM meta")
            except Exception as exc:assert 'readonly' in str(exc)
            else:raise AssertionError
        folder=p/'results'
        dry=contrast.work(root,path,rid,3,contrast.SHORT,False,None)
        assert len(fake.calls)==4 and dry['n']==3
        res=contrast.work(root,path,rid,3,contrast.SHORT,True,folder)
        assert res['failed_calls']==0 and len(fake.calls)==13
        key=json.loads((folder/'key_PRIVATE.json').read_text(encoding='utf-8'))['key']
        order=list(dict.fromkeys(json.loads(l)['question_id'] for l in (folder/'answers_PRIVATE.jsonl').read_text(encoding='utf-8').splitlines()))
        for i,qid in enumerate(order):
            k=key[qid]
            requests={arm:fake.calls[4+i*3+j] for j,arm in enumerate(k['variants'].values())}
            assert requests['normal']['prompt']==requests['short']['prompt']
            assert requests['normal']['system']==requests['reference']['system']
            assert requests['normal']['system']!=requests['short']['system']
        try:score.summarize(folder)
        except ValueError:pass
        else:raise AssertionError
        target=folder/'grades_PRIVATE.jsonl'
        data=score.read(target)
        with target.open('w',encoding='utf-8') as fp:
            for (qid,letter),r in data.items():
                fp.write(st.js(dict(r,correct=key[qid]['variants'][letter]=='short',critical=False))+'\n')
        summary=score.summarize(folder)['summary']['all']
        assert summary['short_wins']==3 and summary['paired_n']==3
        assert hashlib.sha256(path.read_bytes()).digest()==before
        with closing(st.connect(home)) as db:
            cfg=engine.config(db,'mock','mock-embed',1,tuning=dict(rule_mode='tags'))
            rid=engine.create_run(db,cfg,'dev')
            engine.execute(db,rid)
        start=len(fake.calls)
        ablated=p/'omit_schedule'
        res=contrast.work(root,path,rid,3,contrast.SHORT,True,ablated,omit_rule='schedule')
        assert res['n']>0 and res['failed_calls']==0
        mapping=json.loads((ablated/'key_PRIVATE.json').read_text(encoding='utf-8'))['key']
        order=list(dict.fromkeys(json.loads(l)['question_id'] for l in (ablated/'answers_PRIVATE.jsonl').read_text(encoding='utf-8').splitlines()))
        from core.routing4 import RULES
        omitted=next(row[3] for row in RULES if row[0]=='schedule')
        for i,qid in enumerate(order):
            req={arm:fake.calls[start+i*3+j] for j,arm in enumerate(mapping[qid]['variants'].values())}
            assert req['normal']['prompt']==req['short']['prompt']
            assert omitted in req['normal']['system']
            assert req['normal']['system'].replace('\n'+omitted,'')==req['short']['system']
    print('OK. Rule ablation, field extraction, ambiguity, split, RRF, TRAIN replay, read-only DB, three variants, blind scoring. Simulated model.')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    check(p.parse_args().root)
