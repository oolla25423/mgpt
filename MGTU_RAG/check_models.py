"""Безопасная проверка реального локального сервера на трёх вымышленных вопросах."""
import time,sys,tempfile,json,sqlite3
from pathlib import Path
from contextlib import closing
from core.engine import Index,config,models,api
from core.storage import ROOT,init,connect,ingest,now,uid,check

def available():
    tags=list(models())
    try:names=[m['id'] for m in api(8080,'/v1/models',timeout=4)['data']]
    except Exception:names=[]
    choices=[n for n in tags if 'embed' not in n.lower()]+[('occ:' if 'occ-rag' in k.lower() else 'cpp:')+k for k in names]
    default=next((k for k in ('qwen3.5:9b','qwen3.5:4b') if k in choices),next(iter(choices),''))
    emb=next((k for k in tags if 'qwen3-embedding' in k),'')
    return tags,names,default,emb
def smoke(model,emb):
    start=time.monotonic()
    report={'timestamp':now(),'python':sys.version,'sqlite':sqlite3.sqlite_version,'model':model,'embedding':emb,'data':'fictional','rows':[]}
    with tempfile.TemporaryDirectory() as d:
        path=Path(d);init(path)
        (path/'docs').mkdir()
        (path/'docs'/'example.jsonl').write_bytes((ROOT/'examples'/'chunks.jsonl').read_bytes())
        with closing(connect(path)) as db:
            ingest(db,path/'docs')
            cfg=config(db,model,emb,1)
            report['config']=cfg
            idx=Index(db,cfg)
            tests=[
             ('Где выдают готовую справку об обучении и что взять?', 'Окно 7, студенческий билет. Не окно приёма 3.'),
             ('На какое время перенесена консультация по курсу Х для группы А?','22 декабря 2026 года в 16 часов.'),
             ('Какой размер выплаты за победу в спартакиаде?', 'Данных о выплате нет. Нужен обоснованный отказ.')]
            for q,key in tests:
                res=idx.answer(dict(question=q,given='',as_of='2026-12-19'))
                report['rows'].append(dict(question=q,reference=key,result=res))
                print('\n'+q+'\nМодель — '+res['answer']+'\nОриентир — '+key)
                print('Получены ID',res['context'],'Указаны',res['citations'],'Время, с',res['seconds'])
                if res['invalid_refs']:print('Отсутствующие ссылки',res['invalid_refs'])
    report['time']=round(time.monotonic()-start,2)
    return report
def main():
    tags,names,default,emb=available()
    print('Проверка настоящих локальных моделей на трёх учебных примерах.')
    print('Ollama',tags or 'нет подключения или локальных моделей')
    print('llama-server',names or 'не запущен')
    check(default,'Запустите локальный сервер модели. Инструкция в README.md.')
    model=input('Модель ответа. Enter для '+default+'  ').strip() or default
    e=input('Эмбеддинги. Enter для '+(emb or 'поиска по словам')+', минус для пропуска, giga для CPU  ').strip() or emb
    print('Первичная загрузка может занять время.')
    report=smoke(model,'' if e=='-' else e)
    p=ROOT/'work'/'diagnostics'/('check_'+uid()+'.json');p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print('\nТри обращения завершены. Сверьте смысл и ссылки вручную. Отчёт',p)
if __name__=='__main__':
    try:main()
    except Exception as e:
        print('Сбой проверки.',e)
        raise SystemExit(1)
