"""Локальное добавление проверенных train-карточек с сохранением разбиения. Для координатора."""
import argparse, re, sqlite3, tempfile
from pathlib import Path
from contextlib import closing
from core import storage as st, ingress
from core.storage import check, js


def rows(content):
    for line in content.decode('utf-8-sig').splitlines():
        if line.strip():
            value=ingress.strict_json(line)
            check(type(value) is dict,'Ожидается карточка JSON')
            yield value


def extend(home,original,extra,output):
    path=(home/'lab.sqlite').resolve(strict=True)
    check(output.suffix.lower()=='.jsonl' and not output.exists(),'Для результата укажите новое имя .jsonl')
    # The source is opened in read-only mode. The proposed dataset is validated separately.
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as src:
        src.execute('PRAGMA query_only=ON')
        src.execute('BEGIN')
        dataset=st.get(src,'dataset4')
        check(dataset and not st.get(src,'sealed'),'Нужен снимок с разметкой до открытия test')
        folder=Path(st.get(src,'input_folder4')).resolve()
        check(folder not in output.resolve().parents and home.resolve().parents[1]/'exchange' not in output.resolve().parents,
              'Храните новый датасет отдельно от документов и папки обмена')
        old=original.read_bytes()
        check(st.h(old)==dataset['sha256'],'Исходный JSONL отличается от зафиксированного')
        labels={'dev':'train','val':'validation','test':'test'}
        splits={key:labels[s] for key,s in src.execute("SELECT id,split FROM questions WHERE state='accepted'")}
        snapshot=st.get(src,'snapshot')
        check(snapshot==dataset['snapshot'],'Снимок не совпадает с исходным набором')
    total=0
    with tempfile.TemporaryDirectory() as name:
        tmp=Path(name)
        draft=tmp/'next.jsonl'
        with draft.open('x',encoding='utf-8') as fp:
            for card in rows(old):
                key=card.get('question_id',card.get('id')).strip()
                check(key in splits,'Изменилось множество ID')
                fp.write(js(dict(card,split=splits.pop(key),snapshot=snapshot))+'\n')
            check(not splits,'Часть старых карточек отсутствует')
            for card in rows(extra.read_bytes()):
                check(card.get('split') in (None,'','train','dev'),'Допускаются только новые train-вопросы')
                check(not card.get('snapshot') or card['snapshot']==snapshot,'Чужой снимок новой карточки')
                fp.write(js(dict(card,split='train',snapshot=snapshot))+'\n')
                total+=1
        check(total,'Нет новых вопросов')
        st.init(tmp)
        # Shadow only the documents table. Imports and any writes occur in an ephemeral database.
        with closing(sqlite3.connect((tmp/'lab.sqlite').as_uri(),uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('ATTACH DATABASE ? AS frozen',(path.as_uri()+'?mode=ro',))
            check(st.one(db,"SELECT v FROM frozen.meta WHERE k='snapshot'")==js(snapshot) and
                  not st.one(db,"SELECT 1 FROM frozen.meta WHERE k='sealed'"),'Источник изменён или test уже открыт')
            db.execute('CREATE TEMP VIEW docs AS SELECT * FROM frozen.docs')
            with db:st.setv(db,'snapshot',snapshot)
            info=ingress.load_dataset(db,draft,seed=dataset['seed'])
            check(info['counts']==dict(dataset['counts'],dev=dataset['counts']['dev']+total),'Изменились старые выборки')
        with output.open('xb') as fp:fp.write(draft.read_bytes())
    return dict(new_train=total,counts=info['counts'],snapshot=snapshot,sha256=info['sha256'],output=str(output))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project',required=True)
    p.add_argument('--data',type=Path,default=st.ROOT/'inbox'/'questions.jsonl')
    p.add_argument('--extra',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    try:
        check(re.fullmatch(r'[A-Za-z0-9_-]{1,48}',a.project),'Укажите имя проекта')
        print(js(extend(st.ROOT/'work'/a.project,a.data,a.extra,a.out)))
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error) as err:
        p.error(str(err))
