from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from tests.stress import FakeEngine
from core.service import Service
from core.storage import *
from core.engine import Index, execute, config,create_run,generate
from core.metrics import *
from core.packets import *
from core.plans import solve

good={'verdict':'верно','cause':'нет','reason':'Опора подтверждает','hallucination':False,'supported':True}
bad={'verdict':'ошибка','cause':'генерация','reason':'Искажён факт','hallucination':True,'supported':False}

class Lab(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        p=self.p=Path(tmp.name)
        s=self.s=Service(p/'run',p/'documents',p/'inbox')
        (s.folder/'data.jsonl').write_bytes((ROOT/'examples'/'chunks.jsonl').read_bytes())
        db=self.db=connect(s.home);self.addCleanup(db.close)
        s.action(db,{'cmd':'index'})
        self.engine=FakeEngine();api=patch('core.engine.api',self.engine)
        api.start();self.addCleanup(api.stop)
    def entry(self,i,cid='D01',fam=''):
        return dict(question='Где моя справка для курса '+str(i)+'?',family=fam or 'тема '+str(i),
                    expected='Закрытый ключ '+str(i),evidence=[dict(id=cid,quote=doc(self.db,cid)['body'])])
    def add(self,i,**kw):
        with self.db:
            k=add_case(self.db,self.entry(i,**kw),'Первый','human')
            approve(self.db,k,'Второй')
        return k
    def trial(self,scope='dev',**kw):
        cfg=config(self.db,'mock','',1,**kw)
        rid=create_run(self.db,cfg,scope);execute(self.db,rid);return rid
    def test_demo(self):
        s=Service(self.p/'demo',self.p/'a',self.p/'b',True)
        d=connect(s.home);self.addCleanup(d.close)
        self.assertEqual(len(hard(d)['cases']),3)
        self.assertEqual(score(details(d,'R-demo'))['accuracy']['value'],0.5)
    def test_index_formats_and_search(self):
        path=self.p/'other';s=Service(path,path/'docs',path/'inbox')
        for ext,txt in [('txt','Ёжик живёт в Магнитогорске.'),('html','<script>секрет</script><p>Общежитие</p>'),('csv','Факультет;Дата\nАСУ;22 декабря')]:
            (s.folder/('test.'+ext)).write_text(txt,encoding='utf-8')
        d=connect(s.home);self.addCleanup(d.close)
        ingest(d,s.folder)
        self.assertEqual(get(d,'corpus')['sources'],3)
        self.assertIn('Ёжик',s.data(d,dict(page='find',q='ежик'))[0]['body'])
        self.assertFalse(s.data(d,dict(page='find',q='секрет')))
        with self.assertRaises(ValueError):ingest(d,s.folder)
    def test_cards(self):
        db=self.db
        s='Вопрос;Ответ;Автор\nГде справка?;В окне;Иван\n'
        import_cases(db,s,'','human');import_cases(db,s,'','human')
        self.assertEqual(one(db,'select count(*) from questions'),1)
        k=one(db,'select id from questions')
        self.assertEqual(qget(db,k)['body']['expected'],'В окне')
        with self.assertRaises(ValueError):approve(db,k,'Иван')
        with self.assertRaises(ValueError):approve(db,k,'Другой')
        with db:approve(db,k,'Другой',change={'family':'общая','evidence':self.entry(1)['evidence']})
        self.assertEqual(qget(db,k)['state'],'accepted')
    def test_ensemble_transaction_and_approval(self):
        d=self.db;pid=make_packets(d,'generate',count=10)[0]
        a=self.entry(1);b=self.entry(2);b['evidence'][0]['quote']='Сочинил'
        with self.assertRaises(ValueError):import_reply(d,'ChatGPT',dict(packet=pid,items=[a,b]))
        self.assertEqual(one(d,'select count(*) from questions'),0)
        import_reply(d,'ChatGPT',dict(packet=pid,items=[a]))
        import_reply(d,'Gemini',dict(packet=pid,items=[a]))
        self.assertEqual(one(d,'select count(*) from questions'),1)
        k=one(d,'select id from questions')
        pid=make_packets(d,'verify')[0]
        j=dict(packet=pid,items=[dict(id=k,**good)])
        with self.assertRaises(ValueError):import_reply(d,'Verifier',dict(packet=pid,items=[]))
        import_reply(d,'ChatGPT',j)
        act=dict(cmd='batch_review',who='Куратор',ids=[k])
        with self.assertRaises(ValueError):self.s.action(d,act)
        import_reply(d,'Gemini',j)
        self.s.action(d,act)
        self.assertEqual(qget(d,k)['state'],'accepted')
    def test_family_split_and_seal(self):
        d=self.db
        for i in range(1,9):self.add(i,cid=f'D0{i}')
        linked=self.add('близнец',cid='D03',fam='тема 2')
        sizes=freeze(d)
        self.assertTrue(all(sizes.values()))
        self.assertEqual(one(d,"select count(distinct split) from questions where family in ('тема 2','тема 3')"),1)
        with self.assertRaises(ValueError):approve(d,linked,'Эксперт',False)
        val=self.trial('val',alias=True)
        for k in rget(d,val)['config']['aliases']:self.assertEqual(qget(d,k)['split'],'dev')
        with self.assertRaises(ValueError):make_packets(d,'improve',val)
        test=self.trial('test')
        self.assertEqual(get(d,'sealed'),test)
        with self.assertRaises(ValueError):self.trial('test')
        with self.assertRaises(ValueError):self.s.action(d,dict(cmd='newrule',parent=1,text='Очень важная инструкция',why='нельзя'))
    def test_no_answer_leak_agent_and_vectors(self):
        d=self.db;k=self.add(1);freeze(d)
        def output(body):
            self.assertNotIn('Закрытый ключ',body['prompt'])
            if len(self.engine.calls)==1:return js({'action':'search','query':'где консультация'})
            return js({'action':'ответ','answer':'Окно 7','citations':['D01','NO-SOURCE']})
        self.engine.answer=output
        cfg=config(d,'mock','mock-embed',1,True,True)
        rid=create_run(d,cfg,'dev')
        execute(d,rid)
        row=details(d,rid)[0]
        self.assertEqual(len(self.engine.calls),2)
        self.assertEqual(row['result']['invalid_refs'],['NO-SOURCE'])
        self.assertTrue(row['rank'])
        self.assertFalse(any('Закрытый ключ' in e for e in self.engine.embed))
        used=len(self.engine.embed)
        idx=Index(d,cfg);idx.rank('где консультация')
        self.assertEqual(len(self.engine.embed),used)
    def test_pilot_never_counts(self):
        d=self.db
        with d:k=add_case(d,self.entry(1),'Автор','human')
        pilot=self.trial('pilot')
        self.assertEqual(details(d,pilot)[0]['expected'],'')
        with self.assertRaises(ValueError):make_packets(d,'judge',pilot)
        with self.assertRaises(ValueError):decide(d,pilot,k,'Оценка',bad)
        with d:approve(d,k,'Оппонент')
        for i in range(2,7):self.add(i,cid='D0'+str(i))
        self.assertGreater(freeze(d)['val'],0)
        self.assertEqual(qget(d,k)['split'],'dev')
        rid=self.trial()
        decide(d,rid,k,'Судья',bad)
        self.assertEqual(len(hard(d)['cases']),0)
    def test_consensus_first_error_compare_and_export(self):
        d=self.db;k=self.add(1);freeze(d)
        a=self.trial()
        pid=make_packets(d,'judge',a)[0]
        for m,g in [('A',good),('B',bad)]:
            import_reply(d,m,dict(packet=pid,items=[dict(id=k,**g)]))
        self.assertEqual(score(details(d,a))['graded'],0)
        self.assertFalse(hard(d)['cases'])
        decide(d,a,k,'Аудитор',bad)
        pid=make_packets(d,'improve',a)[0]
        import_reply(d,'C',dict(packet=pid,prompt='Проверяй действующую редакцию',reason='ошибка'))
        self.assertEqual(one(d,'select count(*) from rules'),1)
        b=self.trial();decide(d,b,k,'Аудитор',good)
        self.assertEqual(compare(d,a,b)['fixed'],[k])
        self.assertEqual(hard(d)['cases'][0]['run'],a)
        export_hard(d,self.p/'hard');export_run(d,a,self.p/'audit')
        item=json.loads((self.p/'hard'/'questions_only.jsonl').read_text(encoding='utf-8'))
        self.assertEqual(set(item),{'question','id','as_of','given'})
    def test_engine_failure_resume(self):
        d=self.db
        for i in range(3):self.add(i)
        freeze(d)
        rid=create_run(d,config(d,'mock','',1),'dev')
        def fail(_):raise ValueError('Технический сбой')
        self.engine.answer=fail
        with self.assertRaises(ValueError):execute(d,rid)
        self.assertEqual(score(details(d,rid))['tech'],3)
        self.engine.digest='other'
        with self.assertRaises(ValueError):execute(d,rid)
        self.engine.digest='fixed';self.engine.answer=None
        execute(d,rid)
        self.assertEqual(score(details(d,rid))['done'],3)
        for k in rget(d,rid)['ids']:decide(d,rid,k,'Проверка',bad)
        self.assertFalse(hard(d)['cases'])
    def test_local_teacher(self):
        d=self.db
        ids=make_packets(d,'generate',local=True)
        def gen(body):
            header,raw=body['prompt'].split('\n\n')
            pid=re.search(r'"packet":"(P\w+)"',header).group(1)
            doc=json.loads(raw)['data'][0]
            return js(dict(packet=pid,items=[self.entry(doc['id'],doc['id'])]))
        self.engine.answer=gen
        for _ in range(2):local_packets(d,ids,'mock-author',self.s.home,lambda *a:None)
        self.assertEqual(len(self.engine.calls),len(ids))
        self.assertEqual(one(d,'select count(*) from questions'),len(ids))
    def test_gguf_and_occ(self):
        d=self.db
        for model in ('cpp:gguf','occ:gguf'):
            cfg=config(d,model,'',1)
            out=Index(d,cfg).answer({'question':'Где получить справку?','given':'','as_of':''})
            self.assertEqual(out['answer'],'Демо')
    def test_plan(self):
        score0,plans=solve({'ММ':4,'1С':3},{'пн':{'ММ':2},'вт':{'ММ':2,'1С':2},'ср':{'ММ':2},'чт':{'ММ':2},'пт':{'1С':2}})
        self.assertEqual(score0,(7,2,11))
        self.assertTrue(all(p['вт'][0]=='1С' for p in plans))
    def test_external_and_sealed_config(self):
        d=self.db
        with d:
            k=add_case(d,self.entry(54,'D08'),'Другой вуз','external')
            approve(d,k,'Рецензент')
        self.assertEqual(qget(d,k)['split'],'external')
        for i in range(1,8):self.add(i,cid=f'D0{i}')
        self.assertEqual(sum(freeze(d).values()),7)
        self.trial('test')
        with self.assertRaises(ValueError):self.trial('external',agent=True)
        a=self.trial('external')
        self.assertEqual(rget(d,a)['ids'],[k])
        with self.assertRaises(ValueError):make_packets(d,'improve',a)
    def test_suggest_proof_for_raw_question(self):
        d=self.db
        import_cases(d,'Где получить готовую справку об обучении?','Пётр','human')
        k=one(d,'select id from questions')
        pid=make_packets(d,'verify')[0]
        proposal=self.entry(1)
        import_reply(d,'Редактор',dict(packet=pid,items=[dict(id=k,verdict='верно',reason='дословно',draft=proposal)]))
        grade=votes(d,'verify')[k]['Редактор']
        self.assertEqual(grade['verdict'],'спорно')
        self.assertEqual(grade['draft']['evidence'],proposal['evidence'])
        self.assertEqual(qget(d,k)['state'],'pending')
    def test_compact_edits_and_rechecks(self):
        d=self.db;keys=[self.add(i) for i in range(10)]
        freeze(d);rid=self.trial()
        for k in keys:decide(d,rid,k,'Ручная оценка',bad)
        packets=make_packets(d,'improve',rid,count=3,compact=True)
        self.assertEqual(len(packets),1)
        text=one(d,'select prompt from packets where id=?',packets[0])
        payload=json.loads(text.split('\n\n')[-1])
        self.assertEqual(payload['all_errors_by_cause'],{'генерация':10})
        self.assertEqual(len(payload['data']),3)
        with self.assertRaises(ValueError):make_packets(d,'judge',rid,dispute=True)
    def test_diagnostics(self):
        from check_models import smoke
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):report=smoke('mock','mock-embed')
        self.assertEqual(len(report['rows']),3)
    def test_pause_resume_packet_series(self):
        d=self.db;ids=make_packets(d,'generate',count=1)
        self.assertEqual(len(ids),8)
        def pause(i,n,t):
            if i>=3:raise InterruptedError('Пауза')
        def gen(body):
            pid=re.search(r'"packet":"(P\w+)"',body['prompt']).group(1)
            return js(dict(packet=pid,items=[],reason='Недостаточно данных'))
        self.engine.answer=gen
        with self.assertRaises(InterruptedError):local_packets(d,ids,'mock-author',self.s.home,pause)
        self.assertEqual(one(d,'select count(*) from deliveries'),3)
        local_packets(d,ids,'mock-author',self.s.home,lambda *a:None)
        self.assertEqual(len(self.engine.calls),len(ids))
