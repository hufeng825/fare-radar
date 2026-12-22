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

 def test_serpapi_balances_direction_and_rotates_region(self):
  cities={'HGH':{'region':'中国'},'SHA':{'region':'中国'},'OSA':{'region':'日本'},'CJU':{'region':'韩国'},'HKG':{'region':'香港'}}
  now=dt.datetime(2026,12,20,0,tzinfo=dt.timezone.utc)
  rows=[dict(origin=a,destination=b,date='2027-01-01',price=p,source_id='travelpayouts_month_matrix') for a,b,p in [('HGH','CJU',200),('CJU','SHA',300),('HGH','OSA',500),('OSA','SHA',700),('HGH','HKG',400),('HKG','SHA',550)]]
  selections=[module.serpapi_candidates(rows,cities,now+dt.timedelta(hours=6*n),2) for n in range(3)]
  for selection in selections:
   self.assertEqual(len(selection),2)
   self.assertEqual(sum(a in ('HGH','SHA') for a,b,d in selection),1)
  self.assertEqual({b if a in ('HGH','SHA') else a for s in selections for a,b,d in s},
                   {'OSA','CJU','HKG'})
  for offers in (rows, []):
   for slot in range(6):
    selection = module.serpapi_candidates(offers,cities,now+dt.timedelta(hours=6*slot),6)
    self.assertTrue(all('SHA' not in (a,b) or 'OSA' in (a,b) for a,b,_ in selection))
    self.assertTrue(any('HKG' in (a,b) and 'HGH' in (a,b) for a,b,_ in selection))

 def test_serpapi_reserves_quota_and_stops_on_rate_limit(self):
  from unittest.mock import patch
  now=dt.datetime(2026,12,20,0,tzinfo=dt.timezone.utc)
  with patch.object(module,'serpapi_remaining',return_value=0), patch.object(module,'serpapi_search') as search:
   self.assertEqual(module.collect_serpapi([], 'test', 2, {}, now),([],[],0,'quota_reserved'))
   search.assert_not_called()
  with patch.object(module,'serpapi_remaining',return_value=2),patch.object(module,'serpapi_candidates',return_value=[('HGH','OSA','2027-01-01'),('OSA','SHA','2027-01-02')]),patch.object(module,'serpapi_search',side_effect=module.urllib.error.HTTPError('',429,'limit',None,None)) as search:
   rows,err,count,status=module.collect_serpapi([], 'test', 2, {}, now)
   self.assertEqual((rows,count,status),([],1,'partial'))
   self.assertEqual(err[0]['reason'],'429')
   search.assert_called_once()
