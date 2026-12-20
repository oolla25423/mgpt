"""Integration with the actual on-disk exchange. No remote or local inference required."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from contextlib import closing, redirect_stdout
import io, json, tempfile
import cycle, retrieval4, ops
from core import engine, autobatch, routing4, search_audit as audit
from core import storage as st, loop4, exchange4 as ex
from tests.simulate4 import init_args, fake_server, steps, response


class Methods(TestCase):
    def test_autobatch_pilot_then_measured(self):
        ctrl=autobatch.initial(10)
        latency={4:10,2:7,6:16,8:13,10:21}
        for n in latency:
            for _ in range(3):
                self.assertEqual(autobatch.choose(ctrl,[1100]*10),n)
                autobatch.observe(ctrl,n,latency[n])
        self.assertEqual(autobatch.choose(ctrl,[1100]*10),8)
        self.assertEqual(ctrl['current']['mode'],'measured')
        autobatch.observe(ctrl,8,601)
        self.assertEqual(ctrl['ignored_times'],1)
        self.assertEqual(autobatch.choose(ctrl,[6000,6100,5700]),2)
        self.assertEqual(ctrl['current']['mode'],'pilot')
        self.assertEqual(autobatch.choose(ctrl,[8000]),1)
        self.assertEqual(ctrl['current']['mode'],'single')
        self.assertRaises(ValueError,autobatch.shrink,ctrl,1,'dot')

    def test_routing(self):
        q='Как сдать лабораторные до ППА, если консультации совпадают?'
        routes,hint=routing4.select(q,'tags')
        self.assertEqual({r['id'] for r in routes},{'retake','lab','schedule'})
        self.assertIn('пересечения',hint)
        self.assertEqual(routing4.select(q,'off'),([],''))
        self.assertEqual(routing4.select('Где находится музей?', 'tags'),([],''))
        self.assertEqual(routing4.select('Дом', 'semantic', [0.1]*6),([],''))
        self.assertEqual(routing4.select('Дом', 'semantic',[0.1,0.2,0.3,0.7,0.1,0.0])[0][0]['id'],'benefit')
        self.assertLessEqual(len(routing4.select(q,'semantic',[1]*6)[0]),3)

    def test_stages_independent(self):
        q=dict(topic='Два факта',action='ответ',evidence=[dict(id='A'),dict(id='B')])
        def check(candidates,selected,context,verdict='ошибка'):
            return audit.observe('Q',q,dict(top5=selected,retrieval=[dict(lex=candidates,dense=[])],
                                selected=selected,context=context),verdict)
        cases=[check(['A'],['A'],['A']), check(['A','B'],['A'],['A']),
               check(['A','B'],['A','B'],['A']),check(['A','B'],['A','B'],['A','B'])]
        self.assertEqual([x['stage'] for x in cases],list(audit.STAGES[:4]))
        m=audit.report(cases,5)
        self.assertEqual(m['excluded'],1)
        self.assertEqual(m['total']['hit5'],1)
        self.assertEqual(m['total']['all5'],0.5)
        self.assertEqual(m['total']['all_context'],0.25)
        self.assertEqual(m['total']['wrong_with_all_evidence'],1)
        self.assertIsNone(audit.observe('N',dict(q,action='отказ'),dict(context=[])))
        self.assertIsNone(audit.totals([])['all5'])

    def test_second_search_union(self):
        q=dict(topic='T',action='ответ',evidence=[dict(id='a'),dict(id='b')])
        d=dict(top5=['a'],selected=['a','b'],context=['a','b'],retrieval=[dict(lex=['a']),dict(dense=['b'])])
        r=audit.observe('X',q,d)
        self.assertEqual((r['all5'],r['all_candidates'],r['all_context']),(0,1,1))


class Integration(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.home=self.root/'work'/'demo4'
        self.box=self.root/'exchange'/'demo4'
        self.fake=fake_server()
        mock=patch('core.engine.api',self.fake)
        mock.start()
        self.addCleanup(mock.stop)
        quiet=redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__,None,None,None)

    def init(self, every=10, cap=26000, epochs=1):
        a=init_args(self.root,batch=10,epochs=epochs)
        a.auto_batch=a.focused=True
        a.check_every=every
        a.chars=cap
        cycle.cli(a,self.root)
        return steps(self.root)

    def req(self):
        return ex.read(self.box/'REQUEST.json')

    def send(self,value=None):
        loop4.send(self.box,response(self.req()) if value is None else value)
        return steps(self.root)

    def test_shrink_no_lost_votes(self):
        self.init()
        req=self.req()
        self.assertEqual(len(req['data']),4)
        signal=dict(packet=req['packet'],retry='smaller')
        current=self.send(signal)
        self.assertEqual(current['graded'],0)
        self.assertEqual(current['auto_batch']['ceiling'],2)
        self.assertEqual(len(self.req()['data']),2)
        ex.dump(self.box/'REPLY.json',signal)
        self.assertEqual(steps(self.root)['graded'],0)
        self.assertEqual(steps(self.root)['packet'],current['packet'])
        self.assertEqual(self.send()['graded'],2)
        result=self.send()
        self.assertEqual(result['phase'],'done')
        self.assertEqual(result['records'][0]['judge_batches'],2)
        self.assertEqual(len(self.fake.calls),4)
        with closing(st.connect(self.home)) as db:
            self.assertEqual(st.one(db,'select count(*) from votes'),4)
        log=ex.read(self.home/'reports'/('search_'+result['run']+'_PRIVATE.json'))
        self.assertEqual((log['total']['n'],log['excluded']),(3,1))
        self.assertEqual({r['id'] for r in log['details']},{'S001','S002','S004'})

    def test_resize_after_split_does_not_repeat_packet_id(self):
        self.init()
        old=self.req()['packet']
        self.send(dict(packet=old,retry='smaller'))
        cycle.cli(cycle.parse(['resize','--project','demo4','--batch','10','--chars','26000']),self.root)
        steps(self.root)
        self.assertNotEqual(old,self.req()['packet'])
        self.assertEqual(len(self.req()['data']),4)
        self.assertEqual(self.send()['phase'],'done')

    def test_two_incomplete_replies(self):
        self.init()
        req=self.req()
        short=response(req)
        short['items'].pop()
        self.assertIn('rejected',self.send(short))
        state=self.send(short)
        self.assertEqual(state['graded'],0)
        self.assertEqual(state['auto_batch']['malformed'],2)
        self.assertEqual(len(self.req()['data']),2)
        self.assertNotEqual(req['packet'],self.req()['packet'])
        self.assertEqual(self.send()['graded'],2)
        self.assertEqual(self.send()['graded'],4)

    def test_spot_mismatch_is_not_an_extra_question(self):
        self.init(every=1)
        first=self.req()
        state=self.send()
        self.assertEqual(state['phase'],'judge')
        self.assertEqual(state['graded'],4)
        item=self.req()
        self.assertEqual(len(item['data']),1)
        self.assertIn(item['data'][0],first['data'])
        self.assertNotIn('verdict',item['data'][0])
        probe=response(item)
        probe['items'][0]['correctness']=0.5
        after=self.send(probe)
        self.assertEqual(after['phase'],'done')
        self.assertEqual(after['auto_batch']['checked'],1)
        self.assertEqual(after['auto_batch']['disagreements'],1)
        self.assertEqual(after['auto_batch']['ceiling'],2)
        self.assertEqual(after['records'][0]['metrics']['disputed'],1)
        self.assertEqual(after['records'][0]['metrics']['accuracy']['d'],3)
        self.assertEqual(after['records'][0]['check_batches'],1)
        self.assertEqual(after['graded'],4)
        self.assertEqual(len(self.fake.calls),4)

    def test_equal_spot_and_strict_edit_policy(self):
        self.init(every=1,epochs=2)
        self.send()
        status=self.send()
        self.assertEqual(status['auto_batch']['disagreements'],0)
        self.assertEqual(status['phase'],'improve')
        req=self.req()
        self.assertEqual(req['history'][0]['search']['n'],3)
        self.assertNotIn('S005',st.js(req))
        self.assertNotIn('S006',st.js(req))
        change=response(req)
        for override in ({},{'tuning':{'batch':5},'prompt':''},{'tuning':{'seed':3},'prompt':''},
                         {'options':{'agent':True},'tuning':{},'prompt':''}):
            self.assertIn('rejected',self.send(dict(change,**override)))
        status=self.send(dict(change,tuning={'rule_mode':'tags'},prompt=''))
        self.assertEqual(status['phase'],'judge')
        self.assertEqual(self.send()['phase'],'judge')
        self.assertEqual(self.send()['phase'],'done')

    def test_auto_reserve_and_recovery(self):
        with self.assertRaisesRegex(ValueError,'resize'):
            self.init(cap=3000)
        cycle.cli(cycle.parse(['resize','--project','demo4','--batch','10','--chars','6400']),self.root)
        state=steps(self.root)
        seen=[]
        while state['phase']=='judge':
            p=self.req()
            self.assertLessEqual(len(st.js(p))+1+700*len(p['data']),6400)
            seen.extend(d['id'] for d in p['data'])
            state=self.send()
        self.assertEqual(seen,['S001','S002','S003','S004'])
        self.assertEqual(len(self.fake.calls),4)

    def test_same_context_as_live_and_no_generation(self):
        args=init_args(self.root)
        cycle.cli(args,self.root)
        p=ops.profile(self.root/'mock.json')
        p['tuning']['rule_mode']='semantic'
        with closing(st.connect(self.home)) as db:
            result=retrieval4.evaluate(db,retrieval4.variants(p),0)
            self.assertEqual(len(self.fake.calls),0)
            idx=engine.Index(db,engine.config(db,**p))
            for row in result['profiles'][2]['details']:
                q=st.qget(db,row['id'])['body']
                live=idx.answer({k:q[k] for k in ('question','given','as_of')})
                self.assertEqual(row['context'],live['context'])
                self.assertEqual(row['routes'],[r['id'] for r in live['routes']])
            self.assertFalse(any('Сверить старое' in t for t in self.fake.embed))
            self.assertEqual(len(self.fake.calls),3)

    def test_automatic_weights_for_independent_families(self):
        labels=[]
        for i in range(100):
            labels.append(dict(question_id='A'+str(i),question='Как поступить в ситуации '+str(i)+'?',
                               question_type='неизвестно',answerable=False,check='Данных нет',
                               reference_answer='Недостаточно данных',family='f'+str(i)))
        path=self.root/'questions.jsonl'
        path.write_text(''.join(st.js(x)+'\n' for x in labels),encoding='utf-8')
        data=cycle.cli(init_args(self.root,data=path),self.root)
        self.assertEqual(data['dataset']['counts'],dict(dev=60,val=25,test=15))
