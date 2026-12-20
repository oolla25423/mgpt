"""Cross-stage checks for the deliverable. Only small fictional documents and a fake server."""
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import tempfile, io, json
from core import storage as st, loop4, exchange4 as ex, engine, strategy, routing4
from core import comparisons, continuity, learning_report as learning, ingress
from core.service import Service
from tests.simulate4 import init_args, fake_server, response
import cycle, retrieval4, launch4, ops

PAIR='На сколько часов отличается самостоятельная работа по «Анализ» и «Теория»?'


class Decisions(TestCase):
    def test_comparison_scope(self):
        plan=comparisons.workload_queries
        self.assertEqual(len(plan(dict(question=PAIR))),2)
        for args in [dict(question=PAIR,as_of='2026'),dict(question=PAIR,given='вечерняя форма'),
                     dict(question=PAIR+' И что сдавать?'),dict(question=PAIR.replace('Теория','Анализ')),
                     dict(question='Где пересдача?')]:
            self.assertFalse(plan(args))
        self.assertEqual(comparisons.alternate([['x','y','z'],['x','t']],4),['x','y','t','z'])
        self.assertRaises(ValueError,strategy.options,{'compare_mode':'other'})

    def test_rule_omission_never_adds_another_hint(self):
        q='Когда сдать лабораторные до ППА и подать заявление на стипендию?'
        base,_=routing4.select(q,'tags')
        self.assertEqual(len(base),3)
        fewer,_=routing4.select(q,'tags',disabled=base[1]['id'])
        self.assertEqual(fewer,[base[0],base[2]])
        self.assertRaises(ValueError,strategy.options,{'disabled_rule':'bad'})

    def test_forecast_missing_and_observed(self):
        rows=[dict(result=dict(seconds=2))]*4
        fresh=learning.estimate(rows,3000,dict(accepted=4,seconds=16),0,3)
        self.assertEqual(fresh['one_full_epoch_hours'],5)
        self.assertEqual(fresh['all_full_epochs_hours'],15)
        self.assertIsNone(learning.estimate(rows,3000,{},4,3)['one_full_epoch_hours'])
        self.assertIsNone(learning.estimate(rows,3000,dict(accepted=4,seconds=16,unmeasured=True),0,3)['one_full_epoch_hours'])

    def test_need_distinct_families_for_review(self):
        def card(k):
            return dict(id=k,topic='ППА',question_type='срок',family='f',
                        grade=dict(verdict='ошибка',cause='генерация'),result={})
        rows=[card('a'),card('b')]
        audit=dict(details=[dict(id=k,stage='complete') for k in ('a','b')])
        report=learning.analyze(rows,audit)
        self.assertFalse(report['problems'][0]['review_for_rule'])
        self.assertFalse(report['expansion']['topics'])
        rows[1]['family']='f2'
        out=learning.analyze(rows,audit)
        self.assertTrue(out['problems'][0]['review_for_rule'])
        self.assertEqual(out['expansion']['target_split'],'train')
        self.assertEqual(out['by_topic_type'][0]['wrong'],2)
        self.assertNotIn('ids',learning.highlights(out)[0])
        audit['details'][0]['stage']='candidate_gap'
        self.assertFalse(any(g['review_for_rule'] for g in learning.analyze(rows,audit)['problems']))


class FinalPipeline(TestCase):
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
        self.args=init_args(self.root,batch=10)
        self.args.auto_batch=self.args.focused=True

    def advance(self,project='demo4'):
        return cycle.cli(cycle.parse(['step','--project',project]),self.root)

    def complete(self):
        cycle.cli(self.args,self.root)
        for _ in range(10):
            state=self.advance()
            if state['phase']=='done':return state
            req=ex.read(self.box/'REQUEST.json')
            value=response(req)
            if req['task']=='improve':
                self.assertIn('weak_topics',req)
                value['tuning']={}
                for name in ('compare_mode','disabled_rule','batch'):
                    with closing(st.connect(self.home)) as db:
                        self.assertRaises(ValueError,ex.validate,db,st.get(db,'cycle4'),dict(value,prompt='',tuning={name:'lab'}),req)
            loop4.send(self.box,value)
        self.fail('Ожидалось завершение')

    def test_same_sampling_across_topics(self):
        path=self.root/'strata.jsonl'
        rows=[dict(question_id=f'X{i}',question=f'Уточните условие номер {i}?',topic=f't{i%3}',question_type=f'k{i%2}',
                   family=str(i),reference_answer='Нет данных',answerable=False,check='Проверено',split='train') for i in range(24)]
        path.write_text(''.join(st.js(d)+'\n' for d in rows),encoding='utf-8')
        cycle.cli(init_args(self.root,data=path),self.root)
        with closing(st.connect(self.home)) as db:
            ids=ingress.sample_ids(db,6,'mgpt4')
            self.assertEqual(len({(int(i[1:])%3,int(i[1:])%2) for i in ids}),6)
            self.assertEqual(ids,ingress.sample_ids(db,6,'mgpt4'))
            self.assertTrue(set(ids)<=set(ingress.sample_ids(db,8,'mgpt4')))

    def test_search_before_series_and_same_index(self):
        args=self.args
        path=self.root/'questions.jsonl'
        rows=[json.loads(line) for line in args.data.read_text(encoding='utf-8-sig').splitlines() if line]
        rows[0]['question']=PAIR
        path.write_text(''.join(st.js(d)+'\n' for d in rows),encoding='utf-8')
        args.data=path
        args.limit=100
        cfg=ops.profile(args.profile)
        (self.root/'rules.txt').write_bytes((st.ROOT/'rules.txt').read_bytes())
        ex.dump(self.root/'profiles'/'baseline.json',cfg)
        with patch.object(st,'ROOT',self.root):
            retrieval4.main(['--project','demo4','--compare-branches','--compare-queries','--limit','100',
                             '--documents',str(args.documents),'--profile',str(args.profile),'--data',str(path)])
        pre=ex.read(next(self.home.glob('retrieval_*.json')))
        self.assertFalse(self.fake.calls)
        self.assertEqual(len(pre['profiles']),4)
        self.assertEqual(pre['profiles'][-1]['total']['split_queries'],1)
        self.assertEqual(pre['profiles'][-1]['comparisons']['n'],1)
        self.assertEqual(pre['profiles'][-1]['reused'],2)
        cfg['tuning']['compare_mode']='split'
        ex.dump(args.profile,cfg)
        with patch.object(st,'ingest',side_effect=AssertionError('Индекс создан заново')):
            args.limit=2
            self.assertRaisesRegex(ValueError,'ID',cycle.cli,args,self.root)
            args.limit=100
            self.assertTrue(cycle.cli(args,self.root)['same_preflight_ids'])
        self.advance()
        with closing(st.connect(self.home)) as db:
            state=st.get(db,'cycle4')
            x=json.loads(st.one(db,"SELECT data FROM results WHERE qid='S001'"))
            self.assertEqual([t['operand'] for t in x['retrieval']],[1,2])
            self.assertEqual(len(x['calls']),1)
            self.assertEqual(json.loads(x['calls'][0]['user_prompt'])['question'],PAIR)
            report=next(row for row in pre['profiles'][-1]['details'] if row['id']=='S001')
            self.assertEqual(report['context'],x['context'])
            self.assertEqual(pre['id_hash'],st.h(st.js(st.rget(db,state['rid'])['ids'])))
        self.assertEqual(len(self.fake.calls),4)
        loop4.send(self.box,response(ex.read(self.box/'REQUEST.json')))
        self.assertEqual(self.advance()['phase'],'improve')
        packet=ex.read(self.box/'REQUEST.json')
        self.assertEqual(len(packet['search_trial']),4)
        self.assertNotIn('S005',st.js(packet))
        self.assertIn('snippets',packet['data'][0])

    def test_launch_uses_settings_for_preflight(self):
        ex.dump(self.root/'settings.json',dict(project='sample7',short_limit=37,profile='profiles/custom.json'))
        with patch.object(st,'ROOT',self.root),patch.object(retrieval4,'main') as call:
            launch4.search()
            flags=call.call_args.args[0]
            self.assertIn('sample7_short',flags)
            self.assertIn('37',flags)
            self.assertIn(str(self.root/'profiles/custom.json'),flags)

    def test_fresh_full_series_keeps_baseline_and_reuses_vector_snapshot(self):
        self.args.limit=3
        state=self.complete()
        args=init_args(self.root,batch=10)
        args.project='wide'
        args.focused=args.auto_batch=True
        args.short_source=self.home
        with patch.object(st,'ingest',side_effect=AssertionError('Повторная разметка документов')):
            cycle.cli(args,self.root)
        with closing(st.connect(self.root/'work'/'wide')) as db:
            self.assertEqual(st.get(db,'snapshot'),state['snapshot'])
            self.assertGreater(st.one(db,'SELECT count(*) FROM vectors'),0)
            for table in ('results','votes','loop_packets','decisions'):
                self.assertEqual(st.one(db,'SELECT count(*) FROM '+table),0)
            self.assertEqual(st.one(db,'SELECT count(*) FROM rules'),1)
            self.assertEqual(st.one(db,'SELECT count(*) FROM runs'),1)
            self.assertEqual(st.get(db,'cycle4')['total'],4)
        self.fake.embed.clear()
        self.assertEqual(self.advance('wide')['phase'],'judge')
        self.assertLessEqual(len(self.fake.embed),1)
        box=self.root/'exchange'/'wide'
        req=ex.read(box/'REQUEST.json')
        self.assertNotIn('short_train',req)
        loop4.send(box,response(req))
        self.assertEqual(self.advance('wide')['phase'],'improve')
        packet=ex.read(box/'REQUEST.json')
        self.assertEqual(packet['short_train']['n'],3)
        self.assertNotIn('S005',st.js(packet))
        self.assertNotIn('S006',st.js(packet))
        self.assertNotIn('разделяй подачу',packet['base_prompt'].lower())

    def test_prevent_transfer_after_holdout_or_data_change(self):
        self.complete()
        target=self.root/'target'
        st.init(target)
        file=self.root/'other.jsonl';file.write_text('{}',encoding='utf-8')
        with closing(st.connect(target)) as dst,closing(st.connect(self.home)) as src:
            self.assertRaisesRegex(ValueError,'датасет',continuity.seed,dst,self.home,self.args.documents,file)
            with src:st.setv(src,'validation4',{'x':'y'})
            self.assertRaisesRegex(ValueError,'train',continuity.seed,dst,self.home,self.args.documents,self.args.data)
            self.assertFalse(st.get(dst,'snapshot'))

    def test_question_uses_train_winner_and_keeps_run_unchanged(self):
        result=self.complete()
        self.assertEqual(result['best'],result['run'])
        svc=Service(self.home,self.root/'documents',self.root/'inbox')
        with closing(st.connect(self.home)) as db:
            req={'cmd':'ask','question':'В какой кабинет обратиться?','settings':{'model':'bad'}}
            out=svc.action(db,req)
            self.assertEqual(out['source_run'],result['best'])
            self.assertIn('Разделяй подачу',out['calls'][0]['system_prompt'])
            self.assertEqual(st.one(db,'select count(*) from results'),8)
            self.assertEqual(st.one(db,'select count(*) from questions'),6)
            self.assertEqual(svc.data(db,dict(page='main'))['ask_run'],result['best'])
            self.fake.digest='changed'
            self.assertRaisesRegex(ValueError,'версия',svc.action,db,req)

    def test_extension_preserves_split_and_source(self):
        from extend4 import extend
        cycle.cli(self.args,self.root)
        extra=self.root/'extra.jsonl'
        card=dict(question_id='A9',question='В какой срок принимают заявку на выдачу справки?',
                  reference_answer='Недостаточно данных',question_type='нет данных',answerable=False,
                  check='Сроки не указаны в доступных документах',family='срок выдачи')
        extra.write_text(st.js(card),encoding='utf-8')
        out=self.root/'expanded.jsonl'
        result=extend(self.home,self.args.data,extra,out)
        self.assertEqual(result['counts'],dict(dev=5,val=1,test=1))
        content=[json.loads(line) for line in out.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([row['split'] for row in content[-3:]],['validation','test','train'])
        self.assertRaises(ValueError,extend,self.home,self.args.data,extra,out)
        with closing(st.connect(self.home)) as db:
            self.assertEqual(st.one(db,'select count(*) from questions'),6)

    def test_extension_blocks_holdout_leak_and_invalid_citation(self):
        from extend4 import extend
        cycle.cli(self.args,self.root)
        extra=self.root/'extra.jsonl';out=self.root/'expanded.jsonl'
        card=json.loads(self.args.data.read_text(encoding='utf-8-sig').splitlines()[0])
        card.update(question_id='NEW',question='Где забрать справку?',family='срок стажировки')
        for change in ({},{'split':'validation'},{'family':'other','evidence':[dict(id='D01',quote='выдумана')]}):
            extra.write_text(st.js(dict(card,**change)),encoding='utf-8')
            self.assertRaises(ValueError,extend,self.home,self.args.data,extra,out)
            self.assertFalse(out.exists())
        with closing(st.connect(self.home)) as db,db:st.setv(db,'sealed','test')
        self.assertRaisesRegex(ValueError,'test',extend,self.home,self.args.data,extra,out)
