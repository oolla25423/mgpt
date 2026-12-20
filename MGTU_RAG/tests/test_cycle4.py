from contextlib import closing, redirect_stdout
import csv, io, json, os, tempfile, time, threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from core import storage as st, loop4, exchange4 as ex, ingress, engine
from tests.simulate4 import init_args,fake_server,steps,response
from cycle import cli, parse

class CycleTests(TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.p=p=Path(td.name);self.home=p/'work'/'demo4';self.box=p/'exchange'/'demo4'
        self.fake=fake_server()
        mock=patch('core.engine.api',self.fake)
        mock.start();self.addCleanup(mock.stop)
        self.quiet=redirect_stdout(io.StringIO());self.quiet.__enter__()
        self.addCleanup(self.quiet.__exit__,None,None,None)
    def start(self,**params):
        args=init_args(self.p,**params)
        return cli(args,self.p)
    def step(self):
        return steps(self.p)
    def req(self):
        return ex.read(self.box/'REQUEST.json')
    def send(self,value=None):
        loop4.send(self.box,response(self.req()) if value is None else value)
        return self.step()
    def finish(self):
        s=self.step()
        for i in range(10):
            if s['phase']=='done':return s
            s=self.send()
        self.fail('Цикл не завершился')
    def test_isolation_metrics_and_holdouts(self):
        self.start(batch=4)
        self.assertEqual(self.step()['phase'],'judge')
        self.assertEqual(self.send()['phase'],'improve')
        p=self.req()
        self.assertNotIn('S005',st.js(p));self.assertNotIn('S006',st.js(p))
        self.assertEqual(self.send()['phase'],'judge')
        r=self.send()
        self.assertEqual(r['phase'],'done')
        self.assertEqual(len(self.fake.calls),8)
        self.assertEqual(r['records'][1]['fixed'],1)
        self.assertEqual(r['best'],r['run'])
        for b in self.fake.calls:
            self.assertNotIn('выдача справки',b['prompt'])
            self.assertNotIn('Сверить старое',b['prompt'])
            self.assertNotIn('Синтетика',b['prompt'])
            self.assertNotIn('S001',b['prompt'])
            self.assertNotIn('редкий факт',b['prompt'])
        out=self.home/'reports'
        cfg=json.loads((out/'series'/'configs.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg[1]['config']['tuning']['context_k'],4)
        self.assertNotEqual(cfg[0]['config']['prompt'],cfg[1]['config']['prompt'])
        with (out/'answers_PRIVATE.csv').open(encoding='utf-8-sig',newline='') as fp:
            rows=list(csv.DictReader(fp,delimiter=';'))
            self.assertEqual(len(rows),4)
            self.assertEqual([rows[0]['model_answer_'+str(n)] for n in range(3)],['Имитация A','Имитация B',''])
        self.assertFalse((self.box/'REQUEST.json').exists())
        def op(name,*rest):
            return cli(parse([name,'--project','demo4',*rest]),self.p)
        final=['--run',r['best'],'--finalize']
        with self.assertRaises(ValueError):op('final',*final)
        for i in range(2):
            v=op('val','--run',r['records'][i]['run'])
            grades=Path(v['local_only'])/'to_grade.jsonl'
            t=json.loads(grades.read_text(encoding='utf-8'))
            t.update(verdict='верно' if i else 'ошибка',cause='нет' if i else 'генерация',
                     reason='Имитация',correctness=i,supported=bool(i),critical_error=False,hallucination=False)
            grades.write_text(st.js(t),encoding='utf-8')
            op('grade','--who','Контроль','--file',str(grades),'--run',v['run'])
        self.assertTrue(op('gate')['candidate'])
        f=op('final',*final)
        self.assertEqual(op('final',*final)['run'],f['run'])
        self.assertEqual(len(self.fake.calls),11)
        with self.assertRaises(ValueError):op('val')
        self.assertNotIn('S006',(self.box/'STATUS.json').read_text(encoding='utf-8'))
    def test_rejected_non_numeric_and_stale(self):
        self.start(batch=5);self.step()
        packet=self.req()
        malformed=response(packet);malformed['items'][1]['critical_error']=True
        malformed['items'][1]['correctness']=0.5
        self.assertIn('rejected',self.send(malformed))
        self.assertEqual(packet,self.req())
        with closing(st.connect(self.home)) as db:self.assertFalse(st.one(db,'select count(*) from votes'))
        old=response(self.req())
        self.send(old)
        new=self.req()
        ex.dump(self.box/'REPLY.json',old)
        self.assertEqual(self.step()['phase'],'improve');self.assertEqual(new,self.req())
        old['items'][0]['reason']='Повтор со сменой решения'
        ex.dump(self.box/'REPLY.json',old)
        self.assertIn('rejected',self.step());self.assertEqual(new,self.req())
        for patch_ in ({'options':{'command':'x'}},{'options':{'embedding':'unknown'}},{'tuning':{'lex_k':True}},
                       {'prompt':'Проверяем ответ S001 и переносим точную информацию из его ключа.'},
                       {'options':{'ctx':8192}},{'tuning':{'dense_window':200,'dense_overlap':100}}):
            self.assertIn('rejected',self.send({**response(new),**patch_}))
        self.assertEqual(self.finish()['phase'],'done')
        self.assertEqual(len(self.fake.calls),8)
    def test_noop_stop_and_lock(self):
        self.start(batch=10);self.step()
        self.send()
        raw=response(self.req());raw.update(tuning={},prompt='')
        self.assertIn('rejected',self.send(raw))
        raw['decision']='stop'
        self.assertEqual(self.send(raw)['phase'],'done')
        with loop4.lock(self.home/'.loop.lock'):
            with self.assertRaises(ValueError):self.step()
        self.assertEqual(len(self.fake.calls),4)
    def test_watch_with_local_mailbox(self):
        self.start(batch=2,epochs=2)
        result=[];errors=[]
        def run():
            try:result.append(cli(parse(['watch','--project','demo4','--poll','0.1']),self.p))
            except Exception as e:errors.append(str(e))
        worker=threading.Thread(target=run,daemon=True)
        worker.start()
        seen=set()
        deadline=time.monotonic()+12
        while worker.is_alive() and time.monotonic()<deadline:
            try:packet=self.req()
            except (FileNotFoundError,ValueError):time.sleep(.02);continue
            if packet['packet'] not in seen:
                loop4.send(self.box,response(packet));seen.add(packet['packet'])
            time.sleep(.02)
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertFalse(errors,errors)
        self.assertEqual(len(seen),5)
        self.assertEqual(result[0]['phase'],'done')
    def test_integrity_on_failed_load(self):
        data=self.p/'x.jsonl'
        rows=(st.ROOT/'sample'/'questions.jsonl').read_text(encoding='utf-8').splitlines()
        for key,val in [('split','test'),('evidence',[{'id':'D01','quote':'Неверная цитата'}]),('answerable','да'),('model_answer','уже отвечено')]:
            t=json.loads(rows[0]);t.update(question_id='A2',question='В какое окно мне прийти?')
            t[key]=val
            data.write_text(rows[0]+'\n'+st.js(t),encoding='utf-8')
            with self.assertRaises(ValueError):self.start(data=data)
            with closing(st.connect(self.home)) as db:self.assertFalse(st.one(db,'select count(*) from questions'))
    def test_long_form_source_match_and_no_dot(self):
        raw=json.loads((st.ROOT/'sample'/'questions.jsonl').read_text(encoding='utf-8').splitlines()[0])
        raw['sources']=['Вымышленный пример. Учебный реестр справок']
        raw['evidence_quotes']=[raw.pop('evidence')[0]['quote']]
        data=self.p/'questions.jsonl';data.write_text(st.js(raw),encoding='utf-8')
        args=init_args(self.p,data);args.allow_dot=False
        with self.assertRaises(ValueError):cli(args,self.p)
        self.assertFalse(self.box.exists())
        self.start(data=data)
        self.assertEqual(self.step()['answered'],1)
        req=self.req()
        (self.box/'REQUEST.json').unlink()
        self.step();self.assertEqual(self.req(),req)
        self.assertEqual(len(self.fake.calls),1)
    def test_critical_regression_and_reuse(self):
        self.start(batch=5);self.step();self.send();self.send()
        raw=response(self.req());raw['items'][1]['critical_error']=True
        result=self.send(raw)
        self.assertEqual(result['best'],result['records'][0]['run'])
        self.assertEqual(result['records'][1]['new_critical'],1)
        self.assertEqual(self.step()['run'],result['run'])
        with self.assertRaises(ValueError):self.start()
    def test_no_silent_duplicates(self):
        with self.assertRaises(ValueError):ingress.strict_json('{"id":1,"id":2}')
        with self.assertRaises(ValueError):ingress.strict_json('{"x":NaN}')
    def test_embedding_windows(self):
        self.start(batch=5)
        with closing(st.connect(self.home)) as db:
            cfg=engine.config(db,'mock','mock-embed',1,tuning={'dense_window':160,'dense_overlap':35})
            idx=engine.Index(db,cfg)
            self.assertGreater(len(idx.vector_ids),len(idx.ids))
            idx.rank('допуск')
            self.assertEqual(len(set(idx.trace['dense'])),len(idx.trace['dense']))

    def test_reuse_strict_identity(self):
        args=init_args(self.p,batch=10);args.reuse_identical=True
        cli(args,self.p)
        self.step();self.send()
        change=response(self.req())
        change['prompt']=''
        change['tuning']={'temperature':0.1}
        s=self.send(change)
        self.assertEqual(s['phase'],'done')
        self.assertEqual(s['reused'],4)
        self.assertEqual(len(self.fake.calls),8)
        with closing(st.connect(self.home)) as db:
            self.assertEqual(st.one(db,'select count(*) from reused_votes'),4)
            self.assertEqual(st.one(db,'select count(*) from votes'),8)
    def test_dashboard_backend_and_freeze(self):
        from core.service import Service
        self.start(batch=4)
        self.finish()
        panel=Service(self.home,self.p/'docs',self.p/'inbox')
        with closing(st.connect(self.home)) as db:
            x=panel.data(db,dict(page='main'))
            self.assertTrue(x['managed'])
            self.assertEqual(len(x['runs']),2)
            r=panel.data(db,dict(page='cycle'))
            self.assertEqual(r['phase'],'done')
            self.assertEqual(len(r['records']),2)
            hist=panel.data(db,dict(page='evolution',run=r['run'],id='S001'))
            self.assertEqual([x['result']['answer'] for x in hist],['Имитация A','Имитация B'])
            with self.assertRaises(ValueError):panel.action(db,{'cmd':'run'})
            with self.assertRaises(ValueError):panel.action(db,{'cmd':'freeze'})
    def test_offline_planner(self):
        from core.planner import small_schedule
        example=json.loads(st.readtext(st.ROOT/'examples'/'plan.json'))
        plan=small_schedule(example)
        self.assertEqual(plan['points'],3)
        self.assertEqual([s['id'] for s in plan['visits']],['B','C'])
        example['busy']=[example['slots'][-1]]
        self.assertEqual(small_schedule(example)['points'],2)
    def test_dynamic_size_including_protocol(self):
        args=init_args(self.p,batch=10);args.chars=4800
        cli(args,self.p)
        s=self.step()
        sizes=[];ids=[]
        while s['phase']=='judge':
            text=(self.box/'REQUEST.json').read_text(encoding='utf-8')
            sizes.append(len(text))
            self.assertLessEqual(len(text),args.chars)
            ids.extend(t['id'] for t in self.req()['data'])
            s=self.send()
        self.assertTrue(len(sizes)>1)
        self.assertEqual(len(set(ids)),4)
        self.assertEqual(len(ids),4)
        self.assertEqual(s['records'][0]['max_packet_chars'],max(sizes))
        self.assertLessEqual(len((self.box/'REQUEST.json').read_text(encoding='utf-8')),40000)
    def test_resize_without_losing_answers(self):
        args=init_args(self.p,batch=6);args.chars=3000
        cli(args,self.p)
        with self.assertRaisesRegex(ValueError,'resize'):self.step()
        cli(parse(['resize','--project','demo4','--batch','2','--chars','17000']),self.p)
        self.step();self.assertEqual(len(self.req()['data']),2)
        self.send()
        cli(parse(['resize','--project','demo4','--batch','1','--chars','16000']),self.p)
        self.step()
        self.assertEqual(self.req()['data'][0]['id'],'S003')
        self.assertEqual(len(self.fake.calls),4)
    def test_search_only(self):
        import retrieval4,ops
        self.start()
        p=ops.profile(self.p/'mock.json')
        with closing(st.connect(self.home)) as db:
            out=retrieval4.evaluate(db,[('lex',dict(p,embedding='')),('hybrid',p)],0)
        self.assertEqual(out['eligible'],3)
        self.assertEqual(out['selected'],4)
        self.assertEqual(len(self.fake.calls),0)
        self.assertTrue(self.fake.embed)

    def test_pessimistic_comparison(self):
        self.start(batch=6);self.step()
        raw=response(self.req())
        raw['items'][2].update(verdict='спорно',cause='эталон',correctness=None)
        self.send(raw);self.send()
        last=self.send()
        self.assertEqual(last['records'][1]['worst_case_gain'],0)
        self.assertEqual(last['best'],last['records'][0]['run'])
        self.assertEqual(last['records'][0]['metrics']['accuracy']['d'],3)
