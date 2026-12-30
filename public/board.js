import {today,dateAfter,googleFlightLink} from './core.js'
import {fareData} from './fare-data.js'
import {defaults,readSearch,encodeSearch,search,windowFor,modes,blocked,isHome,keywords} from './search.js?v=1222c'
import {alertLabel,lowLink,currentWatch} from './alert-view.js?v=1222c'

const $=id=>document.getElementById(id)
const labels={out:'去程',back:'返程',round:'往返'}
const storeKey='fare-board-v3'
const params=new URLSearchParams(location.search)
let saved=''
try{saved=localStorage.getItem(storeKey)||''}catch{}
let linked=[...params.keys()].some(k=>Object.hasOwn(defaults,k))
let s=readSearch(linked?params:new URLSearchParams(saved))
let cities={},snap,report,view,limit=20,restore,loading=false,error='',day=today()
const name=c=>cities[c]?.name||c
const price=v=>'¥'+Number(v.toFixed(2))
const when=t=>new Date(t).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
const weekday=date=>'周'+'日一二三四五六'[new Date(date+'T00:00:00Z').getUTCDay()]
const stop=f=>f.stops?f.stops+' 次中转':'直飞'
const route=f=>name(f.origin)+(f.back?.destination===f.origin?' ⇄ ':' → ')+name(f.destination)+(f.back&&f.back.destination!==f.origin?' → '+name(f.back.destination):'')
function el(tag,text,cls){
  const node=document.createElement(tag)
  if(text!=null)node.textContent=text
  if(cls)node.className=cls
  return node
}
function button(label,fn,cls){
  const b=el('button',label,cls)
  b.onclick=fn
  return b
}
function google(f,label,back){
  const a=el('a',label+' ↗','verify')
  a.href=googleFlightLink(cities,f.origin,f.destination,f.date,back?.date)
  a.target='_blank'
  a.rel='noreferrer'
  return a
}
function setMode(mode){
  s.mode=mode
  $('stay').hidden=mode!=='round'
  $('budget').value=s[mode]
  const presets=mode==='round'?['',800,1000,1500,1600,2000]:['',300,500,700,800,1000,1500]
  $('budgetBar').replaceChildren(...presets.map(v=>{
    const b=button(v||'不限',()=>{s[mode]=$('budget').value=String(v);render()})
    b.value=v
    return b
  }))
}
function updateDates(){
  if(s.days){
    try{Object.assign(s,windowFor(s,today()))}catch{s.start=s.end=''}
  }
  for(const id of ['days','start','end'])$(id).value=s[id]
}
function places(){
  for(const opt of $('area').options)opt.disabled=blocked(s.home,opt.value)
  $('places').replaceChildren(...Object.entries(cities)
    .filter(([c,v])=>!isHome(c)&&!blocked(s.home,v.region)&&(!s.area||v.region===s.area))
    .map(([c,v])=>new Option(keywords(c,v),v.name)))
}
function setup(){
  for(const id of ['home','query','area','lo','hi','group','sort'])$(id).value=s[id]
  for(const id of ['mix','direct'])$(id).checked=s[id]
  updateDates()
  setMode(s.mode)
  places()
}
function showLeaders(){
  $('leaders').replaceChildren(...modes.map((mode,i)=>{
    const a=view?.visible[mode][0],cap=s[mode]
    const b=button('',()=>{setMode(mode);render();$('leaders').children[i].focus({preventScroll:true})})
    b.setAttribute('aria-pressed',String(mode===s.mode))
    b.append(el('span',labels[mode]+(mode==='round'?'合计':'单程')),el('strong',a?price(a.total):'—'))
    b.append(el('small',a?route(a):view?.lists[mode].length?'超出预算':loading?'加载中':'暂无匹配报价'),
      el('small',a?a.date.slice(5)+(a.back?' 至 '+a.back.date.slice(5):' '+weekday(a.date)):cap?'上限 ¥'+cap:''))
    return b
  }))
}
function showMonths(){
  const months=view.months
  $('months').hidden=months.size<2&&!restore
  $('undo').hidden=!restore
  const best=view.visible[s.mode][0]?.total
  $('strip').replaceChildren(...[...months.keys()].sort().map(key=>{
    const f=months.get(key)
    const b=button(key.slice(2,4)+'年'+Number(key.slice(5))+'月',()=>{
      restore={days:s.days,start:s.start,end:s.end}
      const first=key+'-01',next=dateAfter(first,31).slice(0,7)+'-01',last=dateAfter(next,-1)
      s.days=''
      s.start=first>view.start?first:view.start
      s.end=last<view.end?last:view.end
      updateDates()
      render()
    },f.total===best?'best':'')
    b.append(el('b',price(f.total)))
    return b
  }))
}
function showCoverage(){
  const sources=snap?.sources||{},main=sources.travelpayouts
  const labels={not_configured:'未配置',disabled_config:'已暂停',quota_reserved:'保留额度，未查',quota_unavailable:'额度不明，未查',ok:'查询完成',partial:'部分失败',no_results:'已查，无候选',failed:'失败'}
  const checks={candidate_unverified:'有候选，待最终核价',checked_no_candidates:'已查，无有效候选',failed:'查询失败',not_checked:'未查'}
  const lines=Object.entries(sources).flatMap(([k,v])=>[
    el('p',k+' · '+(v.queries||0)+' 次请求 / '+(v.failed||0)+' 次失败 · '+(labels[v.status]||v.status||'状态未知')),
    ...(v.checks||[]).map(c=>el('p',c.origin+' → '+c.destination+' · '+c.date+(c.kind==='calendar_discovery'?' · 日历范围':'')+' · '+(checks[c.status]||c.status)))
  ])
  $('health').replaceChildren()
  $('missing').replaceChildren(...lines)
  $('coverage').textContent='查看数据源与机场'
  if(!snap?.updated_at)return
  $('health').append(el('p',snap.route_count+' 条单向航线 · '+(main?.successful??snap.successful_queries)+' / '+snap.query_count+' 次月历查询成功'),
    el('small',snap.coverage_start+' 至 '+snap.coverage_end+' · 各航线覆盖可能不同'))
  if(snap.status==='partial')$('health').append(el('small',snap.failed_queries?'部分月份未采集成功':'部分补充来源缺数据'))
  const calendar=(snap.calendar_candidates||[]).filter(c=>c.date>=new Date().toISOString().slice(0,10)&&Date.now()-Date.parse(c.found_at)>=0&&Date.now()-Date.parse(c.found_at)<=48*3600*1000)
  if(calendar.length){
    $('missing').append(el('b','日历发现价（待核实；不参与具体航班提醒）'))
    for(const c of [...calendar].sort((a,b)=>a.price-b.price).slice(0,12))
      $('missing').append(el('p',c.origin+' → '+c.destination+' · '+c.date+' · '+price(c.price)+' · '+c.source_id))
  }
  if(!view)return
  const found=new Set(view.lists[s.mode].map(f=>f.dest))
  $('coverage').textContent='有报价 '+found.size+' / '+view.codes.size+' 个城市组 · 明细'
  for(const code of view.codes)$('missing').append(el('p',(found.has(code)?'✓ ':'— ')+name(code)+' '+(cities[code].airports||[code]).join(' / ')))
}
function showAlerts(){
  const root=$('alert')
  root.replaceChildren()
  $('watches').replaceChildren()
  if(!report){root.textContent=loading?'正在读取…':'暂未读取到推送记录';return}
  if(report.snapshot_at&&report.snapshot_at!==snap?.updated_at){root.textContent='推送记录与票价批次不同，请稍后刷新';return}
  const w=report.channels?.wechat
  root.append(el('b',alertLabel(report)),el('small',when(report.checked_at)+' 检查'+(w?.daily_limit?' · 当日摘要 '+w.digests_today+'/'+w.daily_limit:'')))
  if(w?.repeated)root.append(el('small',w.repeated+' 个选项已提醒且未达降价幅度'))
  for(const rule of report.one_way||[]){
    const watch=currentWatch(rule,snap,cities)
    const card=el('div',null,'watch')
    card.append(el('b',watch.name),el('span',watch.matches==null?'待查':watch.matches+' 个达标'))
    card.append(el('small','单程 ≤ ¥'+watch.budget_cny+' · '+watch.days+' 天'+(watch.priority?' · 优先提醒':'')+(watch.direct_only?' · 直飞':'')))
    for(const dir of ['out','back']){
      const f=watch.lows?.[dir]
      if(!f)continue
      const diff=f.price-watch.budget_cny
      const a=el('a',route(f)+' '+price(f.price)+' ↗')
      a.href=lowLink(f)+(watch.direct_only?'&direct=1':'')
      a.title=f.date+' '+stop(f)
      a.append(el('small',diff>0?'超 '+price(diff):'达标',diff>0?'':'good'))
      card.append(a)
    }
    $('watches').append(card)
  }
}
function details(f){
  const block=el('div',null,'detail')
  const mins=f.duration_minutes??f.duration??f.fly_duration
  const extra=[f.airline,f.flight_number,f.departure_time&&f.arrival_time?f.departure_time+' → '+f.arrival_time:'',
    mins>0?Math.floor(mins/60)+'小时'+mins%60+'分':'',f.layovers?.length?'经 '+f.layovers.map(x=>x.name||x.id).join(' / '):'',
    f.baggage_allowance,f.taxes_status==='itemized'?'税费已拆分':''].filter(Boolean)
  block.append(el('b',name(f.origin)+' → '+name(f.destination)+' · '+price(f.price)+' · '+stop(f)),
    el('small',f.source||'来源未标注'),el('small','发现 '+when(f.found_at)+(f.collected_at?' · 采集 '+when(f.collected_at):'')+'（北京时间）'))
  if(extra.length)block.append(el('small',extra.join(' · ')))
  if(f.previous_price&&snap.compared_at)block.append(el('small',when(snap.compared_at)+' 同来源、同日同中转次数最低 '+price(f.previous_price)))
  return block
}
function resultCard(f){
  const trip=el('article'),left=el('div'),right=el('div',null,'cost')
  trip.dataset.date=f.date
  const dates=f.date+' '+weekday(f.date)+(f.back?' → '+f.back.date+' '+weekday(f.back.date)+' · '+f.nights+' 晚':'')
  left.append(el('h3',route(f)),el('div',dates,'dates'))
  left.append(el('span',f.back?(f.changes?stop(f)+' / '+stop(f.back):'双程直飞'):stop(f),f.changes?'tag':'tag good'))
  const age=Math.floor((Date.now()-f.found)/3600000)
  left.append(el('span',(age?age+' 小时前':'1 小时内')+'发现','age'))
  if(f.back)left.append(el('small','去 '+price(f.price)+' + 回 '+price(f.back.price)))
  const money=el('strong',price(f.total))
  right.append(money)
  if(f.previous_price&&(!f.back||f.back.previous_price)){
    const change=Math.round((f.total-f.previous_price-(f.back?.previous_price||0))*100)/100
    if(change)right.append(el('small',(change>0?'较上次涨 ':'较上次降 ')+price(Math.abs(change)),change<0?'good':''))
  }
  if(f.back&&f.origin!==f.back.destination)right.append(google(f,'查去程'),google(f.back,'查返程'))
  else right.append(google(f,f.back?'查往返':'去核价',f.back))
  const detail=el('details')
  detail.append(el('summary','报价详情'+(f.back?'与分程核价':'')),details(f))
  if(f.back)detail.append(details(f.back),google(f,'查去程'),google(f.back,'查返程'))
  detail.append(el('small','缓存参考价，请核对实际机场、库存、税费和行李。'))
  trip.append(left,right,detail)
  return trip
}
function draw(){
  $('results').replaceChildren(...view.rows.slice(0,limit).map(resultCard))
  $('more').hidden=limit>=view.rows.length
  $('more').textContent='再看 '+Math.min(20,view.rows.length-limit)+' 条'
}
function render(){
  view=null
  limit=20
  for(const id of ['status','notice','results','count','strip'])$(id).replaceChildren()
  $('more').hidden=$('months').hidden=true
  $('title').textContent=labels[s.mode]+(s.mode==='round'?'总价':'单程')+'排行'
  for(const id of ['range','budgetBar'])for(const b of $(id).children)b.setAttribute('aria-pressed',String(b.value===s[id==='range'?'days':s.mode]))
  try{
    if(error)throw Error(error)
    if(loading||!snap)return

    if(!$('budget').validity.valid)throw Error('预算请填 1–99999 的整数，留空不限。')
    if(blocked(s.home,s.area))throw Error('上海仅监控日本及其他自选地区，香港和韩国请切换为杭州。')
    if(!s.days&&(!$('start').value||!$('end').value))throw Error('请补全起止日期。')
    view=search(s,cities,snap.fares,today(),Date.now())
    if(!linked)try{localStorage.setItem(storeKey,encodeSearch(s))}catch{}
    const {rows,start,end,lists}=view
    $('status').textContent=start+' 至 '+end+' · '+(s.home?name(s.home):s.area==='韩国'||s.area==='香港'?'杭州':'杭沪')+' · '+(s.area||'全部地区')+' · '+(s[s.mode]?'上限 ¥'+s[s.mode]:'预算不限')
    $('count').textContent=rows.length+' 条'
    if(!rows.length){
      const a=lists[s.mode][0]
      const note=$('notice')
      note.textContent=a?'最低参考 '+price(a.total)+'，超预算 '+price(a.total-s[s.mode])+'。':!view.codes.size?'没有匹配的城市组，请检查地区或机场代码。':'这段时间暂无符合条件的缓存报价，不代表无票。'
      if(a)note.append(button('放宽预算',()=>{s[s.mode]=$('budget').value='';render()}))
      else if(s.query||s.direct)note.append(button('清除关键词和直飞限制',()=>{s.query='';s.direct=false;setup();render()}))
      else if(s.days!=='365')note.append(button('查看未来一年',()=>{s.days='365';restore=null;updateDates();render()}))
    }
    if(!snap.updated_at||(!rows.length&&!lists[s.mode].length)){
      if(!snap.updated_at)$('notice').textContent='暂无票价快照，可在下方手动查询。'
      const manual=el('details',null,'manual')
      manual.append(el('summary','直接查 '+start+' 出发的航班'))
      for(const c of view.codes)for(const home of s.home?[s.home]:['HGH','SHA']){
        if(blocked(home,cities[c].region))continue
        const [origin,destination]=s.mode==='back'?[c,home]:[home,c]
        const back=s.mode==='round'?{date:dateAfter(start,+s.lo)}:null
        manual.append(google({origin,destination,date:start},name(origin)+(back?' ⇄ ':' → ')+name(destination)+(back?' · '+s.lo+' 晚':''),back))
      }
      if(manual.children.length>1)$('notice').append(manual)
    }
    showMonths()
    draw()
  }catch(e){$('notice').textContent=e.message}
  finally{showLeaders();showCoverage();$('share').disabled=!view}
}
$('more').onclick=()=>{limit+=20;draw()}
$('undo').onclick=()=>{Object.assign(s,restore);restore=null;updateDates();render()}
$('reset').onclick=()=>{s={...defaults};restore=null;setup();render()}
$('share').onclick=async()=>{
  const url=new URL('./',location.href)
  url.search=encodeSearch({...s,days:'',start:view.start,end:view.end})
  try{await navigator.clipboard.writeText(url.href);$('share').textContent='已复制';setTimeout(()=>$('share').textContent='复制筛选链接',1800)}
  catch{window.prompt('复制以下链接',url.href)}
}
for(const b of $('range').children)b.onclick=()=>{s.days=b.value;restore=null;updateDates();render()}
for(const id of ['days','start','end','home','area','query','direct','budget','group','sort','lo','hi','mix']){
  $(id).oninput=()=>{
    s[id==='budget'?s.mode:id]=$(id).type==='checkbox'?$(id).checked:$(id).value
    if(['days','start','end'].includes(id)){
      restore=null
      if(id==='days'){
        if(!s.days)s.start=s.end=''
        updateDates()
      }else{s.days=$('days').value=''}
    }
    if(id==='home'||id==='area'){
      if(blocked(s.home,s.area))s.area=$('area').value='日本'
      if(id==='area')s.query=$('query').value=''
      places()
    }
    render()
  }
  if(['start','end','home','area','group','sort'].includes(id))$(id).onchange=$(id).oninput
}
async function load(){
  if(loading)return
  $('refresh').disabled=loading=true
  day=today()
  updateDates()
  snap=report=null
  error=''
  $('fresh').textContent='正在读取最新报价…'
  render()
  showAlerts()
  const data=async key=>{
    const r=await fetch('./data/'+key+'.json?t='+Date.now(),{cache:'no-store',signal:AbortSignal.timeout(20000)})
    if(!r.ok)throw Error()
    return r.json()
  }
  const alerts=data('alerts').catch(()=>null)
  last=Date.now()
  try{
    const [cfg,snapshot]=await Promise.all([data('config'),fareData.load(true)])
    snap=snapshot
    cities=cfg.cities
    places()
    $('fresh').textContent=snap.updated_at?'北京时间 '+when(snap.updated_at)+' 更新 · '+(Date.now()-Date.parse(snap.updated_at)>86400000?'快照超过 24 小时':'缓存参考价'):'暂无快照'
  }catch{error='读取报价失败，请检查网络后重试。';$('fresh').textContent='更新失败'}
  finally{
    loading=false
    render()
    report=await alerts
    showAlerts()
    $('refresh').disabled=false
  }
}
$('refresh').onclick=load
let last=Date.now()
setInterval(()=>{
  if(document.hidden||loading)return
  checkFreshness()
},60000)
function checkFreshness(){
  if(loading)return
  if(day!==today()||Date.now()-last>=900000){load();return}
  if(snap?.fares.some(f=>Date.parse(f.found_at)+172800000>=lastCheck&&Date.parse(f.found_at)+172800000<Date.now())){
    const expanded=limit
    render()
    if(view&&expanded>20){limit=expanded;draw()}
    showAlerts()
  }
  lastCheck=Date.now()
}
let lastCheck=Date.now()
document.addEventListener('visibilitychange',()=>{if(!document.hidden)checkFreshness()})
// Opening a message must not replace the user’s usual search. Editing it starts a new search.
function leaveLink(event){
  if(!linked||event.type==='click'&&!event.target.closest('#range button,#leaders button,#budgetBar button,#strip button,#notice button,#reset,#undo'))return
  linked=false
  history.replaceState(null,'',location.pathname)
}
document.querySelector('main').addEventListener('input',leaveLink,true)
document.querySelector('main').addEventListener('click',leaveLink,true)
setup()
load()
