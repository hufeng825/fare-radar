import datetime as dt
import unittest
from unittest.mock import patch
from scripts import multisource

class ExtraSourceTests(unittest.TestCase):
 def setUp(self):
  self.now=dt.datetime(2026,12,30,tzinfo=dt.timezone.utc)
  self.date='2027-01-15'
  self.cities={'SHA':{'airports':['PVG','SHA']},'OSA':{'airports':['KIX','ITM','UKB']}}

 def test_calendar_strict_provenance(self):
  expected=dict(engine='google_flights_calendar',departure_id='SHA',arrival_id='OSA',type='2',currency='CNY')
  data=dict(search_parameters=expected,search_metadata={'status':'Success'},prices=[
       dict(outbound_date=self.date,price=399),
       dict(outbound_date=self.date,return_date='2027-01-20',price=1),
       dict(outbound_date='2026-12-01',price=1)])
  with patch.object(multisource,'fetch',return_value=data):
   res=multisource.calendar('serpapi','SHA','OSA',self.date,'secret',self.cities,self.now)
   self.assertEqual(len(res),1);self.assertNotIn('stops',res[0])
   self.assertEqual(res[0]['verification_status'],'calendar_discovery_unverified')
   self.assertNotIn('api_key',res[0]['source_query'])
   data['search_parameters']['currency']='USD'
   with self.assertRaises(ValueError): multisource.calendar('serpapi','SHA','OSA',self.date,'secret',self.cities,self.now)

 def test_scrappa_calendar_and_concrete_quote(self):
  data=dict(search_parameters=dict(origin='SHA',destination='OSA',currency='CNY',adults=1,travel_class=1,trip_type='one_way'),
            search_metadata={'status':'Success'},calendar=[dict(outbound_date=self.date,price=410)])
  with patch.object(multisource,'fetch',return_value=data) as fetch:
   self.assertEqual(multisource.calendar('scrappa','SHA','OSA',self.date,'secret',self.cities,self.now)[0]['price'],410)
   params=fetch.call_args.args[1]
   self.assertEqual((dt.date.fromisoformat(params['outbound_date_end'])-dt.date.fromisoformat(params['outbound_date_start'])).days+1,90)
  leg=dict(departure_airport='PVG',arrival_airport='KIX',departure_time=self.date+'T10:00',arrival_time=self.date+'T13:00',flight_number='XX 1',airline='Example',stops=0)
  row=dict(price=410,currency='CNY',legs=[leg])
  with patch.object(multisource,'fetch',return_value={'flights':[row,dict(row,currency='USD'),dict(row,legs=[dict(leg,arrival_airport='NRT')])]}):
   res=multisource.scrappa_search('SHA','OSA',self.date,'secret',self.cities)
   self.assertEqual(len(res),1);self.assertEqual(res[0]['stops'],0)
   self.assertEqual(res[0]['verification_status'],'aggregator_listed_unverified')

 def test_searchapi_calendar(self):
  payload=dict(search_parameters=dict(engine='google_flights_calendar',departure_id='SHA',arrival_id='OSA',currency='CNY',flight_type='one_way'),
               search_metadata={'status':'Success'},calendar=[dict(departure=self.date,price=450)])
  with patch.object(multisource,'fetch',return_value=payload):
   self.assertEqual(multisource.calendar('searchapi','SHA','OSA',self.date,'secret',self.cities,self.now)[0]['price'],450)

 def test_main_uses_calendar_when_primary_token_missing(self):
  import json,os,tempfile
  from pathlib import Path
  from scripts import collect
  cities={'HGH':{'region':'中国'},'SHA':{'region':'中国'},'OSA':{'region':'日本'},'SEL':{'region':'韩国'},'HKG':{'region':'香港'}}
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp)
   (root/'public/data').mkdir(parents=True)
   (root/'public/data/config.json').write_text(json.dumps(dict(cities=cities,routes=[['HGH','OSA']])))
   (root/'notifications.json').write_text(json.dumps(dict(enabled=False,homes=['HGH'],destinations=[])))
   candidate=dict(origin='HGH',destination='OSA',date=self.date,price=399,currency='CNY',verification_status='calendar_discovery_unverified')
   with patch.object(collect,'ROOT',root),patch.object(collect,'catalog',return_value=cities),patch.object(collect,'load_watches',return_value=[]),patch.object(collect,'compare_published'),patch.object(collect.multisource,'calendar',return_value=[candidate]),patch.object(collect.multisource,'scrappa_search',return_value=[]),patch.dict(os.environ,dict(SCRAPPA_API_KEY='test',SCRAPPA_ENABLED='1',GITHUB_EVENT_NAME='schedule'),clear=True):
    collect.main()
    data=json.loads((root/'public/data/fares.json').read_text())
    self.assertEqual(data['sources']['travelpayouts']['status'],'not_configured')
    self.assertEqual(data['sources']['scrappa']['queries'],2)
    self.assertEqual(data['fares'],[])
    self.assertEqual(data['calendar_candidates'],[candidate])

 def test_all_failed_preserves_previous_snapshot_and_true_empty_publishes(self):
  import json,os,tempfile
  from pathlib import Path
  from scripts import collect
  cities={'HGH':{'region':'中国'},'SHA':{'region':'中国'},'OSA':{'region':'日本'},'SEL':{'region':'韩国'},'HKG':{'region':'香港'}}
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp)
   (root/'public/data').mkdir(parents=True)
   (root/'public/data/config.json').write_text(json.dumps(dict(cities=cities,routes=[['HGH','OSA']])))
   (root/'notifications.json').write_text(json.dumps(dict(enabled=False,homes=['HGH'],destinations=[])))
   target=root/'public/data/fares.json'
   old='{"updated_at":"old","fares":[{"price":399}]}'
   target.write_text(old)
   with patch.object(collect,'ROOT',root),patch.object(collect,'catalog',return_value=cities),patch.object(collect,'load_watches',return_value=[]),patch.object(collect,'compare_published') as compare,patch.object(collect.multisource,'calendar',side_effect=TimeoutError),patch.object(collect.multisource,'scrappa_search',side_effect=TimeoutError),patch.dict(os.environ,dict(SCRAPPA_API_KEY='test',SCRAPPA_ENABLED='1',GITHUB_EVENT_NAME='schedule'),clear=True):
    with self.assertRaises(SystemExit): collect.main()
    self.assertEqual(target.read_text(),old)
    compare.assert_not_called()
   with patch.object(collect,'ROOT',root),patch.object(collect,'catalog',return_value=cities),patch.object(collect,'load_watches',return_value=[]),patch.object(collect,'compare_published'),patch.object(collect.multisource,'calendar',return_value=[]),patch.object(collect.multisource,'scrappa_search',return_value=[]),patch.dict(os.environ,dict(SCRAPPA_API_KEY='test',SCRAPPA_ENABLED='1',GITHUB_EVENT_NAME='schedule'),clear=True):
    collect.main()
    data=json.loads(target.read_text())
    self.assertNotEqual(data['updated_at'],'old')
    self.assertEqual(data['fares'],[])
    self.assertEqual(data['sources']['scrappa']['status'],'no_results')
