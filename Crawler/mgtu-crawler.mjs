import fs from 'node:fs/promises';
import {createHash} from 'node:crypto';
import path from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {fileURLToPath} from 'node:url';
import {gunzipSync} from 'node:zlib';

const UA = 'MGTU-Student-Corpus/1.0';
const pause = ms => new Promise(r=>setTimeout(r,ms));
const iso = () => new Date().toISOString();
const hex = b => createHash('sha256').update(b).digest('hex');
const entity = s => s.replace(/&(#x[0-9a-f]+|#\d+|amp|quot|apos|lt|gt|nbsp);/gi, (m,v)=>{
  if(v[0]==='#') { const n=v[1].toLowerCase()==='x'?parseInt(v.slice(2),16):parseInt(v.slice(1),10);
    return n>=0&&n<=0x10ffff&&!(n>=0xd800&&n<=0xdfff)?String.fromCodePoint(n):m; }
  return ({amp:'&',quot:'"',apos:"'",lt:'<',gt:'>',nbsp:' '})[v.toLowerCase()]??m;
});
const escapeRE=s=>s.replace(/[.*+?^\${}()|[\]\\]/g,'\\$&');
const sensitive=/^(?:token|access_token|refresh_token|auth|authorization|password|passwd|sesskey|session(?:id)?|sid|signature|sig|secret|key|csrf|oauth_token|code)$/i;
const blockedPath=/(?:^|\/)(?:login|logout|register|signup|password|reset-password|account|profile|admin|user|users|message|messages|grade|grades|private|my)(?:[/.]|$)/i;
const docExt=/\.(?:pdf|docx?|xlsx?|pptx?|od[tsfp]|rtf|txt|csv|tsv|zip|7z|rar|epub|xml|json|jpg|jpeg|png|gif|webp|svg|bmp|tiff?|mp[34]|wav|ogg|webm|mov)(?:$|[?#])/i;

export function normalize(raw,base,cfg) {
  let u; try {u=new URL(entity(String(raw).trim()),base)} catch {return [null,'invalid_url']}
  if(!['http:','https:'].includes(u.protocol)||u.username||u.password) return [null,'scheme_or_credentials'];
  const domain=u.hostname.toLowerCase();
  if(!cfg.allowed_domains.some(d=>domain===d||domain.endsWith('.'+d)))return [null,'outside_scope'];
  if(u.port&&!cfg.allow_test_port)return [null,'nonstandard_port'];
  if(blockedPath.test(decodeURIComponentSafe(u.pathname)))return [null,'auth_or_personal_path'];
  for(const [k,v] of [...u.searchParams]){
    if(sensitive.test(k)||/^(?:login|logout|register|edit|delete|unpublish|checkout)$/i.test(v))
      return [null,'sensitive_or_action_query'];
    if(/^utm_|^(?:gclid|fbclid|yclid|_ga)$/i.test(k))u.searchParams.delete(k);
  }
  u.hash=''; return [u.href,null];
}
const decodeURIComponentSafe=s=>{try{return decodeURIComponent(s)}catch{return s}};

export function robotsParse(s,user=UA) {
  let groups=[],g=null,sitemaps=[];
  for(const raw of s.split(/\r?\n/)){
    const line=raw.replace(/#.*$/,'').trim(); const p=line.indexOf(':'); if(p<0)continue;
    const k=line.slice(0,p).trim().toLowerCase(),v=line.slice(p+1).trim();
    if(k==='sitemap'){if(v)sitemaps.push(v);continue;}
    if(k==='user-agent'){
      if(!g||g.seen){g={agents:[],rules:[],delay:0,seen:false}; groups.push(g);}
      g.agents.push(v.toLowerCase());continue;
    }
    if(!g)continue;
    if(['allow','disallow','crawl-delay'].includes(k))g.seen=true;
    if((k==='allow'||k==='disallow')&&v)g.rules.push({allow:k==='allow',p:v});
    if(k==='crawl-delay'&&Number.isFinite(+v)&&+v>=0)g.delay=Math.max(g.delay,1000*+v);
  }
  let best=-1,matched=[];
  for(const x of groups){
    let rank=-1;for(const a of x.agents){if(a==='*')rank=Math.max(rank,0);else if(user.toLowerCase().includes(a))rank=Math.max(rank,a.length)}
    if(rank<0)continue; if(rank>best){best=rank;matched=[]} if(rank===best)matched.push(x);
  }
  const rules=matched.flatMap(x=>x.rules).map(r=>{
    const end=r.p.endsWith('$'), core=end?r.p.slice(0,-1):r.p;
    return {...r,score:core.replace(/\*/g,'').length,re:new RegExp('^'+core.split('*').map(escapeRE).join('.*')+(end?'$':''))};
  });
  return {sitemaps,delay:Math.max(0,...matched.map(x=>x.delay)),allowed:u=>{
    const p=new URL(u).pathname+new URL(u).search; const rs=rules.filter(r=>r.re.test(p)).sort((a,b)=>b.score-a.score||Number(b.allow)-Number(a.allow));return rs.length?rs[0].allow:true;
  }};
}
function decode(buf, mime='') {
  const hint=mime.match(/charset\s*=\s*['"]?([-\w]+)/i)?.[1] ||
    buf.subarray(0,4096).toString('latin1').match(/charset\s*=\s*['"]?([-\w]+)/i)?.[1];
  try{return new TextDecoder(hint||'utf-8').decode(buf)}catch{return buf.toString('utf8')}
}
function attrs(tag) {
  const d={}; for(const m of tag.matchAll(/([a-zA-Z_:][\w:.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>]+))/g))d[m[1].toLowerCase()]=entity(m[2]??m[3]??m[4]??'');
  return d;
}
export function htmlInfo(h) {
  const title=entity((h.match(/<title\b[^>]*>([\s\S]*?)<\/title>/i)?.[1]||'').replace(/<[^>]*>/g,' ').trim());
  const base=h.match(/<base\b[^>]*>/i); const href=base?attrs(base[0]).href:null;
  const urls=[];
  const cleaned=h.replace(/<!--[\s\S]*?-->/g,' ').replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi,' ');
  for(const m of cleaned.matchAll(/<(a|area|img|iframe|frame|embed|object|source|audio|video|link)\b[^>]*>/gi)){
    const t=m[1].toLowerCase(),a=attrs(m[0]);
    if(t==='link'&&!/^(?:alternate|canonical|attachment|enclosure)$/i.test(a.rel||''))continue;
    for(const k of ['href','src','data','poster'])if(a[k])urls.push(a[k]);
    if(a.srcset) for(const v of a.srcset.split(','))if(v.trim())urls.push(v.trim().split(/\s+/)[0]);
  }
  const text=entity(cleaned.replace(/<(style|noscript)\b[^>]*>[\s\S]*?<\/\1\s*>/gi,' ')
    .replace(/<\/?(?:br|p|div|li|tr|th|td|h[1-6]|section|article|header|footer)\b[^>]*>/gi,'\n')
    .replace(/<[^>]+>/g,' ').replace(/[ \t\f]+/g,' ').replace(/\s*\n\s*/g,'\n').replace(/\n{3,}/g,'\n\n').trim());
  return {title,base:href,urls,text};
}
const kindOf=(url,mime)=>/text\/html|application\/xhtml/.test(mime)||(!mime&&/\.html?$/i.test(new URL(url).pathname))?'html':/xml|sitemap/.test(mime)||/sitemap.*\.xml(?:\.gz)?$/i.test(new URL(url).pathname)?'xml':'file';
const extFor=(u,m)=>{
  const e=path.extname(decodeURIComponentSafe(new URL(u).pathname)).toLowerCase();
  const maps={'text/html':'.html','application/xhtml+xml':'.html','application/pdf':'.pdf','application/zip':'.zip','application/json':'.json','text/plain':'.txt','text/csv':'.csv','application/xml':'.xml','text/xml':'.xml','image/jpeg':'.jpg','image/png':'.png','application/vnd.openxmlformats-officedocument.wordprocessingml.document':'.docx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':'.xlsx','application/vnd.openxmlformats-officedocument.presentationml.presentation':'.pptx'};
  return maps[m.split(';')[0].trim()]||(/^\.[a-z0-9]{1,10}$/.test(e)?e:'.bin');
};
async function readBounded(r,limit) {
  const c=Number(r.headers.get('content-length')); if(c>limit){await r.body?.cancel();throw new Error('size_limit')}
  let total=0,bs=[];
  if(r.body)for await(const x of r.body){total+=x.length;if(total>limit)throw new Error('size_limit');bs.push(Buffer.from(x));}
  return Buffer.concat(bs);
}
export class Crawler {
  constructor(cfg,dir,fetcher=globalThis.fetch){
    this.cfg=cfg; this.dir=path.resolve(dir); this.fetcher=fetcher; this.robot=new Map();this.last=new Map();this.stop=false;this.processed=0;
  }
  async open(){
    await fs.mkdir(this.dir,{recursive:true}); for(const d of ['objects','text','tmp','export'])await fs.mkdir(path.join(this.dir,d),{recursive:true});
    this.db=new DatabaseSync(path.join(this.dir,'crawl.sqlite'));
    this.db.exec('PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; CREATE TABLE IF NOT EXISTS urls(url TEXT PRIMARY KEY, pathkey TEXT, referrer TEXT, depth INTEGER, priority INTEGER,status TEXT DEFAULT "pending", discovered TEXT, checked TEXT, attempts INTEGER DEFAULT 0,next_at INTEGER DEFAULT 0,http INTEGER,mime TEXT,bytes INTEGER,sha256 TEXT,object_path TEXT,text_path TEXT,title TEXT,etag TEXT,last_modified TEXT,redirect TEXT,error TEXT,kind TEXT); CREATE INDEX IF NOT EXISTS queue ON urls(status,next_at,priority,depth); CREATE INDEX IF NOT EXISTS pathkey ON urls(pathkey); CREATE TABLE IF NOT EXISTS objects(sha256 TEXT PRIMARY KEY,bytes INTEGER,object_path TEXT); CREATE TABLE IF NOT EXISTS skips(reason TEXT PRIMARY KEY,n INTEGER NOT NULL);');
    this.db.exec("UPDATE urls SET status='pending' WHERE status='fetching'");
    this.totalBytes=Number(this.db.prepare('select coalesce(sum(bytes),0) as n from objects').get().n);
  }
  skip(reason){this.db.prepare('INSERT INTO skips(reason,n) VALUES(?,1) ON CONFLICT(reason) DO UPDATE SET n=n+1').run(reason)}
  enq(raw,base,depth=0,priority=3,ref=null){
    const [url,error]=normalize(raw,base,this.cfg); if(!url){this.skip(error);return null;}
    if(depth>this.cfg.max_depth){this.skip('depth_limit');return null;}
    const u=new URL(url),key=u.origin+u.pathname;
    if(this.db.prepare('select 1 from urls where url=?').get(url))return url;
    if(this.db.prepare('select count(*) as n from urls where pathkey=?').get(key).n>=this.cfg.max_url_variants_per_path){this.skip('variant_limit');return null;}
    if(docExt.test(u.href))priority=Math.min(2,priority);
    this.db.prepare('insert or ignore into urls(url,pathkey,referrer,depth,priority,discovered) values(?,?,?,?,?,?)').run(url,key,ref,depth,priority,iso());return url;
  }
  async rate(url,delay){
    const host=new URL(url).hostname; const wait=Math.max(0,(this.last.get(host)||0)+Math.max(this.cfg.delay_ms,delay||0)-Date.now());if(wait)await pause(wait);this.last.set(host,Date.now());
  }
  async req(url,headers={},delay=0){
    await this.rate(url,delay);
    return this.fetcher(url,{headers:{'User-Agent':UA,'Accept':'*/*',...headers},redirect:'manual',signal:AbortSignal.timeout(this.cfg.timeout_ms)});
  }
  async robots(url){
    const o=new URL(url).origin;if(this.robot.has(o))return this.robot.get(o);
    let r;
    try{
      let robotsUrl=o+'/robots.txt',resp=await this.req(robotsUrl);
      for(let i=0;i<4&&resp.status>=300&&resp.status<400;i++){
        const loc=resp.headers.get('location');await resp.body?.cancel();
        const [target]=loc?normalize(loc,robotsUrl,this.cfg):[null];
        if(!target)throw Error('robots_redirect_outside_or_restricted');
        robotsUrl=target;resp=await this.req(robotsUrl);
      }
      if([404,410].includes(resp.status)){await resp.body?.cancel();r=robotsParse('');}
      else if(resp.ok)r=robotsParse(decode(await readBounded(resp,1024*1024),resp.headers.get('content-type')||''));
      else{await resp.body?.cancel();r={allowed:()=>false,delay:0,sitemaps:[],problem:'robots_http_'+resp.status};}
    }catch(e){r={allowed:()=>false,delay:0,sitemaps:[],problem:'robots_unavailable'};}
    this.robot.set(o,r);
    if(!r.problem){for(const s of r.sitemaps)this.enq(s,o,0,0,o+'/robots.txt');this.enq(o+'/sitemap.xml',o,0,1,o+'/robots.txt');}
    return r;
  }
  set(url,status,extra={}){
    const fields={status,checked:iso(),...extra};
    const keys=Object.keys(fields);
    this.db.prepare('UPDATE urls SET '+keys.map(k=>k+'=?').join(',')+' WHERE url=?').run(...keys.map(k=>fields[k]??null),url);
  }
  retry(row,http,error,seconds=60){
    const attempts=row.attempts+1;
    this.set(row.url,attempts>=this.cfg.max_attempts?'failed':'retry',{attempts,http,error,next_at:Date.now()+1000*Math.max(10,seconds)});
  }
  async storeResponse(r,row){
    const limit=this.cfg.max_file_bytes, announced=Number(r.headers.get('content-length'));
    if(announced>limit){await r.body?.cancel();throw new Error('size_limit')}
    if(this.totalBytes>=this.cfg.max_total_bytes){await r.body?.cancel();throw new Error('disk_budget')}
    const tmp=path.join(this.dir,'tmp',hex(row.url)+'.'+process.pid+'.part'); const h=createHash('sha256');let n=0;
    const fh=await fs.open(tmp,'w');
    try{
      if(r.body)for await(const chunk of r.body){
        n+=chunk.length;
        if(n>limit)throw new Error('size_limit');
        if(n+this.totalBytes>this.cfg.max_total_bytes)throw new Error('disk_budget');
        h.update(chunk);
        for(let off=0;off<chunk.length;){
          const {bytesWritten}=await fh.write(chunk,off,chunk.length-off);
          if(!bytesWritten)throw Error('write_failed');
          off+=bytesWritten;
        }
      }
    }catch(e){await fh.close();await fs.rm(tmp,{force:true});throw e;}
    await fh.close();
    const sha=h.digest('hex'),mime=r.headers.get('content-type')||'', old=this.db.prepare('SELECT * FROM objects WHERE sha256=?').get(sha);
    let rel=old?.object_path;
    if(old){await fs.rm(tmp,{force:true});}
    else{
      rel=path.join('objects',sha.slice(0,2),sha+extFor(row.url,mime));await fs.mkdir(path.dirname(path.join(this.dir,rel)),{recursive:true});
      await fs.rename(tmp,path.join(this.dir,rel));this.db.prepare('insert into objects values(?,?,?)').run(sha,n,rel);this.totalBytes+=n;
    }
    return {sha256:sha,mime,bytes:n,object_path:rel};
  }
  async discover(row,obj){
    let kind=kindOf(row.url,obj.mime), text_path=null,title=null,error=null;
    if(obj.bytes>this.cfg.max_parse_bytes){if(kind!=='file')error='parse_size_limit';return {kind,title,text_path,error};}
    if(kind==='file'&&!/json/.test(obj.mime))return {kind,title,text_path,error};
    let buf=await fs.readFile(path.join(this.dir,obj.object_path));
    if(/sitemap.*\.gz$/i.test(new URL(row.url).pathname)&&buf[0]===31&&buf[1]===139){try{buf=gunzipSync(buf,{maxOutputLength:this.cfg.max_parse_bytes});kind='xml'}catch{return {kind:'xml',error:'sitemap_gzip_error'}}}
    const text=decode(buf,obj.mime);
    if(kind==='html'){
      const d=htmlInfo(text);title=d.title;
      if(/<form\b/i.test(text)&&/<input[^>]+type\s*=\s*['"]?password/i.test(text))
        return {kind,title,text_path:null,error:'possible_login_page_exclude'};
      let base=row.url;if(d.base){try{base=new URL(d.base,row.url).href}catch{}}
      for(const u of d.urls)this.enq(u,base,row.depth+1,3,row.url);
      text_path=path.join('text',obj.sha256+'.txt');await fs.writeFile(path.join(this.dir,text_path),d.text,'utf8');
      if(d.text.length<160&&/<script\b/i.test(text)&&!error)error='possible_js_render_required';
    }else if(kind==='xml'){
      for(const m of text.matchAll(/<(?:[\w-]+:)?loc\b[^>]*>([\s\S]*?)<\/(?:[\w-]+:)?loc\s*>/gi))this.enq(m[1].trim(),row.url,row.depth+1,/sitemap/i.test(m[1])?0:3,row.url);
      for(const m of text.matchAll(/<(?:[\w-]+:)?link\b[^>]*>(https?:\/\/[^<]+)<\/(?:[\w-]+:)?link\s*>/gi))this.enq(m[1].trim(),row.url,row.depth+1,3,row.url);
    }else if(/json/.test(obj.mime)){
      try{const j=JSON.parse(text);const q=[j];let seen=0;while(q.length&&seen++<100000){const v=q.pop();if(typeof v==='string'&&/^https?:\/\//i.test(v))this.enq(v,row.url,row.depth+1,3,row.url);else if(v&&typeof v==='object')q.push(...Object.values(v));}}catch{error='json_parse_error'}
    }
    return {kind,title,text_path,error};
  }
  async process(row){
    const rules=await this.robots(row.url);
    if(!rules.allowed(row.url)){this.set(row.url,'blocked',{error:rules.problem||'robots_disallow'});return;}
    let r;try{
      const headers={};if(row.sha256&&row.etag)headers['If-None-Match']=row.etag;if(row.sha256&&row.last_modified)headers['If-Modified-Since']=row.last_modified;
      r=await this.req(row.url,headers,rules.delay);
      if(r.status===304&&row.sha256){await r.body?.cancel();this.set(row.url,'ok',{http:304,error:row.error,attempts:0,next_at:0});return}
      if(r.status>=300&&r.status<400){
        const loc=r.headers.get('location');await r.body?.cancel();
        const dest=loc?this.enq(loc,row.url,row.depth+1,row.priority,row.url):null;
        this.set(row.url,dest?'redirect':'blocked',{http:r.status,redirect:dest,error:dest?null:'redirect_outside_or_restricted'});return;
      }
      if([408,429].includes(r.status)||r.status>=500){
        const v=r.headers.get('retry-after');let seconds=Number(v); if(!v||!Number.isFinite(seconds))seconds=v?Math.max(60,(Date.parse(v)-Date.now())/1000):60;
        if(!Number.isFinite(seconds))seconds=60;
        await r.body?.cancel();this.retry(row,r.status,'http_retry',seconds);if(r.status===429)this.stop=true;return;
      }
      if(!r.ok){await r.body?.cancel();this.set(row.url,[401,403].includes(r.status)?'blocked':'failed',{http:r.status,error:'http_'+r.status});return;}
      const obj=await this.storeResponse(r,row);
      let extra;try{extra=await this.discover(row,obj);}catch(e){extra={error:'parse_failure',kind:kindOf(row.url,obj.mime)}}
      this.set(row.url,extra.error==='possible_login_page_exclude'?'blocked':'ok',{...obj,...extra,http:r.status,attempts:0,next_at:0,etag:r.headers.get('etag'),last_modified:r.headers.get('last-modified')});
    }catch(e){
      if(e.message==='size_limit')this.set(row.url,'skipped',{error:'file_size_limit'});
      else if(e.message==='disk_budget'){this.set(row.url,'pending',{error:'storage_budget'});this.stop=true;}
      else this.retry(row,null,'network_or_io_error',60);
    }
  }
  async run(refresh=false){
    for(const seed of this.cfg.seeds)this.enq(seed,seed,0,1,null);
    if(refresh)this.db.exec("UPDATE urls SET status='pending',attempts=0,next_at=0 WHERE status IN ('ok','redirect','failed','blocked','skipped','retry')");
    while(!this.stop&&this.processed<this.cfg.max_requests_per_run){
      const row=this.db.prepare("select * from urls where status in ('pending','retry') and next_at<=? order by priority,depth,discovered limit 1").get(Date.now());
      if(!row)break;
      this.set(row.url,'fetching');await this.process(row);this.processed++;
      if(this.processed%25===0)console.log('Processed:',this.processed,'Stored MiB:',(this.totalBytes/1048576).toFixed(1));
    }
    return this.report();
  }
  async importSeed(manifest){
    // Accept only an explicitly reviewed local manifest; never auto-extract untrusted ZIPs.
    const root=await fs.realpath(path.dirname(path.resolve(manifest)));
    const lines=(await fs.readFile(manifest,'utf8')).split(/\r?\n/).filter(Boolean);let n=0,invalid=0;
    for(const l of lines){
      try{
        const j=JSON.parse(l);const [u]=normalize(j.url,j.url,this.cfg);if(!u||!j.path||!j.sha256||!j.public_approved){invalid++;continue;}
        const real=await fs.realpath(path.resolve(root,j.path));const rel=path.relative(root,real);
        if(rel.startsWith('..')||path.isAbsolute(rel))throw Error('outside seed');
        if((await fs.stat(real)).size>this.cfg.max_file_bytes)throw Error('size');
        const b=await fs.readFile(real);if(hex(b)!==String(j.sha256).toLowerCase())throw Error('hash');
        const mime=String(j.mime??'application/octet-stream'),sha=hex(b);
        let old=this.db.prepare('select * from objects where sha256=?').get(sha),object_path=old?.object_path;
        if(!old){if(this.totalBytes+b.length>this.cfg.max_total_bytes)throw Error('budget');object_path=path.join('objects',sha.slice(0,2),sha+extFor(u,mime));await fs.mkdir(path.dirname(path.join(this.dir,object_path)),{recursive:true});await fs.writeFile(path.join(this.dir,object_path),b);this.db.prepare('insert into objects values(?,?,?)').run(sha,b.length,object_path);this.totalBytes+=b.length;}
        this.enq(u,u,0,1,'seed-manifest');const row=this.db.prepare('select * from urls where url=?').get(u);
        const obj={sha256:sha,mime,bytes:b.length,object_path};const extra=await this.discover(row,obj);
        this.set(u,extra.error==='possible_login_page_exclude'?'blocked':'ok',{...obj,...extra,etag:j.etag??null,last_modified:j.last_modified??null,error:extra.error||null}); n++;
      }catch{invalid++;}
    }
    console.log('Seed accepted:',n,'Rejected:',invalid);return this.report();
  }
  async report(){
    const out=path.join(this.dir,'export'),rows=this.db.prepare("SELECT * FROM urls ORDER BY url").all(),ok=rows.filter(x=>x.status==='ok'&&x.sha256);
    const counts=this.db.prepare('select status,count(*) as n from urls group by status').all();
    const skips=this.db.prepare('select * from skips order by n desc').all();
    const snapshot=hex(ok.map(x=>x.url+' '+x.sha256).join('\n'));
    const manifest=ok.map(x=>({snapshot,source:x.url,url:x.url,source_id:hex(x.url),doc_version_id:x.sha256,sha256:x.sha256,title:x.title,mime:x.mime,bytes:x.bytes,object_path:x.object_path,text_path:x.text_path,checked:x.checked,etag:x.etag,last_modified:x.last_modified,warning:x.error,access_scope:'public_candidate'}));
    await fs.writeFile(path.join(out,'manifest.jsonl'),manifest.map(x=>JSON.stringify(x)).join('\n')+(manifest.length?'\n':''));
    await fs.writeFile(path.join(out,'coverage.jsonl'),rows.map(x=>JSON.stringify(x)).join('\n')+(rows.length?'\n':''));
    const report={snapshot,generated_at:iso(),statuses:counts,skip_counts:skips,unique_stored_bytes:this.totalBytes,accepted_urls:ok.length,possible_js_pages:ok.filter(x=>x.error==='possible_js_render_required').length,parse_warnings:ok.filter(x=>x.error).length,processed_this_run:this.processed,limits:{max_depth:this.cfg.max_depth,max_file_bytes:this.cfg.max_file_bytes,max_total_bytes:this.cfg.max_total_bytes,max_requests_per_run:this.cfg.max_requests_per_run},note:'Scope is discovered public resources only; manifest requires approval before indexing or sharing. Storage contains previous versions and excluded objects.'};
    await fs.writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)); console.log(JSON.stringify(report,null,2));return report;
  }
  close(){this.db?.close();}
}
const defaults={allowed_domains:['magtu.ru'],seeds:['https://www.magtu.ru/','https://www.cdo.magtu.ru/','https://www.pifk.magtu.ru/','https://en.magtu.ru/','https://timetable.magtu.ru/','https://newlms.magtu.ru/'],delay_ms:1800,timeout_ms:180000,max_attempts:3,max_depth:40,max_url_variants_per_path:10000,max_file_bytes:250*1024*1024,max_parse_bytes:20*1024*1024,max_total_bytes:20*1024*1024*1024,max_requests_per_run:50000};
async function main(){
  const local=path.dirname(fileURLToPath(import.meta.url)),arg=process.argv.slice(2),action=arg[0]||'crawl';
  const cfg={...defaults,...JSON.parse(await fs.readFile(path.join(local,'config.json'),'utf8'))};
  if(cfg.delay_ms<1000||!cfg.allowed_domains.every(d=>d==='magtu.ru'||d.endsWith('.magtu.ru'))||cfg.allow_test_port)throw Error('Unsafe public configuration');
  const dir=path.resolve(local,cfg.data_dir||'data'),c=new Crawler(cfg,dir);
  await c.open();process.on('SIGINT',()=>{console.log('Stopping after current response...');c.stop=true});
  try{if(action==='crawl')await c.run(false);else if(action==='refresh')await c.run(true);else if(action==='report')await c.report();else if(action==='import-seed'&&arg[1])await c.importSeed(arg[1]);else throw Error('Use crawl | refresh | report | import-seed <manifest.jsonl>');}
  finally{c.close();}
}
if(process.argv[1]&&path.resolve(process.argv[1])===path.resolve(fileURLToPath(import.meta.url)))main().catch(e=>{console.error(e.message);process.exitCode=1;});

