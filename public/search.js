import {dateAfter,dayDiff} from './core.js'

export const modes=['out','back','round']
export const defaults={mode:'out',home:'',area:'日本',query:'',days:'90',start:'',end:'',direct:false,
  mix:false,lo:'3',hi:'14',out:'',back:'',round:'',sort:'price',group:'city'}
export const isHome=c=>c==='HGH'||c==='SHA'
export const blocked=(home,region)=>home==='SHA'&&['韩国','香港'].includes(region)
export const aliases={OSA:['神户','关西','伊丹','Osaka'],TYO:['成田','羽田','Tokyo'],SEL:['仁川','金浦','Seoul'],SPK:['新千岁','Sapporo']}
export const keywords=(c,city)=>[city.name,c,city.en,...(city.airports||[]),...(aliases[c]||[])].join(' ').toUpperCase()

export function readSearch(params){
  const s={...defaults}
  for(const k of Object.keys(s)){
    if(!params.has(k)) continue
    const value=params.get(k).slice(0,60)
    s[k]=typeof s[k]==='boolean'?value==='1':value
  }
  if(!params.has('area')&&s.query)s.area=''
  if(params.has('start')||params.has('end'))s.days=''
  if(!modes.includes(s.mode))s.mode='out'
  if(!isHome(s.home))s.home=''
  if(!['','日本','韩国','香港'].includes(s.area))s.area=''
  if(!['city','day','route','all'].includes(s.group))s.group='city'
  if(!['price','date','fresh'].includes(s.sort))s.sort='price'
  return s
}

export function encodeSearch(s){
  const p=new URLSearchParams({mode:s.mode,area:s.area})
  for(const k of Object.keys(defaults)){
    if(s.days && ['start','end'].includes(k)) continue
    if(s[k]!==defaults[k])p.set(k,s[k]===true?'1':s[k])
  }
  return p.toString()
}
const iso=d=>/^\d{4}-\d\d-\d\d$/.test(d)&&Number.isFinite(Date.parse(d))&&dateAfter(d,0)===d
export function windowFor(s,first){
  if(s.days){
    if(!/^\d+$/.test(s.days)||+s.days<1||+s.days>365)throw Error('请填写 1–365 天，或选择起止日期。')
    return {start:first,end:dateAfter(first,+s.days-1)}
  }
  if(!iso(s.start)||!iso(s.end)||s.end<s.start)throw Error('请补全日期，结束日期不能早于开始日期。')
  if(s.end<first)throw Error('所选日期已过，请重新选择。')
  return {start:s.start<first?first:s.start,end:s.end}
}

export function compare(a,b){
  return a.total-b.total||a.changes-b.changes||b.found-a.found||a.date.localeCompare(b.date)
}
export function search(s,cities,fares,first,now,includeRound=true){
  const {start,end}=windowFor(s,first)
  const stayOK=[s.lo,s.hi].every(v=>/^\d+$/.test(v)&&+v>=1&&+v<=90)&&+s.lo<=+s.hi
  if(!stayOK&&s.mode==='round')throw Error('停留晚数须为 1–90，最多不能小于最少。')
  const q=s.query.trim().toUpperCase()
  const codes=new Set(Object.keys(cities).filter(c=>!isHome(c)&&!blocked(s.home,cities[c].region)&&
    (!s.area||cities[c].region===s.area)&&(!q||(Object.hasOwn(cities,q)?c===q:keywords(c,cities[c]).includes(q)))))
  const last=dateAfter(end,stayOK?+s.hi:0)
  const lists={out:[],back:[],round:[]},returns=new Map()
  for(const f of fares){
    const back=isHome(f.destination),dest=back?f.origin:f.destination,home=back?f.destination:f.origin
    const found=Date.parse(f.found_at)
    if(!isHome(home)||!codes.has(dest)||blocked(home,cities[dest].region)||!iso(f.date)||f.date<start||
      f.date>last||!(now-found>=0&&now-found<=48*3600000)||f.currency!=='CNY'||
      !Number.isFinite(f.price)||f.price<=0||!Number.isInteger(f.stops)||f.stops<0||s.direct&&f.stops!==0)continue
    if(back&&(!s.home||s.mix||home===s.home)){
      if(!returns.has(dest))returns.set(dest,[])
      returns.get(dest).push(f)
    }
    if(f.date<=end&&(!s.home||s.home===home))lists[back?'back':'out'].push({...f,dest,total:f.price,changes:f.stops,found})
  }
  if(includeRound&&stayOK)for(const a of lists.out)for(const b of returns.get(a.dest)||[]){
    if(!s.mix&&a.origin!==b.destination)continue
    const nights=dayDiff(a.date,b.date)
    if(nights>=+s.lo&&nights<=+s.hi)lists.round.push({...a,back:b,nights,
      total:Math.round((a.price+b.price)*100)/100,changes:a.stops+b.stops,found:Math.min(a.found,Date.parse(b.found_at))})
  }
  const visible={},months=new Map()
  for(const [mode,list] of Object.entries(lists)){
    list.sort(compare)
    const cap=+s[mode]||Infinity
    visible[mode]=list.filter(f=>f.total<=cap)
  }
  const rows=[],seen=new Set()
  for(const f of visible[s.mode]){
    const month=f.date.slice(0,7)
    if(!months.has(month))months.set(month,f)
    const key={city:f.dest,day:f.date,route:f.origin+f.destination+(f.back?.destination||'')}[s.group]
    if(key&&seen.has(key))continue
    seen.add(key)
    rows.push(f)
  }
  if(s.sort==='date')rows.sort((a,b)=>a.date.localeCompare(b.date)||compare(a,b))
  if(s.sort==='fresh')rows.sort((a,b)=>b.found-a.found||compare(a,b))
  return {rows,months,codes,start,end,lists,visible}
}
