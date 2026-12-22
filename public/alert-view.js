import {defaults,search} from './search.js?v=1222c'
import {today,dateAfter} from './core.js'

// Keep the delivery record intact while aging out individual prices between runs.
export function currentWatch(watch,snapshot,cities,first=today(),now=Date.now()){
  const result={...watch,lows:{},matches:null}
  if(watch.matches==null||!watch.destinations?.length||!watch.homes?.length||!snapshot?.updated_at)return result
  const end=dateAfter(first,watch.days)
  const s={...defaults,area:'',days:'',start:first,end,direct:watch.direct_only}
  const {lists}=search(s,cities,snapshot.fares,first,now,false)
  const allowed=new Set(watch.destinations)
  const matches=new Set()
  for(const kind of ['out','back']){
    for(const f of lists[kind]){
      if(!allowed.has(f.dest)||!watch.homes.includes(kind==='out'?f.origin:f.destination))continue
      result.lows[kind]??=f
      if(f.price<=watch.budget_cny)matches.add([f.origin,f.destination,f.date].join('-'))
    }
  }
  result.matches=matches.size
  return result
}
export function alertLabel(report){
  const w=report.channels?.wechat
  const run={paused:'后台监控已暂停',unconfigured:'没有可用的推送渠道',no_snapshot:'本轮缺少票价快照',stale:'本轮快照已过期',checking:'推送检查未完成'}
  const result={accepted:'微信平台已受理 '+w?.count+' 条',already_seen:'没有新行程或足额降价',cooldown:'济州 7 天内仅提醒降价',no_match:'暂无达标报价',daily_limit:'今日摘要已达上限',failed:'微信发送失败'}
  return run[report.status]||result[w?.status]||(report.status==='failed'?'推送检查失败':'微信未启用')
}
export function lowLink(f){
  const out=['SHA','HGH'].includes(f.origin)
  return './?'+new URLSearchParams({home:out?f.origin:f.destination,query:out?f.destination:f.origin,
    mode:out?'out':'back',start:f.date,end:f.date,group:'all'})
}
