"use strict";
const {reports, images, live, demo} = JSON.parse(document.querySelector('#data').textContent);
const root = document.querySelector('#root');
const initial = document.documentElement.cloneNode(true);
const $ = selector => document.querySelector(selector);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
  home:'M3 4h7v7H3zM14 4h7v7h-7zM3 15h7v6H3zM14 15h7v6h-7z',
  file:'M14 2H5v20h14V7zM14 2v6h5M8 12h8M8 16h6',
  files:'M8 6h12v15H8zM4 17V2h12M11 11h6m-6 4h4',
  folder:'M3 5h7l2 2h9v13H3zM3 10h18',
  cloud:'M12 17V3m-5 5 5-5 5 5M4 14v6h16v-6',
  close:'m6 6 12 12M6 18 18 6', check:'m4 12 5 5L20 6',
  arrow:'M4 12h16m-6-6 6 6-6 6',prev:'m14 6-6 6 6 6',next:'m10 6 6 6-6 6',
  down:'m6 9 6 6 6-6', fold:'M3 4h18v16H3zM9 4v16',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0zm-2 5 6 6',
  note:'M4 4h16v13H9l-5 4zM8 9h8m-8 4h5',
  plus:'M4 12h16M12 4v16', box:'M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10',
  info:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 11v5m0-9v.3',
  shield:'m12 2 8 3v6q0 7-8 11-8-4-8-11V5zM8.5 12l2.5 2.5 5-5',
  alert:'M12 4 2 21h20zM12 10v4m0 3v.5',
  expand:'M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6',
  save:'M12 3v13m-5-5 5 5 5-5M4 16v5h16v-5',
  filter:'M4 6h16m-13 6h10m-7 6h4', graph:'M4 19v-6m5 6V9m6 10V4m5 15v-9',
  list:'M4 6h.1M8 6h12M4 12h.1M8 12h12M4 18h.1M8 18h12',
  print:'M6 8V3h12v5M6 17H3V8h18v9h-3M6 14h12v7H6z',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 6v6l4 2',
  play:'m7 4 12 8-12 8z', link:'M10 14l4-4M8 11l-3 3a4 4 0 1 0 6 6l3-3m2-4 3-3a4 4 0 1 0-6-6l-3 3',
  undo:'M4 4v6h6M4 10a9 9 0 1 1 .7 7',
};
const icon = (name,size=18) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]||paths.file}"/></svg>`;
const logo = `<span class="logo"><svg viewBox="0 0 38 38" width="35" height="35" fill="none" aria-hidden="true"><rect width="38" height="38" rx="11" fill="currentColor"/><path d="M8 13 19 7l11 6-11 6z" fill="white"/><path d="m8 19 11 6 11-6M8 25l11 6 11-6" stroke="#98f5db" stroke-width="3" stroke-linejoin="round"/></svg>Сверка</span>`;
const roles = {contract:'Договор',act:'Акт',upd:'УПД',invoice:'Счёт',content_report:'Содержательный отчёт',financial_report:'Финансовый отчёт',calculation:'Калькуляция',content:'Отчёт',expenses:'Расходы',application:'Заявка',specification:'Техническое задание',receipt:'Подтверждение',other:'Прочее'};
const levels = {critical:'Критично',high:'Высокая',medium:'Средняя',low:'Низкая',info:'Справочно'};
const statuses = {new:'К проверке',confirm:'Подтверждено',dismiss:'Снято',hold:'Уточнить'};
const fmt = n=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(n);
const rub = n=>n===null||n===undefined?'—':fmt(n)+' ₽';
const bytes = n=>n>1048576?(n/1048576).toFixed(1)+' МБ':Math.ceil(n/1024)+' КБ';
const pc = n=>Math.round(n*100)+'%';
const loc = e=>e.location||(e.page?'Стр. '+e.page:'');
const tag = f=>`<span class="level ${esc(f.severity)}"><i></i>${esc(f.severity_label||levels[f.severity])}</span>`;
const notify = msg=>{let t=$('#toast');t.textContent=msg;t.classList.add('visible');clearTimeout(notify.timer);notify.timer=setTimeout(()=>t.classList.remove('visible'),2600)};
const btn = (action, title, ic, cls='ghost')=>`<button class="${cls}" data-do="${action}" title="${esc(title)}">${icon(ic)}<span>${esc(title)}</span></button>`;
function dialogClose(){return btn('close','Закрыть','close','square')}
function topbar(home=false){
  return `<header>${logo}<span class="product">Аудит отчётности</span><div class="grow"></div>
    <span class="local">${icon('shield',16)} Локальный режим</span>
    ${home ? '' : `<details class="menu"><summary>${icon('save',16)} Экспорт ${icon('down',14)}</summary><div>
    ${btn('json','Все данные JSON','file')}${btn('csv','Реестр CSV','list')}${btn('print','Печать / PDF','print')}${live?btn('html','Отчёт HTML','save'):''}</div></details>`}
    ${btn('help','Справка','info','square')}</header>`;
}
const all = reports.flatMap((p,i)=>p.findings.map(f=>({...f,pack:i,key:i+'-'+f.id})));
let scope=-1, tab='queue', search='', severity='', status='', category='', current='', reviews={}, files=[], busy=false;
for(const f of all) if(f.review)reviews[f.key]=f.review;
const packs=()=>reports.map((p,i)=>({...p,index:i})).filter(p=>scope===-1||p.index===scope);
const queue=()=>all.filter(f=>scope===-1||scope===f.pack);
const state=f=>reviews[f.key]?.status||'new';
const reviewed=f=>['confirm','dismiss'].includes(state(f));
function filtered(){
  return queue().filter(f=>(!search||[f.id,f.title,f.explanation,f.category_label,f.check_id,reports[f.pack].package_id,...f.evidence.map(e=>e.doc_name+' '+e.quote)].join(' ').toLowerCase().includes(search.toLowerCase()))
    &&(!severity||severity===f.severity)&&(!status||state(f)===status)&&(!category||category===f.category_label));
}
function sidebar(){
  let done=queue().filter(reviewed).length, total=queue().length;
  return `<aside id="rail">
    ${live?btn('home','Новая проверка','plus','primary new'):''}
    <div class="rail-title">Комплекты <b>${reports.length}</b></div>
    <button class="pack ${scope===-1?'chosen':''}" data-pack="-1">${icon('home')}<span>Все комплекты</span><b>${all.length}</b></button>
    <div class="package-list">${reports.map((p,i)=>{
      let parts=p.package_id.split(' / '), title=parts.shift();
      return `<button class="pack ${i===scope?'chosen':''}" data-pack="${i}">${icon('folder')}<span>${esc(title)}<small>${esc(parts.join(' / ')||p.extracted?.period?.label||'Комплект документов')}</small></span><b class="${p.findings.length?'':'zero'}">${p.findings.length||icon('check',15)}</b></button>`
    }).join('')}</div>
    <div class="rail-end"><div>Разобрано <strong>${done} из ${total}</strong></div><progress max="${total||1}" value="${done}"></progress>
    <p>Решение по каждому замечанию принимает специалист.</p></div></aside>`;
}
function header(){
  let selected=packs(), items=queue(), n=items.filter(f=>!reviewed(f)).length;
  const count=new Set(selected.flatMap(p=>p.documents.map(d=>d.sha256||d.path||d.name))).size;
  const skip=selected.reduce((s,p)=>s+p.checks.filter(c=>c.status==='skipped').length,0);
  const ran=selected.reduce((s,p)=>s+p.checks.length,0)-skip;
  const title=scope===-1?'Сводка проверки':reports[scope].package_id;
  return `<div class="page-head"><div><h1>${esc(title)}</h1>
    <p>${count} док. <span>·</span> Проверок выполнено ${ran} из ${ran+skip}${scope>=0&&selected[0].extracted?.period?' <span>·</span> '+esc(selected[0].extracted.period.label):''}</p></div>
    <div class="counter"><strong>${n}</strong><div>Осталось<br>проверить</div></div></div>
    <nav>${[['queue','Замечания',items.length],['facts','Данные'],['docs','Документы'],['checks','Проверки']].map(([id,name,total])=>`<button class="${tab===id?'active':''}" data-tab="${id}">${name}${total!==undefined?`<b>${total}</b>`:''}</button>`).join('')}</nav>`;
}
function select(id,label,options,selected){
  return `<select aria-label="${label}" id="${id}"><option value="">${label}</option>${Object.entries(options).map(([k,v])=>`<option value="${esc(k)}" ${k===selected?'selected':''}>${esc(v)}</option>`).join('')}</select>`;
}

function source(e){
  return `<section class="source">
    <div class="source-head">${icon('file',17)}<span>${esc(e.label||roles[e.role]||'Источник')}</span><b>${esc(loc(e))}</b></div>
    <p>${esc(e.doc_name)}</p>
    <blockquote>${esc(e.quote)}</blockquote>
    ${e.preview?`<figure class="frag"><button class="preview" data-zoom="${esc(e.preview)}" title="Увеличить фрагмент"><img alt="Фрагмент документа" src="${images[e.preview]}"><i>${icon('expand',15)}</i></button></figure>`:''}</section>`;
}
function values(f){
  const v=f.values||{};
  const names={hours:'ч',rate:'₽/ч',amount:'₽'};
  const moneyField=['arithmetic','amount_mismatch','rate_mismatch'].includes(f.category);
  const show=value=>esc(moneyField&&!isNaN(Number(value))?rub(value):value+(names[v.field]?' '+names[v.field]:''));
  let pairs=[];
  if(v.claimed!==undefined) pairs=[['Заявлено',rub(v.claimed)],['Сумма строк',rub(v.row_sum)],['Пересчёт',rub(v.expected)]];
  else if(v.documented!==undefined) pairs=[['Заявлено',v.declared||v.quantity],['Подтверждений',v.documented]];
  else if(v.sheet) pairs=[['Таблица',rub(v.table)],['Справка',rub(v.sheet)]];
  else if(v.actual!==undefined&&v.expected!==undefined&&v.actual!==''&&v.expected!==''&&Math.max(String(v.actual).length,String(v.expected).length)<36) pairs=[['Ожидается',show(v.expected)],['Указано',show(v.actual)]];
  if(!pairs.length)return '';
  return `<div class="compare">${pairs.map(([k,x])=>`<div><small>${k}</small><b>${x}</b></div>`).join('')}</div>`;
}
function detail(f,list){
  const index=list.indexOf(f);
  return `<div class="detail-head"><div class="meta">${esc(f.id)} <span>·</span> ${esc(f.category_label)}</div>
    <div class="arrows"><span>${index+1} / ${list.length}</span>
    <button aria-label="Предыдущее" data-do="previous" ${!index?'disabled':''}>${icon('prev',16)}</button>
    <button aria-label="Следующее" data-do="next" ${index+1===list.length?'disabled':''}>${icon('next',16)}</button></div></div>
    <h2>${esc(f.title)}</h2>
    <div class="labels">${tag(f)}<span title="Оценка правила, без статистической калибровки">Уверенность ${pc(f.confidence)}</span></div>
    ${values(f)}<p class="why">${esc(f.explanation)}</p>
    <div class="hint">${icon('info',18)}<div><b>Ручная проверка</b>${esc(f.review_hint||'Проверьте расхождение по оригиналу документа.')}</div></div>
    <h3>Основания <b>${f.evidence.length}</b></h3>
    ${f.evidence.map(source).join('')}
    <div class="review"><h3>Решение специалиста</h3>
    <div class="actions">${Object.entries(statuses).map(([key,v])=>`<button data-review="${key}" class="${key===state(f)?'selected':''}">${v}</button>`).join('')}</div>
    <textarea id="note" maxlength="3000" aria-label="Комментарий" placeholder="Комментарий к решению">${esc(reviews[f.key]?.note)}</textarea>
    <small>Пометки действуют до закрытия страницы. Сохраните их через экспорт.</small></div>
    <footer>${esc(f.check_id)} · ${esc(reports[f.pack].package_id)}</footer>`;
}
function renderQueue(){
  const list=filtered();
  const f=list.find(x=>x.key===current)||list[0];
  current=f?.key||'';
  const items=$('#cards'), details=$('#detail');
  if(!items||!details)return;
  $('#found').textContent=list.length;
  items.innerHTML=list.map(x=>`<button class="card ${x===f?'focus':''}" data-card="${x.key}" aria-current="${x===f}">
    <div>${tag(x)} <span class="identifier">${esc(x.id)}</span>${state(x)!=='new'?`<small>${statuses[state(x)]}</small>`:''}</div>
    <strong>${esc(x.title)}</strong>
    <p>${esc(scope===-1?reports[x.pack].package_id.split(' / ')[0]+' · ':'')}${esc(roles[x.evidence[0]?.role]||x.category_label)} · ${esc(loc(x.evidence[0]||{}))}</p>
    </button>`).join('')||`<div class="empty">${icon('search',25)}<b>Нет совпадений</b>${btn('clear','Сбросить фильтры','undo')}</div>`;
  details.innerHTML=f?detail(f,list):'';
  details.scrollTop=0;
}
function pane(){
  const categories=[...new Set(queue().map(f=>f.category_label))].sort();
  const warnings=packs().flatMap(p=>p.summary.warnings||[]);
  const warning=warnings.length?`<details class="warnings"><summary>${icon('alert',16)} Ограничения извлечения · ${warnings.length}</summary>${warnings.map(w=>`<p>${esc(w)}</p>`).join('')}</details>`:'';
  if(tab!=='queue')return warning+`<div class="sheets">${packs().map(records).join('')}</div>`;
  if(!queue().length){
    const complete=packs().some(p=>p.checks.some(c=>c.status==='ok'));
    return warning+`<div class="empty empty-package">${icon(complete?'check':'info',38)}<h2>${complete?'Нет замечаний по выполненным проверкам':'Не хватило данных для проверки'}</h2>
    <p>Откройте список проверок, чтобы увидеть пропуски и их причины.</p><button class="primary" data-tab="checks">Что проверялось ${icon('arrow')}</button></div>`;
  }
  return warning+`<div class="workspace"><div class="inbox"><div class="filters">
  <label class="search">${icon('search',17)}<input type="search" aria-label="Поиск" id="search" placeholder="Поиск по замечаниям" value="${esc(search)}"><b id="found"></b></label>
  <div>${select('severity','Критичность',levels,severity)}${select('status','Статус',statuses,status)}${select('category','Тип',Object.fromEntries(categories.map(c=>[c,c])),category)}</div></div>
  <div id="cards"></div></div><article id="detail" tabindex="-1"></article></div>`;
}
function table(heads,rows){
  return `<div class="table"><table><thead><tr>${heads.map(s=>`<th>${s}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(c=>`<td>${esc(c??'—')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}
function records(pack){
  const d=pack.extracted||{};
  let content='';
  if(tab==='checks')content=table(['Проверка','Статус','Комментарий'],pack.checks.map(c=>[c.subject||c.check_id,({skipped:'Пропущено',issues:'Сигналы · '+c.findings,ok:'Пройдено'})[c.status],c.skipped_reason||c.note||c.check_id]));
  if(tab==='docs')content=table(['Документ','Тип','Объём','Изображения','Страниц OCR'],pack.documents.map(doc=>[doc.name,roles[doc.role]||doc.role,doc.pages?doc.pages+' стр.':doc.records+' строк',doc.images,doc.ocr_pages]));
  if(tab==='facts'){
    content=`<div class="facts">${[['Договор',d.contract_number],['Период',d.period?.label],['Цена договора',rub(d.contract_price)],['Счёт',rub(d.invoice_amount)]].map(([a,b])=>`<div><small>${a}</small>${esc(b||'—')}</div>`).join('')}</div>`;
    const block=(name,rows,headers,fn)=>!rows?.length?'':`<details class="data" open><summary>${esc(name)} <b>${rows.length}</b></summary>${table(headers,rows.map(fn))}</details>`;
    const rationale=r=>{
      if(!r.features)return r.method;
      const parts=[r.method==='Номер'?'Совпал номер':'Сходство от '+pc(r.threshold),
        'лексика '+pc(r.features.lexical)];
      if(r.features.cosine!=null)parts.push('косинус RuBERT '+r.features.cosine.toFixed(3).replace('.',','));
      if(r.features.conflict)parts.push('противоречие в названии, оценка снижена в 4 раза');
      return parts.join(', ');
    };
    content+=block('Сопоставление · '+d.matching,d.task_links,['В плане','В отчёте','Основание связи','Сходство'],r=>[r.name,r.matched_name,rationale(r),pc(r.similarity)]);
    content+=block('Задачи по этапам',d.task_links?.filter(r=>r.stages),['Задача','Этапы и строки отчёта','Всего часов','Всего к оплате','Последняя дата'],r=>[r.matched_name,r.stages.map(a=>a.stage+' ('+loc(a.source)+')').join(', '),r.totals.hours,rub(r.totals.amount),r.deadline||'—']);
    content+=block('Задачи',d.tasks,['Источник','Задача','Категория','Срок','Часы','Ставка','Стоимость','Результат или требование'],r=>[r.source.doc_name+' · '+loc(r.source),r.id+' '+r.name+(r.stage?' · '+r.stage:''),r.category,r.deadline,r.hours,rub(r.rate),rub(r.amount),r.detail]);
    for(const [key,name] of [['calculation','Калькуляция'],['act','Акт или УПД']]){
      content+=block(name,d[key],['Пункт','Наименование','Ед.','Объём','Цена','Сумма','Стр.'],r=>[r.number,r.name,r.unit,key==='act'?r.qty_fact:r.qty,rub(key==='act'?r.price_fact:r.price),rub(key==='act'?r.cost_fact:r.cost),r.page]);
    }
    content+=block('Затраты',d.expenses,['Пункт','Наименование','План','Факт','Первичные документы','Стр.'],r=>[r.number,r.name,rub(r.calc_cost),r.currency!=='RUB'&&r.currency?fmt(r.fact_cost)+' '+r.currency:rub(r.fact_cost),r.docs,r.page]);
    const types={payment_order:'Платёжное поручение',timesheet:'Табель',act:'Акт',invoice_offer:'Счёт-оферта',invoice:'Счёт',upd:'УПД',accounting_note:'Справка',explanatory:'Пояснение',calculation_sheet:'Расчёт'};
    content+=block('Приложения к финансовому отчёту',d.primary,['Вид','Номер','Дата','Сумма','Стр.'],r=>[types[r.kind]||r.kind,r.number,r.date,rub(r.amount),r.page]);
  }
  return `<section class="sheet"><h2>${esc(pack.package_id)}</h2>${content}</section>`;
}
function render(){
  root.innerHTML=topbar()+`<div class="shell">${sidebar()}<main id="main">${header()}${pane()}</main></div>`;
  if(tab==='queue')renderQueue();
}


function home(){
  root.innerHTML=topbar(true)+`<main class="home" id="main"><div class="welcome"><div class="kicker"><i></i> Локальная проверка</div>
  <h1>Проверка отчётности</h1><p>Сопоставьте заявку, калькуляцию, техническое задание и отчёт подрядчика. Документы остаются на этом компьютере.</p></div>
  <div class="drop" id="drop"><div class="drop-icon">${icon('cloud',30)}</div><h2>Перетащите документы сюда</h2>
  <p>PDF, DOCX, XLSX, CSV, TXT, PNG, JPG или ZIP · до 250 МБ</p>
  <div class="actions">${btn('files','Выбрать файлы','files','primary')}${btn('folder','Открыть папку','folder','outline')}</div>
  <input id="picker" type="file" hidden multiple accept=".pdf,.docx,.xlsx,.txt,.md,.csv,.tsv,.zip,.png,.jpg,.jpeg,.tif,.tiff">
  <input id="folder" type="file" webkitdirectory multiple hidden></div>
  <div id="files"></div>
  <div class="demo"><div class="demo-icon">${icon('box',23)}</div><div><b>Демонстрационные комплекты</b>
  <p>${demo?'Три договора в двух версиях. Откройте готовый отчёт или запустите проверку заново.':'Попробуйте сверку часов, ставок и требований на примере из четырёх документов.'}</p></div>
  <div class="actions">${demo?btn('demo','Открыть отчёт','arrow','outline'):''}
  ${btn('example','Часы и ставки','play','ghost')}${btn('expenses','Расходы и чеки','play','ghost')}${btn('stages','Этапы работ','play','ghost')}${demo?btn('rerun','Пересчитать','undo','ghost'):''}</div></div>
  <p class="caption">${icon('shield',17)} Без передачи во внешние сервисы. Для аудита на новом комплекте положите документы одного периода в одну папку.</p></main>`;
  showFiles();
  const drop=$('#drop');
  for(const name of ['dragover','dragenter']) drop.addEventListener(name,e=>{e.preventDefault();drop.classList.add('over')});
  drop.addEventListener('dragleave',()=>drop.classList.remove('over'));
  drop.addEventListener('drop',e=>{e.preventDefault();drop.classList.remove('over');addFiles(e.dataTransfer.files)});
  for(const id of ['picker','folder'])$('#'+id).onchange=e=>{addFiles(e.target.files);e.target.value=''};
}
function addFiles(list){
  let skipped=0;
  for(const f of list){
    if(!/\.(?:pdf|docx|xlsx|txt|md|csv|tsv|zip|png|jpe?g|tiff?)$/i.test(f.name)||f.name.startsWith('~$')){
      skipped++;continue;
    }
    const path=f.webkitRelativePath||f.name;
    if(!files.some(x=>(x.webkitRelativePath||x.name)===path))files.push(f);
  }
  if(skipped)notify('Пропущено неподдерживаемых файлов · '+skipped);
  showFiles();
}
function showFiles(){
  const total=files.reduce((n,f)=>n+f.size,0);
  const holder=$('#files');
  holder.innerHTML=files.length?`<div class="selection"><div class="split"><b>Выбрано файлов · ${files.length} / ${bytes(total)}</b>${btn('removeAll','Очистить','close')}</div>
  <div class="filelist">${files.map((f,i)=>`<div>${icon('file',16)}<span>${esc(f.webkitRelativePath||f.name)}</span>${bytes(f.size)}<button aria-label="Убрать файл" data-remove="${i}">${icon('close',16)}</button></div>`).join('')}</div>
  ${total>250*1024**2?'<p>Разделите комплект на части до 250 МБ.</p>':btn('start','Запустить проверку','arrow','primary start')}</div>`:'';
}
async function start(mode){
  if(busy)return;
  busy=true;
  const fd=new FormData();
  if(mode==='upload')for(const f of files)fd.append('file',f,f.webkitRelativePath||f.name);
  root.innerHTML=topbar(true)+`<main class="home" id="main"><section class="working"><div class="spinner"></div>
    <h2>Проверяем документы</h2><p role="status" id="progress">Готовим комплект…</p>
    <p id="timer"></p><small>Сканы читаются локально. Первое распознавание большого комплекта может занять несколько минут.</small></section></main>`;
  const t=Date.now();
  const interval=setInterval(()=>{if($('#timer'))$('#timer').textContent=Math.floor((Date.now()-t)/1000)+' с'},1000);
  const response=async r=>{const body=await r.json();if(!r.ok)throw Error(body.error||'Не удалось обработать комплект');return body};
  try{
    const job=await fetch('/api/check/'+mode,{method:'POST',headers:{'X-Sverka':'local'},body:fd}).then(response);
    for(;;){
      const state=await fetch('/api/jobs/'+job.id,{cache:'no-store'}).then(response);
      if(state.error)throw Error(state.error);
      if(state.done){location.href='/reports/'+job.id;break}
      $('#progress').textContent=state.message;
      await new Promise(resolve=>setTimeout(resolve,650));
    }
  }catch(e){home();notify(e.message)}
  finally{clearInterval(interval);busy=false}
}
function download(text,name,type){
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),2000);
}
function save(kind){
  const list=filtered();
  if(kind==='csv'){
    const cell=t=>{
      const s=String(t??'').replaceAll('"','""');
      return '"'+(/^\s*[=@+\-]/.test(s)?"'":"")+s+'"';
    };
    const rows=[['Комплект','ID','Проверка','Тип','Критичность','Уверенность','Замечание','Объяснение','Документы','Рекомендация','Статус','Комментарий'],
      ...list.map(f=>[reports[f.pack].package_id,f.id,f.check_id,f.category_label,f.severity_label,pc(f.confidence),f.title,f.explanation,f.evidence.map(e=>e.doc_name+' · '+loc(e)+' · '+e.quote).join('\n'),f.review_hint,statuses[state(f)],reviews[f.key]?.note])];
    download('\ufeff'+rows.map(row=>row.map(cell).join(';')).join('\r\n'),'сверка.csv','text/csv;charset=utf-8');
  }else if(kind==='json'){
    const data=reports.map((p,i)=>({...p,findings:p.findings.map(f=>({...f,review:reviews[i+'-'+f.id]||{status:'new',note:''},evidence:f.evidence.map(({preview,...e})=>e)}))}));
    download(JSON.stringify(data,null,2),'сверка.json','application/json');
  }else if(kind==='html'){
    const copy=initial.cloneNode(true);
    const saved=reports.map((p,i)=>({...p,findings:p.findings.map(f=>({...f,review:reviews[i+'-'+f.id]}))}));
    copy.querySelector('#data').textContent=JSON.stringify({reports:saved,images,live:false,demo:false}).replaceAll('<','\\u003c');
    download('<!doctype html>'+copy.outerHTML,'сверка.html','text/html;charset=utf-8');
  }else{
    $('#print').innerHTML=`<h1>Сверка · заключение специалиста</h1><p>Сигналы для ручной проверки. В выборке ${list.length}.</p>`+
    list.map(f=>`<section><small>${esc(reports[f.pack].package_id)} · ${f.id} · ${esc(f.severity_label)} · ${pc(f.confidence)}</small><h2>${esc(f.title)}</h2><p>${esc(f.explanation)}</p>${f.evidence.map(e=>`<p><b>${esc(e.doc_name)} · ${esc(loc(e))}</b><br>${esc(e.quote)}</p>`).join('')}<p>${esc(f.review_hint)}</p><b>${statuses[state(f)]}</b> ${esc(reviews[f.key]?.note)}</section>`).join('');
    window.print();$('#print').innerHTML='';
  }
}

function resetFilters(){search=severity=status=category=current=''}
function goCard(key){
  current=key;renderQueue();
  const active=$('.card.focus');
  active?.scrollIntoView({block:'nearest'});
  if(window.innerWidth<850)$('#detail')?.scrollIntoView({block:'start'});
}
document.addEventListener('click',e=>{
  const menu=$('.menu');if(menu&&!menu.contains(e.target))menu.open=false;
  const b=e.target.closest('button');
  if(!b)return;
  const d=b.dataset;
  if(d.pack!==undefined){scope=Number(d.pack);resetFilters();render();return}
  if(d.card){goCard(d.card);return}
  if(d.tab){tab=d.tab;render();return}
  if(d.remove!==undefined){files.splice(Number(d.remove),1);showFiles();return}
  if(d.zoom){
    $('#zoom').innerHTML=dialogClose()+`<img src="${images[d.zoom]}" alt="Фрагмент оригинала">`;
    $('#zoom').showModal();return;
  }
  if(d.review){
    reviews[current]={...reviews[current],status:d.review};
    const pos=$('#detail').scrollTop,scroll=$('#cards').scrollTop;
    render();$('#cards').scrollTop=scroll;$('#detail').scrollTop=pos;
    notify('Статус сохранён · '+statuses[d.review]);return;
  }
  switch(d.do){
    case 'clear':resetFilters();render();break;
    case 'home':location.assign('/');break;
    case 'demo':location.assign('/demo');break;
    case 'files':$('#picker').click();break;
    case 'folder':$('#folder').click();break;
    case 'removeAll':files=[];showFiles();break;
    case 'start':start('upload');break;
    case 'rerun':start('demo');break;
    case 'example':start('example');break;
    case 'expenses':start('expenses');break;
    case 'stages':start('stages');break;
    case 'json':case 'csv':case 'html':case 'print':menu.open=false;save(d.do);break;
    case 'close':b.closest('dialog')?.close();break;
    case 'previous':case 'next':{
      const list=filtered(), pos=list.findIndex(f=>f.key===current)+(d.do==='next'?1:-1);
      if(list[pos])goCard(list[pos].key);break;
    }
    case 'help':
      $('#help').innerHTML=dialogClose()+`<h2>Как работать со Сверкой</h2>
      <p>Соберите документы одного периода в отдельной папке. Подпишите файлы по их роли, например «Заявка», «ТЗ», «Калькуляция» и «Отчёт». В таблицах нужна строка заголовков.</p>
      <p>Каждое замечание можно сверить с цитатой и местом в документе. Нажмите на изображение, чтобы увеличить. Для перехода между сигналами используйте кнопки со стрелками.</p>
      <p>Критичность отражает возможное влияние на приёмку. Уверенность — оценка правила, без калибровки вероятности. Пропущенные проверки перечислены отдельно.</p>
      <p>JSON содержит все комплекты и решения. В CSV и печать попадёт текущая выборка. Сохраняйте пометки перед выходом.</p>`;
      $('#help').showModal();
  }
});
document.addEventListener('input',e=>{
  const t=e.target;
  if(t.id==='note'){reviews[current]={status:'new',...reviews[current],note:t.value};return}
  if(t.id==='search'){search=t.value;renderQueue()}
});
document.addEventListener('change',e=>{
  const t=e.target;
  if(t.id==='severity')severity=t.value;
  else if(t.id==='status')status=t.value;
  else if(t.id==='category')category=t.value;
  else return;
  renderQueue();
});
document.addEventListener('keydown',e=>{
  if($('dialog[open]')||e.ctrlKey||e.metaKey||e.altKey||e.target.matches('input,textarea,select'))return;
  if(e.key==='/'&&$('#search')){e.preventDefault();$('#search').focus()}
  if(e.key==='ArrowRight')$('[data-do=next]')?.click();
  if(e.key==='ArrowLeft')$('[data-do=previous]')?.click();
});
for(const modal of document.querySelectorAll('dialog'))modal.onclick=e=>{if(e.target===modal)modal.close()};
if(reports.length)render();else home();
