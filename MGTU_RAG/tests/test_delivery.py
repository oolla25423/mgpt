from unittest import TestCase,skipUnless
from unittest.mock import patch
from contextlib import closing
from tests import test_pipeline as base
from core.storage import *
from core.engine import Index,config,execute,create_run
from core.metrics import decide,details,export_run
from core.epochs import history, evolution
from core.strategy import canonical,options
from core.planner import schedule,verify
from core.packets import make_packets,import_reply
from ops import gate,profile
from vk_bridge import eligible
from importlib.util import find_spec

class Delivery(TestCase):
    setUp=base.Lab.setUp
    entry=base.Lab.entry
    add=base.Lab.add
    trial=base.Lab.trial

    def test_explicit_splits_and_conflict(self):
        d=self.db
        for num,s in enumerate(('train','val','test'),1):
            t=self.entry(num,'D0'+str(num))
            t.update(question_id='X'+str(num),split=s)
            k=add_case(d,t,'Автор','ai')
            approve(d,k,'Рецензент')
        self.assertEqual(freeze(d),dict(dev=1,val=1,test=1))
        self.assertEqual(qget(d,'X2')['split'],'val')
        t=self.entry(10,'D01');t.update(split='test')
        k=add_case(d,t,'Автор','ai');approve(d,k,'Рецензент')
        with self.assertRaises(ValueError):freeze(d)

    def test_guard_external(self):
        self.add(1)
        k=add_case(self.db,self.entry(2),'Другой','external')
        with self.assertRaises(ValueError):approve(self.db,k,'Рецензент')

    def test_two_epochs_and_reply(self):
        d=self.db;k=self.add(1);freeze(d)
        a=self.trial()
        pid=make_packets(d,'judge',a)[0]
        import_reply(d,'Судья',dict(packet=pid,items=[dict(id=k,**base.bad,critical_error=True,correctness=0)]))
        first=details(d,a)[0]['result']['answer']
        pid=make_packets(d,'improve',a)[0]
        change=options({'patterns':True})
        import_reply(d,'Редактор',dict(packet=pid,prompt='',reason='Проверить паттерны',tuning=change))
        self.engine.answer=lambda b:js(dict(answer='Другой вариант',action='ответ',citations=['D01']))
        b=self.trial(tuning=change)
        decide(d,b,k,'Проверка',dict(**base.good,critical_error=False,correctness=1))
        result=history(d,b,self.p/'series')
        self.assertEqual(result[-1]['fixed'],[k])
        self.assertEqual(len(evolution(d,b,k)),2)
        with (self.p/'series'/'history_dev_PRIVATE.csv').open(encoding='utf-8-sig') as f:
            r=next(csv.DictReader(f,delimiter=';'))
            self.assertEqual([r['model_answer_'+str(i)] for i in range(3)],[first,'Другой вариант',''])
            self.assertEqual(r['critical_error_0'],'True')
            self.assertEqual(r['experiment_id_1'],b)
        self.assertNotIn('Закрытый ключ',str(self.engine.calls))
        self.assertEqual(len(self.engine.calls),2)
        self.assertIn('retrieval',details(d,b)[0]['result'])

    def test_no_aliases_or_gold_in_search(self):
        d=self.db;self.add(11);freeze(d)
        cfg=config(d,'mock','mock-embed',1,alias=True,tuning={'patterns':True,'examples':3})
        self.assertEqual(cfg['aliases'],[])
        idx=Index(d,cfg)
        idx.answer(dict(question='Где получить справку?',given='',as_of=''))
        self.assertIn('вымышленном архиве',self.engine.calls[-1]['system'])
        self.assertNotIn('Закрытый ключ',str(self.engine.embed)+str(self.engine.calls))
        self.assertTrue(idx.trace['lex'] and idx.trace['dense'])

    def test_group_variants(self):
        target='апиб-23-1'
        ds=self.p/'groups';ds.mkdir()
        (ds/'test.jsonl').write_text('\n'.join(js(dict(id=cid,text=text,source='каталог')) for cid,text in [
            ('A','АПИб-24-1 расписание сдачи'),('B','АПИБ23-1 расписание сдачи')]),encoding='utf-8')
        home=self.p/'db';init(home)
        with closing(connect(home)) as d:
            ingest(d,ds)
            idx=Index(d,config(d,'mock','',1,tuning={'rerank':'coverage'}))
            for form in ('АПИБ 23 1','апиб23-1','АПИб–23–1','АПИб-23-1'):
                self.assertEqual(canonical(form),target)
                self.assertEqual(idx.rank('Расписание '+form)[0],'B')
            self.assertEqual(idx.rank('АПИб-24-1')[0],'A')

    def test_split_isolation_and_gate(self):
        d=self.db
        for i in range(1,9):self.add(i,cid='D0'+str(i))
        freeze(d)
        a=self.trial('val');b=self.trial('val',tuning={'examples':1})
        with self.assertRaises(ValueError):gate(d,a,b)
        with self.assertRaises(ValueError):self.s.action(d,dict(cmd='pack',kind='judge',local=False,run=a))
        for rid,g in [(a,base.bad),(b,base.good)]:
            for k in rget(d,rid)['ids']:decide(d,rid,k,'Рецензент',dict(**g,critical_error=False))
        self.assertTrue(gate(d,a,b)['candidate'])
        decide(d,b,rget(d,b)['ids'][0],'Рецензент',dict(**base.bad,critical_error=True))
        self.assertFalse(gate(d,a,b)['candidate'])
        c=self.trial('dev');export_run(d,c,self.p/'dev')
        self.assertNotIn(a,(self.p/'dev'/'series'/'configs.json').read_text(encoding='utf-8'))

    def test_skip_missing_and_holdout(self):
        d=self.db;self.add(1);freeze(d)
        a=self.trial()
        m=history(d,a)[0]['metrics']
        self.assertIsNone(m['accuracy']['value'])
        self.assertIsNone(m['critical_error'])
        self.assertEqual(m['pending'],1)
        with self.assertRaises(ValueError):self.trial('external')
        with self.assertRaises(ValueError):self.trial(tuning={'lex_k':0})

    def test_public_vk_filters(self):
        msg={'id':30,'text':'Где взять справку?','peer_id':41,'from_id':41}
        self.assertTrue(eligible(msg,{41}))
        for change in (dict(from_id=12),dict(out=1),dict(peer_id=2000000033),dict(attachments=['doc'])):
            self.assertFalse(eligible({**msg,**change},{41}))
        self.assertFalse(eligible(msg,{12}))

    def test_config_contract(self):
        for path in (ROOT/'profiles').glob('*.json'):profile(path)
        for t in (dict(foo=1),dict(examples=4),dict(temperature=-2),dict(max_tokens=True),dict(patterns='false')):
            with self.assertRaises(ValueError):options(t)

    def test_reject_qa_in_corpus(self):
        home=self.p/'secret';init(home)
        folder=home/'docs';folder.mkdir()
        (folder/'oops.jsonl').write_text(js(dict(id='K',source='x',text='x',expected='секрет')),encoding='utf-8')
        with closing(connect(home)) as d:
            with self.assertRaises(ValueError):ingest(d,folder)
            self.assertIsNone(get(d,'snapshot'))

    def test_validate_schedule_without_solver(self):
        ex=json.loads(readtext(ROOT/'examples'/'plan.json'))
        with self.assertRaises(ValueError):verify(ex,[(0,0),(2,1)])
        with self.assertRaises(ValueError):verify(ex,[(0,0),(0,2)])
        verify(ex,[(0,2),(1,2),(2,1)])
        ex['slots'][0]['confirmed']=False
        with self.assertRaises(ValueError):verify(ex,[])

    @skipUnless(find_spec('ortools'),'Установите planner-requirements.txt для расчёта плана')
    def test_schedule_with_ortools(self):
        ex=json.loads(readtext(ROOT/'examples'/'plan.json'))
        plan=schedule(ex)
        self.assertEqual(plan['status'],'OPTIMAL')
        self.assertEqual([s['id'] for s in plan['visits']],['B','C'])
        self.assertEqual(plan['points'],3)
        ex['busy']=[ex['slots'][-1]]
        self.assertEqual(schedule(ex)['points'],2)
        ex['work'][-1]['points']=4
        self.assertEqual(schedule(ex)['points'],4)

    def test_isolated_deployment_rehearsal(self):
        from rehearsal import run
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):
            mock=profile(ROOT/'profiles'/'baseline.json')
            mock.update(model='mock',embedding='mock-embed')
            f=self.p/'mock.json'
            f.write_text(js(mock),encoding='utf-8')
            target=run(f,self.p)
        self.assertEqual(len(self.engine.calls),6)
        with closing(connect(target)) as db:
            self.assertEqual(one(db,'select count(*) from runs'),2)
            self.assertEqual(one(db,'select count(*) from votes'),0)
        self.assertFalse(one(self.db,'select count(*) from runs'))
