"""Collect cached CNY fares. Token stays in environment, never in public JSON."""
import datetime as dt
import json
import os
from pathlib import Path
import time
import urllib.request
import urllib.parse
try:
    from destinations import catalog, expand_config
    from oneway import deadline, directions, load_watches
except ModuleNotFoundError:
    from scripts.destinations import catalog, expand_config
    from scripts.oneway import deadline, directions, load_watches

ROOT = Path(__file__).resolve().parents[1]
UTC = dt.timezone.utc
TZ = dt.timezone(dt.timedelta(hours=8))

def normalize(row, origin, destination, start, end, now=None, collected_at=None):
    try:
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
            source_record_id=str(row.get('id')) if row.get('id') is not None else None,
            flight_number=str(flight_number) if flight_number else None,
            airline=str(airline) if airline else None,
            taxes_status='not_itemized', taxes_cny=None,
            baggage_status='not_provided', baggage_allowance=None,
            verification_status='cached_unverified',
            verification_note='缓存参考价；未验证具体可售航班、税费及行李，需在出票平台重新核价'
        )
    except (KeyError, ValueError, TypeError, OverflowError):
        return None

def route_ends(routes, policy, start, base_end, watches=()):
    ends = {tuple(route): base_end for route in routes}
    if not policy['enabled']:
        return ends
    departure_end = dt.date.fromisoformat(policy['depart_end'])
    for home in policy['homes']:
        for dest in policy['destinations']:
            if policy['mode'] != 'back':
                ends[home, dest] = max(base_end, departure_end)
            if policy['mode'] != 'out':
                days = policy['max_stay'] if policy['mode'] == 'round' else 0
                ends[dest, home] = max(base_end, departure_end + dt.timedelta(days=days))
    for watch in watches:
        for route in directions(watch):
            ends[route] = max(ends.get(route, base_end), deadline(start, watch))
    return ends

def latest_prices(fares):
    # Keep the cheapest eligible quote per flight day and stop count. If
    # prices tie, prefer the latest discovery for the freshness indicator.
    result = {}
    for fare in fares:
        key = (fare['origin'], fare['destination'], fare['date'], fare['stops'])
        previous = result.get(key)
        if not previous or (fare['price'], -dt.datetime.fromisoformat(fare['found_at']).timestamp()) < (
            previous['price'], -dt.datetime.fromisoformat(previous['found_at']).timestamp()
        ):
            result[key] = fare
    return list(result.values())

def main():
    token = os.getenv('TRAVELPAYOUTS_TOKEN')
    if not token:
        raise SystemExit('请先设置 TRAVELPAYOUTS_TOKEN 环境变量或仓库 Secret；已有票价不会被覆盖。')
    config = json.loads((ROOT/'public/data/config.json').read_text())
    start = dt.datetime.now(TZ).date()
    end = start + dt.timedelta(days=365)
    policy=json.loads((ROOT/'notifications.json').read_text())
    config=expand_config(config,policy)
    ends = route_ends(config['routes'], policy, start, end, load_watches(ROOT, catalog()))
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
    query_count = len(jobs)
    print(f'采集计划：{len(ends)} 个单向城市航线，{query_count} 个航线/月请求，出发日期 {start} 至 {max(ends.values())}。')
    def query_month(job):
        month, origin, destination, route_end = job
        if time.monotonic() >= deadline_at:
            return None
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
                if payload.get('success') is not True or not isinstance(payload.get('data'),list):
                    raise ValueError('invalid response')
                break
            except Exception:
                payload = None
                time.sleep(2**attempt)
        return payload
    with ThreadPoolExecutor(max_workers=5) as pool:
        for (month, origin, destination, route_end), payload in zip(jobs, pool.map(query_month, jobs)):
            if payload is None:
                errors.append(dict(route=f'{origin}-{destination}',month=month,reason='请求失败；未使用旧报价补充'))
            else:
                for row in payload['data']:
                    fare = normalize(row,origin,destination,start,route_end,now=dt.datetime.now(UTC),collected_at=collected_at)
                    if fare: fares.append(fare)

    if len(errors)==query_count:
        raise SystemExit('全部请求失败，保留上次数据；请检查 Token 权限和供应商状态。')
    finished = dt.datetime.now(UTC)
    unique = latest_prices(f for f in fares if finished - dt.datetime.fromisoformat(f['found_at']) <= dt.timedelta(hours=48))
    coverage = {f'{a}-{b}': limit.isoformat() for (a, b), limit in ends.items()}
    successful = query_count - len(errors)
    result = dict(status='partial' if errors else 'ok', updated_at=finished.isoformat(), collected_at=collected_at.isoformat(),
                  coverage_start=start.isoformat(), coverage_end=max(ends.values()).isoformat(),
                  route_count=len(ends), query_count=query_count, successful_queries=successful,
                  failed_queries=len(errors), coverage_by_route=coverage, fares=unique, errors=errors)
    target=ROOT/'public/data/fares.json'
    temp=target.with_suffix('.tmp')
    temp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    temp.replace(target)
    print(f'采集完成：{len(unique)} 条有效报价；{successful}/{query_count} 个航线/月请求成功；失败 {len(errors)} 个。')

if __name__=='__main__': main()
