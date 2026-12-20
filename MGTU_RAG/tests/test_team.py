from tests import test_pipeline as base
from core.service import *
from unittest import TestCase
from unittest.mock import patch
from contextlib import closing

class Team(TestCase):
    setUp=base.Lab.setUp
    entry=base.Lab.entry
    add=base.Lab.add
    trial=base.Lab.trial

    def test_cross_sources(self):
        d=self.db
        with self.assertRaises(ValueError):make_packets(d,'generate',style='join')
        with self.assertRaises(ValueError):make_packets(d,'generate',focus='D01 D01',style='join')
        pid=make_packets(d,'generate',focus='D01 D03',style='join')[0]
        q=self.entry(900);q['check']='Сравнить.'
        with self.assertRaises(ValueError):import_reply(d,'A',dict(packet=pid,items=[q]))
        q['evidence']+=self.entry(11,'D03')['evidence']
        import_reply(d,'A',dict(packet=pid,items=[q]))
        self.assertEqual(one(d,'select count(*) from questions'),1)
    def test_refusal_requires_manual_review(self):
        d=self.db
        pid=make_packets(d,'generate',style='absent',focus='D01')[0]
        q=self.entry(33)
        with self.assertRaises(ValueError):import_reply(d,'A',dict(packet=pid,items=[q]))
        q.update(action='отказ',check='Сверить реестр и приложения')
        import_reply(d,'A',dict(packet=pid,items=[q]))
        k=one(d,'select id from questions')
        p=make_packets(d,'verify')[0]
        import_reply(d,'B',dict(packet=p,items=[dict(id=k,verdict='верно',reason='тест')]))
        with self.assertRaises(ValueError):self.s.action(d,dict(cmd='batch_review',who='Семён',ids=[k]))
        with d:approve(d,k,'Семён')
        self.assertEqual(qget(d,k)['state'],'accepted')
    def test_two_pcs(self):
        d=self.db
        with d:k=add_case(d,self.entry(101),'Автор A','ai')
        self.s.action(d,dict(cmd='candidates'))
        f=next(self.s.out.glob('candidates*.jsonl'))
        self.s.action(d,dict(cmd='docs_export'))
        target=Service(self.p/'other',self.p/'docs2',self.p/'inbox2')
        (target.folder/'same.jsonl').write_bytes(next(self.s.out.glob('fragments*.jsonl')).read_bytes())
        with closing(connect(target.home)) as other:
            ingest(other,target.folder)
            self.assertEqual(get(d,'snapshot'),get(other,'snapshot'))
            import_cases(other,readtext(f),'','ai')
            self.assertEqual(one(other,'select author from questions'),'Автор A')
            wrong=json.loads(readtext(f));wrong['snapshot']='other'
            with self.assertRaises(ValueError):import_cases(other,js(wrong),'','ai')
    def test_independent_pass(self):
        d=self.db;k=self.add_pending(d)
        pid=make_packets(d,'solve')[0]
        prompt=one(d,'select prompt from packets where id=?',pid)
        v=json.loads(prompt.split('\n\n')[1])['data'][0]
        self.assertEqual(set(v),{'id','given','question','as_of','documents'})
        for needle in ('Закрытый ключ','Секретная ловушка','Секретный автор','Проверочный комментарий'):
            self.assertNotIn(needle,prompt)
        payload=dict(packet=pid,items=[dict(id=k,action='ответ',answer='отдельный вывод',citations=['D01'],reason='есть основание')])
        with self.assertRaises(ValueError):import_reply(d,'Секретный автор',payload)
        import_reply(d,'B',payload)
        verify=make_packets(d,'verify')[0]
        full=one(d,'select prompt from packets where id=?',verify)
        self.assertIn('отдельный вывод',full)
        self.assertIn('Закрытый ключ',full)
        self.assertEqual(qget(d,k)['state'],'pending')
        self.assertFalse(votes(d,'verify'))
    def add_pending(self,d):
        q=self.entry(18)
        q.update(check='Проверочный комментарий',trap='Секретная ловушка')
        with d:return add_case(d,q,'Секретный автор','human')
    def test_human_baseline(self):
        d=self.db
        a=self.add(1)
        with d:
            for i in range(2,9):
                k=add_case(d,self.entry(i,'D0'+str(i)),'ИИ','ai')
                approve(d,k,'Куратор')
        sz=freeze(d,human_dev=True)
        self.assertTrue(all(sz.values()))
        self.assertEqual(qget(d,a)['split'],'dev')
        r=self.trial()
        decide(d,r,a,'Куратор',base.bad)
        k=self.add(111)
        freeze(d,human_dev=True)
        b=self.trial(agent=True)
        decide(d,b,k,'Куратор',base.bad)
        st=hard(d);self.assertEqual(st['excluded'],1)
        self.assertEqual(len(st['cases']),1)
    def test_two_different_evaluators(self):
        d=self.db;k=self.add_pending(d)
        with d:approve(d,k,'Проверяющий')
        freeze(d);rid=self.trial()
        p=make_packets(d,'judge',rid)[0]
        t=one(d,'select prompt from packets where id=?',p)
        self.assertIn('Проверочный комментарий',t)
        self.assertNotIn('current_prompt',t)
        decide(d,rid,k,'Эксперт',base.bad)
        p=make_packets(d,'improve',rid)[0]
        t=one(d,'select prompt from packets where id=?',p)
        self.assertIn('fixed_system_suffix',t)
        self.assertIn('current_prompt',t)
        self.assertNotIn('Секретный автор',t)
