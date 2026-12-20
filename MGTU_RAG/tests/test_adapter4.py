import json,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from core import engine,storage as st

class HTTPAdapter(unittest.TestCase):
    def test_local_transport(self):
        requests=[]
        class Local(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def output(self,payload):
                data=st.js(payload).encode('utf-8')
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                self.output(dict(models=[dict(name='local',digest='vv'),dict(name='online:cloud',digest='x')]))
            def do_POST(self):
                raw=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path,raw))
                if self.path=='/api/embed':self.output(dict(embeddings=[[1,2]]))
                else:self.output(dict(response='{"answer":"ответ"}',prompt_eval_count=40,eval_count=4,done_reason='stop'))
        server=ThreadingHTTPServer(('127.0.0.1',0),Local)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        original=engine.api
        try:
            with patch('core.engine.api',lambda port,*a,**kw:original(server.server_port,*a,**kw)):
                self.assertEqual(engine.models(),{'local':'vv'})
                self.assertEqual(engine.embedded('local',['справка'],True),[[1,2]])
                body,info=engine.generate('local','Система','Условия')
                self.assertEqual(json.loads(body)['answer'],'ответ')
                self.assertEqual(info['prompt_tokens'],40)
                self.assertEqual(requests[0][0],'/api/embed')
                self.assertEqual(requests[1][0],'/api/generate')
                self.assertFalse(requests[1][1]['stream'])
        finally:
            server.shutdown();server.server_close();thread.join()
