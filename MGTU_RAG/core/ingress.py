"""Проверка уже размеченного набора до первого запуска. Сомнительные ключи сюда не включают."""
from collections import Counter
import json
from pathlib import Path
from . import storage as st
from .storage import check, js, norm, one, get

def strict_json(text):
    def pairs(xs):
        obj={}
        for k,v in xs:
            check(k not in obj,'Повтор поля JSON '+k)
            obj[k]=v
        return obj
    value=json.loads(text,object_pairs_hook=pairs,parse_constant=lambda k:float(k))
    js(value)  # Reject NaN and infinity.
    return value

def clean_str(x,k,limit=8000):
    check(type(x) is str and 0<len(x.strip())<=limit and '\0' not in x,'Нужно заполнить '+k)
    return x.strip()

def seq(v):
    return v if type(v) is list else [v] if v else []

def evidence(db,x):
    refs=x.get('evidence')
    if refs is None:
        src=seq(x.get('sources') or x.get('source_ids') or x.get('source_urls') or x.get('source_id'))
        quotes=seq(x.get('evidence_quotes') or x.get('quotes') or x.get('quote'))
        check(len(src)==len(quotes),'Число источников и цитат различается')
        refs=[dict(s,quote=q) if type(s) is dict else dict(source=s,quote=q) for s,q in zip(src,quotes)]
    check(type(refs) is list,'evidence должен быть массивом')
    result=[]
    for r in refs:
        check(type(r) is dict,'Нужен объект evidence')
        cid=r.get('id') or r.get('fragment_id')
        src=r.get('source') or r.get('url') or r.get('path')
        place=r.get('location') or r.get('place')
        quote=clean_str(r.get('quote'),'quote')
        if not cid and src and one(db,'select 1 from docs where id=?',src):
            cid,src=src,None
        if cid:
            options=[st.doc(db,cid)]
        else:
            clean_str(src,'source')
            options=db.execute('select * from docs where source=?',(src,))
        matches=[row['id'] for row in options if (not src or row['source']==src) and
                 (not place or row['place']==place) and
                 ' '.join(quote.split()) in ' '.join(row['body'].split())]
        check(len(matches)==1,'Цитата не найдена или неоднозначна. Укажите точный id и location')
        result.append(dict(id=matches[0],quote=quote))
    return result

def normalize(db,x):
    check(type(x) is dict,'Нужна запись JSON')
    check(x.get('model_answer') in ('',None),'model_answer заполняется при прогоне')
    check(x.get('access','public') in ('public','demo') and x.get('access_scope','public') in ('public','demo')
          and x.get('cloud_allowed',True) is True,'Для очереди Dot пригодны только разрешённые записи')
    check(x.get('verification_status','accepted') in ('verified','accepted','approved'),'Сначала проверьте спорный эталон')
    for k in ('snapshot','snapshot_id','corpus_version'):
        if x.get(k):check(x[k]==get(db,'snapshot'),'Чужая версия корпуса')
    qid=clean_str(x.get('question_id',x.get('id')),'question_id',90)
    q=clean_str(x.get('question'),'question',5999)
    target=clean_str(x.get('reference_answer',x.get('expected')),'reference_answer')
    kind=clean_str(x.get('question_type') or x.get('type') or x.get('topic'),'question_type',160)
    ans=x.get('answerable')
    action=x.get('action')
    check(type(ans) is bool or (ans is None and action),'Нужен answerable=true/false или явное action')
    action=action or ('ответ' if ans else 'отказ')
    if ans is None:ans=action in ('ответ','план')
    check(ans==(action in ('ответ','план')),'Несовместимы answerable и action')
    refs=evidence(db,x)
    logic=x.get('logic') or x.get('reasoning') or x.get('check') or ''
    rub=x.get('check') or logic or x.get('unanswerable_reason') or ''
    for a in (logic,rub,x.get('given',''),x.get('as_of','')):
        check(type(a) is str and len(a)<=6000,'Условия, логика и дата должны быть коротким текстом')
    check(ans or rub.strip(),'Для неполных данных укажите check с основанием')
    family=x.get('family') or x.get('question_group_id') or x.get('family_id')
    if not family:
        family='доказательство '+' '.join(sorted(set(r['id'] for r in refs))) if refs else 'семья '+qid
    clean_str(family,'family',300)
    split=x.get('split') or ''
    check(split in ('','train','dev','validation','val','test'),'Некорректная выборка')
    meta=x.get('metadata',{})
    check(type(meta) is dict,'metadata должно быть объектом JSON')
    return dict(question_id=qid,question=q,expected=target,question_type=kind,topic=clean_str(x.get('topic') or kind,'topic',300),
        evidence=refs,logic=logic,check=rub,given=x.get('given',''),as_of=x.get('as_of',''),family=family,
        answerable=ans,action=action,split=split,metadata=meta,trap=x.get('trap',''))

def load_dataset(db,path,seed='mgpt4'):
    """Only for a new snapshot. All cards, split checks and metadata commit together."""
    path=Path(path)
    check(get(db,'snapshot'),'Сначала загрузите корпус')
    digest=st.h(path.read_bytes())
    old=get(db,'dataset4')
    if old:
        check(old['sha256']==digest,'Датасет уже зафиксирован. Для другого файла создайте новый проект.')
        return old
    check(not one(db,'select 1 from questions') and not one(db,'select 1 from runs'),'Нужен проект без старых карточек и прогонов')
    labels=Counter()
    unbound=0
    with db,path.open(encoding='utf-8-sig') as f:
        for i,line in enumerate(f,1):
            if not line.strip():continue
            try:
                raw=strict_json(line)
                x=normalize(db,raw)
                if not any(raw.get(k) for k in ('snapshot','snapshot_id','corpus_version')):unbound+=1
                k=st.add_case(db,x,'Синтетика','ai')
                check(k,'Повтор вопроса')
                st.approve(db,k,'Импорт готовых ключей',notes='Проверена структура. Смысл проверяет составитель набора.')
                labels[x['question_type']]+=1
            except Exception as e:
                raise ValueError(f'Строка {i}. {e}') from e
        weights=dict(dev=60,val=25,test=15)
        counts=st.freeze(db,seed=seed,transaction=False,weights=weights)
        check(counts['dev'],'Нет train-вопросов')
        check(st.h(path.read_bytes())==digest,'Файл изменился во время чтения')
        info=dict(sha256=digest,snapshot=get(db,'snapshot'),counts=counts,split_weights=weights,types=dict(labels),seed=seed,
                  without_snapshot=unbound,total=sum(labels.values()),loaded=st.now())
        st.setv(db,'dataset4',info)
        st.event(db,'dataset4',info)
    return info

def sample_ids(db,limit,seed):
    """Cover topics first, then rotate skills within each topic. No card order from gold."""
    check(type(limit) is int and limit>=0,'Проверьте размер выборки')
    sql="select id,body from questions where split='dev' and state='accepted' order by id"
    if not limit:
        return [r['id'] for r in db.execute("select id from questions where split='dev' and state='accepted' order by id")]
    groups={}
    for t in db.execute(sql):
        d=json.loads(t['body'])
        groups.setdefault(d['topic'],{}).setdefault(d.get('question_type',d['topic']),[]).append(t['id'])
    ranked=[]
    for topic,skills in groups.items():
        rank=st.h(st.js([seed,topic]))
        pool=[]
        for kind,ids in skills.items():
            priority=st.h(st.js([seed,topic,kind]))
            pool.extend((i,priority,k) for i,k in enumerate(sorted(ids,key=lambda x:st.h(seed+x))))
        ranked.extend((i,rank,k) for i,(_,_,k) in enumerate(sorted(pool)))
    return sorted(k for _,_,k in sorted(ranked)[:limit])
