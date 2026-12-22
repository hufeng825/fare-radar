import {alertLabel,lowLink,currentWatch} from './alert-view.js?v=1222c';
import {blocked} from './search.js?v=1222c';
import {today,dateAfter,dayDiff,googleFlightLink} from './core.js?v=20261212a';
import {searchDestinations,policySignature,MAX_DESTINATIONS} from './destinations.js?v=20261030b';
import {preserveDraftOnRefresh,dateFilterLabel} from './monitor-state.js?v=20261030d';
import {dateState,withinDateWindow} from './date-state.js?v=20261031a';
import {fareData} from './fare-data.js?v=20261031a';
import {matchingTrips, routeCoverage, watchedRoutes} from './watch-results.js?v=20261212a';
const $=id=>document.getElementById(id),repo='hufeng825/fare-radar',storageKey='fare-watch-draft-v2';
let cities={},routeConfig,snapshot={fares:[],status:"loading",updated_at:null},saved,known={},watched=new Set(),ready=false,loading=false,catalogReady=false,faresLoading=true;
const fields={'monitor-budget':'budget_cny','monitor-leg-budget':'per_leg_budget_cny','monitor-min-stay':'min_stay','monitor-max-stay':'max_stay','monitor-drop':'min_drop_cny','monitor-daily':'max_digests_per_day','monitor-items':'max_items_per_digest','monitor-per-route':'max_per_route'};
const toggles={'monitor-enabled':'enabled','monitor-direct':'direct_only','monitor-wechat':'wechat_enabled','monitor-email':'email_enabled'};
function selected(id){return [...$(id).querySelectorAll('input:checked')].map(x=>x.value);}
function draft(){const c={homes:selected('monitor-homes'),destinations:[...watched],mode:$('monitor-mode').value,depart_start:$('monitor-start').value,depart_end:$('monitor-end').value};for(const [id,key]of Object.entries(fields))c[key]=+$(id).value;for(const [id,key]of Object.entries(toggles))c[key]=$(id).checked;return c;}
function dirty(c=draft()){return saved&&policySignature(c)!==policySignature(saved);}
function fill(c,forceDates=false){watched=new Set(c.destinations);for(const x of $('monitor-homes').querySelectorAll('input'))x.checked=c.homes.includes(x.value);for(const [id,key]of Object.entries(fields))$(id).value=c[key];for(const [id,key]of Object.entries(toggles))$(id).checked=c[key];$('monitor-mode').value=c.mode;dateState.set({start:c.depart_start,end:c.depart_end},'monitor',forceDates?2:1);const range=dateState.read()||{start:c.depart_start,end:c.depart_end};$('monitor-start').value=range.start;$('monitor-end').value=range.end;$('monitor-period').value=(range.start===`${+today().slice(0,4)+1}-01-01`&&range.end===`${+today().slice(0,4)+1}-12-31`)?'next-year':'custom';updateMode();renderWatched();}
function updateMode(){
 const round=$('monitor-mode').value==='round';
 $('monitor-budget-label').textContent=round?'往返总预算（元）':'单程预算上限（元）';
 for(const id of ['monitor-min-stay','monitor-max-stay'])$(id).disabled=!round;
 document.querySelectorAll('.stay-field').forEach(field=>field.hidden=!round);
}
function names(xs){return xs.map(x=>cities[x]?.name||x).join(' / ');}
function summarize(c){return `${names(c.homes)} ${c.mode==='round'?'⇄':c.mode==='back'?'←':'→'} ${names(c.destinations)} · ${c.depart_start} 至 ${c.depart_end} · ${c.mode==='round'?'往返':'单程'} ≤ ¥${c.budget_cny} / 每程 ≤ ¥${c.per_leg_budget_cny} · ${c.mode==='round'?`停留 ${c.min_stay}–${c.max_stay} 晚 · `:''}${c.wechat_enabled?'微信开启':'微信关闭'} · 每天最多 ${c.max_digests_per_day} 次`;}
function check(c){if(!$('monitor-form').checkValidity())throw Error('请填写有效的预算、日期和停留天数。');if(!c.homes.length||!c.destinations.length)throw Error('请选择出发城市，并至少添加一个关注目的地。');if(c.homes.length===1&&c.homes[0]==='SHA'&&c.destinations.some(d=>blocked('SHA',cities[d]?.region)))throw Error('香港和韩国仅监控杭州航线，请勾选杭州或移除相关目的地。');if(c.destinations.length>MAX_DESTINATIONS)throw Error('最多关注 12 个目的地。');if(c.destinations.some(d=>!known[d]&&!routeConfig.cities[d]))throw Error('目的地不在城市目录中，请重新搜索添加。');if(c.depart_start>c.depart_end||c.depart_end>dateAfter(today(),730)||c.depart_end<today())throw Error('请选择有效的出发日期，最晚可到今天起两年内。');if(c.min_stay>c.max_stay)throw Error('最少停留天数不能大于最多停留天数。');return true;}
function element(tag,value,cls){const e=document.createElement(tag);if(value!==undefined)e.textContent=value;if(cls)e.className=cls;return e;}
function searchAction(label,url){const a=element('a',label);a.href=url;a.target='_blank';a.rel='noreferrer';return a;}
function renderWatched(){
 $('monitor-destinations').replaceChildren();$('destination-count').textContent=watched.size+' / '+MAX_DESTINATIONS;
 if(!watched.size)$('monitor-destinations').append(element('p','还没选好？从上方搜索或下方常用城市添加。','monitor-help'));
 for(const code of watched){const b=element('button',`${names([code])} ${code} ×`,'destination-chip');b.type='button';b.setAttribute('aria-label','取消关注'+names([code])+' '+code);b.addEventListener('click',()=>{watched.delete(code);renderWatched();renderSuggestions();preview();});$('monitor-destinations').append(b);}
 $('destination-popular').replaceChildren();for(const code of ['TYO','OSA','SDJ','HIJ','FUK','SPK','OKA','HKG','SEL','PUS','CJU','BKK','SIN','TPE']){if(!known[code])continue;const b=element('button',(watched.has(code)?'✓ ':'＋ ')+names([code]),'popular-chip');b.type='button';b.disabled=watched.has(code);b.addEventListener('click',()=>addDestination(code));$('destination-popular').append(b);}
}
function addDestination(code){
 if(watched.has(code))return;
 if(watched.size>=MAX_DESTINATIONS){$('destination-status').textContent='最多关注 12 个目的地，请先移除一个城市。';return;}
 watched.add(code);$('destination-query').value='';$('destination-status').textContent='已添加'+names([code])+'；当前为本机草稿，尚未修改微信提醒。';renderWatched();renderSuggestions();preview();$('destination-query').focus();
}
function renderSuggestions(){
 const q=$('destination-query').value.trim(),box=$('destination-suggestions');box.replaceChildren();box.hidden=!q;if(!q)return;
 const rows=searchDestinations(known,q);if(!rows.length){box.append(element('p',catalogReady?'未找到该城市。可试英文名或机场三字代码；请从目录结果中添加。':'完整城市目录正在加载，完成后会自动显示搜索结果。'));return;}
 for(const c of rows){const b=element('button',undefined,'destination-option');b.type='button';b.append(element('strong',c.name+' '+c.code),element('span',`${c.region} · ${c.en}${c.airports.length?' · '+c.airports.slice(0,4).join(' / '):''}`),element('small',watched.has(c.code)?'已关注':'＋ 关注'));b.disabled=watched.has(c.code);b.addEventListener('click',()=>addDestination(c.code));box.append(b);}
}
function remember(c){try{if(dirty(c))localStorage.setItem(storageKey,JSON.stringify({base:policySignature(saved),policy:c}));else localStorage.removeItem(storageKey);}catch{}}
async function json(url,timeout=30000,cache="no-store"){const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeout);try{const r=await fetch(url,{cache,signal:controller.signal});if(!r.ok)throw Error('读取失败');return await r.json();}finally{clearTimeout(timer);}}
async function load(refresh=true){
 if(loading)return;loading=true;$('reload-policy').disabled=true;const started=ready?draft():null,savedBefore=saved;
 try{
  if(ready&&refresh)await loadFares();
  let c,cloud=true;
  try{const payload=await json(`https://api.github.com/repos/${repo}/contents/notifications.json?t=${Date.now()}`,8000);c=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(payload.content.replace(/\s/g,'')),x=>x.charCodeAt(0))));if(!Array.isArray(c.destinations))throw Error();}
  catch{cloud=false;try{c=await json('./data/monitor.json?t='+Date.now());}catch{if(!saved)throw Error('无法读取规则');c=saved;}}
  const keepDraft=preserveDraftOnRefresh(started,ready?draft():null,savedBefore);
  saved=c;
  if(!keepDraft)fill(c);$('saved-policy').textContent=(cloud?'云端正在执行：':'云端暂不可读；上次已保存规则：')+summarize(c);ready=true;$('monitor-controls').disabled=false;preview();
 }catch{$('monitor-feedback').textContent='读取失败，请检查网络后重试。已有草稿没有提交到后台。';}
 finally{loading=false;$('reload-policy').disabled=false;}
}
const cny = value => '¥'+value.toLocaleString('zh-CN',{maximumFractionDigits:2});
const localTime = value => new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'});
const stopLabel = fare => fare.stops === 0 ? '直飞' : `${fare.stops} 次中转`;
function renderMatch(f,outside=false){
 const card=element('article',undefined,'monitor-preview-row');card.dataset.departureDate=f.date;if(f.returnFare)card.dataset.returnDate=f.returnFare.date;
 const trip=element('div');trip.append(element('h4',`${names([f.origin])} ${f.returnFare?'⇄':'→'} ${names([f.destination])}`));
 trip.append(element('p',`${f.date} 出发${f.returnFare?' · '+f.returnFare.date+' 返回 · '+dayDiff(f.date,f.returnFare.date)+' 晚':' · '+stopLabel(f)}`));
 if(f.returnFare)trip.append(element('p',`去 ${cny(f.outbound_price)} · ${stopLabel(f)} / 回 ${cny(f.returnFare.price)} · ${stopLabel(f.returnFare)}`));
 if(outside)trip.append(element('p','预算外参考','reference-label'));
 const booking=element('div',undefined,'match-booking');booking.append(element('div',cny(f.price),'match-price'));
 booking.append(element('small',f.returnFare?'两张独立单程合计':'单程'));
 const a=searchAction(f.returnFare?'查此往返 ↗':'查此单程 ↗',googleFlightLink(cities,f.origin,f.destination,f.date,f.returnFare?.date));a.className='match-book';booking.append(a);
 const detail=element('details',undefined,'match-detail');detail.append(element('summary','分程核实 / 复制行程'));
 detail.append(element('p',`缓存发现（北京时间） ${localTime(f.found_at)}${f.returnFare?' / 返程 '+localTime(f.returnFare.found_at):''}。税费、行李和实际可购价请在购票页复核。`));
 if(f.returnFare)detail.append(searchAction('单独核实去程 ↗',googleFlightLink(cities,f.origin,f.destination,f.date)));
 if(f.returnFare)detail.append(searchAction('单独核实返程 ↗',googleFlightLink(cities,f.destination,f.origin,f.returnFare.date)));
 const copy=element('button','复制行程','secondary');copy.type='button';copy.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(`${names([f.origin])} ${f.returnFare?'⇄':'→'} ${names([f.destination])}\n${f.date}${f.returnFare?' / '+f.returnFare.date:''}\n缓存报价 ¥${f.price}\n${a.href}`);copy.textContent='已复制';}catch{copy.textContent='复制失败，可直接打开链接';}});detail.append(copy);
 card.append(trip,booking,detail);return card;
}

let visibleCount = 8;
function routeText(a,b,c) {
 return names([a]) + (c.mode === 'round' ? ' ⇄ ' : ' → ') + names([b]);
}
function updateRouteFilter(routes,c) {
 const filter = $('match-route');
 const current = filter.value;
 const choices = routes.map(([a,b]) => [a+'-'+b,routeText(a,b,c)]);
 const next = JSON.stringify(choices);
 if (filter.dataset.choices !== next) {
  filter.replaceChildren(new Option('全部关注航线',''), ...choices.map(([value,label]) => new Option(label,value)));
  filter.value = choices.some(([value]) => value === current) ? current : '';
  filter.dataset.choices = next;
 }
}
function renderCoverage(routes,c,reference) {
 const coverage = element('details',undefined,'coverage-detail');
 const labels = {complete:'所选月份请求成功',partial:'部分月份或日期缺数据',uncovered:'所选范围还未采到',unknown:'暂无按航线的采集记录'};
 coverage.append(element('summary','查看每条航线的采集情况'));
 const list = element('ul');
 for (const [a,b] of routes) {
  const {status,missing} = routeCoverage(snapshot,c,a,b);
  const best = reference.find(f => f.origin === a && f.destination === b);
  const extra = missing.length ? ' · 缺 ' + missing.slice(0,4).join('、') + (missing.length > 4 ? ' 等月份' : '') : '';
  list.append(element('li',routeText(a,b,c)+' · '+labels[status]+extra+(best ? ' · 缓存最低 '+cny(best.price) : '')));
 }
 coverage.append(list);
 return coverage;
}
function renderManual(routes,c) {
 const manual=element('details',undefined,'manual-search');
 manual.append(element('summary','直接查票'));
 const d=c.depart_start<today()?today():c.depart_start,back=c.mode==='round'?dateAfter(d,c.min_stay):null;
 manual.append(element('p',`搜索日期 ${d}${back?' / '+back:''}，可在查询页更换日期。`));
 for(const [a,b] of routes) {
  manual.append(searchAction(routeText(a,b,c)+' ↗',googleFlightLink(cities,a,b,d,back)));
 }
 return manual;
}
function preview(){
 if(!ready)return;
 const c=draft(),changed=dirty(c);
 remember(c);
 $('watch-summary').textContent = (changed?'草稿预览 · ':'')+summarize(c);
 $('board-open').hidden=true;
 $('monitor-applied').textContent = dateFilterLabel(c);
 $('watch-state').textContent=`${saved.enabled?'后台监控开启':'后台监控暂停'} · ${saved.wechat_enabled?'微信开启':'微信关闭'}${changed?' · 有本机草稿':''}`;
 $('draft-state').textContent=changed?'本机草稿待同步':'已与云端规则一致';
 $('reset-policy').disabled=!changed;
 $('save-policy').disabled=!changed;
 const results = $('monitor-preview');
 results.replaceChildren();
 results.dataset.filterStart=c.depart_start;
 results.dataset.filterEnd=c.depart_end;
 try{check(c);}catch(e){
  $('monitor-feedback').textContent=e.message;
  $('date-preview-status').textContent='请补全条件后再查看';
  $('save-policy').disabled=true;
  return;
 }
 $('date-preview-status').textContent='浏览机票页同步使用此日期';
 const age=Date.now()-Date.parse(snapshot.updated_at);
 const stale = age > 24*3600000;
 $('watch-health').textContent=faresLoading?'正在读取票价…':snapshot.status==='error'?'票价读取失败':
  Number.isFinite(age)?`票价更新 ${localTime(snapshot.updated_at)}${stale?' · 快照超过 24 小时':''}`:'暂无票价快照';
 const routes = watchedRoutes(c).filter(([a,b])=>!blocked(c.mode==='back'?b:a,cities[c.mode==='back'?a:b]?.region));
 updateRouteFilter(routes,c);
 $('board-open').hidden=false;
 $('board-open').href='./?'+new URLSearchParams({mode:c.mode,start:c.depart_start,end:c.depart_end,lo:c.min_stay,hi:c.max_stay,area:'',
    direct:c.direct_only?'1':'0',home:c.homes.length===1?c.homes[0]:'',query:c.destinations.length===1?c.destinations[0]:'',group:'route'});
 const selectedRoute = $('match-route').value;
 const shownRoutes = routes.filter(([a,b]) => !selectedRoute || a+'-'+b === selectedRoute);
 const shown = f => !selectedRoute || f.origin+'-'+f.destination === selectedRoute;
 const rows = matchingTrips(snapshot.fares,c).filter(f => shown(f) && withinDateWindow(f.date,{start:c.depart_start,end:c.depart_end}));
 if ($('match-sort').value === 'date') rows.sort((a,b) => a.date.localeCompare(b.date));
 $('monitor-feedback').textContent = faresLoading ? '正在读取最新票价。' : snapshot.status === 'error' ?
  '暂时无法读取报价，请点击刷新。' : rows.length ? `${rows.length} 个出发选项${changed?' · 本机草稿预览':''}` : '当前条件下暂无达标报价';
 const reference = !faresLoading && snapshot.status !== 'error' ? matchingTrips(snapshot.fares,c,{ignoreBudget:true}).filter(shown) : [];
 if (rows.length) {
  results.append(...rows.slice(0,visibleCount).map(f => renderMatch(f)));
  if (rows.length > visibleCount) {
   const more = element('button',`再看 ${Math.min(rows.length-visibleCount,8)} 条`,'secondary more-matches');
   more.type='button';
   more.addEventListener('click',() => {
    const next = visibleCount;
    visibleCount += 8;
    preview();
    const card = results.querySelectorAll('.monitor-preview-row')[next];
    card?.querySelector('.match-book')?.focus({preventScroll:true});
    card?.scrollIntoView({block:'nearest'});
   });
   results.append(more);
  }
 } else if (!faresLoading && snapshot.status !== 'error') {
  const alternative = reference[0];
  const box = element('div',undefined,'empty-match');
  if (alternative) {
   const cap = Math.max(alternative.outbound_price || alternative.price,alternative.returnFare?.price || 0);
   box.append(element('h4','有票价参考，超出当前预算'),element('p',`同路线和日期最低 ${cny(alternative.price)} · 当前预算 ${cny(c.budget_cny)}${c.mode==='round'?' / 每程 '+cny(c.per_leg_budget_cny):''}`));
   const adjust = element('button','按参考预算预览','secondary');
   adjust.type='button';
   adjust.addEventListener('click',() => {
    $('monitor-budget').value = Math.ceil(alternative.price);
    $('monitor-leg-budget').value = Math.ceil(cap);
    preview();
   });
   box.append(adjust);
   results.append(box,renderMatch(alternative,true));
  } else {
   const coverage = shownRoutes.map(([a,b]) => routeCoverage(snapshot,c,a,b).status);
   const missing = coverage.some(status => status === 'partial' || status === 'uncovered');
   const message = missing ? '部分航线或月份尚未查到，请展开下方采集情况。' :
    coverage.every(status => status === 'complete') ? '已查过这些路线和日期，缓存里没有满足班型或停留条件的报价。' :
    '当前快照还没有这些条件下的报价。';
   box.append(element('p',message));
   results.append(box);
  }
 }
 if (!faresLoading && snapshot.status !== 'error') {
  results.append(renderCoverage(shownRoutes,c,reference));
 }
 results.append(renderManual(shownRoutes,c));
}

let lastReport;
async function loadAlertStatus() {
 try {
  lastReport=await json('./data/alerts.json?t='+Date.now(),8000);
 } catch {
  lastReport=null;
 }
 showAlertStatus();
}
function showAlertStatus(){
  const report=lastReport;
  const status=$('alert-status');
  $('oneway-status').hidden=true;
  if(!report){status.textContent='暂无后台推送记录';return;}
  if(report.snapshot_at&&snapshot.updated_at&&report.snapshot_at!==snapshot.updated_at){
    status.textContent='推送记录与票价批次不同，请稍后刷新';return;
  }
  const watches = $('oneway-status');
  watches.hidden = !report.one_way?.length;
  $('oneway-rules').replaceChildren(...(report.one_way || []).map(rule => {
   const watch=currentWatch(rule,snapshot,cities);
   const item = element('li');
   const result = watch.matches == null ? '等待查价' : watch.matches ? `当前 ${watch.matches} 个达标出发选项` : '当前暂无达标报价';
   const wechat = watch.wechat_items ? ` · 微信已受理 ${watch.wechat_items} 条` : '';
   item.append(element('strong', watch.name + (watch.priority ? ' · 优先推送' : '')), element('span',
    `单程 ≤ ${cny(watch.budget_cny)} · 未来 ${watch.days} 天 · ${watch.direct_only?'直飞':'可中转'} · 去程和返程分别提醒`),
    element('small',result+wechat));
   for(const kind of ['out','back']){
    const f=watch.lows?.[kind];
    if(!f)continue;
    const diff=f.price-watch.budget_cny;
    const a=element('a',names([f.origin])+' → '+names([f.destination])+' '+cny(f.price)+(diff>0?' · 超 '+cny(diff):' · 达标')+' ↗');
    a.href=lowLink(f)+(watch.direct_only?'&direct=1':'');
    item.append(a);
   }
   return item;
  }));
  const channel = report.channels?.wechat;
  status.textContent = '推送检查 '+localTime(report.checked_at)+' · '+alertLabel(report)+
   (channel?.daily_limit?' · 当日摘要 '+channel.digests_today+'/'+channel.daily_limit:'')+
   (channel?.repeated?' · '+channel.repeated+' 个选项未达重复提醒条件':'');
}
setInterval(()=>{if(!document.hidden&&lastReport)showAlertStatus();},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&lastReport)showAlertStatus();});

function showWorkspace(name){document.querySelector('.monitor-panel').hidden=name!=='monitor';$('explore-panel').hidden=name!=='explore';for(const n of ['monitor','explore']){$('tab-'+n).classList.toggle('active',n===name);$('tab-'+n).setAttribute('aria-pressed',String(n===name));}}
for(const name of ['monitor','explore'])$('tab-'+name).addEventListener('click',()=>showWorkspace(name));
const editor = $('watch-editor');
function openEditor(alerts=false) {
 showWorkspace('monitor');
 editor.open = true;
 const target = alerts ? editor.querySelector('.advanced-settings') : editor;
 if (alerts) target.open = true;
 target.querySelector('summary').focus({preventScroll:true});
 target.scrollIntoView({behavior:'smooth',block:'start'});
}
editor.addEventListener('toggle',()=> $('edit-watch').setAttribute('aria-expanded',String(editor.open)));
$('edit-watch').addEventListener('click',()=>openEditor());
$('edit-alerts').addEventListener('click',()=>openEditor(true));
document.querySelector('.settings-link').addEventListener('click',e=>{e.preventDefault();openEditor();});
for (const id of ['match-route','match-sort']) $(id).addEventListener('change',()=>{visibleCount=8;preview();});
$('destination-query').addEventListener('input',renderSuggestions);$('destination-query').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();const first=$('destination-suggestions').querySelector('button:not(:disabled)');if(first)first.click();}if(e.key==='Escape'){$('destination-query').value='';renderSuggestions();}});
$('clear-destinations').addEventListener('click',()=>{watched.clear();renderWatched();renderSuggestions();preview();});
$('reset-policy').addEventListener('click',()=>{fill(saved,true);$('destination-status').textContent='已恢复云端保存的关注列表和条件。';preview();});
$('monitor-form').addEventListener('submit',e=>{e.preventDefault();try{const c=draft();check(c);if(!dirty(c))return;const body='由候鸟机票雷达配置页面提交。仅仓库主人提交的配置会被自动应用。\n\n```json\n'+JSON.stringify(c,null,2)+'\n```';const url=`https://github.com/${repo}/issues/new?`+new URLSearchParams({title:'候鸟配置：更新监控规则',body});window.open(url,'_blank','noopener,noreferrer');$('draft-state').textContent='请在 GitHub 点击 Create 确认；提交后回来刷新。';}catch(e){$('draft-state').textContent=e.message;}});
$('monitor-mode').addEventListener('change',updateMode);
$('monitor-period').addEventListener('change',()=>{const v=$('monitor-period').value;if(v==='next-year'){const y=+today().slice(0,4)+1;$('monitor-start').value=`${y}-01-01`;$('monitor-end').value=`${y}-12-31`;}else if(v!=='custom'){$('monitor-start').value=today();$('monitor-end').value=dateAfter(today(),+v-1);}publishDates();});
for(const id of ['monitor-start','monitor-end']){for(const event of ['input','change'])$(id).addEventListener(event,()=>{$('monitor-period').value='custom';publishDates();preview();});}
$('apply-dates').addEventListener('click',()=>{publishDates();preview();$('match-heading').focus({preventScroll:true});$('match-heading').scrollIntoView({behavior:'smooth'});});
$('monitor-form').addEventListener('change',()=>{visibleCount=8;preview();});
let timer;
$('monitor-form').addEventListener('input',e=>{if(['destination-query','monitor-start','monitor-end'].includes(e.target.id))return;clearTimeout(timer);timer=setTimeout(preview,250);});
$('reload-policy').addEventListener('click',()=>{if(!routeConfig)location.reload();else{load();loadAlertStatus();if(!catalogReady)loadCatalog();}});
async function loadCatalog(){
 $('reload-destinations').hidden=true;
 try{const catalog=await json('./data/destinations.json?v=20261030b',30000,'force-cache');known=catalog.cities;cities={...known,...routeConfig.cities};catalogReady=true;$('destination-help').textContent=`支持 ${Object.keys(known).length.toLocaleString('zh-CN')} 个城市，可搜索中文、英文或机场代码。最多关注 12 个。`;renderWatched();renderSuggestions();preview();}
 catch{$('destination-help').textContent='完整城市目录暂未载入，现有关注仍可编辑。请重试后再搜索新城市。';$('reload-destinations').hidden=false;}
}
function publishDates(){dateState.set({start:$('monitor-start').value,end:$('monitor-end').value},'monitor');}
dateState.subscribe((range,source)=>{if(source==='monitor')return;$('monitor-start').value=range.start;$('monitor-end').value=range.end;$('monitor-period').value='custom';preview();});
fareData.subscribe(event=>{
 faresLoading=event.status==='loading';
 snapshot=event.status==='ready'?event.snapshot:{fares:[],status:event.status,updated_at:null};
 if(lastReport)showAlertStatus();
 preview();
});
async function loadFares(force=true){try{await fareData.load(force);}catch{}}
$('reload-destinations').addEventListener('click',loadCatalog);
try{
 const [config,deployed]=await Promise.all(['config','monitor'].map(n=>json(`./data/${n}.json?t=${Date.now()}`)));routeConfig=config;saved=deployed;
 known=Object.fromEntries(Object.entries(config.cities).map(([code,c])=>[code,{...c,en:c.name,airports:[]}]));cities={...known};
 for(const code of ['HGH','SHA']){const label=element('label'),input=document.createElement('input');input.type='checkbox';input.value=code;label.append(input,document.createTextNode(cities[code].name));$('monitor-homes').append(label);}
 for(const id of ['monitor-start','monitor-end'])$(id).max=dateAfter(today(),730);
 let initial=deployed,restored=false;try{const d=JSON.parse(localStorage.getItem(storageKey));if(d?.base===policySignature(deployed)){initial=d.policy;restored=true;$('destination-status').textContent='已恢复上次未同步的本机草稿。';}else localStorage.removeItem(storageKey);}catch{}
 fill(initial,restored&&!dateState.committed());ready=true;$('monitor-controls').disabled=false;$('saved-policy').textContent='上次部署保存的规则：'+summarize(deployed);preview();
 await Promise.allSettled([loadCatalog(),loadFares(false),load(false),loadAlertStatus()]);
}catch{$('saved-policy').textContent='基本配置读取失败，请点击刷新重试。';$('monitor-feedback').textContent='无法读取页面数据，请检查网络后重试。';}
