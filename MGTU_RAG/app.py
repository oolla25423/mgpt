"""Запуск на одном ПК, только loopback. Никаких внешних серверов разметки."""
import argparse, sys, re, secrets, webbrowser, traceback, json
from urllib.parse import urlsplit,parse_qs
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from core.storage import ROOT,connect,js,check
from core.service import Service
from contextlib import closing

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def send(self,data,typ='application/json; charset=utf-8',code=200):
        if not isinstance(data,bytes):data=js(data).encode()
        self.send_response(code)
        self.send_header('Content-Type',typ)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers();self.wfile.write(data)
    def authorize(self):
        host=f'127.0.0.1:{self.server.server_port}'
        check(self.headers.get('Host')==host,'Локальный доступ через '+host)
        check(self.headers.get('Origin') in (None,'http://'+host),'Неверный источник')
    def do_GET(self):
        try:
            self.authorize()
            path=urlsplit(self.path)
            if path.path in ('/','/ui.js','/ui.css'):
                name=path.path[1:] or 'index.html'
                data=(ROOT/'web'/name).read_bytes().replace(b'__NONCE__',self.server.nonce.encode())
                typ={'index.html':'text/html','ui.js':'application/javascript','ui.css':'text/css'}[name]
                return self.send(data,typ+'; charset=utf-8')
            if path.path=='/data':
                check(self.headers.get('X-Lab')==self.server.nonce,'Откройте страницу заново')
                with closing(connect(self.server.svc.home)) as db:
                    return self.send(self.server.svc.data(db,{k:v[0] for k,v in parse_qs(path.query).items()}))
            self.send({},code=404)
        except Exception as e:self.send({'error':str(e)},code=400)
    def do_POST(self):
        try:
            self.authorize()
            check(self.path=='/act' and self.headers.get('X-Lab')==self.server.nonce,'Обновите страницу')
            size=int(self.headers.get('Content-Length',0))
            check(0<size<25_000_000,'Максимум 25 МБ. Для больших файлов используйте папку inbox.')
            a=json.loads(self.rfile.read(size))
            self.send({'id':self.server.svc.start(a)})
        except Exception as e:self.send({'error':str(e)},code=400)
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',default='main')
    parser.add_argument('--demo',action='store_true')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--port',type=int,default=8750)
    args=parser.parse_args()
    check(re.fullmatch(r'[A-Za-z0-9_-]{1,48}',args.project) and args.project.lower()!='demo','Имя проекта латиницей, например v2')
    home=ROOT/'work'/('demo' if args.demo else args.project)
    shared=home if args.demo else ROOT
    svc=Service(home,shared/'documents',shared/'inbox',args.demo)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    server.svc=svc;server.nonce=secrets.token_urlsafe(24)
    link=f'http://127.0.0.1:{server.server_port}/'
    print('МГТУ · локальная панель',link,'\nПапка проекта',home,'\nОставьте окно открытым. Для выхода после завершения операции нажмите Ctrl+C.',flush=True)
    if not args.no_browser:webbrowser.open(link)
    try:server.serve_forever()
    except KeyboardInterrupt:print('Работа остановлена')
    finally:server.server_close()
if __name__=='__main__':main()
