"""Два коротких прогона на учебной базе. Никаких внешних чатов, test и ручного ввода."""
import argparse, csv
from contextlib import closing
from core import storage as st, engine, epochs, metrics
from core.packets import make_packets,folder_export
from ops import profile

def run(name,root=st.ROOT):
    cfg=profile(name)
    st.check(cfg['embedding'] and cfg['rule']==1 and not cfg['agent'] and not cfg['tuning']['patterns'],'Нужен профиль baseline с эмбеддингами и v1')
    label='rehearsal_'+st.uid()
    home=root/'work'/label
    docs=home/'synthetic';docs.mkdir(parents=True,exist_ok=False)
    print('Учебный проект',label,flush=True)
    (docs/'docs.jsonl').write_bytes((st.ROOT/'examples'/'chunks.jsonl').read_bytes())
    st.init(home)
    with closing(st.connect(home)) as db:
        st.ingest(db,docs)
        with db:
            for i,t in enumerate(st.read_cases(st.readtext(st.ROOT/'examples'/'cards.txt'))[:3]):
                k=st.add_case(db,dict(t,question_id=f'LAB{i+1}'),'Учебный набор','demo')
                st.approve(db,k,'Проверка формата')
        st.freeze(db,dev_only=True)
        for n in range(2):
            cfg['tuning']['patterns']=bool(n)
            rid=engine.create_run(db,engine.config(db,**cfg),'dev')
            print('Эпоха',n,rid,flush=True)
            print(engine.execute(db,rid),flush=True)
            errors=[t['err'] for t in metrics.details(db,rid) if not t['result']]
            st.check(not errors,str(errors[:1]))
            metrics.export_run(db,rid,home/'exports'/rid)
            folder_export(db,make_packets(db,'judge',rid,count=3,budget=24000),home/'exports'/(rid+'_judge'))
        out=home/'two_epochs'
        epochs.history(db,rid,out)
        with (out/'history_dev_PRIVATE.csv').open(encoding='utf-8-sig') as f:
            rows=list(csv.DictReader(f,delimiter=';'))
            st.check(len(rows)==3 and all(t['model_answer_0'] and t['model_answer_1'] and not t['model_answer_2'] for t in rows),'Проверьте накопление')
        print('Шесть ответов записаны, поля 2 пусты. Правильность ещё не оценена.')
        print('Для просмотра запустите app.py --project',label)
        print(out)
    return home

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',default='profiles/baseline.json')
    run(p.parse_args().profile)
