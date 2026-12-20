"""Создание фиксированного корпуса и пакета для синтетики. Никаких сетевых вызовов."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import argparse, csv, hashlib, json, os, re, sys, zipfile
from core import storage as st, ingress, exchange4 as ex
from core.storage import js,check,h

def canonical_url(value):
    u=urlsplit(value)
    check(u.scheme in ('http','https') and u.hostname and (u.hostname=='magtu.ru' or u.hostname.endswith('.magtu.ru')) and not u.username
          and not u.password and not re.search(r'(?:token|sesskey|passw|private|/login|/user/|/my/|/auth/)',value,re.I),
          'Непригодный адрес')
    return value

def from_crawler(manifest,output,size,overlap):
    manifest=manifest.resolve()
    root=manifest.parents[1]
    objects=(root/'objects').resolve()
    check(objects.is_dir() and objects.parent==root,'Нужен data/export/manifest.jsonl рядом с data/objects')
    output.mkdir(exist_ok=False,parents=True)
    corpus=output/'corpus';corpus.mkdir()
    seen={};counts=dict(files=0,duplicates=0,skipped=0,fragments=0)
    with manifest.open(encoding='utf-8-sig') as f,(corpus/'fragments.jsonl').open('x',encoding='utf-8') as fp,(output/'catalog.jsonl').open('x',encoding='utf-8') as log:
        for i,line in enumerate(f,1):
            if not line.strip():continue
            record={'line':i}
            try:
                x=ingress.strict_json(line)
                check(x.get('access_scope') in ('public_candidate','public') and x.get('public_approved',True) is True and not x.get('warning'),'Доступ или предупреждение краулера')
                url=canonical_url(x['url'])
                record.update(source=url,title=x.get('title'),source_id=h(url),checked=x.get('checked'),doc_version_id=x.get('sha256'))
                p=(root/x['object_path'].replace('\\','/')).resolve()
                check(objects in p.parents and p.is_file(),'Путь вне objects')
                check(p.stat().st_size<=262144000,'Превышен размер файла')
                digest=hashlib.sha256()
                with p.open('rb') as binary:
                    for part in iter(lambda:binary.read(1024*1024),b''):digest.update(part)
                sha=digest.hexdigest()
                check(sha==x['sha256'],'Файл изменился')
                if sha in seen:
                    counts['duplicates']+=1
                    record.update(status='duplicate',canonical=seen[sha])
                else:
                    entries=[];empty=[]
                    for location,raw in st.contents(p):
                        if not raw.strip():empty.append(location)
                        check(not re.search(r'question_id|reference_answer|model_answer|вопрос;ответ',raw[:1500],re.I),'Похоже на файл разметки')
                        for j,body in enumerate(st.blocks(raw,size,overlap),1):
                            ident='D'+h(js([url,sha,location,j,body]))[:18]
                            entries.append(dict(id=ident,source=url,location=location+f' · {j}',text=body,access='public'))
                    check(entries,'Нет текста, проверьте необходимость OCR')
                    for row in entries:fp.write(js(row)+'\n')
                    seen[sha]=url
                    record.update(status='ok',fragments=len(entries),empty_pages=empty)
                    counts['files']+=1
                    counts['fragments']+=len(entries)
            except Exception as e:
                record.update(status='skipped',reason=str(e)[:400]);counts['skipped']+=1
            log.write(js(record)+'\n')
    ex.dump(output/'coverage.json',dict(counts,chunk_chars=size,overlap_chars=overlap))
    check(counts['fragments'],'Нет фрагментов. Проверьте catalog.jsonl')
    return counts

def synthesis(folder,output,size=1050,overlap=110):
    check(folder.resolve() not in output.resolve().parents and folder.resolve()!=output.resolve(),'Выход отдельно от корпуса')
    with TemporaryDirectory() as tmp:
        st.init(tmp)
        with closing(st.connect(tmp)) as db:
            st.ingest(db,folder,size=size,overlap=overlap)
            snap=st.get(db,'snapshot')
            output.mkdir(exist_ok=True,parents=True)
            pack=output/('SynthesisPack_'+snap+'.zip')
            scratch=output/(st.uid()+'.part')
            check(not pack.exists(),'Такой снимок уже упакован')
            checksums={};sources={}
            def put(z,name,body):
                checksums[name]=h(body)
                z.writestr(name,body)
            try:
                with zipfile.ZipFile(scratch,'x',zipfile.ZIP_DEFLATED) as z:
                    rows=[];cost=0;number=1
                    for row in db.execute('select * from docs order by source,rowid'):
                        source=row['source']
                        meta=sources.setdefault(source,dict(source_id=h(source),source=source,n=0,digest=hashlib.sha256()))
                        meta['n']+=1;meta['digest'].update(js(dict(row)).encode())
                        line=js(dict(id=row['id'],text=row['body'],source=source,location=row['place'],snapshot=snap,source_id=h(source),access='public'))+'\n'
                        if rows and cost+len(line)>32000:
                            put(z,f'fragments/part_{number:05}.jsonl',''.join(rows))
                            rows=[];number+=1;cost=0
                        rows.append(line);cost+=len(line)
                    if rows:put(z,f'fragments/part_{number:05}.jsonl',''.join(rows))
                    for v in sources.values():v['extracted_version']=v.pop('digest').hexdigest()
                    put(z,'documents.jsonl',''.join(js(v)+'\n' for v in sources.values()))
                    put(z,'GUIDE.md',(st.ROOT.parent/'DATASET.md').read_text(encoding='utf-8'))
                    manifest=dict(snapshot=snap,created=st.now(),format=4,corpus=st.get(db,'corpus'),options=st.get(db,'index_options'),
                        warnings=st.get(db,'warnings',[]),sha256=checksums)
                    z.writestr('manifest.json',js(manifest))
                os.replace(scratch,pack)
            finally:scratch.unlink(missing_ok=True)
            return dict(file=str(pack),snapshot=snap,parts=number,corpus=manifest['corpus'],warnings=len(manifest['warnings']))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('op',choices=['crawler','pack'])
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--chunk',type=int,default=1050)
    p.add_argument('--overlap',type=int,default=110)
    p.add_argument('--public-approved',action='store_true')
    a=p.parse_args()
    try:
        check(a.public_approved,'Сначала отберите разрешённый корпус. Используйте --public-approved для проверенных данных')
        check(300<=a.chunk<=4000 and 0<=a.overlap<=a.chunk//3,'Проверьте размер и перекрытие')
        print(js((from_crawler if a.op=='crawler' else synthesis)(a.source,a.output,a.chunk,a.overlap)))
    except (ValueError,OSError) as exc:print(str(exc),file=sys.stderr);raise SystemExit(1)
