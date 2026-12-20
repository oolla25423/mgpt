import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {Crawler,robotsParse,normalize,htmlInfo} from './mgtu-crawler.mjs';
const cfg={allowed_domains:['magtu.ru'],seeds:['https://test.magtu.ru/'],delay_ms:0,timeout_ms:3000,max_attempts:2,max_depth:8,max_url_variants_per_path:100,max_file_bytes:100000,max_parse_bytes:100000,max_total_bytes:1000000,max_requests_per_run:100};
const root='https://test.magtu.ru';
test('URL boundaries, robots and HTML discovery',()=>{
  assert.equal(normalize('/docs/x.pdf?utm_source=x#y',root,cfg)[0],root+'/docs/x.pdf');
  assert.equal(normalize('https://outside.test/x',root,cfg)[0],null);
  assert.equal(normalize('/private/a',root,cfg)[0],null);
  assert.equal(normalize('/a?sesskey=z',root,cfg)[0],null);
  const r=robotsParse('User-agent: *\nDisallow: /limited*\nAllow: /limited/public$\nCrawl-delay: 2\nSitemap: '+root+'/sitemap.xml');
  assert.equal(r.delay,2000);assert.equal(r.allowed(root+'/limited/x'),false);assert.equal(r.allowed(root+'/limited/public'),true);
  assert.deepEqual(htmlInfo('<title>Title</title><a href="/page?a=1&amp;b=2">One</a>').urls,['/page?a=1&b=2']);
});
test('crawl, robots, sitemap, duplicate content, redirect, resume, conditional refresh',async()=>{
  const base=path.join(path.dirname(fileURLToPath(import.meta.url)),'_testdata');
  await fs.mkdir(base,{recursive:true});const dir=await fs.mkdtemp(path.join(base,'fixture-'));const requested=[];
  const fetcher=async(u,opt)=>{
    requested.push(u);const p=new URL(u).pathname;
    const resp=(b,m='text/html',st=200,extra={})=>new Response(b,{status:st,headers:{'content-type':m,...extra}});
    if(p==='/robots.txt')return resp('User-agent: *\nDisallow: /forbidden\nSitemap: '+root+'/sitemap.xml','text/plain');
    if(p==='/sitemap.xml')return resp('<urlset><url><loc>'+root+'/extra</loc></url></urlset>','application/xml');
    if(p==='/')return resp('<title>Home</title><a href="/docs/a.pdf">a</a><a href="/docs/b.pdf">b</a><a href="/forbidden">f</a><a href="/jump">j</a><a href="/restricted">r</a><a href="/docs/a.pdf?token=abc">secret</a><a href="https://other.invalid">external</a>');
    if(p.startsWith('/docs/'))return opt.headers['If-None-Match']==='"v1"'?resp(null,'application/pdf',304):resp('same document','application/pdf',200,{etag:'"v1"'});
    if(p==='/extra')return resp('<title>From sitemap</title><p>Text</p>');
    if(p==='/restricted')return resp('<form><input type="password"><a href="/secret">bad</a></form>');
    if(p==='/jump')return resp(null,'text/plain',302,{location:'https://outside.invalid/x'});
    return resp('not found','text/plain',404);
  };
  let c=new Crawler(cfg,dir,fetcher);
  try{
    await c.open();await c.run();
    assert.equal(c.db.prepare("select status from urls where url=?").get(root+'/forbidden').status,'blocked');
    assert.equal(c.db.prepare("select status from urls where url=?").get(root+'/jump').status,'blocked');
    assert.equal(c.db.prepare("select status from urls where url=?").get(root+'/restricted').status,'blocked');
    assert.ok(!requested.includes(root+'/secret'));assert.ok(!requested.includes(root+'/forbidden'));assert.ok(!requested.some(x=>x.includes('outside.invalid')||x.includes('token=')));
    const a=c.db.prepare("select * from urls where url=?").get(root+'/docs/a.pdf'),b=c.db.prepare("select * from urls where url=?").get(root+'/docs/b.pdf');
    assert.equal(a.sha256,b.sha256);assert.equal(a.object_path,b.object_path);
    assert.equal(c.db.prepare("select status from urls where url=?").get(root+'/extra').status,'ok');
    c.close();const count=requested.length;c=new Crawler(cfg,dir,fetcher);await c.open();await c.run();assert.equal(requested.length,count);
    await c.run(true);assert.equal(c.db.prepare("select http from urls where url=?").get(root+'/docs/a.pdf').http,304);
    const manifest=await fs.readFile(path.join(dir,'export','manifest.jsonl'),'utf8');assert.ok(manifest.includes(root+'/docs/a.pdf'));assert.ok(!manifest.includes(root+'/restricted'));
  }finally{try{c.close()}catch{}await fs.rm(dir,{recursive:true,force:true});}
});

