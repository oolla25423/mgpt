"""One Windows-friendly entry point for a separate, restartable experiment."""
import argparse, json, os, sys, re, secrets, threading, webbrowser, subprocess, sqlite3
from pathlib import Path
from contextlib import closing
from http.server import ThreadingHTTPServer
import app, cycle, ops, retrieval4
from core import storage as st, loop4, exchange4 as ex
from core.service import Service

def series_settings(root):
    settings=ex.read(root/'settings.json')
    name=settings['project']
    st.check(re.fullmatch(r'[A-Za-z0-9_-]{1,42}',name) and name.lower() not in ('pilot4','demo','con','aux','prn','nul'),
             'Проверьте имя проекта в settings.json. Используйте до 42 символов.')
    limit=settings.get('short_limit',100)
    st.check(type(limit) is int and limit>0,'short_limit должен быть положительным целым')
    st.check(type(settings.get('reuse_short',True)) is bool,'Проверьте настройку reuse_short')
    return settings

def search():
    cfg=series_settings(st.ROOT)
    retrieval4.main(['--project',cfg['project']+'_short','--profile',str(st.ROOT/cfg['profile']),
                     '--compare-branches','--compare-queries','--limit',str(cfg.get('short_limit',100))])

def initialize(mode):
    pilot=mode=='pilot'
    root=st.ROOT
    settings=series_settings(root)
    project='pilot4' if pilot else settings['project']+('_short' if mode=='short' else '')
    args=['init','--project',project,'--allow-dot','--profile',str(root/settings['profile'])]
    if pilot:
        args+=['--data',str(root/'sample'/'questions.jsonl'),'--documents',str(root/'sample'/'corpus'),'--epochs','2','--batch','4']
    else:
        for k in ('epochs','limit','patience','chars','batch'):
            args+=['--'+k,str(settings.get('short_limit',100) if mode=='short' and k=='limit' else settings[k])]
        for value in settings['allowed_embeddings']:args+=['--allow-embedding',value]
        for ctx in settings['allowed_contexts']:args+=['--allow-ctx',str(ctx)]
        if settings['reuse_identical']:args+=['--reuse-identical']
    if settings.get('auto_batch'):args+=['--auto-batch','--check-every',str(settings.get('check_every',10))]
    if settings.get('focused'):args+=['--focused']
    opts=cycle.parse(args)
    st.check(re.fullmatch(r'[A-Za-z0-9_-]{1,48}',project) and (pilot or project.lower() not in ('pilot4','demo')),'Проверьте имя проекта в settings.json')
    home=root/'work'/project
    state=None
    if (home/'lab.sqlite').exists():
        with closing(st.connect(home)) as db:state=st.get(db,'cycle4')
    if not state:
        if mode=='train' and settings.get('reuse_short',True):
            source=root/'work'/(project+'_short')
            if (source/'lab.sqlite').is_file():
                opts.short_source=source
                print('Используется сохранённый снимок короткой серии. Для других документов задайте новое имя.',flush=True)
        print(json.dumps(cycle.cli(opts),ensure_ascii=False,indent=2))
    else:
        if opts.data.is_file():
            st.check(st.h(opts.data.read_bytes())==state['dataset'],'Под тем же именем уже есть серия с другим набором. Выберите новое имя.')
        print('Серия уже создана. Возобновляю сохранённые настройки и снимок.',flush=True)
    return project,home

def main(mode):
    os.chdir(st.ROOT)
    if mode=='search':return search()
    if mode=='check':
        for args in (['bootstrap.py','--offline'],['cycle.py','check','--documents','sample/corpus','--data','sample/questions.jsonl'],['-m','tests.simulate4','50']):
            subprocess.run([sys.executable,*args],check=True)
        return
    project,home=initialize(mode)
    print('Проект',project,'| Передайте Dot задание из DOT.md. Остановка Ctrl+C.',flush=True)
    srv=None
    try:
        try:
            srv=ThreadingHTTPServer(('127.0.0.1',8760 if mode=='pilot' else 8762 if mode=='short' else 8761),app.Handler)
        except OSError as err:
            print('Порт интерфейса занят. Цикл доступен в консоли.',err)
        if srv:
            srv.svc=Service(home,st.ROOT/'documents',st.ROOT/'inbox')
            srv.nonce=secrets.token_urlsafe(24)
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            url=f'http://127.0.0.1:{srv.server_port}/#cycle'
            print('Панель',url,flush=True)
            webbrowser.open(url)
        result=cycle.cli(cycle.parse(['watch','--project',project]))
        print(json.dumps(result,ensure_ascii=False,indent=2))
        print('Сводная таблица',home/'reports'/'answers_PRIVATE.csv',flush=True)
        if srv and sys.stdin.isatty():input('Серия завершена. Нажмите Enter для закрытия панели.')
    finally:
        if srv:srv.server_close()

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=('check','pilot','search','short','train'))
    try:main(p.parse_args().mode)
    except KeyboardInterrupt:print('Прервано. Возобновление той же кнопкой.');raise SystemExit(130)
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,subprocess.CalledProcessError) as err:
        print('Ошибка.',str(err),file=sys.stderr)
        raise SystemExit(1)
