import {today,dateAfter,dayDiff,googleFlightLink} from './core.js'
import {fareData} from './fare-data.js'
const $=id=>document.getElementById(id),val=id=>$(id).value,labels=['去程','返程','往返'],caps=['','','']
let mode=0,limit=20,cities={},snap,rows=[],status='正在读取快照…'
const home=c=>['HGH','SHA'].includes(c),name=c=>cities[c]?.name||c
const group=c=>[name(c),c,...(cities[c]?.airports||[]),...({OSA:['神户','关西','伊丹'],TYO:['成田','羽田'],SEL:['仁川','金浦'],SPK:['新千岁']}[c]||[])].join(' ').toUpperCase()
const el=(k,v,cls)=>{let e=document.createElement(k);e.textContent=v;if(cls)e.className=cls;return e}
function meta(f){const bits=[];bits.push(el('span',f.stops===0?'直飞':Number.isInteger(f.stops)?`${f.stops} 次中转`:'中转信息待核','tag '+(f.stops===0?'direct':Number.isInteger(f.stops)?'transfer':'unknown')));const mins=f.duration_minutes??f.duration??f.fly_duration;if(Number.isFinite(Number(mins))&&Number(mins)>0){const n=Number(mins);bits.push(el('span',`飞行约 ${Math.floor(n/60)}小时${n%60?`${n%60}分`:''}`,'tag'));}else bits.push(el('span','耗时待核','tag unknown'));if(f.flight_number)bits.push(el('span',f.flight_number,'tag'));if(f.airline)bits.push(el('span',f.airline,'tag'));if(f.departure_time&&f.arrival_time)bits.push(el('span',f.departure_time+' → '+f.arrival_time,'tag'));if(f.layovers?.length)bits.push(el('span','经 '+f.layovers.map(x=>x.name||x.id||'未知机场').join(' / '),'tag transfer'));bits.push(el('span',f.verification_status==='verified'?'已核实可售': '缓存参考价 · 未核价','tag cached'));return bits;}
function change(i){mode=i;$('budget').value=caps[i];render()}
function route(a){return name(a.origin)+' → '+name(a.destination)}
function link(f,label){let a=el('a',label+' ↗');a.href=f.source_url||googleFlightLink(cities,f.origin,f.destination,f.date);a.target='_blank';a.rel='noreferrer';return a}
function render(){
 limit=20;rows=[];$('results').replaceChildren();$('more').hidden=true;$('notice').textContent='';$('status').textContent=status
 $('stay').hidden=mode!==2;$('leaders').replaceChildren()
 const start=today(),n=+val('days'),low=+val('lo'),high=+val('hi'),q=val('query').trim().toUpperCase(),h=val('home'),area=val('area'),now=Date.now()
 for(let id of ['range','budgetBar'])for(let b of $(id).querySelectorAll('button'))b.setAttribute('aria-pressed',b.value===val(id==='range'?'days':'budget'))
 $('title').textContent=labels[mode]+' · '+(mode===2?'两程总价':'单程票价')
 $('missing').textContent='';$('coverage').textContent='查看采集范围'
 if(!n||!$('days').validity.valid){$('notice').textContent='请输入 1–365 的整数天数';return}
 let end=dateAfter(start,n-1),stayOK=Number.isInteger(low)&&Number.isInteger(high)&&low>0&&high>=low&&high<=90
 const returnEnd=dateAfter(end,stayOK?high:0)
 const codes=Object.keys(cities).filter(c=>!home(c)&&['韩国','日本','香港'].includes(cities[c].region)&&(!area||cities[c].region===area)&&(!q||group(c).includes(q)))
 const set=new Set(codes),lists=[[],[],[]],returns=new Map()
 for(const f of snap?.fares||[]){
  const age=now-Date.parse(f.found_at),back=home(f.destination),dest=back?f.origin:f.destination,dom=back?f.destination:f.origin
  if(!home(dom)||!set.has(dest)||!(age>=0&&age<=172800000)||f.date<start||f.currency!=='CNY'||!Number.isFinite(f.price)||f.price<=0||$('direct').checked&&f.stops!==0)continue
  if(back&&f.date<=returnEnd&&($('mix').checked||!h||dom===h)){if(!returns.has(dest))returns.set(dest,[]);returns.get(dest).push(f)}
  if(f.date<=end&&(!h||dom===h))lists[+back].push({...f,dest,total:f.price})
 }
 if(stayOK)for(const a of lists[0])for(const b of returns.get(a.dest)||[]){
  if(!$('mix').checked&&b.destination!==a.origin||b.date<=a.date)continue
  let nights=dayDiff(a.date,b.date)
  if(nights>=low&&nights<=high)lists[2].push({...a,back:b,nights,total:Math.round((a.price+b.price)*100)/100})
 }
 for(let [i,list] of lists.entries()){
  list.sort((a,b)=>a.total-b.total||a.date.localeCompare(b.date)||a.stops-b.stops)
  let a=list[0],b=el('button',labels[i]+' · 最低参考')
  b.append(el('strong',a?'¥'+a.total:'—'),el('small',a?a.date.slice(5)+(a.back?' 至 '+a.back.date.slice(5):''):'暂无匹配样本'),el('small',a?route(a)+(a.back?' → '+name(a.back.destination):''):''))
  b.setAttribute('aria-pressed',i===mode);b.onclick=()=>change(i);$('leaders').append(b)
 }
 if(!snap)return
 if(mode===2&&!stayOK){$('notice').textContent='停留范围应在 1–90 晚，最多不能小于最少。';return}
 if(!$('budget').validity.valid){$('notice').textContent='请填写正整数预算，或留空不限。';return}
 let list=lists[mode],found=new Set(list.map(a=>a.dest)),cap=+val('budget')||Infinity,seen=new Set()
 $('coverage').textContent='当前方向有样本 '+found.size+' / '+codes.length+' 个境外城市组 · 查看机场范围'
 $('missing').textContent=codes.map(c=>name(c)+' '+(cities[c].airports||[c]).join('/')+(found.has(c)?' ✓':' 未核实')).join('　')
 for(let a of list){
  if(a.total>cap)break
  const k=[a.dest,a.date][ $('group').selectedIndex ]
  if(k&&seen.has(k))continue
  seen.add(k);rows.push(a)
 }
 if($('sort').selectedIndex)rows.sort((a,b)=>a.date.localeCompare(b.date)||a.total-b.total)
 $('status').textContent=start+' 至 '+end+' · '+rows.length+' 条 · '+status+' · '+(snap?.successful_queries??'—')+'/'+(snap?.query_count??'—')+' 个航线/月查询成功 · '+(snap?.failed_queries??snap?.errors?.length??0)+' 个失败'+(snap?.sources?' · 数据源：'+Object.entries(snap.sources).map(([k,v])=>k+' '+v.status+'('+v.queries+')').join(' / '):'')
 if(!rows.length)$('notice').textContent=list.length?'最低参考 ¥'+list[0].total+'，超预算 ¥'+(list[0].total-cap).toFixed(2)+'。点击「不限」查看。':'该范围暂无匹配样本，不代表无票。'
 draw()
}
function draw(){
 let root=$('results');root.replaceChildren()
 for(let a of rows.slice(0,limit)){
  let card=el('article',''),left=el('div',''),right=el('div','')
  left.append(el('b',a.date+(a.back?' 至 '+a.back.date+' · '+a.nights+' 晚':'')))
  for(let f of a.back?[a,a.back]:[a]){
   left.append(el('div',route(f)+(a.back?' · ¥'+f.price:'')));const tags=el('div','');for(const t of meta(f))tags.append(t);left.append(tags,el('small','数据源：'+(f.source||'未记录')+' · 供应商发现：'+new Date(f.found_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+' · 本系统采集：'+(f.collected_at?new Date(f.collected_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'旧数据未记录')),el('small','航班：'+(f.flight_number||'供应商未提供')+' · 航司：'+(f.airline||'未提供')+' · 税费：'+(f.taxes_status==='itemized'?'已拆分':'未拆分/待核')+' · 行李：'+(f.baggage_allowance||'供应商未提供')+' · 核价状态：'+(f.verification_status==='verified'?'已核实':'缓存待核价')))
  }
  right.append(el('strong','¥'+a.total),link(a,a.back?'查去程':'核价'));if(a.back)right.append(link(a.back,'查返程'))
  card.append(left,right);root.append(card)
 }
 $('more').hidden=limit>=rows.length
}
$('more').onclick=()=>{limit+=20;draw()}
for(let id of ['days','home','area','query','direct','budget','group','sort','lo','hi','mix'])$(id).oninput=()=>{caps[mode]=val('budget');render()}
for(let id of ['range','budgetBar'])for(let b of $(id).querySelectorAll('button'))b.onclick=()=>{let f=$(id==='range'?'days':'budget');f.value=b.value;f.oninput()}
$('reset').onclick=()=>{for(let id of ['home','area','group','sort'])$(id).selectedIndex=0;$('query').value='';$('direct').checked=$('mix').checked=false;$('days').value=30;$('lo').value=3;$('hi').value=14;caps.fill('');change(0)}
async function load(){
 $('refresh').disabled=true;snap=null;status='正在读取快照…';render()
 try{
 const [cfg,s]=await Promise.all([fetch('./data/config.json',{cache:'no-store'}).then(r=>r.json()),fareData.load(true)])
 cities=cfg.cities;snap=s
 $('places').replaceChildren(...Object.keys(cities).filter(c=>!home(c)).map(c=>new Option(group(c),name(c))))
 status=s.updated_at?(s.status==='partial'?'部分采集失败 · ':'采集状态正常 · ')+'北京时间 '+new Date(s.updated_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+' 更新':'尚无有效快照'
 }catch{status='快照读取失败，请刷新重试。'}
 finally{$('refresh').disabled=false;render()}
}
$('refresh').onclick=load;load()
