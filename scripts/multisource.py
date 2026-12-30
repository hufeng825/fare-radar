"""Documented additional Google Flights providers. Never handles payments."""
import datetime as dt
import json
import urllib.parse
import urllib.request

UTC = dt.timezone.utc
TZ = dt.timezone(dt.timedelta(hours=8))
SCRAPPA = 'https://scrappa.co/api/flights/'
SERP = 'https://serpapi.com/search.json'
SEARCHAPI = 'https://www.searchapi.io/api/v1/search'

def fetch(endpoint, params, key, header=None):
    query = dict(params)
    headers = {'Accept':'application/json','User-Agent':'FareRadar/1.0'}
    if header: headers[header] = key
    else: query['api_key'] = key
    # Never automatically forward credentials to a redirect location.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs): return None
    req = urllib.request.Request(endpoint+'?'+urllib.parse.urlencode(query), headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=35) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get('error'):
        raise ValueError('invalid provider response')
    return payload

def airport_set(code, cities):
    return {code, *cities.get(code, {}).get('airports', [])}

def calendar(provider, origin, destination, date, key, cities, now):
    # Date window around the chosen lead; keep within future 329 days for
    # Scrappa concrete flight follow-up. Calendar prices are NOT itineraries.
    today = now.astimezone(TZ).date()
    width = 90 if provider=='scrappa' else 30
    lead = 30 if provider=='scrappa' else 14
    beginning = max(today+dt.timedelta(days=1), min(dt.date.fromisoformat(date)-dt.timedelta(days=lead),
                                                    today+dt.timedelta(days=330-width)))
    ending = min(beginning+dt.timedelta(days=width-1), today+dt.timedelta(days=329))
    a,b = beginning.isoformat(),ending.isoformat()
    if provider == 'serpapi':
        endpoint=SERP
        params=dict(engine='google_flights_calendar', departure_id=origin, arrival_id=destination,
                    type=2, date_range_start=a,date_range_end=b,currency='CNY',adults=1,travel_class=1,gl='cn',hl='zh-cn',no_cache='true')
        payload=fetch(endpoint,params,key)
        expected={'engine':'google_flights_calendar','departure_id':origin,'arrival_id':destination,'type':'2','currency':'CNY'}
        rows=payload.get('prices')
        datekey='outbound_date'
    elif provider == 'scrappa':
        endpoint=SCRAPPA+'calendar'
        params=dict(origin=origin,destination=destination,outbound_date_start=a,outbound_date_end=b,
                    currency='CNY',adults=1,travel_class=1,gl='cn',hl='zh-cn')
        payload=fetch(endpoint,params,key,'X-API-KEY')
        expected={'origin':origin,'destination':destination,'currency':'CNY','trip_type':'one_way','adults':'1','travel_class':'1'}
        rows=payload.get('calendar')
        datekey='outbound_date'
    else:
        endpoint=SEARCHAPI
        params=dict(engine='google_flights_calendar',departure_id=origin,arrival_id=destination,
                    flight_type='one_way',outbound_date=a,outbound_date_start=a,outbound_date_end=b,
                    currency='CNY',adults=1,travel_class='economy',gl='cn',hl='zh-cn')
        payload=fetch(endpoint,params,key)
        expected={'engine':'google_flights_calendar','departure_id':origin,'arrival_id':destination,'currency':'CNY','flight_type':'one_way'}
        rows=payload.get('calendar')
        datekey='departure'
    observed=payload.get('search_parameters',{})
    status=payload.get('search_metadata',{}).get('status')
    # No currency/route echo = no trustworthy RMB quote.
    if str(status).lower()!='success' or not isinstance(rows,list) or any(str(observed.get(k))!=v for k,v in expected.items()):
        raise ValueError('calendar query mismatch')
    fetched=dt.datetime.now(UTC).isoformat()
    result=[]
    for r in rows:
        try:
            d=dt.date.fromisoformat(r[datekey])
            amount=float(r['price'])
            if not beginning<=d<=ending or not 0<amount<1000000 or r.get('return_date') or r.get('return'):
                continue
            result.append(dict(origin=origin,destination=destination,date=d.isoformat(),price=amount,currency='CNY',
                               source_id=provider+'_google_flights_calendar',source_endpoint=endpoint,source_query=params,
                               found_at=fetched,collected_at=fetched,verification_status='calendar_discovery_unverified',
                               verification_note='日历发现价；中转、航班号、税费及行李未核实；不参与具体航班提醒'))
        except (TypeError,ValueError,KeyError,AttributeError):
            continue
    return result

def scrappa_search(origin,destination,date,key,cities):
    endpoint=SCRAPPA+'one-way'
    params=dict(origin=origin,destination=destination,departure_date=date,currency='CNY',
                adults=1,cabin_class='economy',sort_by='cheapest',gl='cn',hl='zh-cn')
    payload=fetch(endpoint,params,key,'X-API-KEY')
    flights=payload.get('flights')
    if not isinstance(flights,list): raise ValueError('invalid flights schema')
    received=dt.datetime.now(UTC).isoformat()
    output=[]
    for f in flights:
        try:
            if f['currency']!='CNY' or not 0<float(f['price'])<1000000: continue
            legs=f['legs']
            if not isinstance(legs,list) or not legs: continue
            first,last=legs[0],legs[-1]
            if first['departure_time'][:10]!=date or first['departure_airport'] not in airport_set(origin,cities) or last['arrival_airport'] not in airport_set(destination,cities): continue
            # Documented legs can carry a stop count; reject unknown stops.
            stops=sum(int(l['stops']) for l in legs)+len(legs)-1
            if stops<0 or any(int(l['stops'])<0 for l in legs): continue
            output.append(dict(origin=origin,destination=destination,date=date,price=float(f['price']),currency='CNY',
                stops=stops,found_at=received,collected_at=received,source='Scrappa / Google Flights 聚合',
                source_id='scrappa_google_flights',source_endpoint=endpoint,source_query=params,
                source_origin=first['departure_airport'],source_destination=last['arrival_airport'],
                flight_number=', '.join(str(l['flight_number']) for l in legs if l.get('flight_number')) or None,
                airline=', '.join(dict.fromkeys(str(l['airline']) for l in legs if l.get('airline'))) or None,
                departure_time=first['departure_time'],arrival_time=last['arrival_time'],
                duration_minutes=f.get('total_duration_minutes'),taxes_status='aggregator_total_not_itemized',
                taxes_cny=None,baggage_status='not_reliably_provided',baggage_allowance=None,
                verification_status='aggregator_listed_unverified',
                verification_note='Google Flights 聚合展示价，未核实航司最终结算、税费及行李'))
        except (TypeError,ValueError,KeyError,AttributeError,OverflowError): continue
    return output
