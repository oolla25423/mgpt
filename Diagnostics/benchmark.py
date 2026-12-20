"""Reproducible search/packing experiment. Requires MGPT 4.3 with its Practice folder."""
import argparse, json, sqlite3, shutil, tempfile, sys, re, statistics
from itertools import combinations
from collections import Counter
from decimal import Decimal
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from hours import Workload, norm
sys.dont_write_bytecode=True

def prepare(root):
    root=root.resolve()
    if (root/'MGTU_RAG').is_dir():root=root/'MGTU_RAG'
    if not (root/'core'/'engine.py').is_file():raise ValueError('Укажите доверенную папку MGTU_RAG версии 4.3.')
    sys.path.insert(0,str(root))
    return root

def lab_cases(docs):
    # Source metadata is public to both search paths. Gold IDs/numbers are never inputs to search.
    titles={src:Path(src).stem.split('_plx_',1)[1].replace('_',' ').rstrip('-').strip()
            for src in sorted({d['source'] for d in docs.values()})
            if 'working_programs/' in src and '_plx_' in src}
    counts=Counter(map(norm,titles.values()))
    gold={}
    for d in docs.values():
        src=d['source']
        if src not in titles:continue
        txt=' '.join(d['body'].casefold().split())
        if 'форма аттестации' in txt and 'самостоятельная работа' in txt and 'контактная работа' in txt:
            # Independent marker in the source section, used only in the evaluator.
            value=re.search(r'самостоятельная работа\s*[–—-]\s*([\d,\.]+)\s+акад',txt)
            if value:
                if src in gold:raise ValueError('Два эталонных блока. Требуется разбор.')
                gold[src]=(d['id'],Decimal(value[1].replace(',','.')))
    valid=[s for s in titles if counts[norm(titles[s])]==1 and s in gold]
    unique=[(f'Сколько часов самостоятельной работы по дисциплине «{titles[s]}»?',[s]) for s in valid]
    pairs=[(f'На сколько часов отличается самостоятельная работа по «{titles[s]}» и «{titles[t]}»?',[s,t])
           for s,t in zip(valid[::2],valid[1::2])]
    all_pairs=[(f'На сколько часов отличается самостоятельная работа по «{titles[s]}» и «{titles[t]}»?',[s,t])
               for s,t in combinations(valid,2)]
    return titles,gold,unique,pairs,all_pairs

def metrics(idx,tool,cases,gold):
    scores=Counter(n=len(cases));missing=[]
    for q,sources in cases:
        query=dict(question=q,given='',as_of='')
        trace=idx.answer(query)
        result=tool.try_question(q)
        refs={gold[s][0] for s in sources}
        candidates=set(trace['retrieval'][0]['lex'])
        scores['bm25_all_candidates']+=int(refs<=candidates)
        scores['bm25_any5']+=int(bool(refs.intersection(trace['top5'])))
        scores['bm25_all5']+=int(refs<=set(trace['top5']))
        scores['bm25_all_packed']+=int(refs<=set(trace['context']))
        if len(sources)==2:
            with patch.dict(idx.opt,compare_mode="split"):
                split_answer=idx.answer(query)
            assert [x.get('operand') for x in split_answer['retrieval']]==[1,2]
            scores['two_queries_all5']+=int(refs<=set(split_answer['top5']))
            scores['two_queries_all_packed']+=int(refs<=set(split_answer['context']))
        got=bool(result and result['action']=='ответ' and refs==set(result['citations']))
        scores['tool_all_ids']+=int(got)
        expected=[gold[s][1] for s in sources]
        if len(expected)==2:expected.append(expected[0]-expected[1])
        if got:
            for d in result['evidence']:
                assert d['quote'] in idx.docs[d['id']]['body']
        def decimal_text(x):return format(x.normalize(),'f').replace('.',',')
        labels=[tool.titles[s] for s in sources]
        numbers_ok=got and all(f'«{label}» – {decimal_text(v)} акад. ч.' in result['answer'] for label,v in zip(labels,expected))
        if len(sources)==2:
            delta=expected[2]
            expected_comparison='Объём одинаковый.' if not delta else f'«{labels[int(delta<0)]}» на {decimal_text(abs(delta))} акад. ч. больше.'
            numbers_ok=numbers_ok and expected_comparison in result['answer']
        scores['tool_checked_values']+=int(numbers_ok)
        if not numbers_ok:missing.append(q)
    return {**scores,'unresolved':missing}

def run(root,exhaustive=False):
    root=prepare(root)
    from core import engine,storage as st
    practice=root.parent/'Practice'
    with tempfile.TemporaryDirectory() as td:
        tmp=Path(td);data=tmp/'corpus';data.mkdir()
        shutil.copyfile(practice/'fragments_78.jsonl',data/'fragments.jsonl')
        st.init(tmp)
        with closing(st.connect(tmp)) as db,patch.object(engine,'fingerprint',return_value='offline'),patch.object(
                engine,'generate',return_value=('{"answer":"offline","action":"отказ","citations":[]}',{})):
            st.ingest(db,data)
            snap=st.get(db,'snapshot')
            if snap!='5cd9ec446485e3c7':raise ValueError('Нужен оригинальный снимок Practice.')
            cfg=engine.config(db,'offline','',1)
            idx=engine.Index(db,cfg)
            titles,gold,unique,pairs,all_pairs=lab_cases(idx.docs)
            tool=Workload(idx.docs.values(),titles,scoped=True)
            out=dict(snapshot=snap,sqlite=sqlite3.sqlite_version,fragments=len(idx.docs),syllabi=len(titles),
                     extracted_reference_rows=len(gold),excluded_syllabi=len(titles)-len(unique),
                     setup='Practice. Template queries, same documents. Stock BM25 only. Generation mocked, no dense model or LLM.',
                     single=metrics(idx,tool,unique,gold),pair=metrics(idx,tool,pairs,gold))
            if exhaustive:out["all_pairs"]=metrics(idx,tool,all_pairs,gold)
            base=cfg['prompt']
            practice_rows=[json.loads(line) for line in (practice/'examples_4.jsonl').read_text(encoding='utf-8-sig').splitlines() if line.strip()]
            budget=[]
            for length in (len(base),len(base)+400,1200,2400):
                cfg['prompt']=base+'x'*max(0,length-len(base))
                row={'prompt_chars':len(cfg['prompt']),'all5':0,'all_packed':0,'packed_counts':[]}
                for d in practice_rows:
                    answer=idx.answer({k:d.get(k,'') for k in ('question','given','as_of')})
                    ids={x['id'] for x in d['evidence']}
                    row['all5']+=int(ids<=set(answer['top5']))
                    row['all_packed']+=int(ids<=set(answer['context']))
                    row['packed_counts'].append(len(answer['context']))
                row['mean_packed']=statistics.mean(row['packed_counts'])
                budget.append(row)
            out['four_original_questions']=budget
            out['example']=tool.lookup(['Математическое моделирование','Исследование операций и методы оптимизации'])
            return out

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--save',type=Path);p.add_argument('--all-pairs',action='store_true')
    a=p.parse_args()
    txt=json.dumps(run(a.root,a.all_pairs),ensure_ascii=False,indent=2)
    if a.save:
        with a.save.open('x',encoding='utf-8') as f:f.write(txt+'\n')
    print(txt)
