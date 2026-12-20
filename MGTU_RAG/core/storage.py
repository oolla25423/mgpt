"""База одного снимка. Ключи и ответы хранятся отдельно от индекса FTS."""
import json, hashlib, re, sqlite3, datetime, os, secrets, csv, io, zipfile
from pathlib import Path
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
def js(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def uid(): return secrets.token_hex(6)
def h(x): return hashlib.sha256(x if isinstance(x,bytes) else x.encode()).hexdigest()
def now(): return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
def check(v,msg):
    if not v: raise ValueError(msg)
def norm(x): return ' '.join(re.findall(r'\w+',str(x).lower().replace('ё','е'),re.U))
def one(db,sql,*params):
    r=db.execute(sql,params).fetchone()
    return r[0] if r else None
def get(db,k,default=None):
    v=one(db,'select v from meta where k=?',k)
    return json.loads(v) if v is not None else default
def setv(db,k,v):
    db.execute('insert or replace into meta values(?,?)',(k,js(v)))
def connect(home):
    home=Path(home)
    home.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(home/'lab.sqlite',timeout=40)
    db.row_factory=sqlite3.Row
    db.execute('pragma foreign_keys=on')
    return db
def init(home):
    db=connect(home)
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY,source TEXT,place TEXT,body TEXT);
    CREATE VIRTUAL TABLE IF NOT EXISTS ft USING fts5(id UNINDEXED,body,tokenize='unicode61');
    CREATE TABLE IF NOT EXISTS vectors(k TEXT PRIMARY KEY, data BLOB);
    CREATE TABLE IF NOT EXISTS questions(id TEXT PRIMARY KEY,fp TEXT UNIQUE, family TEXT,author TEXT,origin TEXT,
        body TEXT, state TEXT DEFAULT 'pending',split TEXT DEFAULT '',reviewer TEXT DEFAULT '',note TEXT DEFAULT '',created TEXT);
    CREATE INDEX IF NOT EXISTS qst ON questions(state,split);
    CREATE INDEX IF NOT EXISTS qo4 ON questions(origin,state);
    CREATE INDEX IF NOT EXISTS docs_source ON docs(source);
    CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY,parent INTEGER,body TEXT,why TEXT,created TEXT);
    CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,scope TEXT,config TEXT,ids TEXT,created TEXT);
    CREATE TABLE IF NOT EXISTS results(seq INTEGER PRIMARY KEY, run TEXT REFERENCES runs(id),qid TEXT REFERENCES questions(id),
        data TEXT,err TEXT,created TEXT);
    CREATE INDEX IF NOT EXISTS res ON results(run,qid);
    CREATE UNIQUE INDEX IF NOT EXISTS oneanswer ON results(run,qid) WHERE err='';
    CREATE TABLE IF NOT EXISTS exposed(qid TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS packets(id TEXT PRIMARY KEY,kind TEXT,run TEXT,ids TEXT,prompt TEXT,created TEXT);
    CREATE TABLE IF NOT EXISTS deliveries(packet TEXT,who TEXT,raw TEXT,created TEXT,PRIMARY KEY(packet,who));
    CREATE TABLE IF NOT EXISTS votes(kind TEXT,run TEXT,qid TEXT,who TEXT,body TEXT,created TEXT,PRIMARY KEY(kind,run,qid,who));
    CREATE TABLE IF NOT EXISTS decisions(run TEXT,qid TEXT,reviewer TEXT,body TEXT,created TEXT,PRIMARY KEY(run,qid));
    CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY,created TEXT,event TEXT,detail TEXT);
    """)
    with db:
        if not one(db,'select count(*) from rules'):
            db.execute("insert into rules values (1,0,?,?,?)",((ROOT/'rules.txt').read_text(encoding='utf-8'),"Исходная версия",now()))
    db.close()

def event(db,k,obj):
    db.execute("insert into history(created,event,detail) values(?,?,?)",(now(),k,js(obj)))
def doc(db,k):
    r=db.execute("select * from docs where id=?",(k,)).fetchone()
    check(r,'Не найден фрагмент '+str(k))
    return dict(r)
def qget(db,k):
    r=db.execute("select * from questions where id=?",(k,)).fetchone()
    check(r,'Не найден вопрос '+str(k))
    return {**dict(r),'body':json.loads(r['body'])}
def public(q):
    d=q['body']
    return dict(id=q['id'],question=d['question'],given=d['given'],as_of=d['as_of'])
def rget(db,k):
    r=db.execute("select * from runs where id=?",(k,)).fetchone()
    check(r,'Выберите прогон')
    return {**dict(r),'config':json.loads(r['config']),'ids':json.loads(r['ids'])}

class Reader(HTMLParser):
    def __init__(self):
        super().__init__();self.out=[];self.skip=0
    def handle_starttag(self,t,a):
        if t in ('style','script','noscript'): self.skip+=1
        if t in ('p','h1','h2','h3','li','br','tr','div'): self.out.append('\n')
        if t in ('th','td'):self.out.append(' | ')
    def handle_endtag(self,t):
        if t in ('style','script','noscript'):self.skip=max(0,self.skip-1)
    def handle_data(self,t):
        if not self.skip:self.out.append(t)
def readtext(p):
    data=p.read_bytes()
    try: return data.decode('utf-8-sig')
    except UnicodeDecodeError:return data.decode('cp1251')
def blocks(s,size,overlap=None):
    if overlap is not None: check(type(overlap) is int and 0<=overlap<=size//3,'Некорректное перекрытие')
    text='\n'.join(' '.join(t.split()) for t in s.replace('\0','').splitlines() if t.strip())
    start=0
    while start<len(text):
        end=min(start+size,len(text))
        if end<len(text):
            mid=start+size//2
            pivot=max(text.rfind('\n',mid,end),text.rfind('. ',mid,end))
            if pivot<0:pivot=text.rfind(' ',mid,end)
            if pivot>=mid:end=pivot+1
        if text[start:end].strip():yield text[start:end].strip()
        if end>=len(text):break
        start=end-(min(110,size//6) if overlap is None else overlap)
def contents(path):
    ext=path.suffix.lower()
    if ext=='.pdf':
        try: from pypdf import PdfReader
        except ImportError as e:raise ValueError('Установите pypdf через 02_FORMATS.cmd') from e
        for n,page in enumerate(PdfReader(str(path)).pages,1):
            yield f'стр. {n}',page.extract_text() or ''
    elif ext=='.docx':
        with zipfile.ZipFile(path) as z:
            check(z.getinfo('word/document.xml').file_size<100_000_000,'Слишком большой XML')
            t=ET.fromstring(z.read('word/document.xml'))
        ns='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
        body=t.find(ns+'body')
        parts=[]
        for el in body:
            if el.tag==ns+'tbl':
                rows=[[' '.join(x.text or '' for x in cell.iter(ns+'t')) for cell in row.findall(ns+'tc')] for row in el.findall(ns+'tr')]
                if rows:
                    for row in rows[1:] or rows:
                        parts.append(' | '.join(k+' '+v for k,v in zip(rows[0],row)))
            else:parts.append(''.join(x.text or '' for x in el.iter(ns+'t')))
        yield 'Word','\n'.join(parts)
    elif ext in ('.html','.htm'):
        r=Reader();r.feed(readtext(path));yield 'HTML',' '.join(r.out)
    elif ext in ('.csv','.tsv'):
        t=readtext(path)
        delimiter='\t' if ext=='.tsv' else (';' if t.splitlines()[0].count(';')>t.splitlines()[0].count(',') else ',')
        for n,row in enumerate(csv.DictReader(io.StringIO(t),delimiter=delimiter),2):
            yield f'строка {n}',' | '.join(f'{k} {v}' for k,v in row.items())
    elif ext in ('.txt','.md'): yield 'текст',readtext(path)
    else: raise ValueError('Формат не поддержан. Преобразуйте в текст, CSV или PDF.')

def ingest(db,folder,progress=lambda *a:None,size=1050,overlap=None):
    check(not get(db,'snapshot'),'Снимок уже зафиксирован. Для другого снимка создайте новый проект.')
    folder=Path(folder)
    paths=sorted(p for p in folder.rglob('*') if p.is_file() and not p.is_symlink() and folder.resolve() in p.resolve().parents and not p.name.startswith(('.','~$')))
    check(paths,'Поместите документы в папку documents')
    rows={};warnings=[];dedup=set();declared=set()
    for i,p in enumerate(paths):
        source=p.relative_to(folder).as_posix()
        progress(i,len(paths),source)
        try:
            if p.suffix.lower()=='.jsonl':
                for line in readtext(p).splitlines():
                    if not line.strip():continue
                    d=json.loads(line)
                    if d.get('snapshot') and d.get('access')!='demo':
                        declared.add(d['snapshot'])
                    check(not set(d) & {'expected','question','reference_answer','model_answer','evidence','gold','question_id','answerable','evidence_quotes','split'},'Карточки нельзя индексировать')
                    check(d.get('cloud_allowed',True) is True,'Фрагмент не предназначен для облачной обработки')
                    check(d.get('access','public') in ('public','demo') and d.get('access_scope','public') in ('public','demo'),'Только общие разрешённые документы')
                    check(all(isinstance(d.get(k),str) and d[k].strip() for k in ('id','source','text')),'Фрагменту нужны id, source, text')
                    check(d['id'] not in rows and re.fullmatch(r'[\w.:\-]{1,90}',d['id']),'Неверный или повторный ID '+d['id'])
                    rows[d['id']]=(d['source'],str(d.get('location','')),d['text'])
            else:
                if p.suffix.lower() in ('.csv','.tsv','.txt','.md'):
                    first=readtext(p)[:1500].casefold()
                    check(not any(k in first for k in ('question_id','reference_answer','model_answer','эталон;','вопрос;ответ','семейство:','опора:')), 'Обнаружены признаки разметки, файл исключён')
                for location,raw in contents(p):
                    if not raw.strip():warnings.append(source+' '+location+' — нет текста, проверьте OCR')
                    for j,body in enumerate(blocks(raw,size,overlap),1):
                        if (source,body) in dedup: continue
                        dedup.add((source,body))
                        key='D'+h(js([source,location,j,body]))[:14]
                        check(key not in rows,'Повтор ID '+key)
                        rows[key]=(source,location+f' · {j}',body)
        except Exception as e:
            if p.suffix.lower()=='.jsonl':raise ValueError(source+' — '+str(e)) from e
            warnings.append(source+' — '+str(e))
    check(rows,'Нет пригодного текста. '+' '.join(warnings[:8]))
    snap=h(js(rows))[:16]
    check(not declared or declared=={snap},'Заявленный снимок не совпадает. Не смешивайте файлы или неполные выгрузки.')
    with db:
        db.executemany('insert into docs values(?,?,?,?)',[(k,*v) for k,v in rows.items()])
        db.executemany('insert into ft values(?,?)',[(k,norm(' '.join(v))) for k,v in rows.items()])
        setv(db,'index_options',dict(chunk_chars=size,overlap_chars=min(110,size//6) if overlap is None else overlap,precut_jsonl=True));setv(db,'snapshot',snap);setv(db,'warnings',warnings)
        setv(db,'corpus',{'fragments':len(rows),'sources':len(set(x[0] for x in rows.values())),'characters':sum(len(v[2]) for v in rows.values())})
        event(db,'index',get(db,'corpus'))
    return f'Создано фрагментов: {len(rows)}. Замечаний: {len(warnings)}.'

def parse_json(s):
    s=re.sub(r'^```(?:jsonl?|JSON)?\s*|\s*```$','',s.strip().lstrip('\ufeff')).strip()
    try:return json.loads(s)
    except json.JSONDecodeError:return [json.loads(l) for l in s.splitlines() if l.strip()]
def read_cases(s):
    check(s.strip(),'Нет вопросов для загрузки')
    s=s.strip().lstrip('\ufeff')
    if s.startswith(('Код:','Вопрос:')):
        cases=[]
        for block in re.split(r'(?m)^\s*---\s*$',s):
            if not block.strip():continue
            row={'evidence':[]}
            for line in block.splitlines():
                if not line.strip():continue
                k,_,v=line.partition(':')
                if k.strip()=='Опора':
                    cid,_,quote=v.partition('|')
                    if cid.strip() not in ('','-'):row['evidence'].append({'id':cid.strip(),'quote':quote.strip()})
                else:row[k.strip()]=v.strip()
            cases.append(row)
        return cases
    if s.startswith(('[','{','```')):
        o=parse_json(s)
        if isinstance(o,list):return o
        return o.get('items',[o])
    header=s.splitlines()[0]
    delim=max((';','\t',','),key=lambda d:header.count(d))
    if delim in header and any(k.strip().strip(chr(34)).casefold() in ('вопрос','question') for k in header.split(delim)):
        return list(csv.DictReader(io.StringIO(s),delimiter=delim))
    return [{'question':l.strip()} for l in s.splitlines() if l.strip()]

def add_case(db,d,author,origin,packet='',strict=False):
    check(isinstance(d,dict),'Нужен объект вопроса')
    if d.get('split'):
        check(d['split'] in ('dev','train','val','validation','test','external'),'Неизвестный split')
        check((d['split']=='external')==(origin=='external'),'Проверьте origin и split')
    if d.get('snapshot') and not packet:
        check(d['snapshot']==get(db,'snapshot'),'Отличается снимок базы. Сверьте файлы fragments.')
    check(origin in ('human','ai','external','demo'),'Уточните происхождение')
    def key(*names):
        for n in names:
            if d.get(n) is not None and str(d[n]).strip():return str(d[n]).strip()
        return ''
    question=key('question','Вопрос','вопрос','q')
    given=key('given','Вводные','context','условия')
    if given=='-':given=''
    as_of=key('as_of','Дата','date')
    check(question and norm(question) and len(question)+len(given)<6000,'Проверьте длину и текст вопроса')
    f=key('family','family_id','Семейство')
    expected=key('expected','reference_answer','answer','Критерий','Ответ','ответ','эталон','Эталон','reference','correct_answer')
    action=key('action','Действие') or ('отказ' if d.get('answerable') is False else 'ответ')
    check(action in ('ответ','отказ','уточнение','частичный ответ','конфликт','план','вне темы'),'Неизвестное действие '+action)
    topic=key('topic','Тема','category') or 'Общие'
    author=str(author).strip()
    check(author and len(author)<100,'Укажите автора')
    refs=d.get('evidence',[])
    if isinstance(refs,str):refs=json.loads(refs) if refs else []
    if not refs and key('source_id','doc_id','chunk_id'):refs=[{'id':key('source_id','doc_id','chunk_id'),'quote':key('quote')}]
    check(isinstance(refs,list),'evidence должен быть списком')
    clean=[]
    for ref in refs:
        if isinstance(ref,str):ref={'id':ref}
        cid=ref['id'].strip()
        quote=str(ref.get('quote','')).strip()
        source=doc(db,cid)
        if quote:
            check(' '.join(quote.split()) in ' '.join(source['body'].split()),'Цитата расходится с фрагментом '+cid)
        clean.append({'id':cid,'quote':quote})
    if strict:check(expected and f and clean and all(e['quote'] for e in clean),'Не заполнены эталон, семейство или опора')
    fp=h(js([norm(question),norm(given),as_of]))
    existing=one(db,'select id from questions where fp=?',fp)
    if existing:
        check(not d.get('question_id') or d.get('question_id')==existing,'Два ID у одинакового вопроса')
        old=qget(db,existing)
        check((origin=='external')==(old['origin']=='external'),'Внешний вопрос дублирует внутренний')
        requested={'train':'dev','validation':'val'}.get(d.get('split'),d.get('split'))
        prev=old['split'] or old['body'].get('requested_split')
        check(not requested or not prev or requested==prev,'Одинаковый вопрос в разных выборках')
        return None
    ids=sorted({x['id'] for x in clean})
    family=norm(f) or ('источник '+' '.join(ids) if ids else 'ожидает '+fp[:8])
    body=dict(question=question,given=given,as_of=as_of,expected=expected,action=action,topic=topic,evidence=clean,
              check=key('check','Проверка','logic','reasoning'),trap=key('trap','Ловушка'),original_id=key('question_id','id','Код'),metadata=d.get('metadata',{}),packet=packet)
    body['question_type']=key('question_type','type','Тип вопроса') or topic
    body['logic']=key('logic','reasoning','Логика') or body['check']
    body['answerable']=d.get('answerable',action in ('ответ','план'))
    if d.get('split'):
        body['requested_split']={'train':'dev','validation':'val'}.get(d['split'],d['split'])
    code=key('question_id') or 'Q'+uid()
    check(re.fullmatch(r'[a-zA-Z0-9._-]{1,90}',code),'Недопустимый question_id')
    db.execute('insert into questions(id,fp,family,author,origin,body,created) values(?,?,?,?,?,?,?)',
               (code,fp,family,author,origin,js(body),now()))
    return code

def import_cases(db,s,author,origin):
    n=dups=0
    with db:
        for i,d in enumerate(read_cases(s),1):
            try:
                name=(author.strip() or str(d.get('author') or d.get('Автор') or '')).strip()
                typ=d.get('origin') or origin
                if add_case(db,d,name,typ):n+=1
                else:dups+=1
            except Exception as e:raise ValueError(f'Вопрос {i}. {e}') from e
        event(db,'import',{'author':author,'new':n,'duplicates':dups})
    return f'Новых вопросов: {n}. Точных дублей: {dups}.'

def approve(db,qid,who,ok=True,change=None,notes=''):
    q=qget(db,qid);d=q['body']
    check(not q['split'],'Нельзя изменять распределённую карточку')
    check(who.strip() and norm(who)!=norm(q['author']),'Укажите другого проверяющего')
    family=q['family']
    if change:
        family=norm(change['family'])
        for k in ('action','expected','check','evidence'):
            if k in change:d[k]=change[k]
    if ok:
        d['answerable']=d['action'] in ('ответ','план')
        if d['action']=='план':check(d['check'].strip(),'Укажите способ проверки ограничений плана')
        check(d['expected'].strip() and family and not family.startswith('ожидает '),'Укажите критерий и осмысленное семейство')
        check(d['action'] in ('ответ','отказ','уточнение','частичный ответ','конфликт','план','вне темы'),'Проверьте действие')
        for e in d['evidence']:
            check(e['quote'].strip() and ' '.join(e['quote'].split()) in ' '.join(doc(db,e['id'])['body'].split()),'Нужна точная цитата из '+e['id'])
        if d['action'] in ('ответ','план','частичный ответ','конфликт'):
            check(d['evidence'],'Укажите фрагмент и цитату для оценки ответа')
        if d['action']=='конфликт':check(len(d['evidence'])>=2,'Нужны обе опоры')
        if d['action'] in ('отказ','вне темы','уточнение','частичный ответ'):
            check(d['check'].strip(),'Опишите проверку отсутствия или причину уточнения')
    state='accepted' if ok else 'rejected'
    if ok and (q['origin']=='external' or one(db,"select 1 from questions where origin='external' and state='accepted' limit 1")):
        for old in db.execute("select family,body from questions where state='accepted' and id<>? and (origin='external')<>?",(qid,int(q['origin']=='external'))):
            check(family!=old['family'] and not ({v['id'] for v in d['evidence']} & {v['id'] for v in json.loads(old['body'])['evidence']}),'Внешний вопрос пересекается с внутренней выборкой')
    if ok and q['origin']=='external':
        db.execute("update questions set split='external' where id=?",(qid,))
    if change:
        db.execute("delete from votes where kind='verify' and qid=?",(qid,))
    db.execute('update questions set state=?,body=?,reviewer=?,family=?,note=? where id=?',(state,js(d),who.strip(),family,notes,qid))
    event(db,'review',[qid,state,who,notes,change])

def freeze(db,seed='mgtu-1',dev_only=False,human_dev=False,transaction=True,weights=None):
    """Связанные вопросы распределяются целыми компонентами по семье и общим опорам."""
    qs=[qget(db,r[0]) for r in db.execute("select id from questions where state='accepted' and origin!='external' order by id")]
    check(qs,'Нет подтверждённых карточек')
    group={};parent=list(range(len(qs)))
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,q in enumerate(qs):
        for key in ['family:'+q['family']]+['id:'+s['id'] for s in q['body']['evidence']]:
            if key in group:parent[root(i)]=root(group[key])
            group[key]=i
    clusters={}
    for i,q in enumerate(qs):clusters.setdefault(root(i),[]).append(q)
    sizes={'dev':0,'val':0,'test':0}
    weights=weights or dict(dev=60,val=25,test=15)
    seen={r[0] for r in db.execute('select qid from exposed')}
    new=[]
    def rank(g):return (-len(g),h(seed+min(q['fp'] for q in g)))
    from contextlib import nullcontext
    with (db if transaction else nullcontext()):
        for g in sorted(clusters.values(),key=rank):
            existing=set(q['split'] for q in g if q['split'])
            for q in g:
                if q['body'].get('requested_split'):existing.add(q['body']['requested_split'])
            if any(q['id'] in seen for q in g):existing.add('dev')
            if human_dev and any(q['origin']=='human' and not q['split'] for q in g):
                check(not existing-{'dev'},'Ручная карточка пересекает контроль. Отложите пересечение.')
                existing.add('dev')
            check(len(existing)<2,'Новый вопрос связал две выборки. Отложите пересекающуюся карточку.')
            if existing:
                split=existing.pop()
                if split!='dev' and any(not q['split'] for q in g) and one(db,"select 1 from runs where scope!='pilot'"):
                    raise ValueError('Новые карточки пересекаются с закрытой группой. Начните новый проект или отклоните пересечение.')
                sizes[split]+=len(g)
                for q in g:
                    if not q['split']:db.execute('update questions set split=? where id=?',(split,q['id']))
            else:new.append(g)
        locked=bool(one(db,"select 1 from runs where scope!='pilot'"))
        for g in new:
            split='dev' if dev_only or locked else min(sizes,key=lambda x:sizes[x]/weights[x])
            sizes[split]+=len(g)
            for q in g:db.execute('update questions set split=? where id=?',(split,q['id']))
        event(db,'freeze',sizes)
    return sizes
