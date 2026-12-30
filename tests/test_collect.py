import importlib.util
from pathlib import Path
import datetime as dt
import unittest
spec=importlib.util.spec_from_file_location('collect',Path(__file__).parents[1]/'scripts/collect.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class NormalizeTests(unittest.TestCase):
 def test_valid_and_invalid_provider_rows(self):
  row=dict(origin='HGH',destination='OSA',depart_date='2026-11-01',value=388,found_at='2026-10-26T00:00:00Z',number_of_changes=0,actual=True)
  f=lambda r:module.normalize(r,'HGH','OSA',dt.date(2026,10,26),dt.date(2027,1,1))
  self.assertEqual(f(row)['currency'],'CNY')
  for change in [dict(value=-1),dict(value=float('nan')),dict(return_date='2026-11-10'),dict(actual=False),dict(origin='SHA'),dict(found_at='bad')]:
   self.assertIsNone(f(dict(row,**change)))

 def test_stale_and_premium_quotes_cannot_hide_fresh_economy_quote(self):
  start=dt.date(2026,12,12)
  now=dt.datetime(2026,12,12,9,tzinfo=dt.timezone.utc)
  base=dict(origin='HGH',destination='OSA',depart_date='2027-01-01',found_at=now.isoformat(),number_of_changes=0,actual=True)
  rows=[
   dict(base,value=200,trip_class=1),
   dict(base,value=250,found_at=(now-dt.timedelta(hours=49)).isoformat()),
   dict(base,value=300,found_at=(now+dt.timedelta(hours=1)).isoformat()),
   dict(base,value=500,found_at=(now-dt.timedelta(hours=5)).isoformat()),
   dict(base,value=500)
  ]
  fares=[module.normalize(row,'HGH','OSA',start,dt.date(2027,1,30),now) for row in rows]
  self.assertEqual(module.latest_prices(f for f in fares if f),[fares[-1]])

 def test_latest_prices_keeps_independent_provider_quotes(self):
  base=dict(origin='HGH',destination='KIX',date='2027-01-10',stops=0,found_at='2026-12-19T00:00:00+00:00')
  rows=[dict(base,price=300,source_id='travelpayouts_month_matrix'),dict(base,price=320,source_id='serpapi_google_flights')]
  result=module.latest_prices(rows)
  self.assertEqual({x['source_id'] for x in result},{'travelpayouts_month_matrix','serpapi_google_flights'})

 def test_roundtrip_extends_return_direction_by_stay_and_keeps_other_routes_at_baseline(self):
  base=dt.date(2027,6,10)
  policy=dict(enabled=True, depart_end='2027-12-31', max_stay=14, mode='round', homes=['HGH'], destinations=['OSA'])
  routes=[['HGH','OSA'],['OSA','HGH'],['HGH','CJU']]
  self.assertEqual(module.route_ends(routes,policy,dt.date(2026,12,12),base),{
   ('HGH','OSA'):dt.date(2027,12,31),('OSA','HGH'):dt.date(2028,1,14),('HGH','CJU'):base
  })

 def test_serpapi_weights_and_balances_directions(self):
  from collections import Counter
  cities={'HGH':{'region':'中国'},'SHA':{'region':'中国'},'OSA':{'region':'日本'},
          'CJU':{'region':'韩国'},'SEL':{'region':'韩国'},'HKG':{'region':'香港'}}
  now=dt.datetime.fromtimestamp(6*3600*10*100,dt.timezone.utc)
  date=(now.date()+dt.timedelta(days=25)).isoformat()
  rows=[dict(origin=a,destination=b,date=date,price=p,source_id='travelpayouts_month_matrix')
        for a,b,p in [('HGH','CJU',200),('CJU','SHA',300),('HGH','OSA',500),('OSA','SHA',700),
                      ('HGH','HKG',400),('HKG','SHA',550),('HGH','SEL',450)]]
  def classify(a,b):
   home, target, direction = (a,b,'out') if a in ('SHA','HGH') else (b,a,'back')
   return (home,cities[target]['region']),direction
  expected={('SHA','日本'):9,('HGH','日本'):5,('HGH','韩国'):3,('HGH','香港'):3}
  for offers in (rows,[]):
   counts=Counter()
   for n in range(20):
    selection=module.serpapi_candidates(offers,cities,now+dt.timedelta(hours=6*n),2)
    self.assertEqual(len(selection),2)
    self.assertEqual(len(set(selection)),2)
    self.assertEqual(sum(a in ('HGH','SHA') for a,b,d in selection),1)
    for a,b,d in selection:
     family,direction=classify(a,b)
     counts[family,direction]+=1
     self.assertTrue(family in expected)
   for family,n in expected.items():
    self.assertEqual(counts[family,'out'],n)
    self.assertEqual(counts[family,'back'],n)
   single=Counter(classify(a,b)[0] for n in range(20)
                  for a,b,d in module.serpapi_candidates(offers,cities,now+dt.timedelta(hours=6*n),1,slots_per_run=1))
   self.assertEqual(single,expected)
  all_rows=[module.serpapi_candidates(rows,cities,now+dt.timedelta(hours=6*n),2) for n in range(20)]
  self.assertLessEqual(sum('CJU' in (a,b) for selected in all_rows for a,b,_ in selected),1)

 def test_serpapi_limit_is_explicit_and_cannot_exceed_cap(self):
  self.assertEqual([module.serpapi_limit(v) for v in ('0','1','2','40','bad','-1')],[0,1,2,2,0,0])

 def test_serpapi_reserves_quota_and_stops_on_rate_limit(self):
  from unittest.mock import patch
  now=dt.datetime(2026,12,20,0,tzinfo=dt.timezone.utc)
  with patch.object(module,'serpapi_remaining',return_value=0), patch.object(module,'serpapi_search') as search:
   self.assertEqual(module.collect_serpapi([], 'test', 2, {}, now),([],[],0,'quota_reserved'))
   search.assert_not_called()
  with patch.object(module,'serpapi_remaining',return_value=2),patch.object(module,'serpapi_candidates',return_value=[('HGH','OSA','2027-01-01'),('OSA','SHA','2027-01-02')]),patch.object(module,'serpapi_search',side_effect=module.urllib.error.HTTPError('',429,'limit',None,None)) as search:
   metrics={}
   rows,err,count,status=module.collect_serpapi([], 'test', 2, {}, now, metrics=metrics)
   self.assertEqual([c['status'] for c in metrics['checks']],['failed','not_checked'])
   self.assertEqual((rows,count,status),([],1,'partial'))
   self.assertEqual(err[0]['reason'],'429')
   search.assert_called_once()

 def test_main_retains_provider_status_and_never_uses_stale_or_exhausted_trial(self):
  import io, json, os, tempfile, urllib.parse
  from unittest.mock import patch
  now=dt.datetime.now(dt.timezone.utc)
  cities={'HGH':{'region':'中国'},'SHA':{'region':'中国'},'OSA':{'region':'日本'},
          'SEL':{'region':'韩国'},'HKG':{'region':'香港'}}
  fare_date=(now.astimezone(module.TZ).date()+dt.timedelta(days=1)).isoformat()
  def fetch(request, timeout=10):
   query=urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)
   date=query['month'][0]
   rows=[]
   if date[:7]==fare_date[:7]:
    base=dict(origin=query['origin'][0],destination=query['destination'][0],depart_date=fare_date,
              value=400,number_of_changes=0,actual=True)
    rows=[dict(base,found_at=now.isoformat()),
          dict(base,value=100,found_at=(now-dt.timedelta(hours=49)).isoformat())]
   return io.StringIO(json.dumps(dict(success=True,currency='cny',data=rows)))
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   (root/'public/data').mkdir(parents=True)
   (root/'public/data/config.json').write_text(json.dumps(dict(cities=cities,routes=[['HGH','OSA']])))
   (root/'notifications.json').write_text(json.dumps(dict(enabled=False,homes=['HGH'],destinations=[])))
   with patch.object(module,'ROOT',root), patch.object(module,'catalog',return_value=cities), \
        patch.object(module,'load_watches',return_value=[]), patch.object(module,'compare_published'), \
        patch.object(module,'supplement',return_value=([],[],dict(status='ok',queries=0))), \
        patch.object(module.urllib.request,'urlopen',side_effect=fetch), patch.object(module.time,'sleep'), \
        patch.object(module,'serpapi_remaining',return_value=0), patch.object(module,'serpapi_search') as serp, \
        patch.object(module,'flightapi_search') as flight, \
        patch.dict(os.environ,dict(TRAVELPAYOUTS_TOKEN='test',SERPAPI_KEY='test',FLIGHTAPI_KEY='test',
                                   SERPAPI_MAX_QUERIES='40',FLIGHTAPI_MAX_QUERIES='0',DUFFEL_ACCESS_TOKEN=''),clear=True):
    module.main()
    data=json.loads((root/'public/data/fares.json').read_text())
    self.assertEqual(data['sources']['serpapi']['status'],'quota_reserved')
    self.assertEqual(data['sources']['flightapi']['status'],'disabled_config')
    self.assertEqual([f['price'] for f in data['fares']],[400])
    self.assertEqual(data['fares'][0]['verification_status'],'cached_unverified')
    serp.assert_not_called()
    flight.assert_not_called()
