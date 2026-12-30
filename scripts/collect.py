"""Collect cached CNY fares. Token stays in environment, never in public JSON."""
import datetime as dt
import json
import os
from pathlib import Path
import time
import urllib.request
import urllib.error
import urllib.parse
try:
    from compare import compare_published
    from destinations import catalog, expand_config, route_allowed
    from oneway import deadline, directions, load_watches
except ModuleNotFoundError:
    from scripts.compare import compare_published
    from scripts.destinations import catalog, expand_config, route_allowed
    from scripts.oneway import deadline, directions, load_watches

try:
    import multisource
except ModuleNotFoundError:
    from scripts import multisource

ROOT = Path(__file__).resolve().parents[1]
UTC = dt.timezone.utc
TZ = dt.timezone(dt.timedelta(hours=8))

def normalize(row, origin, destination, start, end, now=None, collected_at=None):
    try:
        if not isinstance(row,dict) or str(row.get('currency','cny')).lower()!='cny':
            return None
        date = dt.date.fromisoformat(str(row['depart_date'])[:10])
        price = float(row['value'])
        found = dt.datetime.fromisoformat(row['found_at'].replace('Z', '+00:00'))
        stops = int(row['number_of_changes'])
        if (row.get('actual') is False or row.get('return_date')
                or row.get('trip_class', 0) not in (0, '0')
                or not start <= date <= end or not 0 < price < 1000000
                or stops < 0 or found.tzinfo is None):
            return None
        if now is not None and not dt.timedelta() <= now - found <= dt.timedelta(hours=48):
            return None
        if row.get('origin') != origin or row.get('destination') != destination:
            return None
        # Month-matrix is a cached price feed, not a bookable flight offer.
        flight_number = row.get('flight_number') or row.get('flight')
        airline = row.get('airline') or row.get('airline_name')
        return dict(
            origin=origin, destination=destination, date=date.isoformat(),
            price=price, currency='CNY', stops=stops,
            found_at=found.isoformat(),
            collected_at=(collected_at or dt.datetime.now(UTC)).isoformat(),
            source='Aviasales / Travelpayouts 月度缓存 API',
            source_endpoint='https://api.travelpayouts.com/v2/prices/month-matrix',
            source_query=dict(origin=origin, destination=destination, month=date.replace(day=1).isoformat(), currency='cny', one_way=True),
            source_id='travelpayouts_month_matrix',
            source_record_id=str(row.get('id')) if row.get('id') is not None else None,
            flight_number=str(flight_number) if flight_number else None,
            airline=str(airline) if airline else None,
            taxes_status='not_itemized', taxes_cny=None,
            baggage_status='not_provided', baggage_allowance=None,
            verification_status='cached_unverified',
            verification_note='缓存参考价；未验证具体可售航班、税费及行李，需在出票平台重新核价'
        )
    except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
        return None

def route_ends(routes, policy, start, base_end, watches=(), *, cities=None):
    cities = catalog() if cities is None else cities
    ends = {tuple(route): base_end for route in routes if route_allowed(*route, cities)}
    if not policy['enabled']:
        return ends
    departure_end = dt.date.fromisoformat(policy['depart_end'])
    for home in policy['homes']:
        for dest in policy['destinations']:
            if not route_allowed(home, dest, cities):
                continue
            if policy['mode'] != 'back':
                ends[home, dest] = max(base_end, departure_end)
            if policy['mode'] != 'out':
                days = policy['max_stay'] if policy['mode'] == 'round' else 0
                ends[dest, home] = max(base_end, departure_end + dt.timedelta(days=days))
    for watch in watches:
        for route in directions(watch):
            if route_allowed(*route, cities):
                ends[route] = max(ends.get(route, base_end), deadline(start, watch))
    return ends

def latest_prices(fares):
    # Keep the cheapest eligible quote per flight day and stop count. If
    # prices tie, prefer the latest discovery for the freshness indicator.
    result = {}
    for fare in fares:
        key = (fare['origin'], fare['destination'], fare['date'], fare['stops'], 'aviasales' if str(fare.get('source_id')).startswith('travelpayouts_') else fare.get('source_id'))
        previous = result.get(key)
        if not previous or (fare['price'], -dt.datetime.fromisoformat(fare['found_at']).timestamp()) < (
            previous['price'], -dt.datetime.fromisoformat(previous['found_at']).timestamp()
        ):
            result[key] = fare
    return list(result.values())


def serpapi_search(origin, destination, date, api_key):
    """Search one candidate date on Google Flights via SerpApi."""
    params = dict(engine='google_flights', departure_id=origin, arrival_id=destination,
                  outbound_date=date, type=2, adults=1, travel_class=1,
                  currency='CNY', hl='zh-CN', gl='cn', sort_by=2, no_cache='true', api_key=api_key)
    url = 'https://serpapi.com/search.json?' + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={'User-Agent':'FareRadar/1.0'})
    with urllib.request.urlopen(request, timeout=35) as response:
        payload = json.load(response)
    if payload.get('search_metadata', {}).get('status') != 'Success':
        raise ValueError(payload.get('error') or 'SerpApi search not successful')
    observed = payload.get('search_parameters', {})
    if (any(str(observed.get(k,'')) != str(params[k]) for k in ('departure_id','arrival_id','outbound_date','currency'))
            or observed.get('return_date')
            or str(observed.get('type', 2)) != '2'
            or str(observed.get('adults', 1)) != '1'
            or str(observed.get('travel_class', 1)) != '1'):
        raise ValueError('SerpApi query mismatch')
    rows = []
    def airports(code):
        return {'SHA':('SHA','PVG'),'TYO':('HND','NRT'),'OSA':('KIX','ITM','UKB'),
                'SEL':('ICN','GMP'),'SPK':('CTS','OKD')}.get(code,(code,))
    for group in ('best_flights', 'other_flights'):
        rows.extend(payload.get(group) or [])
    output = []
    for row in rows:
        try:
            price = float(row['price'])
            segments = row.get('flights') or []
            if not 0 < price < 1000000 or not segments:
                continue
            first, last = segments[0], segments[-1]
            depart, arrive = first['departure_airport'], last['arrival_airport']
            if (depart['time'][:10] != date or depart['id'] not in airports(origin) or arrive['id'] not in airports(destination)):
                continue
            flight_numbers = [str(x.get('flight_number')) for x in segments if x.get('flight_number')]
            airlines = list(dict.fromkeys(str(x.get('airline')) for x in segments if x.get('airline')))
            layovers = row.get('layovers') or []
            output.append(dict(
                origin=origin, destination=destination, date=date, price=price,
                currency='CNY', stops=len(segments)-1,
                found_at=dt.datetime.now(UTC).isoformat(),
                collected_at=dt.datetime.now(UTC).isoformat(),
                source='Google Flights（SerpApi 聚合搜索）',
                source_id='serpapi_google_flights',
                source_endpoint='https://serpapi.com/search.json',
                source_query={k:v for k,v in params.items() if k!='api_key'},
                source_record_id=None,
                flight_number=', '.join(flight_numbers) or None,
                airline=', '.join(airlines) or None,
                source_origin=depart['id'], source_destination=arrive['id'],
                departure_time=depart['time'],
                arrival_time=arrive['time'],
                duration_minutes=row.get('total_duration'),
                layovers=[dict(name=x.get('name'), id=x.get('id'), duration=x.get('duration')) for x in layovers],
                taxes_status='aggregator_total_not_itemized', taxes_cny=None,
                baggage_status='not_reliably_provided', baggage_allowance=None,
                verification_status='aggregator_listed_unverified',
                verification_note='Google Flights 聚合展示价；尚未进入航司/代理结算页核实最终可售价格、税费及行李',
                source_url=None
            ))
        except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
            continue
    return output


def serpapi_remaining(api_key):
    """Account endpoint is free; fail closed if remaining free quota is unknown."""
    url = 'https://serpapi.com/account.json?' + urllib.parse.urlencode(dict(api_key=api_key))
    with urllib.request.urlopen(url, timeout=15) as response:
        account = json.load(response)
    remaining = min(int(account['total_searches_left']), int(account['plan_searches_left']))
    return max(0, remaining - 10)


# Each complete 20-search cycle: Shanghai/Japan 9, Hangzhou/Japan 5,
# Hangzhou/Korea 3, Hangzhou/Hong Kong 3. Each six-hour pair has one
# outbound and one return. Reverse direction parity every 20 searches.
SERPAPI_FAMILIES = (
    ('SHA', '日本'), ('HGH', '日本'),
    ('HGH', '韩国'), ('SHA', '日本'),
    ('SHA', '日本'), ('HGH', '香港'),
    ('HGH', '日本'), ('SHA', '日本'),
    ('SHA', '日本'), ('HGH', '韩国'),
    ('HGH', '香港'), ('HGH', '日本'),
    ('SHA', '日本'), ('SHA', '日本'),
    ('HGH', '日本'), ('HGH', '韩国'),
    ('HGH', '香港'), ('SHA', '日本'),
    ('SHA', '日本'), ('HGH', '日本'),
)
SERPAPI_CAP = 2

def serpapi_limit(value):
    """Allow an explicit lower limit, not a silent quota increase."""
    try:
        return max(0, min(SERPAPI_CAP, int(value)))
    except (ValueError, TypeError):
        return 0

def serpapi_candidates(candidates, cities, now, limit, *, slots_per_run=SERPAPI_CAP):
    """Choose specific route/dates by user priority, not region count."""
    if limit <= 0:
        return []
    groups = {}
    start = now.astimezone(TZ).date()
    slot = int(now.timestamp() // (6 * 3600))
    for f in candidates:
        if not str(f.get('source_id','')).startswith('travelpayouts_'):
            continue
        try:
            org, dst, date = f['origin'], f['destination'], f['date']
            days = (dt.date.fromisoformat(date) - start).days
            price = float(f['price'])
            if days < 1 or not 0 < price < 1000000:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        if not route_allowed(org, dst, cities):
            continue
        if org in ('HGH', 'SHA', 'PVG'):
            home, target, direction = org, dst, 'out'
        elif dst in ('HGH', 'SHA', 'PVG'):
            home, target, direction = dst, org, 'back'
        else:
            continue
        family = ('SHA' if home == 'PVG' else home, cities.get(target, {}).get('region'))
        if family not in SERPAPI_FAMILIES:
            continue
        groups.setdefault((family,direction), []).append((days, price, org, dst, date))

    selected, seen = [], set()
    # If configured for one query per run, advance one position instead of
    # permanently skipping the second half of each pair.
    base = slot * slots_per_run
    for offset in range(len(SERPAPI_FAMILIES) * 2):
        if len(selected) >= limit:
            break
        idx = base + offset
        cycle, position = divmod(idx, len(SERPAPI_FAMILIES))
        family = SERPAPI_FAMILIES[position]
        home, region = family
        direction = 'out' if (position + cycle) % 2 == 0 else 'back'
        # Diversify date windows; Jeju is only a supplementary Korea check.
        window = (90, 30, 14, 7, 60, 365)[cycle % 6]
        allow_jeju = cycle % 2 == 0 and position == 15
        rows = [r for r in groups.get((family,direction), [])
                if tuple(r[2:]) not in seen and (allow_jeju or 'CJU' not in r[2:4])]
        if rows:
            choice = min(rows, key=lambda r:(r[0] > window, r[1], r[4], r[2], r[3]))[2:]
        else:
            # A missing cached quote is not evidence of no fare. Probe a
            # valid destination/date, even without a cached lead.
            hubs = {'日本': ('OSA','UKB','SPK','TYO','FUK','NGO','OKA'),
                    '韩国': ('SEL','PUS'), '香港': ('HKG',)}[region]
            if allow_jeju:
                hubs += ('CJU',)
            targets = [t for t in hubs if cities.get(t, {}).get('region') == region]
            targets.extend(t for t,v in sorted(cities.items())
                           if v.get('region') == region and t not in targets
                           and (allow_jeju or t != 'CJU'))
            homes = [h for h in (('SHA','PVG') if home == 'SHA' else ('HGH',)) if h in cities]
            options = [(h,t) for h in homes for t in targets if route_allowed(h,t,cities)]
            if not options:
                continue
            # Use family occurrence + cycle rather than just wall-clock parity.
            h,t = options[(cycle + position) % len(options)]
            org,dst = (h,t) if direction == 'out' else (t,h)
            date = (start + dt.timedelta(days=(6,12,25,48,80)[(cycle + position) % 5])).isoformat()
            choice = org,dst,date
        if choice not in seen:
            seen.add(choice)
            selected.append(choice)
    return selected


def collect_serpapi(candidates, api_key, max_queries, cities, now, *, metrics=None, discoveries=None):
    """Fail closed on unknown quota, expose every planned and attempted check."""
    configured = serpapi_limit(max_queries)
    if not configured:
        return [], [], 0, 'disabled_config'
    try:
        limit = min(configured, serpapi_remaining(api_key))
    except Exception as exc:
        return [], [dict(route='account', date=now.date().isoformat(), reason='quota check: '+type(exc).__name__)], 0, 'quota_unavailable'
    if limit <= 0:
        return [], [], 0, 'quota_reserved'
    selected = serpapi_candidates(candidates, cities, now, limit, slots_per_run=configured)
    checks = [dict(origin=a,destination=b,date=d,status='not_checked',accepted=0)
              for a,b,d in selected]
    if metrics is not None:
        metrics.update(planned=len(selected), checks=checks)
    rows, errors, attempted = [], [], 0
    for i,check in enumerate(checks):
        origin, destination, date = check['origin'], check['destination'], check['date']
        attempted += 1
        try:
            use_calendar = discoveries is not None and i == (int(now.timestamp()//(6*3600))%2)
            if use_calendar:
                check['kind']='calendar_discovery'
                result = multisource.calendar('serpapi',origin,destination,date,api_key,cities,now)
                discoveries.extend(result)
            else:
                result = serpapi_search(origin, destination, date, api_key)
                rows.extend(result)
            check.update(status='candidate_unverified' if result else 'checked_no_candidates',accepted=len(result))
        except Exception as exc:
            check['status'] = 'failed'
            code = getattr(exc, 'code', None)
            errors.append(dict(route=f'{origin}-{destination}', date=date, reason=str(code or type(exc).__name__)))
            if code in (401, 403, 429):
                break
        time.sleep(0.25)
    return rows, errors, attempted, 'partial' if errors else 'ok' if rows or discoveries else 'no_results'


def duffel_search(origin, destination, date, access_token):
    """Request live airline offers from Duffel; retain only CNY offers for the current board."""
    body = dict(data=dict(
        slices=[dict(origin=origin, destination=destination, departure_date=date)],
        passengers=[dict(type='adult')], cabin_class='economy', max_connections=2
    ))
    request = urllib.request.Request(
        'https://api.duffel.com/air/offer_requests?return_offers=true',
        data=json.dumps(body).encode(),
        headers={'Authorization':'Bearer '+access_token, 'Accept':'application/json',
                 'Content-Type':'application/json', 'Duffel-Version':'v2',
                 'Accept-Encoding':'gzip'},
        method='POST'
    )
    with urllib.request.urlopen(request, timeout=50) as response:
        raw = response.read()
        if response.info().get('Content-Encoding') == 'gzip':
            import gzip
            raw = gzip.decompress(raw)
        payload = json.loads(raw)
    offers = (payload.get('data') or {}).get('offers') or []
    output = []
    for offer in offers:
        try:
            currency = offer.get('total_currency')
            amount = float(offer.get('total_amount'))
            slices = offer.get('slices') or []
            segments = (slices[0].get('segments') or []) if slices else []
            if currency != 'CNY' or not 0 < amount < 1000000 or not segments:
                continue
            first, last = segments[0], segments[-1]
            carrier_names = list(dict.fromkeys(
                (x.get('operating_carrier') or {}).get('name') for x in segments
                if (x.get('operating_carrier') or {}).get('name')
            ))
            numbers = [x.get('operating_carrier_flight_number') or x.get('marketing_carrier_flight_number')
                       for x in segments]
            baggages = []
            for passenger in offer.get('passengers') or []:
                for bag in passenger.get('baggages') or []:
                    baggages.append(dict(type=bag.get('type'), quantity=bag.get('quantity')))
            output.append(dict(
                origin=origin, destination=destination, date=date, price=amount, currency='CNY',
                stops=len(segments)-1, found_at=dt.datetime.now(UTC).isoformat(),
                collected_at=dt.datetime.now(UTC).isoformat(),
                source='Duffel 航司实时 Offer API', source_id='duffel_live_offers',
                source_endpoint='https://api.duffel.com/air/offer_requests',
                source_query=dict(origin=origin, destination=destination, departure_date=date,
                                  passengers=1, cabin_class='economy', max_connections=2),
                source_record_id=offer.get('id'),
                flight_number=', '.join(str(x) for x in numbers if x) or None,
                airline=', '.join(carrier_names) or None,
                departure_time=first.get('departing_at'), arrival_time=last.get('arriving_at'),
                duration_minutes=None, layovers=[],
                taxes_status='included_in_total_not_itemized', taxes_cny=None,
                baggage_status='provider_offer_baggage_data' if baggages else 'not_provided',
                baggage_allowance=baggages or None,
                verification_status='live_offer_not_checkout_verified',
                verification_note='Duffel 实时航司 Offer；总价为供应商报价，尚未重新获取单个 Offer 核实最终结算金额'
            ))
        except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
            continue
    return output


def collect_duffel(candidates, access_token, max_queries):
    selected, seen = [], set()
    for fare in sorted(candidates, key=lambda x: x['price']):
        key = (fare['origin'], fare['destination'], fare['date'])
        if key in seen:
            continue
        seen.add(key)
        selected.append(key)
        if len(selected) >= max_queries:
            break
    rows, errors = [], []
    for origin, destination, date in selected:
        try:
            rows.extend(duffel_search(origin, destination, date, access_token))
        except Exception as exc:
            errors.append(dict(route=f'{origin}-{destination}', date=date, reason=type(exc).__name__))
        time.sleep(0.3)
    return rows, errors, len(selected)



def flightapi_search(origin, destination, date, api_key):
    """Search a concrete one-way route/date using FlightAPI's multi-vendor fare API."""
    url = 'https://api.flightapi.io/onewaytrip/' + '/'.join([
        urllib.parse.quote(api_key, safe=''), origin, destination, date,
        '1', '0', '0', 'Economy', 'CNY'
    ])
    request = urllib.request.Request(url, headers={'User-Agent':'FareRadar/1.0'})
    with urllib.request.urlopen(request, timeout=45) as response:
        payload = json.load(response)
    legs = {str(x.get('id')): x for x in payload.get('legs', [])}
    segments = {str(x.get('id')): x for x in payload.get('segments', [])}
    carriers = {str(x.get('id')): x for x in payload.get('carriers', [])}
    places = {str(x.get('id')): x for x in payload.get('places', [])}
    output = []
    for itinerary in payload.get('itineraries', []):
        try:
            leg_ids = itinerary.get('leg_ids') or []
            if len(leg_ids)!=1:
                continue
            leg = legs.get(str(leg_ids[0]), {})
            segment_rows = [segments[str(x)] for x in leg.get('segment_ids', [])]
            if not segment_rows or str(leg.get('departure'))[:10]!=date:
                continue
            if (places.get(str(leg.get('origin_place_id')),{}).get('iata') != origin or
                    places.get(str(leg.get('destination_place_id')),{}).get('iata') != destination):
                continue
            for option in itinerary.get('pricing_options', []):
                price_obj = option.get('price') or {}
                amount = float(price_obj.get('amount'))
                # FlightAPI returns the currency requested; reject malformed/non-CNY results.
                if price_obj.get('currency',payload.get('currency','CNY')) != 'CNY' or not 0 < amount < 1000000:
                    continue
                ids = leg.get('marketing_carrier_ids') or leg.get('operating_carrier_ids') or []
                airline_names = [carriers.get(str(x), {}).get('name') for x in ids]
                flight_numbers = [x.get('marketing_flight_number') for x in segment_rows]
                departure = leg.get('departure')
                arrival = leg.get('arrival')
                items = option.get('items') or []
                deeplink = itinerary.get('deepLink') or (items[0].get('url') if items else None)
                output.append(dict(
                    origin=origin, destination=destination, date=date, price=amount, currency='CNY',
                    stops=int(leg.get('stop_count', max(0, len(segment_rows)-1))),
                    found_at=dt.datetime.now(UTC).isoformat(), collected_at=dt.datetime.now(UTC).isoformat(),
                    source='FlightAPI 多供应商票价 API', source_id='flightapi_multi_vendor',
                    source_endpoint='https://api.flightapi.io/onewaytrip',
                    source_query=dict(origin=origin,destination=destination,departure_date=date,
                                      adults=1,children=0,infants=0,cabin='Economy',currency='CNY'),
                    source_record_id=str(itinerary.get('id') or option.get('id') or ''),
                    flight_number=', '.join(str(x) for x in flight_numbers if x) or None,
                    airline=', '.join(dict.fromkeys(str(x) for x in airline_names if x)) or None,
                    departure_time=departure, arrival_time=arrival,
                    duration_minutes=leg.get('duration'),
                    layovers=[places.get(str(x), {}).get('name', str(x)) for x in (leg.get('stop_ids') or [])],
                    taxes_status='provider_price_not_itemized', taxes_cny=None,
                    baggage_status='check_ticket_attributes', baggage_allowance=None,
                    verification_status='aggregator_listed_unverified',
                    verification_note='FlightAPI 聚合票价；最终含税价格、行李及实时库存仍须打开供应商购票链接核实',
                    source_url=deeplink if isinstance(deeplink, str) and deeplink.startswith('http') else None,
                    quote_age=price_obj.get('quote_age'), price_update_status=price_obj.get('update_status')
                ))
        except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
            continue
    return output


def collect_flightapi(candidates, api_key, max_queries):
    selected, seen = [], set()
    for fare in sorted(candidates, key=lambda x: x['price']):
        key = (fare['origin'], fare['destination'], fare['date'])
        if key in seen:
            continue
        seen.add(key)
        selected.append(key)
        if len(selected) >= max_queries:
            break
    rows, errors = [], []
    for origin, destination, date in selected:
        try:
            rows.extend(flightapi_search(origin, destination, date, api_key))
        except Exception as exc:
            errors.append(dict(route=f'{origin}-{destination}', date=date, reason=type(exc).__name__))
        time.sleep(0.35)
    return rows, errors, len(selected)


def supplement(kind, token, ends, start, cutoff, cities):
    """Independent, rate-limited cache readers. No guessed discovery times."""
    latest = kind == 'latest'
    endpoint = 'https://api.travelpayouts.com/' + (
        'aviasales/v3/get_latest_prices' if latest else 'v2/prices/nearest-places-matrix')
    label = '按日期低价' if latest else '附近机场'
    hubs = {'HKG','TYO','OSA','UKB','SPK','CTS','SEL','ICN','PUS','CJU','NGO','FUK','OKA','KIX'}
    routes = sorted(ends, key=lambda r: (not hubs.intersection(r), r))
    jobs = []
    if latest:
        for year in range(start.year, max(ends.values()).year+1):
            for a,b in routes:
                if year <= ends[a,b].year:
                    jobs.append(dict(origin=a,destination=b,period_type='year',
                                     beginning_of_period=str(year),group_by='dates',
                                     sorting='price',page=1,one_way='true',trip_class=0))
    else:
        month = start.replace(day=1)
        while month <= start+dt.timedelta(days=89):
            for a,b in routes:
                if hubs.intersection((a,b)):
                    jobs.append(dict(origin=a,destination=b,depart_date=month.isoformat()[:7],
                                     distance=150,limit=20))
            month = (month+dt.timedelta(days=32)).replace(day=1)
    aliases = {ap:city for city,item in cities.items() for ap in item.get('airports',[]) if ap not in cities}
    results, errors = [], []
    sent = streak = 0
    for q in jobs:
        if time.monotonic() >= cutoff or streak >= 4:
            break
        q.update(currency='cny',show_to_affiliates='false')
        sent += 1
        try:
            req = urllib.request.Request(endpoint+'?'+urllib.parse.urlencode(q),headers={'X-Access-Token':token})
            with urllib.request.urlopen(req, timeout=9) as response:
                body = json.load(response)
            rows = body['data'] if latest else body['prices']
            if (not isinstance(rows,list) or body.get('success') is False or
                    str(body.get('currency','cny')).lower() != 'cny' or
                    (latest and body.get('success') is not True)):
                raise ValueError('invalid response')
            now = dt.datetime.now(UTC)
            for row in rows:
                if not isinstance(row,dict) or str(row.get('currency','cny')).lower()!='cny':
                    continue
                x,y = row.get('origin'),row.get('destination')
                if not isinstance(x,str) or not isinstance(y,str):
                    continue
                a,b = aliases.get(x,x),aliases.get(y,y)
                if (a,b) not in ends or (latest and (a,b)!=(q['origin'],q['destination'])):
                    continue
                if not str(row.get('depart_date')).startswith(q.get('depart_date') or q.get('beginning_of_period')):
                    continue
                fare = normalize(row,x,y,start,ends[a,b],now,now)
                if fare:
                    fare.update(origin=a,destination=b,source_origin=x,source_destination=y,
                                source='Aviasales / '+label,source_id='travelpayouts_'+kind,
                                source_endpoint=endpoint,source_query=q)
                    results.append(fare)
            streak = 0
        except Exception as exc:
            streak += 1
            code = getattr(exc,'code',None)
            errors.append(dict(route=q['origin']+'-'+q['destination'],
                               month=q.get('depart_date') or q.get('beginning_of_period'),
                               reason=label+' '+str(code or type(exc).__name__)))
            if code in (401,403,429):
                break
        time.sleep(0.42 if latest else 1.1)
    ok = sent-len(errors)
    stats = dict(status='failed' if not ok else 'partial' if errors or sent<len(jobs) else 'ok',
                 planned=len(jobs),queries=sent,successful=ok,failed=len(errors),
                 skipped=len(jobs)-sent,accepted=len(results))
    print(label,stats,flush=True)
    return results,errors,stats


def main():
    token = os.getenv('TRAVELPAYOUTS_TOKEN')

    config = json.loads((ROOT/'public/data/config.json').read_text())
    start = dt.datetime.now(TZ).date()
    end = start + dt.timedelta(days=365)
    policy=json.loads((ROOT/'notifications.json').read_text())
    known = catalog()
    config = expand_config(config, policy, known)
    watches = load_watches(ROOT, known)
    ends = route_ends(config['routes'], policy, start, end, watches, cities={**known, **config['cities']})
    fares, errors = [], []
    collected_at = dt.datetime.now(UTC)
    # Preserve the original request rate, but overlap network latency.
    from concurrent.futures import ThreadPoolExecutor
    import threading
    gate = threading.Lock()
    next_request = [0.]
    deadline_at = time.monotonic() + 36 * 60
    jobs = []
    for (origin, destination), route_end in ends.items():
        month = start.replace(day=1)
        while month <= route_end:
            jobs.append((month.isoformat(), origin, destination, route_end))
            month = (month + dt.timedelta(days=32)).replace(day=1)
    jobs.sort()
    planned_queries=len(jobs)
    if not token: jobs=[]
    query_count = len(jobs)
    print(f'采集计划：{len(ends)} 个单向城市航线，{query_count} 个航线/月请求，出发日期 {start} 至 {max(ends.values())}。')
    def query_month(job):
        month, origin, destination, route_end = job
        if time.monotonic() >= deadline_at:
            return None, None
        query = urllib.parse.urlencode(dict(origin=origin,destination=destination,month=month,currency='cny',one_way='true',show_to_affiliates='false',limit=31))
        request = urllib.request.Request('https://api.travelpayouts.com/v2/prices/month-matrix?'+query,headers={'X-Access-Token':token})
        payload = None
        for attempt in range(2):
            with gate:
                time.sleep(max(0, next_request[0] - time.monotonic()))
                next_request[0] = time.monotonic() + 0.35
            try:
                with urllib.request.urlopen(request,timeout=10) as response:
                    payload = json.load(response)
                if payload.get('success') is not True or not isinstance(payload.get('data'),list) or str(payload.get('currency','cny')).lower()!='cny':
                    raise ValueError('invalid response')
                break
            except Exception:
                payload = None
                time.sleep(2**attempt)
        return payload, dt.datetime.now(UTC)
    readers = {}
    if token:
      with ThreadPoolExecutor(max_workers=7) as pool:
        readers = {kind:pool.submit(supplement,kind,token,ends,start,deadline_at,config['cities'])
                   for kind in ('latest','nearby')}
        for (month, origin, destination, route_end), (payload, received) in zip(jobs, pool.map(query_month, jobs)):
            if payload is None:
                errors.append(dict(route=f'{origin}-{destination}',month=month,reason='请求失败；未使用旧报价补充'))
            else:
                for row in payload['data']:
                    fare = normalize(row,origin,destination,start,route_end,now=received,collected_at=received)
                    if fare: fares.append(fare)

    matrix_failed = len(errors)
    sources = dict(travelpayouts=dict(status='not_configured' if not token else 'failed' if matrix_failed==query_count else 'partial' if matrix_failed else 'ok',
                   planned=planned_queries, queries=query_count, successful=query_count-matrix_failed,failed=matrix_failed,accepted=len(fares)))
    for kind,reader in readers.items():
        extra, failures, stats = reader.result()
        sources['aviasales_'+kind] = stats
        fares.extend(extra)
        errors.extend(failures)
    finished = dt.datetime.now(UTC)
    serpapi_key = os.getenv('SERPAPI_KEY')
    serpapi_errors = []
    serpapi_queries = 0
    serpapi_status = 'not_configured'
    serpapi_accepted = 0
    serpapi_metrics = dict(planned=0, checks=[])
    discoveries=[]
    if serpapi_key:
        base_candidates = latest_prices(f for f in fares if finished - dt.datetime.fromisoformat(f['found_at']) <= dt.timedelta(hours=48))
        extra, serpapi_errors, serpapi_queries, serpapi_status = collect_serpapi(
            base_candidates, serpapi_key, os.getenv('SERPAPI_MAX_QUERIES', '2'),
            config['cities'], finished, metrics=serpapi_metrics, discoveries=discoveries if os.getenv('SERPAPI_CALENDAR','1')=='1' else None
        )
        serpapi_accepted = len(extra)
        fares.extend(extra)
        errors.extend(dict(route=e['route'], month=e['date'], reason='SerpApi '+e['reason']) for e in serpapi_errors)
    # Scrappa free plan: key-only, at most two scheduled calls per run
    # (248 calls/31 days on the 6-hour schedule; no additional push/manual runs).
    # Explicit opt-in, no automatic payments. SearchApi is a one-time trial,
    # only use on explicit manual collection when its flag and key are present.
    for provider, key, enabled in (
        ('scrappa',os.getenv('SCRAPPA_API_KEY'),os.getenv('SCRAPPA_ENABLED','0')=='1' and os.getenv('GITHUB_EVENT_NAME')=='schedule'),
        ('searchapi',os.getenv('SEARCHAPI_KEY'),os.getenv('SEARCHAPI_TRIAL_ENABLED','0')=='1' and os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'),
    ):
        info=dict(status='not_configured' if not key else 'disabled_config',queries=0,failed=0,accepted=0,checks=[])
        sources[provider]=info
        if not key or not enabled: continue
        checks=serpapi_candidates(fares,config['cities'],finished,2 if provider=='scrappa' else 1)
        for i,(a,b,d) in enumerate(checks):
            c=dict(origin=a,destination=b,date=d,status='not_checked',accepted=0)
            info['checks'].append(c)
            # Alternate calendar and concrete route by time slot.
            cal=provider=='searchapi' or i==int(finished.timestamp()//(6*3600))%2
            if cal: c['kind']='calendar_discovery'
            info['queries']+=1
            try:
                if cal:
                    extra=multisource.calendar(provider,a,b,d,key,config['cities'],finished)
                    discoveries.extend(extra)
                else:
                    limit_day=(finished.astimezone(TZ).date()+dt.timedelta(days=329)).isoformat()
                    d=min(d,limit_day); c['date']=d
                    extra=multisource.scrappa_search(a,b,d,key,config['cities'])
                    fares.extend(extra)
                info['accepted']+=len(extra)
                c.update(status='candidate_unverified' if extra else 'checked_no_candidates',accepted=len(extra))
            except Exception as exc:
                c['status']='failed'
                info['failed']+=1
                code=getattr(exc,'code',None)
                errors.append(dict(route=f'{a}-{b}',month=d,reason=provider+' '+str(code or type(exc).__name__)))
                if code in (401,402,403,429,503): break
        info['status']='partial' if info['failed'] else 'ok' if info['accepted'] else 'no_results'
    duffel_token = os.getenv('DUFFEL_ACCESS_TOKEN')
    duffel_errors = []
    duffel_queries = 0
    if duffel_token and duffel_token.startswith('duffel_live_'):
        base_candidates = latest_prices(f for f in fares if finished - dt.datetime.fromisoformat(f['found_at']) <= dt.timedelta(hours=48))
        extra, duffel_errors, duffel_queries = collect_duffel(
            base_candidates, duffel_token, max(1, min(100, int(os.getenv('DUFFEL_MAX_QUERIES', '20'))))
        )
        fares.extend(extra)
        errors.extend(dict(route=e['route'], month=e['date'], reason='Duffel '+e['reason']) for e in duffel_errors)
    flightapi_key = os.getenv('FLIGHTAPI_KEY')
    flightapi_errors = []
    flightapi_queries = 0
    flightapi_enabled = os.getenv('FLIGHTAPI_MAX_QUERIES', '0') == '1'
    if flightapi_key and flightapi_enabled:
        base_candidates = latest_prices(f for f in fares if finished - dt.datetime.fromisoformat(f['found_at']) <= dt.timedelta(hours=48))
        extra, flightapi_errors, flightapi_queries = collect_flightapi(
            base_candidates, flightapi_key, 1
        )
        fares.extend(extra)
        errors.extend(dict(route=e['route'], month=e['date'], reason='FlightAPI '+e['reason']) for e in flightapi_errors)
    finished = dt.datetime.now(UTC)
    unique = latest_prices(f for f in fares if finished - dt.datetime.fromisoformat(f['found_at']) <= dt.timedelta(hours=48))
    coverage = {f'{a}-{b}': limit.isoformat() for (a, b), limit in ends.items()}
    successful = query_count - matrix_failed
    # A successful empty search is evidence of no candidates for its checked
    # scope. A skipped or failed search is not. Preserve the previous published
    # snapshot (including its actual timestamp) if no provider succeeded.
    source_success = any(v.get('queries',0)>v.get('failed',0) for v in sources.values())
    source_success = source_success or any(n>len(failures) for n,failures in (
        (serpapi_queries,serpapi_errors),(duffel_queries,duffel_errors),(flightapi_queries,flightapi_errors)))
    if not unique and not discoveries and not source_success:
        raise SystemExit('所有已启用数据源均未成功完成查询；保留上一份票价快照和原更新时间，不发送本轮低价提醒。')
    incomplete = not token or bool(errors) or any(v.get('skipped') for v in sources.values())
    status = 'partial' if incomplete else 'ok' if unique or discoveries else 'no_results'
    result = dict(status=status, updated_at=finished.isoformat(), collected_at=collected_at.isoformat(),
                  coverage_start=start.isoformat(), coverage_end=max(ends.values()).isoformat(),
                  route_count=len(ends), query_count=query_count, successful_queries=successful,
                  failed_queries=matrix_failed, coverage_by_route=coverage,
                  sources=dict(**sources,
                               serpapi=dict(status=serpapi_status, queries=serpapi_queries, failed=len(serpapi_errors), accepted=serpapi_accepted, **serpapi_metrics),
                               duffel=dict(status='not_configured' if not duffel_token or not duffel_token.startswith('duffel_live_') else ('partial' if duffel_errors else 'ok'), queries=duffel_queries, failed=len(duffel_errors)),
                               flightapi=dict(status='not_configured' if not flightapi_key else 'disabled_config' if not flightapi_enabled else ('partial' if flightapi_errors else 'ok'), queries=flightapi_queries, failed=len(flightapi_errors))),
                  fares=unique, calendar_candidates=discoveries, errors=errors)
    compare_published(result)
    target=ROOT/'public/data/fares.json'
    temp=target.with_suffix('.tmp')
    temp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    temp.replace(target)
    print(f'采集完成：{len(unique)} 条有效报价；{successful}/{query_count} 个航线/月请求成功；月历失败 {matrix_failed} 个。')

if __name__=='__main__': main()
