'use strict';
const by=id=>document.getElementById(id), E=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const button=(k,title,id='',primary=false)=>`<button data-a="${k}" data-id="${E(id)}" class="${primary?'primary':''}">${E(title)}</button>`;
const num=(n,s,t='')=>`<div class="metric"><small>${E(s)}</small><b>${E(n)}</b><small>${E(t)}</small></div>`;
const tag=(s,c='')=>`<span class="badge ${c}">${E(s)}</span>`;
const input=(id,s,v='',type='text')=>`<label>${E(s)}<input type="${type}" id="${id}" value="${E(v)}"></label>`;
const area=(id,s,v='',rows=3)=>`<label>${E(s)}<textarea id="${id}" rows="${rows}">${E(v)}</textarea></label>`;
const options=(a,v)=>a.map(e=>{let [k,t]=Array.isArray(e)?e:[e,e];return `<option value="${E(k)}" ${String(k)===String(v)?'selected':''}>${E(t)}</option>`}).join('');
const sel=(id,s,a,v='')=>`<label>${E(s)}<select id="${id}">${options(a,v)}</select></label>`;
const check=(id,t,b=false)=>`<label><input id="${id}" type="checkbox" ${b?'checked':''}>${E(t)}</label>`;
const val=id=>by(id)?.value??'',json=x=>JSON.stringify(x,null,2);
const menu={home:'Начало',cycle:'Цикл Dot',docs:'Документы',cards:'Вопросы',pack:'Обмен с ИИ',run:'Прогоны',report:'Оценка ответов',epochs:'Динамика эпох',plan:'План сдачи',authors:'Ошибки по авторам',rules:'Инструкции',ask:'Задать вопрос'};
const kindLabels=[['generate','1. Создать вопросы'],['solve','2а. Решить без эталона'],['verify','2б. Проверить эталоны'],['judge','3. Оценить ответы'],['improve','4. Предложить правку']];
const actions=['ответ','частичный ответ','отказ','уточнение','конфликт','план','вне темы'];
const nonce=document.querySelector('[name=lab]').content;
let S={},M={tags:[],cpp:[]},rid='',state='pending',offset=0,kind='generate',serial=0,reportData=null,filter='all',pageN=0,cardData=[],pending=false,seen='',cache={},remember={},suggestions=[];
const page=()=>location.hash.slice(1) in menu?location.hash.slice(1):'home';
const head=(title,t)=>`<h1>${E(title)}</h1><p class="desc">${E(t)}</p>`;
const selectRun=(name='rid',label='Прогон',v=rid)=>sel(name,label,S.runs.map(r=>[r.id,`${r.id} · ${r.scope} · v${r.rule} · ${r.model} · ${r.done}/${r.n}`]),v);
const escerr=e=>{by('jobs').innerHTML=`<div class="err">${button('hide','Закрыть')}${E(e.message||e)}</div>`};
async function request(path,payload){
 let opt={headers:{'X-Lab':nonce}};
 if(payload){opt.method='POST';opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(payload)}
 const res=await fetch(path,opt),v=await res.json();if(!res.ok)throw Error(v.error||res.status);return v;
}
const data=(k,p={})=>request('/data?'+new URLSearchParams({page:k,...p}));
async function submit(cmd,p={}){
 if(pending&&cmd!=='pause')throw Error('Дождитесь окончания операции');
 await request('/act',{cmd,...p});await poll(true);
}
function getSettings(){
 let model=val('model').trim(),embedding=val('embed').trim(),rule=+val('rule'),ctx=+val('ctx'),alias=by('alias')?.checked||false,agent=by('agent')?.checked||false;
 let tuning=JSON.parse(val('tuning')||'{}');
 remember={...remember,model,embedding,rule,ctx,alias,agent,tuning};return {model,embedding,rule,ctx,alias,agent,tuning};
}
function modelField(id='model',name='Модель ответа',v=remember.model||(M.tags.includes('qwen3.5:9b')?'qwen3.5:9b':'qwen3.5:4b')){
 const all=[...new Set([...M.tags,...M.cpp.flatMap(x=>['cpp:'+x,'occ:'+x]),'qwen3.5:9b','qwen3.5:4b'])];
 return `<label>${E(name)}<input id="${id}" value="${E(v)}" list="models"></label><datalist id="models">${options(all,'')}</datalist>`
}
function settings(){
 return `<div class="panel"><div class="titleline"><h2>Параметры запуска</h2>${button('models','Обновить список моделей')}</div>
 <div class="grid">${modelField()}${input('embed','Эмбеддинги • пусто для поиска по словам',remember.embedding??'qwen3-embedding:0.6b')}
 ${sel('rule','Инструкция',S.rules.map(x=>[x.id,'v'+x.id+' · '+x.why.slice(0,54)]),remember.rule||1)}
 ${sel('ctx','Контекст Ollama в токенах',[4096,8192,16384],remember.ctx||4096)}
 ${check('agent','Разрешить один дополнительный поиск',remember.agent)}</div>
 <details><summary>Поиск, примеры и генерация · JSON</summary>
 ${area('tuning','Параметры tuning текущего эксперимента',json(remember.tuning||S.tuning),14)}
 <small>patterns — инструкции по типу запроса. examples — от 0 до 3 учебных примеров. rerank — none или coverage. Применяется при запуске. Для восстановления выберите «Настройки» у нужного прогона.</small></details>
 <p class="small">Ответы из ключей скрыты. Для CPU Giga укажите giga. Для GGUF в llama-server укажите cpp:имя или occ:имя. OCC использует свой шаблон, без правил и второго поиска.</p>
 <small>Доступны сейчас · ${E(M.tags.concat(M.cpp).join(', ')||'локальные серверы не обнаружены')}</small></div>`;
}
function home(){
 let c=S.counts,r=S.runs,accepted=(c.accepted||0)+(c.dev||0)+(c.val||0)+(c.test||0)+(c.external||0);
 let steps=[['docs','Подготовить документы','Поместите файлы в documents и создайте снимок базы.',S.snapshot],
 ['cards','Добавить вопросы','Импортируйте готовую сотню или начните с генерации в «Обмен с ИИ».',accepted||c.pending],
 ['pack','Сверить эталоны','Получите независимую проверку. Разметчик утверждает ключи в «Вопросах».',accepted],
 ['run','Проверить сборку','Распределите семейства. Начните с короткого прогона на dev.',r.length],
 ['report','Проверить ответы','Поручите ИИ первичную оценку. Подтвердите ошибки и сохраните отчёт.',false],
 ['rules','Сравнить инструкции','Запросите правку на ошибках dev. Сравните две версии на val.',S.rules.length>1]];
 return head('Лаборатория RAG','Соберите проверяемый набор вопросов, запустите локальную модель и проследите, где возникают ошибки.')+
 `<div class="nums">${num(S.corpus.sources||0,'Источников')+num(S.corpus.fragments||0,'Фрагментов')+num(c.pending||0,'На проверке')+num(accepted,'Допущено')+num(r.length,'Прогонов')}</div>
 <div class="panel"><div class="titleline"><h2>Порядок работы</h2>${tag(S.snapshot?'Снимок готов':'Новый проект',S.snapshot?'ok':'')}</div>
 ${steps.map(([k,a,b,done],i)=>`<div class="line ${done?'complete':''}"><span class="num">${done?'✓':i+1}</span><div><b>${a}</b><small>${b}</small></div>${button('go',menu[k],k,!done&&steps.slice(0,i).every(s=>s[3]))}</div>`).join('')}</div>
 <div class="panel"><h2>Локальные модели</h2><p>${E(M.tags.concat(M.cpp).join(', ')||'Не обнаружены. Запустите Ollama или llama-server. Импорт и обмен с ИИ доступны без модели.')}</p>
 <div class="row">${button('models','Обновить')+button('folder','Папка проекта','project')}</div><small class="space">${E(S.directory)}</small></div>`
}
function docs(){
 return head('Документы','Один проект соответствует одной зафиксированной версии базы. Ключи, чаты и ответы моделей держите вне папки документов.')+
 `<div class="panel"><h2>${S.snapshot?'Снимок '+E(S.snapshot):'Загрузите разрешённые документы'}</h2><code>${E(S.docs)}</code>
 <p>TXT, MD, DOCX, HTML, CSV, TSV, JSONL. Для PDF с текстовым слоем выполните 02_FORMATS.cmd. Сканам требуется распознавание.</p>
 <div class="row">${button('folder','Открыть папку','documents')+(S.managed?'':S.snapshot?button('docs_export','Выгрузить фрагменты'):button('index','Создать индекс','',true))}</div>
 ${S.snapshot&&!S.managed?`<div class="nums">${num(S.corpus.sources,'Источники')+num(S.corpus.fragments,'Фрагменты')+num(S.corpus.characters,'Знаки')+num(S.linked,'С опорами','Принятые и черновики')+num(S.covered,'В эталонах','Принятые вопросы')}</div><div class="row">${button('gaps','Выгрузить фрагменты без принятых вопросов')}</div>`:''}
 ${S.warnings.length?`<div class="warn">${E(S.warnings.join('\n'))}</div>`:''}</div>
 <div class="panel"><h2>Проверить извлечение текста</h2>${input('search','Слово, фраза или ID фрагмента')}<div class="row space">${button('search','Искать')}</div><div id="found"></div></div>`
}
function cardPage(){
 return head('Вопросы и эталоны','Укажите автора. Для вопросов других команд выберите «Другая команда». После допуска они попадут в отдельную выборку. Сохраняйте вопрос студента отдельно от эталона и выдержек из документов.')+
 `<details ${S.counts.pending?'':'open'}><summary>Импорт вопросов и ручное добавление</summary>
 <div class="grid space">${sel('origin','Происхождение',[['human','Человек'],['ai','Синтетика'],['external','Другая команда']])}
 ${input('author','Автор или модель • пусто, если в файле есть author')}</div>
 <p class="small">Поместите один тип файлов от одного автора в inbox. Для разных авторов оставьте имя пустым и используйте поле author. Поле origin в файле имеет приоритет. Поддерживаются JSON(L), CSV и TXT. Можно вставить вопросы по одному на строку.</p>
 <div class="row">${button('folder','Открыть inbox','inbox')+button('importdir','Импорт из inbox')}</div>
 <div class="space">${area('paste','Вопросы или карточка в JSON', '',3)}</div>
 <div class="row space">${button('template','Пример формата')+button('import','Добавить текст','',true)}</div></details>
 <div class="panel"><div class="grid">${input('reviewer','Кто проверяет',remember.who||'')+sel('cardstate','Статус',[['pending','Ожидают'],['accepted','Приняты'],['rejected','Отклонены']],state)}</div>
 <div class="row space">${button('go','Проверить эталоны с ИИ','pack')+button('go','Распределить по выборкам','run')+button('candidates','Выгрузить кандидатов ИИ')}</div>
 <div id="cards"></div></div>`
}
function pager(total,pos,size){
 return `<div class="row space">${pos>0?button('prev','← Назад'):''}<small>${total?pos+1:0}–${Math.min(pos+size,total)} из ${total}</small>${pos+size<total?button('next','Далее →'):''}</div>`;
}
function showSources(d){return d.map(s=>`<details><summary>${E(s.id+' · '+s.source+' · '+s.place)}</summary><pre>${E(s.body)}</pre></details>`).join('')}
function opinions(obj){return Object.entries(obj).map(([m,v])=>`<p>${tag(m+' · '+v.verdict,v.verdict=='верно'?'ok':'bad')}${E(v.reason)}</p>`).join('')}
async function loadCards(){
 let c=await data('cards',{offset,state});if(!by('cards'))return;
 if(offset&&offset>=c.total){offset=Math.max(0,offset-30);return loadCards()}cardData=c.rows;
 by('cards').innerHTML=pager(c.total,offset,30)+cardData.map(t=>{
 let b=t.body,id=t.id;
 return `<details><summary>${tag(t.verdict||t.split||'Заявка',t.verdict=='верно'?'ok':'')}${E(b.question)}<small>${E(t.author+' · '+t.origin+' · '+id+' · '+b.topic)}</small></summary>
 <p>${E(b.given)} ${E(b.as_of)}</p>${opinions(t.opinions)}
 ${Object.entries(t.solutions||{}).map(([who,z])=>`<p>${tag('Без эталона · '+who)}${E(z.action)} · ${E(z.answer)}<small>${E(z.reason)} · ${E(z.citations.join(', '))}</small></p>`).join('')}
 ${!t.split?Object.entries(t.opinions).map(([m,v],i)=>v.draft?`<details><summary>Предложение · ${E(m)}</summary><pre>${E(json(v.draft))}</pre>${button('draft','Заполнить поля для сверки',id+'_'+i)}</details>`:'').join(''):''}
 <div class="grid">${input('fam'+id,'Семейство',t.family)+sel('act'+id,'Ожидаемое действие',actions,b.action)}</div>
 ${area('exp'+id,'Эталон и обязательные факты',b.expected)}
 ${area('ev'+id,'Опоры • на строке ID | точная цитата',b.evidence.map(e=>e.id+' | '+e.quote).join('\n'),2)}
 ${showSources(t.sources)}
 ${!t.split?`<details><summary>Найти недостающую опору</summary>${input('find'+id,'Искать по фрагментам',b.question)}${button('lookup','Показать фрагменты',id)}<div id="lookup${id}"></div></details>`:''}
 ${input('chk'+id,'Проверка отсутствия или способ расчёта',b.check)}
 <small class="space">${E(b.trap)}</small>
 ${!t.split?`<div class="row space">${button('approve','Подтвердить',id,true)+button('reject','Отклонить',id)}</div>`:`<small>Проверил ${E(t.reviewer)} · закреплено в ${t.split}</small>`}</details>`
 }).join('')+(state==='pending'&&c.total?`<div class="row space">${button('approvegroup','Подтвердить согласованные на этой странице')}</div><small>Проверяйте каждую опору. В группу войдут только действия «ответ» и «вне темы» с подтверждением другой модели. Несохранённые правки не попадут.</small>`:'')
}
function pack(){
 return head('Обмен с ИИ','Внешние чаты получают задания только через файлы, которые вы передаёте вручную. Для автоматической обработки можно выбрать локальную модель.')+
 `<div class="panel"><h2>Создать пакеты</h2>
 ${sel('kind','Задача',kindLabels,kind)}<div class="space" id="packparams"></div>
 <div class="grid space">${input('amount','Максимум записей на файл',kind=='generate'?4:kind=='verify'?10:5,'number')+input('budget','Лимит знаков в записях',14000,'number')}</div>
 <p class="small">Длинные случаи занимают больше места. Программа ограничивает каждый пакет сразу по двум параметрам. Заголовок с инструкцией добавляется отдельно.</p>
 <div class="row">${button('pack','Подготовить файлы','',true)+button('savepack','Выгрузить последнюю серию')}</div>
 <p class="small">Скопируйте содержимое одного TXT в ChatGPT или Gemini. В ответе сохраняйте поле packet. Для второго мнения можно использовать тот же пакет.</p>
 <details><summary>Обработать на этом ПК</summary><div class="grid space">${modelField('teacher','Модель для заданий',remember.teacher||'qwen3.5:4b')+sel('pctx','Контекст Ollama',[8192,16384],8192)}</div>
 <p class="small">Кнопки последней серии относятся к выбранному типу задачи. Работает последовательно. Для локального запуска пакеты меньше. Меняйте модель между генерацией и проверкой. Для повтора с другой моделью используйте «Последняя серия».</p>
 <div class="row">${button('localpack','Создать и выполнить','',true)+button('retrypack','Последняя серия')}</div></details>
 <div id="series" class="space"></div><small>Заданий за всё время ${S.packets} · ответов ИИ ${S.replies}</small></div>
 <div class="panel"><h2>Импорт ответов ChatGPT или Gemini</h2>
 ${input('who','Название модели, одно для всех файлов',remember.ai||'ChatGPT')}<p class="small">Один JSON на файл. Положите ответы одной модели в inbox или вставьте один ответ ниже. После успешного импорта уберите файлы из inbox.</p>
 <div class="row">${button('folder','Открыть inbox','inbox')+button('replydir','Принять файлы')}</div>
 <div class="space">${area('reply','JSON из диалога','',4)}</div><div class="row space">${button('reply','Принять ответ','',true)}</div></div>`
}
function packparams(){
 const key=kind;
 data('series',{kind:key}).then(s=>{
 if(key===kind&&by('series'))by('series').innerHTML=s.total?`<div class="hint">Последняя серия · ${E(s.run)} · принято ${s.answered} из ${s.total} пакетов<br>${Object.entries(s.by_model).map(([m,n])=>E(m)+' · '+n).join(' / ')}</div>`:''
 }).catch(escerr);
 by('packparams').innerHTML=kind=='generate'?input('want','Вопросов на пакет, до',6,'number')+sel('style','Вид задания',[['any','Разные сценарии'],['pin','Редкое условие'],['join','Вывод из разных источников'],['absent','Кандидаты на отказ']])+area('focus','Фрагменты по ID через пробел. Одна строка = один пакет. Пусто = весь снимок. Для вывода нужны разные источники.','',2):kind=='solve'?'<p>Предложите другой модели самостоятельно решить ожидающие вопросы по фрагментам. В задания не попадают ключи, разметка цитат, ловушки и имена авторов. Используйте модель, отличную от авторов всех вопросов в пакете.</p>':kind=='verify'?'<p>Будут включены все ожидающие карточки с их эталонами и фрагментами. Для черновиков без опоры будут подобраны кандидаты по словам. Результаты появятся в разделе «Вопросы».</p>':selectRun()+(kind==='improve'?check('compact','Один пакет со статистикой всех ошибок и примерами разных причин',true):check('dispute','Только ошибки, спорные и ещё не оценённые без решения человека'))+`<p class="small">${kind=='improve'?'Только ошибки dev и до двух успешных примеров. Новую инструкцию сохраните вручную.':'В пакет входят ответ, скрытый ключ и контекст. Для нескольких судей импортируйте ответы под разными именами.'}</p>`
}
function runPage(){
 return head('Прогоны','Каждый запрос обрабатывается отдельно. После прерывания можно продолжить с сохранённой точки без замены готовых ответов.')+
 `<div class="panel"><h2>Подготовка выборок</h2><div class="nums">${['accepted','dev','val','test','external'].map((k,i)=>num(S.counts[k]||0,['Без выборки','Разработка','Валидация','Тест','Внешние'][i])).join('')}</div>
 <div>${check('humanDev','Направить новые ручные вопросы и связанные с ними группы в dev')}</div>
 <div class="row">${button('freeze','Распределить по семействам')+button('devonly','Всё новое в dev')}</div>
 <p class="small">Цель 60/25/15. Вопросы с общими опорами сохраняются вместе. После первого запуска новые независимые вопросы идут в dev. Сначала соберите базовую контрольную выборку. Проверьте, что val и test непустые.</p></div>
 ${settings()}<div class="panel">
 <div class="grid">${sel('scope','Выборка',[['dev','dev · разработка'],['val','val · выбор версии'],['test','test · финал'],['external','Внешние · другая команда'],['pilot','Черновики · без оценки']])+input('limit','Первые N в dev или черновиках • 0 означает все',0,'number')}</div>
 <div class="row space">${button('run','Начать прогон','',true)+button('vectors','Только индекс векторов')}</div>
 <p class="small">Черновики запускаются по ожидающим карточкам. Их можно использовать только для разработки. Запуск test фиксирует выпуск. После этого доступны продолжение и внешняя проверка с теми же настройками. Открывайте test только после валидации.</p></div>
 <div class="panel"><h2>История запусков</h2>${S.runs.map(r=>`<div class="line"><div><b>${E(r.id+' · '+r.scope+' · v'+r.rule)}</b><small>${E(r.created+' · '+r.model)} · ${r.done}/${r.n}</small><progress value="${r.done}" max="${r.n}"></progress></div>${r.done<r.n?button('resume','Продолжить',r.id):''}${r.id==='R-demo'?'':button('reuse','Настройки',r.id)}${button('details','Результаты',r.id)}</div>`).join('')||'Пока пусто'}</div>`
}
const pct=m=>m.d?Math.round(m.value*1000)/10+'%':'—';
const fraction=m=>m.d?m.n+' / '+m.d:'нет данных';
function scoreCards(s){
 return `<div class="nums">${num(s.done+'/'+s.total,'Ответов',s.tech+' тех. сбоев')+num(s.graded,'Оценено',s.reviewed+' вручную')+num(pct(s.accuracy),'Верных реакций',fraction(s.accuracy))+num(s.p95??'—','P95, с','Медиана '+(s.p50??'—'))}</div>
 <div class="nums">${[['hit','HitRate@5'],['mrr','MRR@5'],['all_evidence','Все опоры'],['correct','Ответы по фактам'],['support','Обоснованность'],['hallucination','Галлюцинации'],['refusals','Верные отказы'],['false_refusals','Ложные отказы']].map(([k,t])=>num(k=='mrr'?s[k].value??'—':pct(s[k]),t,k=='mrr'?s[k].d+' вопросов':fraction(s[k]))).join('')}</div>`
}
function report(){
 if(!S.runs.length)return head('Оценка ответов','Сначала выполните прогон модели.')+button('go','Перейти к запускам','run',true);
 return head('Оценка ответов','В основной сводке участвуют мнения ИИ и решения людей. Ручная оценка имеет приоритет. Спорные случаи вынесены из знаменателя.')+
 `<div class="panel">${selectRun()}<div class="row space">${button('judge','Оценить через ИИ','',true)+button('export','Сохранить CSV и JSONL')+button('improve','Передать ошибки для правки')}</div></div><div id="metrics"></div>
 <div class="grid">${input('reviewer','Кто проверяет',remember.who||'')+sel('verdict','Показать',[['all','Все'],['ошибка','Ошибки'],['верно','Верные'],['спорно','Спорные'],['manual','Без оценки человека'],['tech','Технический сбой']],filter)}</div>
 <div id="results"></div>`
}
async function loadReport(){
 reportData=await data('report',{run:rid});if(!by('metrics'))return;
 const s=reportData.summary;
 const pilot=S.runs.find(r=>r.id===rid)?.scope==='pilot';
 for(const key of ['judge','improve'])document.querySelector('[data-a="'+key+'"]').hidden=pilot;
 by('metrics').innerHTML=pilot?`<div class="hint">Черновая проверка подключения. Готово ${s.done} из ${s.total}. Ручная оценка и метрики качества отключены.</div>`:scoreCards(s)+`<small>С повторным поиском ${s.second} · с несуществующими ссылками ${s.invalid_refs}. Время без пакетной подготовки эмбеддингов.</small>
 <details><summary>Только решения людей · ${reportData.human.graded}</summary>${scoreCards(reportData.human)}</details>`;
 showRows()
}
const bools=[['null','Не оценено'],['true','Да'],['false','Нет']];
function showRows(){
 let rows=reportData.rows.filter(t=>filter=='all'||t.grade.verdict==filter||filter=='manual'&&!t.reviewer||filter=='tech'&&t.err);
 if(pageN>=rows.length)pageN=0;
 by('results').innerHTML=pager(rows.length,pageN,25)+rows.slice(pageN,pageN+25).map(t=>{
 const g=t.grade,id=t.id,r=t.result,v=g.verdict||'Без оценки';
 return `<details><summary>${tag(v,v=='верно'?'ok':v=='ошибка'?'bad':'')}${E(t.question)}<small>${E(t.author+' · '+t.topic+' · '+id+' · '+(t.reviewer||'предварительно'))}</small></summary>
 <p>${E(t.given)} ${E(t.as_of)}</p>
 ${t.err?`<div class="err">${E(t.err)}</div>`:!r.answer?'Ещё не выполнено':`<h3>Ответ модели · ${E(r.action)}</h3><pre>${E(r.answer)}</pre>
 ${t.target==='черновик'?`${button('sources','Фрагменты в запросе',id)}<div id="source${id}"></div>`:`<h3>Критерий · ${E(t.target)}</h3><p>${E(t.expected)}</p><small>${E(t.check)}</small><pre>${E(t.evidence.map(e=>e.id+' · '+e.quote).join('\n'))}</pre>
 <small>Найдено: ${E(r.top5.join(', '))} · модель указала: ${E(r.citations.join(', '))}</small>
 ${button('sources','Фрагменты в запросе',id)}<div id="source${id}"></div>${opinions(t.opinions)}
 <div class="grid space">${sel('ver'+id,'Решение',['спорно','верно','ошибка'],v)+sel('cause'+id,'Причина',['нет','поиск','контекст','генерация','план','отказ','данные','эталон','другое'],g.cause)+sel('supp'+id,'Все факты обоснованы',bools,String(g.supported??null))+sel('hall'+id,'Есть выдуманные факты',bools,String(g.hallucination??null))}</div>
 <div class="grid space">${sel('crit'+id,'Критическая ошибка',bools,String(g.critical_error??null))+sel('partial'+id,'Балл ответа',[['null','По вердикту'],['0','0'],['0.5','0,5'],['1','1']],String(g.correctness??null))}</div>
 ${area('reason'+id,'Обоснование решения',g.reason||'',2)}<div class="space">${button('decide','Записать оценку',id,true)}</div>`}`}</details>`
 }).join('')+pager(rows.length,pageN,25)
}
function rules(){
 return head('Инструкции и сравнение','Новые правила становятся отдельной версией. Веса модели остаются прежними. Только результаты dev используются для предложений.')+
 `<div class="panel"><h2>Редактор правила</h2>
 ${sel('parent','Исходная версия',S.rules.map(x=>[x.id,'v'+x.id+' · '+x.why.slice(0,55)]),S.rules[0].id)}
 ${area('prompt','Новая инструкция',S.rules[0].body,10)}
 ${input('why','Что и зачем изменили')}
 <div class="row space">${button('newrule','Сохранить как новую версию','',true)+button('improve','Собрать ошибки dev')}</div></div>
 <div class="panel"><h2>Предложения моделей</h2>${S.suggestions.map((v,i)=>`<details><summary>${E(v.model+' · '+v.run)}</summary><p>${E(v.body.reason)}</p><pre>${E(v.body.prompt)}</pre>${v.body.tuning?`<pre>${E(json(v.body.tuning))}</pre>`:""}<p>${E(v.body.engineering_task||"")}</p>${v.body.prompt?button('edit','В редактор',i):''}</details>`).join('')||'Здесь появятся варианты правок после этапа 4 в разделе «Обмен с ИИ».'}</div>
 <div class="panel"><h2>Парное сравнение</h2><div class="grid">${selectRun('left','До',S.runs[1]?.id)+selectRun('right','После',S.runs[0]?.id)}</div><div class="space">${button('compare','Сравнить')}</div><div id="diff"></div></div>`
}
async function authors(){
 let d=await data('progress');
 return head('Ошибки первой попытки','Счётчик учитывает решения человека по первой попытке dev с конфигурацией первого запуска. Черновики, технический сбой, дефект эталона и пробел в базе исключены. Одна семья приносит один зачёт первому автору подтверждённого случая.')+
 `<div class="panel"><h2>По авторам</h2><p>Базовый запуск · ${E(d.baseline_run||'нет')}. Вне зачёта из-за других настроек · ${d.excluded||0}</p><div class="table"><table><thead><tr><th>Источник</th><th>Попыток</th><th>В ожидании</th><th>Ошибок</th><th>Уникальных</th></tr></thead><tbody>
 ${d.authors.map(a=>`<tr><td>${E(a.author)}<small>${E(a.origin)}</small></td><td>${a.attempted}</td><td>${a.pending}</td><td>${a.errors}</td><td><b>${a.unique}${a.origin=='human'?' / 20':''}</b>${a.origin=='human'?`<progress max="20" value="${Math.min(20,a.unique)}"></progress>`:''}</td></tr>`).join('')}</tbody></table></div>
 <div class="row space">${button('hard','Выгрузить сложные вопросы','',true)+button('go','Оценить ответы','report')}</div>
 <p class="small">Для обмена отдавайте только questions_only.jsonl после просмотра вводных. Такой набор специально отобран по нашим ошибкам и не показывает среднюю точность системы.</p></div>
 <div class="panel"><h2>Документы с ошибками</h2>${Object.entries(d.sources).map(([k,v])=>`<div class="line"><div>${E(k)}</div><b>${v}</b></div>`).join('')||'Пока нет подтверждённых случаев.'}</div>
 ${d.cases.map(v=>`<details><summary>${tag(v.author)}${E(v.question)}</summary><p>${E(v.reason)}</p><small>${E(v.cause+' · '+v.run+' · '+v.model+' · v'+v.rule+' · '+v.id)}</small></details>`).join('')}`
}
function ask(){
 return head('Задать вопрос','Проверка отдельного запроса без изменения выборок. Вопрос не добавляется в набор разметки.')+
 `<div class="panel">${area('question','Вопрос студента',S.demo?'Когда консультация по курсу Х для группы А?':'',2)}
 <div class="grid">${input('given','Личные вводные • без ФИО')+input('asof',S.managed?'Дата и время, если важны для ответа':'Дата и время • пусто для текущего')}</div><div class="space">${button('ask','Получить ответ','',true)}</div></div><div id="answer"></div>`+(S.managed?`<p>Профиль прогона · <code>${E(S.ask_run)}</code> · ${S.sealed?'зафиксирован для финальной проверки':'текущий ориентир на train'}</p>`:settings())
}

async function render(){
 let p=page(),i=++serial,s=await data('main');if(i!==serial)return;S=s;
 if(!S.runs.some(x=>x.id===rid))rid=S.runs[0]?.id||'';
 by('project').textContent='Локальный проект  /  '+S.project+'  /  '+menu[p];
 const activeMenu=s.managed?{cycle:menu.cycle,epochs:menu.epochs,docs:menu.docs,plan:menu.plan,ask:menu.ask}:menu;
 if(s.managed&&!(p in activeMenu))p='cycle';
 by('menu').innerHTML=Object.entries(activeMenu).map(([k,v])=>`<a href="#${k}" class="${p===k?'chosen':''}">${v}</a>`).join('');
 by('banner').innerHTML=(S.demo?'<div class="warn">Демонстрация на вымышленных данных. Результаты R-demo заданы для примера. Реальный проект запускается через 01_START.cmd.</div>':'')+(S.sealed?'<div class="hint">Финальный тест начат. Доступна проверка внешних вопросов с теми же настройками.</div>':'');
 by('status').textContent='На этом ПК · '+(M.tags.length+M.cpp.length)+' моделей';
 let content=await ({home,cycle,docs,cards:cardPage,pack,run:runPage,report,epochs,plan,authors,rules,ask})[p]();
 if(i!==serial)return;
 by('main').innerHTML=content;
 if(p==='cycle'&&s.managed)setTimeout(()=>{if(i===serial&&by('cycleMain'))refreshCycle(i)},4000);
 if(p==='cards')await loadCards();
 if(p==='report'&&rid)await loadReport();
 if(p==='pack')packparams();
}
function showAnswer(v){
 return `<div class="panel"><h2>Ответ · ${E(v.action)}</h2><p>${E(v.answer)}</p>
 <small>${v.source_run?E(v.source_run)+" · "+E(v.config_id)+" · ":""}Время ${v.seconds} с · ссылки ${E(v.citations.join(', ')||'отсутствуют')}</small>
 ${v.invalid_refs.length?'<div class="warn">Отсутствуют в контексте '+E(v.invalid_refs.join(', '))+'</div>':''}
 <h3 class="space">Контекст последнего запроса</h3>${showSources(v.documents)}
 ${v.routes?.length?'<p>Подсказки для ответа · '+v.routes.map(r=>E(r.id)).join(' · ')+'</p>':''}
 <details><summary>Протокол вызовов</summary><pre>${E(json(v.calls))}</pre></details></div>`
}
let timer;
async function poll(force=false){
 clearTimeout(timer);
 try{
  let j=await data('job');pending=!!j.busy;
  if(pending){
   by('jobs').innerHTML=`<div class="hint">${button('pause','Приостановить')}${E(j.label)}${j.total?` · ${j.n} / ${j.total}<progress value="${j.n}" max="${j.total}"></progress>`:''}</div>`
  }else if(j.id&&(j.id!==seen||force)){
   seen=j.id;
   let m=typeof j.message==='string'?j.message:json(j.message);
   if(j.cmd==='plan'&&j.success&&by('plan-result')){
    let r=j.message;by('jobs').innerHTML='';by('plan-result').innerHTML=`<div class="panel"><h2>${r.status==='OPTIMAL'?'Оптимальный план':'Допустимый план'} · ${r.points} балл.</h2>${r.visits.map(v=>`<p><b>${E(v.subject)}</b> · ${E(v.items.join(', '))}<small>${E(v.start)} – ${E(v.end)} · ${E(v.source)}</small></p>`).join('')}<b>Остаток</b> · ${E(r.left.join(', ')||'все работы в плане')}</div>`
   }else if(j.cmd==='ask'&&j.success&&by('answer')){by('jobs').innerHTML='';by('answer').innerHTML=showAnswer(j.message)}
   else{
    by('jobs').innerHTML=`<div class="${j.success?'good':'err'}">${button('hide','Закрыть')}${E(m)}</div>`;
    if(['run','resume'].includes(j.cmd)&&j.success){if(j.cmd==='run')rid='';if(page()==='run' && val('scope')!=='pilot')go('epochs')}
    if(!['folder','backup','export','hard','docs_export','gaps','candidates','ask'].includes(j.cmd)&&(j.success||['run','pack','resume','retry_packets'].includes(j.cmd)))await render();
   }
  }
 }catch(e){escerr(e)}
 finally{timer=setTimeout(poll,pending?610:4000)}
}
function editData(id){
 let b=cardData.find(c=>c.id===id),ev=val('ev'+id).split('\n').filter(l=>l.trim()).map(l=>{
 let pos=l.indexOf('|');if(pos<1)throw Error('Для каждой опоры нужны ID | цитата');
 return {id:l.slice(0,pos).trim(),quote:l.slice(pos+1).trim()}
 });
 const m={family:val('fam'+id),action:val('act'+id),check:val('chk'+id),expected:val('exp'+id),evidence:ev};
 return m.family===b.family&&['check','action','expected','evidence'].every(k=>json(b.body[k])===json(m[k]))?null:m
}
function go(k){if(page()===k)return render();location.hash=k}
async function clicked(a,id){
 if(a==='go'){if(page()==='cards'&&id==='pack')kind='verify';return go(id)}
 if(a==='history')return submit('history',{run:rid});
 if(a==='plan'){by('plan-result').innerHTML='';return submit('plan',{payload:JSON.parse(val('planning'))})}
 if(a==='track')return track();
 if(a==='hide'){by('jobs').innerHTML='';return}
 if(a==='folder')return submit('folder',{which:id});
 if(['pause','index','docs_export','gaps','candidates','backup','hard'].includes(a))return submit(a);
 if(a==='models'){if(by('model'))getSettings();M=await data('models');return render()}
 if(a==='search'||a==='lookup'){
  const el=by(a==='search'?'found':'lookup'+id);
  const docs=await data('find',{q:val(a==='search'?'search':'find'+id)});
  el.innerHTML=showSources(docs)||'<small>Совпадений нет.</small>';return
 }
 if(a==='draft'){
  let [key,i]=id.split('_'),v=Object.values(cardData.find(t=>t.id===key).opinions)[+i].draft;
  by('fam'+key).value=v.family;by('exp'+key).value=v.expected;by('act'+key).value=v.action||'ответ';by('chk'+key).value=v.check||'';
  by('ev'+key).value=v.evidence.map(e=>e.id+' | '+e.quote).join('\n');by('exp'+key).focus();return
 }
 if(a==='template'){
  if(val('paste')&&!confirm('Заменить введённый текст шаблоном?'))return;
  by('paste').value=json({question:'Когда можно прийти на защиту?',given:'Группа А, курс Х',as_of:'2026-12-19',topic:'Расписание',family:'Курс Х консультация А',action:'ответ',expected:'Минимально достаточный ответ',evidence:[{id:'ID из раздела Документы',quote:'Точная цитата'}],trap:'Похожая группа'});return
 }
 if(['import','importdir','reply','replydir'].includes(a)){
  let reply=a.startsWith('reply'),dir=a.endsWith('dir'),who=reply?val('who'):val('author');
  if(reply)remember.ai=who;
  offset=0;state='pending';
  return submit(dir?'folder_import':'import',{mode:reply?'reply':'cases',origin:val('origin')||'ai',who,text:val(reply?'reply':'paste')})
 }
 if(a==='prev'||a==='next'){
  let dir=a==='prev'?-1:1;
  if(page()==='cards'){offset=Math.max(0,offset+30*dir);await loadCards();by('cards').scrollIntoView()}
  else{pageN=Math.max(0,pageN+25*dir);showRows();by('results').scrollIntoView()}
  return
 }
 if(['approve','reject','decide','approvegroup'].includes(a)){
  let who=remember.who=val('reviewer').trim();
  if(!who)throw Error('Укажите имя проверяющего');
  if(a==='decide')return submit('decision',{who,run:rid,qid:id,grade:{critical_error:JSON.parse(val('crit'+id)),correctness:JSON.parse(val('partial'+id)),verdict:val('ver'+id),cause:val('cause'+id),reason:val('reason'+id),supported:JSON.parse(val('supp'+id)),hallucination:JSON.parse(val('hall'+id))}});
  if(a==='approvegroup'){
   const ids=cardData.filter(t=>t.verdict==='верно'&&['ответ','вне темы'].includes(t.body.action)&&t.body.expected&&!t.family.startsWith('ожидает ')&&t.body.evidence.every(e=>e.quote.trim())&&Object.keys(t.opinions).some(e=>e.toLowerCase()!==t.author.toLowerCase())&&t.author.toLowerCase()!==who.toLowerCase()&&!editData(t.id)).map(t=>t.id);
   if(!ids.length)throw Error('Нет независимо подтверждённых эталонов без правок');
   if(confirm('Вы проверили эти карточки и подтверждаете их? Количество '+ids.length))return submit('batch_review',{ids,who});return
  }
  return submit('review',{who,qid:id,accept:a==='approve',change:a==='approve'?editData(id):null})
 }
 if(a==='pack'||a==='localpack'){
  const local=a==='localpack',model=remember.teacher=val('teacher');
  if(local&&kind==='generate'&&!confirm('Запустить генерацию по всему снимку на этом ПК? Можно приостановить и продолжить последнюю серию.'))return;
  return submit('pack',{kind,focus:val('focus'),style:val('style')||'any',compact:!!by('compact')?.checked,dispute:!!by('dispute')?.checked,run:val('rid'),count:+val('amount'),budget:+val('budget'),n:+val('want')||6,local,model,ctx:+val('pctx')})
 }
 if(['savepack','retrypack'].includes(a))return submit('retry_packets',{kind,save:a==='savepack',model:val('teacher'),ctx:+val('pctx')});
 if(['freeze','devonly'].includes(a)){
  if(confirm(a==='freeze'?'Зафиксировать выборки принятых карточек? Решение необратимо в этом проекте.':'Новые независимые семейства останутся только в dev. Добавить?'))return submit('freeze',{all_dev:a==='devonly',human_dev:!!by('humanDev')?.checked});return
 }
 if(['run','vectors'].includes(a)){
  if(a==='run'&&val('scope')==='pilot'&&!confirm('Запустить ожидающие вопросы без оценки? Выбранные вопросы попадут только в dev после допуска. В зачёт авторам они не войдут. Для первой проверки установите лимит 3.'))return;
  if(a==='run'&&val('scope')==='test'&&!confirm('Открыть финальный test? После этого останется только внешняя проверка с теми же настройками.'))return;
  return submit(a,{settings:getSettings(),scope:val('scope'),limit:+val('limit')})
 }
 if(a==='reuse'){
  const r=S.runs.find(t=>t.id===id);remember={...remember,...r.settings};await render();by('scope').value=r.scope;by('model').focus();return
 }
 if(a==='resume'){rid=id;return submit('resume',{run:id})}
 if(a==='ask'){by('answer').innerHTML='';return submit('ask',{settings:S.managed?null:getSettings(),question:val('question'),given:val('given'),as_of:val('asof')})}
 if(a==='details'){rid=id;filter='all';pageN=0;return go('report')}
 if(['judge','improve'].includes(a)){kind=a;return go('pack')}
 if(a==='export')return submit('export',{run:rid});
 if(a==='sources'){by('source'+id).innerHTML=showSources(await data('context',{run:rid,id}))||'Нет фрагментов';return}
 if(a==='newrule')return submit('newrule',{parent:+val('parent'),text:val('prompt'),why:val('why')});
 if(a==='edit'){
  let v=S.suggestions[+id];by('prompt').value=v.body.prompt;by('parent').value=S.runs.find(r=>r.id===v.run).rule;by('why').value=v.body.reason;by('prompt').focus();return
 }
 if(a==='compare'){
  const v=await data('compare',{a:val('left'),b:val('right')});
  by('diff').innerHTML=`<div class="nums">${num(v.comparable+'/'+v.ids,'Сопоставимо')+num(v.fixed.length,'Исправлено')+num(v.lost.length,'Потеряно')+num(v.fixed.length-v.lost.length,'Изменение')}</div>
  <small>Изменённые параметры · ${E(v.changed.join(', ')||'нет')}</small><p>Исправлено · ${E(v.fixed.join(', ')||'—')}</p><p>Потеряно · ${E(v.lost.join(', ')||'—')}</p>`;return
 }
}
document.addEventListener('click',ev=>{
 let b=ev.target.closest('button[data-a]');if(!b)return;
 clicked(b.dataset.a,b.dataset.id).catch(escerr)
});
document.addEventListener('change',ev=>{
 const id=ev.target.id;
 if(id==='cardstate'){state=val(id);offset=0;loadCards().catch(escerr)}
 if(id==='kind'){kind=val(id);by('amount').value=kind==='generate'?4:kind==='verify'?10:5;packparams()}
 if(id==='rid'){rid=val(id);if(page()==='epochs')render().catch(escerr);pageN=0;if(page()==='report')loadReport().catch(escerr)}
 if(id==='verdict'){filter=val(id);pageN=0;showRows()}
 if(id==='parent')by('prompt').value=S.rules.find(r=>r.id===+val(id)).body;
 if(id==='reviewer')remember.who=val(id);
});
window.addEventListener('hashchange',()=>{window.scrollTo(0,0);render().catch(escerr)});
(async()=>{await render();await poll();M=await data('models');if(page()==='home')await render()})().catch(escerr);
function plan(){
 return head('План сдачи','Расчёт на этом ПК. Замените учебный пример своими данными. Для каждого окна укажите подтверждение, что работы действительно принимают.')+
 `<div class="panel"><h2>Работы и доступные окна</h2><p>Все даты указываются со смещением часового пояса. По умолчанию за визит можно сдать две работы, у каждой один балл. Сначала максимизируем баллы, затем число работ и сокращаем число визитов.</p>
 ${area('planning','Данные JSON · пример вымышлен',S.example_plan,18)}
 <div class="row space">${button('plan','Рассчитать план','',true)}<small>Для больших планов нужен OR-Tools</small></div></div><div id="plan-result"></div>`
}
const fmtRatio=x=>x==null?'—':(100*x).toLocaleString('ru-RU',{maximumFractionDigits:1})+'%';
function trend(rows,title,read,color='#087968',seconds=false){
 const a=rows.map(r=>read(r.metrics)),cap=seconds?Math.max(.01,...a.map(v=>v||0)):1;
 const step=Math.max(1,Math.ceil(a.length/8)),x=i=>a.length===1?204:35+340*i/(a.length-1),y=t=>119-t*99/cap;
 const display=v=>seconds?(v==null?'—':v.toFixed(2)+' с'):fmtRatio(v);
 return `<div class="panel plot"><div class="titleline"><b>${E(title)}</b><strong style="color:${color}">${display(a.at(-1))}</strong></div>
 ${a.every(v=>v==null)?'<div class="small empty">Пока нет достаточных оценок</div>':`<svg viewBox="0 0 400 150" role="img" aria-label="${E(title)}">
 ${[0,.5,1].map(n=>`<path d="M35 ${y(cap*n)} H375" stroke="#dee6ee"/><text x="30" y="${4+y(cap*n)}" text-anchor="end">${seconds?(cap*n).toFixed(1):n*100}</text>`).join('')}
 ${a.map((v,i)=>`${i%step===0||i===a.length-1?`<text x="${x(i)}" y="140" text-anchor="middle">Э${i}</text>`:''}${v==null?'':`${i&&a[i-1]!=null?`<path d="M${x(i-1)} ${y(a[i-1])} L${x(i)} ${y(v)}" fill="none" stroke="${color}" stroke-width="2.8"/>`:''}<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="${color}"><title>Э${i} · ${display(v)}</title></circle>`}`).join('')}</svg>`}</div>`
}
async function epochs(){
 let choices=S.runs.filter(r=>r.scope!=='pilot');
 let html=head('Динамика эпох','Одна линия объединяет прогоны с одинаковыми вопросами, выборкой и снимком. Последняя точка показывает последнюю эпоху серии. Пропуски означают отсутствие данных.');
 if(!choices.length)return html+'<div class="hint">Сначала запустите train или откройте демонстрацию.</div>';
 if(!choices.some(r=>r.id===rid))rid=choices[0].id;
 const response=await data('epochs',{run:rid}),a=response.rows,t=a.at(-1),s=t.metrics;
 const bars=(dict,cap,percent)=>Object.entries(dict).map(([k,v])=>`<div class="barline"><div class="titleline"><span>${E(k)}</span><b>${percent?fmtRatio(v.value)+' · '+v.n+'/'+v.d:v}</b></div><progress value="${percent?v.value||0:v}" max="${cap}"></progress></div>`).join('')||'<small>Данных пока нет</small>';
 return html+`<div class="panel">${sel('rid','Серия по выбранному прогону',choices.map(r=>[r.id,r.scope+' · '+r.id+' · '+r.n+' вопр. · v'+r.rule]),rid)}
 <div class="row space">${tag(t.scope)}${tag('Эпоха '+t.epoch,'ok')}${tag(t.model)}${button('history','Выгрузить историю CSV')}</div></div>
 <div class="nums">${num(s.done+'/'+s.total,'Обработано','Оценено '+s.graded)+num(fmtRatio(s.accuracy.value),'Верно среди оценённых',s.correct_count+' из '+s.graded)+num(t.paired?t.fixed.length:'—','Исправлено','Сопоставимо '+t.paired)+num(t.paired?t.lost.length:'—','Новых ошибок','Повторилось '+t.repeat)+num(s.p95==null?'—':s.p95+' с','P95 задержки','Сбоев '+s.tech)}</div>
 <div class="grid">${trend(a,'Правильность',s=>s.accuracy.value)+trend(a,'Полнота поиска @5',s=>s.recall5,'#2d62a1')+trend(a,'Галлюцинации',s=>s.hallucination.value,'#b44b39')+trend(a,'Критические ошибки',s=>s.critical_error,'#a74c26')+trend(a,'Опоры в контексте',s=>s.context_coverage)+trend(a,'Отказы · F1',s=>s.ref_f1,'#2d62a1')+trend(a,'Время ответа · P95',s=>s.p95,'#634aad',true)+trend(a,'Обоснованность',s=>s.faithfulness)}
 <div class="panel"><h2>По темам</h2>${bars(t.topics,1,true)}</div>
 <div class="panel"><h2>Причины ошибок</h2>${bars(s.errors,Math.max(1,...Object.values(s.errors)),false)}</div></div>
 <div class="panel"><h2>История ответов</h2>${sel('qidTrack','Вопрос',response.questions.map(([id,q])=>[id,id+' · '+q.slice(0,115)]))}
 <div class="row space">${button('track','Сравнить ответы','',true)}</div><div id="track"></div></div>
 <div class="panel"><h2>Метрики и изменения по эпохам</h2>${a.slice().reverse().map(r=>`<details><summary>Э${r.epoch} · ${E(r.id)} · v${r.rule} · ${fmtRatio(r.metrics.accuracy.value)} · ${r.metrics.graded} оценок</summary><pre>${E(json(r))}</pre></details>`).join('')}</div>`
}
async function track(){
 const records=await data('evolution',{run:rid,id:val('qidTrack')});
 if(!by('track'))return;
 by('track').innerHTML=records.map((r,i)=>`<div class="space"><b>Э${i} · ${E(r.id)}</b> ${tag(r.grade.verdict||'нет оценки')}<p>${E(r.result.answer||r.error||'—')}</p><small>${E(r.grade.reason)}</small>
 <details><summary>Фрагменты и настройки</summary>${showSources(r.sources)}<pre>${E(json({config:r.cfg,routes:r.result.routes,selected:r.result.selected,retrieval:r.result.retrieval,actual_calls:r.result.calls}))}</pre></details></div>`).join('')
}
async function refreshCycle(i) {
 try {
  const view=await cycle();
  if(i===serial&&by('cycleMain'))by('main').innerHTML=view;
 }catch(e){escerr(e)}
 if(i===serial&&by('cycleMain'))setTimeout(()=>refreshCycle(i),5000);
}
async function cycle(){
 const state=await data('cycle');
 if(state.phase==='empty')return head('Цикл Dot','В этом проекте автоматическая серия пока не создана.')+
  '<div class="panel"><h2>Проверка цепочки</h2><p>Запустите 02_PILOT.cmd из корня MGPT4. Он работает с вымышленными вопросами на реальных локальных моделях. Для рабочей серии используйте 03_TRAIN.cmd.</p></div>';
 const labels={run:'Локальный прогон',judge:'Оценка ответов',report:'Расчёт метрик',improve:'Выбор изменения',done:'Серия завершена'};
 const latest=state.records.at(-1), stats=latest?.metrics, audit=latest?.search, batch=state.auto_batch;
 const modes={check:'сверка по одной карточке',single:'одна карточка',pilot:'замер скорости',measured:'подбор по времени'};
 const rows=state.records.slice().reverse().map(t=>{
  const x=t.metrics;
  return `<tr><td><strong>${t.epoch}</strong>${state.best===t.run?' '+tag('Лучший train','ok'):''}</td><td>${x.accuracy.n} / ${x.accuracy.d}</td><td>${fmtRatio(x.recall5)}</td><td>${t.judge_batches}</td><td>${fmtRatio(x.critical_error)}</td><td>${t.fixed??'—'} / ${t.lost??'—'}</td><td>${x.p95??'—'} с</td></tr>`
 }).join('');
 const budget=latest?.budget, weak=latest?.weak_topics||[];
 const stageTitles={candidate_gap:'Поиск',ranking_gap:'Отбор',packing_gap:'Упаковка',complete:'Опоры в контексте',other_action:'Отказ или уточнение',review:'Проверка данных',missing_trace:'Нет журнала'};
 const done=state.phase==='done';
 return head('Цикл Dot','Обновление каждые пять секунд. Здесь показана только обучающая выборка. Для сравнения конкретных ответов откройте динамику эпох.')+
 `<div id="cycleMain" class="panel"><div class="titleline"><h2>${E(labels[state.phase])}</h2>${tag('Эпоха '+state.epoch+' из 0–'+(state.epochs-1),done?'ok':'')}</div>
 <div class="grid"><div><div class="titleline">Ответы Qwen <b>${state.answered} / ${state.n}</b></div><progress value="${state.answered}" max="${state.n}"></progress></div>
 <div><div class="titleline">Вердикты <b>${state.graded} / ${state.n}</b></div><progress value="${state.graded}" max="${state.n}"></progress></div></div>
 <small>Лимит пакета · ${state.batch} вопросов и ${state.chars} знаков. Повторно использовано оценок · ${state.reused} &nbsp; Снимок · ${E(state.snapshot)} &nbsp; Прогон · ${E(state.run)}</small>
 ${batch?`<p>Автоподбор · до ${batch.ceiling} карточек. ${batch.current?('Сейчас '+batch.current.n+' · '+E(modes[batch.current.mode]||'')):'В ожидании оценки'}. Перепроверено по одной · ${batch.checked}. Расхождений · ${batch.disagreements}.</p>`:''}
 ${state.packet?'<div class="hint">Ожидается ответ Dot на пакет '+E(state.packet)+'. При остановке процесса повторите запуск с тем же именем проекта.</div>':''}
 ${done?'<div class="good">'+E(state.reason)+'</div>':''}
 <div class="row space">${button('go','Динамика эпох','epochs',true)}${button('folder','Папка проекта','project')}</div></div>
 ${stats?`<h2>Итог эпохи ${latest.epoch}</h2><div class="nums">${num(fmtRatio(stats.accuracy.value),'Верно среди оценённых',stats.accuracy.n+' из '+stats.accuracy.d)+num(fmtRatio(stats.context_coverage),'Полнота опор')+num(fmtRatio(stats.hallucination.value),'Галлюцинации')+num(stats.disputed,'Спорно')}</div>
 ${audit?`<div class="panel"><h2>Куда попали нужные фрагменты</h2><p>Все размеченные фрагменты дошли до модели в <b>${audit.complete} из ${audit.n}</b> вопросов с полным ответом или планом. Ошибок при полном комплекте · ${audit.wrong_with_all_evidence} из ${audit.graded_complete} оценённых.</p>
 <div class="nums">${num(audit.candidate_gap,'Поиск','Неполный набор кандидатов')+num(audit.ranking_gap,'Отбор','Часть выпала до упаковки')+num(audit.packing_gap,'Контекст','Выбранное не поместилось')+num(audit.missing_trace,'Нет журнала','Нужна проверка')}</div>
 <small>Проверяются ID фрагментов из разметки. Другой источник может содержать те же сведения. Подробности по темам и вопросам в локальном отчёте search_…_PRIVATE.json.</small></div>`:''}
 ${weak.length?`<div class="panel"><h2>Где повторяются ошибки</h2>
 <div class="table"><table><thead><tr><th>Тема</th><th>Тип</th><th>Этап</th><th>Причина по оценке</th><th>Ошибки / всего</th><th>Семьи ошибок</th></tr></thead>
 <tbody>${weak.map(g=>`<tr><td>${E(g.topic)}</td><td>${E(g.question_type)}</td><td>${E(stageTitles[g.stage]||g.stage)}</td><td>${E(g.cause)}</td><td>${g.wrong} / ${g.total}</td><td>${g.families}</td></tr>`).join('')}</tbody></table></div>
 <small>До шести групп. Общее число вопросов относится к теме и типу. Причина по оценке требует проверки. Все группы есть в analysis_…_PRIVATE.json.</small></div>`:''}
 ${budget?`<div class="panel"><h2>Сколько времени займёт весь train</h2><p>Одна эпоха · ${budget.full_train_ids} вопросов. По замерам на ${budget.observed_ids} вопросах локальное выполнение займёт около ${budget.local_only_hours} ч. ${budget.one_full_epoch_hours==null?'Для прогноза с Dot недостаточно замеров.':'С проверкой Dot около '+budget.one_full_epoch_hours+' ч за эпоху.'}</p><small>${E(budget.scope)}</small></div>`:''}
 <div class="panel"><h2>Результаты по эпохам</h2><div class="table"><table><thead><tr><th>Эпоха</th><th>Верно</th><th>Recall@5</th><th>Пакеты</th><th>Критические</th><th>Исправлено / потеряно</th><th>P95</th></tr></thead><tbody>${rows}</tbody></table></div>
 <small class="space">Изменения рассчитаны относительно лучшего предыдущего варианта на train. Окончательный выбор проходит независимую проверку.</small></div>`:'<div class="hint">Метрики появятся после полной оценки первой эпохи.</div>'}
 <div class="panel"><h2>Локальные отчёты</h2><code>${E(S.directory)}/reports/answers_PRIVATE.csv</code><p class="small">Ответы по ID и эпохам. В series находятся полные конфигурации и метрики. Файлы этой папки содержат эталоны.</p></div>`;
}
