"""Локальное сравнение ранжирования. Замеры только на train, без генерации, судьи и отправки в облако."""
import argparse, re, time
from pathlib import Path
from contextlib import closing
from core import engine,storage as st,ingress,loop4,exchange4 as ex
from ops import profile
from core import search_audit, comparisons

def evaluate(db,profiles,limit):
    ids=ingress.sample_ids(db,limit,st.get(db,'dataset4',{}).get('seed','mgpt4'))
    st.check(ids and limit>=0,'Проверьте train и limit')
    cases=[]
    for k in ids:
        d=st.qget(db,k)['body']
        if d['answerable'] and d['evidence']:
            cases.append((k,d))
    st.check(cases,'Нет размеченных полных вопросов с опорами')
    result=[]
    idx=None;loaded=None;last=None
    for name,p in profiles:
        prompt=st.one(db,'select body from rules where id=?',p['rule'])
        st.check(prompt,'Для аудита нужен текст правила в базе этого проекта')
        cfg=dict(embedding=p['embedding'],embed_ver=engine.embedding_version(p['embedding']),
                 tuning=p['tuning'],ctx=p['ctx'],prompt=prompt)
        st.check((p['tuning']['lex_k'] and p['tuning']['lex_weight']) or
                 (cfg['embedding'] and p['tuning']['dense_k'] and p['tuning']['dense_weight']),'Нет активной поисковой ветки')
        start=time.perf_counter()
        tuning=cfg['tuning']
        active=bool(cfg['embedding'] and tuning['dense_k'] and tuning['dense_weight'])
        signature=(cfg['embedding'],cfg['embed_ver'],active,tuning['dense_window'],tuning['dense_overlap'],tuning['group_ids'])
        if signature!=loaded:
            idx=None
            idx=engine.Index(db,cfg)
            loaded=signature
        else:
            idx.cfg=cfg
            idx.opt=tuning
        index_s=time.perf_counter()-start
        # A two-query trial changes nothing for unsupported questions.
        identical_except_split=dict(cfg,tuning=dict(tuning,compare_mode=None))
        reuse=last==identical_except_split and result
        rows=[];reused=0
        for k,card in cases:
            # Mirror Index.answer. No gold fields are exposed to rank, routing or pack.
            entry={key:card[key] for key in ('question','given','as_of')}
            can_split=bool(comparisons.workload_queries(entry))
            if reuse and not can_split:
                rows.append(result[-1]['details'][len(rows)])
                reused+=1
                continue
            top,traces=idx.first_pass(entry)
            chosen=top[:idx.opt['context_k']]
            routes,hint=idx.instructions(entry)
            docs=idx.pack(entry,chosen,hint)
            trace=dict(top5=top[:5],retrieval=traces,selected=chosen,
                       routes=routes,context=[d['id'] for d in docs])
            row=search_audit.observe(k,card,trace)
            row['can_split']=can_split
            rows.append(row)
        result.append(dict(name=name, config=cfg, index_s=round(index_s,3),reused=reused,
                           comparisons=search_audit.totals([row for row in rows if row['can_split']]),
                           **search_audit.report(rows,len(ids))))
        last=identical_except_split
    return dict(snapshot=st.get(db,'snapshot'),split='train',eligible=len(cases),selected=len(ids),id_hash=st.h(st.js(ids)),
                note='Ранги первого поиска и сборка первого контекста. Генератор и облачный судья не вызываются. Все ID из evidence считаются обязательными.',profiles=result)

def digest(report):
    """Short train-only hints for improve. No question text, keys, or IDs."""
    summary=[]
    for arm in report['profiles'][:4]:
        x=arm['total'];p=arm['comparisons'];t=arm['config']['tuning']
        summary.append(dict(lex=t['lex_weight'],dense=t['dense_weight'],compare=t['compare_mode'],
                            n=x['n'],all_candidates=x['all_candidates'],all5=x['all5'],all_context=x['all_context'],
                            eligible_pairs=p['n'],complete_pairs=p['complete']))
    return summary

def variants(p):
    def branch(lex,dense):
        return dict(p,tuning=dict(p['tuning'],lex_weight=lex,dense_weight=dense))
    l,d=p['tuning']['lex_weight'],p['tuning']['dense_weight']
    st.check(l and d and p['tuning']['lex_k'] and p['tuning']['dense_k'] and p['embedding'],
             'Для сравнения ветвей укажите гибридный профиль')
    # Keep the embedding setting for optional rule routing in the lex-only arm.
    return [('BM25',branch(l,0)),('dense',branch(0,d)),('hybrid',p)]

def with_comparison(profiles):
    name,p=profiles[-1]
    alternate='single' if p['tuning']['compare_mode']=='split' else 'split'
    return profiles+[(name+' · '+alternate,dict(p,tuning=dict(p['tuning'],compare_mode=alternate)))]

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--documents',type=Path,default=st.ROOT/'documents')
    parser.add_argument('--data',type=Path,default=st.ROOT/'inbox'/'questions.jsonl')
    parser.add_argument('--profile',action='append',default=[])
    parser.add_argument('--limit',type=int,default=0)
    parser.add_argument('--project',default='rank4')
    parser.add_argument('--compare-branches',action='store_true',help='BM25, эмбеддер, гибрид с одинаковым профилем')
    parser.add_argument('--compare-queries',action='store_true',help='Сравнить один запрос и два для поддерживаемых сравнений')
    a=parser.parse_args(argv)
    st.check(re.fullmatch(r'[A-Za-z0-9_-]{1,48}',a.project) and a.project.lower()!='demo','Проверьте имя проекта')
    home=st.ROOT/'work'/a.project
    st.check(a.documents.resolve() not in a.data.resolve().parents and a.documents.resolve() not in home.resolve().parents,'Храните данные раздельно')
    with loop4.lock(home/'.loop.lock'):
        st.init(home)
        with closing(st.connect(home)) as db:
            st.check(not st.get(db,'cycle4') and not st.get(db,'sealed'),'Нужен отдельный проект поиска')
            if not st.get(db,'snapshot'):
                st.ingest(db,a.documents)
                with db:st.setv(db,'input_folder4',str(a.documents.resolve()))
            else:
                st.check(st.get(db,'input_folder4')==str(a.documents.resolve()),'Для другого корпуса задайте новое имя проекта.')
                print('Используется сохранённый снимок. Если изменились документы, запустите с новым --project.')
            st.check(not st.get(db,'warnings'),'Проверьте пропуски извлечения через cycle.py check')
            ingress.load_dataset(db,a.data)
            lex=profile(st.ROOT/'profiles'/'baseline.json');lex['embedding']=''
            if a.compare_branches:
                st.check(len(a.profile)<=1,'Укажите один профиль для сравнения')
                profiles=variants(profile(a.profile[0] if a.profile else st.ROOT/'profiles'/'baseline.json'))
            else:
                profiles=[('BM25',lex)]+[(s,profile(s)) for s in a.profile]
            if a.compare_queries:
                profiles=with_comparison(profiles)
            report=evaluate(db,profiles,a.limit)
            with db:
                st.setv(db,'preflight4',dict(id_hash=report['id_hash'],limit=a.limit,code=engine.strategy.revision(),snapshot=report['snapshot']))
                st.setv(db,'search_hint4',digest(report) if a.compare_branches else [])
            path=home/('retrieval_'+st.uid()+'.json')
            ex.dump(path,report)
            for rec in report['profiles']:
                x=rec['total']
                print(f"{rec['name']}  ·  вопросов {x['n']}  ·  все фрагменты в контексте {x['complete']}  ·  потери при поиске {x['candidate_gap']}, отборе {x['ranking_gap']}, упаковке {x['packing_gap']}")
                pair=rec['comparisons']
                if pair['n']:print('   Сравнения по двум дисциплинам · оба фрагмента',pair['complete'],'из',pair['n'],'· раздельных запросов на пару',2 if pair['split_queries'] else 1)
            if a.compare_queries and not report['profiles'][-1]['comparisons']['n']:
                print('В выбранных вопросах нет поддерживаемых сравнений. Эффект двух запросов не измерен.')
            print(st.js(dict(file=str(path),eligible=report['eligible'],scores=[(r['name'],r['total']) for r in report['profiles']])))
if __name__=='__main__':main()
