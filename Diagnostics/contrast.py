"""Train only. Compare a prompt change with an evidence change, one variable at a time.
Without --local-ollama this is a dry run. Existing records stay untouched.
"""
import argparse,json,random,time
from contextlib import closing
from pathlib import Path
from replay import readonly, train, entries
from benchmark import prepare

SHORT=('Ты консультант МГТУ. Учитывай адресата, срок действия и исключения. '
       'Подтверждай выводы ID источников. При нехватке личных вводных задай один точный вопрос. '
       'При пробеле в документах укажи его. При противоречии покажи обе версии. '
       'Занятие в расписании само по себе не подтверждает возможность сдачи.')

def assembly(db,cfg,q,data,short,omit_rule=None):
    from core import storage as st
    calls=data.get('calls') or []
    if len(calls)!=1 or not calls[0].get('system_prompt'):return None
    call=calls[0]
    system=call['system_prompt']
    if not system.startswith(cfg['prompt']):raise ValueError('В журнале другой системный промпт.')
    if omit_rule:
        from core.routing4 import RULES
        route_ids=[r['id'] for r in data.get('routes',[])]
        if omit_rule not in route_ids:return None
        bank={r[0]:r[3] for r in RULES}
        def suffix(keys):return ''.join('\n'+bank[key] for key in keys)
        start=cfg['prompt']+suffix(route_ids)
        if not system.startswith(start):raise ValueError('Инструкции отличаются от сохранённой версии.')
        alternative=cfg['prompt']+suffix(k for k in route_ids if k!=omit_rule)+system[len(start):]
    else:
        alternative=short+system[len(cfg['prompt']):]
    actual=json.loads(call['user_prompt'])
    public={k:q[k] for k in ('question','given','as_of')}
    if set(actual)!=set(public)|{'documents'} or any(actual[k]!=v for k,v in public.items()):
        raise ValueError('Неожиданные поля запроса.')
    actual_ids=[x['id'] for x in actual['documents']]
    if actual_ids!=data['context']:raise ValueError('Контекст расходится с журналом.')
    if actual['documents']!=[st.doc(db,key) for key in actual_ids]:raise ValueError('Документы не совпали со снимком.')
    # Same serialization as core.engine, entire chunks only. Never copy a quote, answer or label.
    refs=sorted(set(e['id'] for e in q['evidence']))
    selected=[st.doc(db,k) for k in refs]
    if len(refs)>cfg['tuning']['context_k']:return None
    base_budget=max(1000,int((cfg['ctx']-cfg['tuning']['max_tokens'])*1.28)-len(st.js(public))-len(cfg['prompt'])-(len(suffix(route_ids)) if omit_rule else 0))
    if sum(len(st.js(d)) for d in selected)>base_budget:return None
    ideal=st.js(dict(**public,documents=selected))
    return {'normal':(system,call['user_prompt']),'short':(alternative,call['user_prompt']),
            'reference':(system,ideal)}

def select(db,rid,cfg,ids,limit,short,omit_rule=None):
    if omit_rule:
        from core.routing4 import RULES
        if omit_rule not in [r[0] for r in RULES] or cfg['tuning'].get('rule_mode','off')=='off':
            raise ValueError('Укажите ID применённого правила из профиля tags или semantic.')
    if cfg.get('agent') or cfg['tuning']['patterns'] or cfg['tuning']['examples'] or (not omit_rule and cfg['tuning'].get('rule_mode','off')!='off'):
        raise ValueError('Для изолированной проверки выберите прогон без agent, patterns, examples и с rule_mode=off.')
    if not omit_rule and (len(short)>len(cfg['prompt']) or not short.strip() or short.strip()==cfg['prompt'].strip()):
        raise ValueError('Нужен отличный от исходного промпт не длиннее исходного.')
    pool={True:[],False:[]}
    seen=set()
    # Randomized ID order, no selection on correctness, one ID per family.
    order=random.Random(42).sample(ids,len(ids))
    skipped=0
    for qid,q,family,data,_,missing in entries(db,rid,order):
        if not data or family in seen or q['action'] not in ('план','ответ') or not q.get('evidence'):continue
        full={r['id'] for r in q['evidence']}<=set(data.get('context',[]))
        if len(pool[full])>=limit:continue
        arms=assembly(db,cfg,q,data,short,omit_rule)
        if not arms:skipped+=1;continue
        seen.add(family)
        pool[full].append((qid,full,arms))
        if min(map(len,pool.values()))>=limit:break
    mixed=[]
    for i in range(limit):
        for flag in (True,False):
            if i<len(pool[flag]):mixed.append(pool[flag][i])
    return mixed[:limit],skipped

def work(root,path,run,limit,short,local,out,omit_rule=None):
    root=prepare(root)
    from core import engine,storage as st
    if not 1<=limit<=100:raise ValueError('Выберите от 1 до 100 карточек для диагностики.')
    with closing(readonly(path)) as db:
        rid,cfg,ids=train(db,run)
        if db.execute("select 1 from meta where k='sealed'").fetchone():raise ValueError('Подбор после начала test закрыт.')
        selected,skipped=select(db,rid,cfg,ids,limit,short,omit_rule)
    stats=dict(run=rid,omitted_rule=omit_rule,n=len(selected),complete=sum(int(x[1]) for x in selected),
               skipped_during_selection=skipped,max_calls=3*len(selected),local=local)
    if not local or not selected:return stats
    if not out:raise ValueError('Укажите новую папку --out для локальных ответов.')
    if cfg['model'].startswith(('cpp:','occ:')) or 'cloud' in cfg['model'].lower():
        raise ValueError('Для этой проверки нужна локальная модель Ollama.')
    if engine.fingerprint(cfg['model'])!=cfg['model_ver'] or cfg.get('runner')!=st.h(Path(engine.__file__).read_bytes()) or cfg.get('code_hash')!=engine.strategy.revision():
        raise ValueError('Версия кода или модели изменилась. Выберите совместимую серию.')
    out.mkdir(parents=True,exist_ok=False)
    mapping={}
    failures=0
    with (out/'answers_PRIVATE.jsonl').open('x',encoding='utf-8') as fp:
        for qid,complete,arms in selected:
            ordering=list(arms);random.SystemRandom().shuffle(ordering)
            mapping[qid]={'complete':complete,'variants':dict(zip('ABC',ordering))}
            for letter,arm in zip('ABC',ordering):
                system,prompt=arms[arm]
                req=json.loads(prompt);docs=req['documents']
                start=time.perf_counter()
                try:
                    raw,usage=engine.generate(cfg['model'],system,prompt,cfg['tuning']['max_tokens'],cfg['ctx'],docs,cfg['tuning'])
                    parsed=st.parse_json(raw)
                    if not isinstance(parsed,dict):raise ValueError('Не получен объект ответа.')
                    cites=parsed.get('citations',[])
                    if not isinstance(cites,list) or not all(isinstance(x,str) for x in cites):raise ValueError('Некорректный формат цитат.')
                    answer=parsed.get('answer')
                    if not isinstance(answer,str) or not answer.strip():raise ValueError('Пустой ответ.')
                    info=dict(answer=answer,action=parsed.get('action'),citations=cites,usage=usage,
                              missing_citation_ids=[k for k in cites if k not in {d['id'] for d in docs}])
                except (OSError,ValueError,TypeError,KeyError) as exc:
                    info={'technical_error':str(exc)[:240]};failures+=1
                fp.write(st.js(dict(question_id=qid,variant=letter,question=req['question'],given=req['given'],
                    as_of=req['as_of'],context_ids=[d['id'] for d in docs],seconds=round(time.perf_counter()-start,3),**info))+'\n')
                fp.flush()
            (out/'key_PRIVATE.json').write_text(st.js(dict(snapshot=cfg['snapshot'],run=rid,model=cfg['model_ver'],
                    prompts=dict(normal=cfg['prompt'],short=None if omit_rule else short),omitted_rule=omit_rule,key=mapping)),encoding='utf-8')
    with (out/'grades_PRIVATE.jsonl').open('x',encoding='utf-8') as fp:
        for qid,complete,arms in selected:
            for letter in 'ABC':
                fp.write(st.js(dict(question_id=qid,variant=letter,correct=None,critical=None))+'\n')
    return dict(stats,failed_calls=failures,out=str(out))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path);p.add_argument('db',type=Path)
    p.add_argument('--run');p.add_argument('--limit',type=int,default=10)
    p.add_argument('--local-ollama',action='store_true');p.add_argument('--out',type=Path)
    p.add_argument('--omit-rule',help='Уберите одно активное правило на тех же документах, например lab')
    a=p.parse_args()
    print(json.dumps(work(a.root,a.db,a.run,a.limit,SHORT,a.local_ollama,a.out,a.omit_rule),ensure_ascii=False,indent=2))

