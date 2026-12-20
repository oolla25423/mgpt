"""Use only frozen data, embeddings and a short train summary in a fresh experiment."""
from contextlib import closing
from . import storage as st, strategy
from .storage import get, setv, check, one, rget


def short_hint(db,state):
    """The short winner is information, never a silently promoted profile or a vote."""
    first=state['runs'][0]
    base=rget(db,first)['config']
    best=rget(db,state['best'])['config']
    delta={k:v for k,v in best['tuning'].items() if v!=base['tuning'][k]}
    changes=dict(tuning=delta, prompt=best['prompt'] if base['prompt']!=best['prompt'] else '')
    scores=[dict(epoch=t['epoch'],accuracy=t['metrics']['accuracy'],critical=t['metrics']['critical_error'],
                 all_context=t['search']['all_context'],decision=t['decision']) for t in state['records'][:6]]
    return dict(n=state['total'],best_epoch=state['runs'].index(state['best']),scores=scores,changes=changes,
                same_baseline_hash=st.h(st.js(base)),focused=state.get('focused',False))


def seed(db,source,folder,data):
    # Caller holds the short and full project locks. Copy a whitelist only.
    check(not get(db,'cycle4') and not get(db,'snapshot') and not one(db,'select 1 from runs'),
          'Для переноса нужен новый проект')
    path=source/'lab.sqlite'
    check(path.is_file() and data.is_file() and folder.is_dir(),'Проверьте исходные данные для переноса')
    with closing(st.connect(source)) as src:
        state=get(src,'cycle4')
        check(state and state['phase']=='done','Завершите короткую серию либо выберите другой проект')
        check(not get(src,'sealed') and not get(src,'validation4'),'Для переноса нужна серия только с train')
        check(state['code']==strategy.revision(),'Короткая серия использует другую версию программы')
        check(state['dataset']==get(src,'dataset4')['sha256']==st.h(data.read_bytes()),'Изменился датасет короткой серии')
        check(get(src,'input_folder4')==str(folder.resolve()) and state['snapshot']==get(src,'snapshot'),
              'Проверьте каталог и снимок короткой серии')
        hint=short_hint(src,state)
    db.execute('ATTACH DATABASE ? AS pilot',(str(path),))
    try:
        with db:
            db.execute("INSERT INTO main.meta SELECT k,v FROM pilot.meta WHERE k IN ('snapshot','corpus','warnings','index_options','input_folder4','dataset4','search_hint4')")
            for tbl in ('docs','ft','vectors','questions'):
                db.execute(f'INSERT INTO main.{tbl} SELECT * FROM pilot.{tbl}')
            check(one(db,'select count(*) from questions')==get(db,'dataset4')['total'],'Неполная копия вопросов')
            check(one(db,'select count(*) from docs')==get(db,'corpus')['fragments']==one(db,'select count(*) from ft'),'Неполный индекс')
            setv(db,'short_hint4',hint)
            st.event(db,'short_seed',dict(project=source.name,snapshot=get(db,'snapshot'),
                     cached_vectors=one(db,'select count(*) from vectors'),short_best=state['best']))
    finally:
        db.execute('DETACH DATABASE pilot')


def for_optimizer(db,state):
    hint=get(db,'short_hint4')
    if not hint or not hint['focused'] or not state.get('focused'):return
    first=rget(db,state['runs'][0])['config']
    if st.h(st.js(first))!=hint['same_baseline_hash']:return
    return {k:hint[k] for k in ('n','best_epoch','scores','changes')}
