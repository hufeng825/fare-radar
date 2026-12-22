import test from 'node:test'
import assert from 'node:assert/strict'
import {defaults,search,readSearch,encodeSearch,windowFor} from '../public/search.js'
import {lowLink,alertLabel} from '../public/alert-view.js'

const first='2026-12-22',now=Date.parse(first+'T04:00Z')
const cities={HGH:{},SHA:{},OSA:{region:'日本',name:'大阪',airports:['KIX']},SEL:{region:'韩国'},HKG:{region:'香港'}}
const fare=(origin,destination,date,price)=>({origin,destination,date,price,currency:'CNY',stops:0,found_at:first+'T03:00Z'})
const out=fare('SHA','OSA','2027-01-31',480)
const back=fare('OSA','SHA','2027-02-04',520)
const mixed={...back,destination:'HGH',price:100}
const run=(change={},rows=[out,back,mixed])=>search({...defaults,...change},cities,rows,first,now)
test('window and budget apply to cards, months and rows together',()=>{
 const custom={days:'',start:out.date,end:out.date,query:'KIX',mode:'round',round:'1000'}
 const v=run(custom)
 assert.equal(v.visible.back.length,0)
 assert.equal(v.rows[0].total,1000)
 assert.equal(v.months.get('2027-01').back.date,back.date)
 assert.equal(run({...custom,mix:true}).rows[0].total,580)
 assert.equal(run({...custom,round:'999'}).months.size,0)
 assert.equal(run({...custom,round:'999'}).visible.round.length,0)
 assert.throws(()=>run({...custom,start:back.date}))
 assert.throws(()=>run({...custom,end:''}))
 assert.throws(()=>run({...custom,lo:'15'}))
 assert.deepEqual(windowFor({days:'1'},first),{start:first,end:first})
})
test('alerts and saved links retain exact direction, dates and price settings',()=>{
 const linked=readSearch(new URL(lowLink(mixed),'https://example.com').searchParams)
 assert.equal(run(linked).rows[0].price,100)
 const s={...linked,direct:true,back:'500',sort:'fresh'}
 assert.deepEqual(readSearch(new URLSearchParams(encodeSearch(s))),s)
 assert.match(alertLabel({channels:{wechat:{status:'cooldown'}}}),/济州/)
})
test('excludes Shanghai in either direction for Korea and HK, filters invalid and expired samples',()=>{
 const fares=[out,{...out,price:-5},{...out,stops:null},{...out,found_at:'2026-12-20T03:59Z'},
   {...out,found_at:'2026-12-22T04:01Z'},{...out,currency:'USD'}]
 for(const code of ['HKG','SEL'])fares.push(fare('SHA',code,out.date,5),fare(code,'SHA',out.date,10))
 const v=run({area:'',group:'all'},fares)
 assert.equal(v.lists.out.length,1)
 assert.equal(v.lists.back.length,0)
})
