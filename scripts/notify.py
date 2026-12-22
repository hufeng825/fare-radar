"""Server-side notifications. No secrets or recipient addresses in state/public assets."""
import argparse
import base64
from collections import defaultdict
import datetime as dt
from email.message import EmailMessage
import hashlib
import json
import math
import os
from pathlib import Path
import re
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
try:
    from destinations import catalog, expand_config, route_allowed
    from oneway import deadline, directions, load_watches
except ModuleNotFoundError:
    from scripts.destinations import catalog, expand_config, route_allowed
    from scripts.oneway import deadline, directions, load_watches

ROOT = Path(__file__).resolve().parents[1]
BRANCH = 'notification-state'
STATE_PATH = '.notification-state/state.json'
TZ = dt.timezone(dt.timedelta(hours=8))

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def key(fare):
    parts=[str(fare[k]) for k in ('origin','destination','date','stops')]
    if fare.get('returnFare'):parts += [fare['returnFare']['date'],str(fare['returnFare']['stops'])]
    return digest('|'.join(parts))

def day_key(fare):
    # A different return date or stop count is another option for the same
    # departure, not another WeChat alert at the same price.
    direction = 'round' if fare.get('returnFare') else 'one-way'
    return digest('|'.join(('day', direction, fare['origin'], fare['destination'], fare['date'])))

def candidates(fares, config, routes, now):
    first=now.astimezone(TZ).date()
    last=first+dt.timedelta(days=config.get('horizon_days',90))
    if config.get('depart_end'):
        first=max(first,dt.date.fromisoformat(config['depart_start']))
        last=dt.date.fromisoformat(config['depart_end'])+dt.timedelta(days=config.get('max_stay',0) if config.get('mode')=='round' else 0)
    cap=min(config['budget_cny'],config.get('per_leg_budget_cny',config['budget_cny']))
    cheapest={}
    for fare in fares:
        try:
            price=float(fare['price'])
            date=dt.date.fromisoformat(fare['date'])
            found=dt.datetime.fromisoformat(fare['found_at'].replace('Z','+00:00'))
            fresh=0 <= (now-found).total_seconds() <= 48*3600
            stops = fare['stops']
            if ((fare['origin'], fare['destination']) not in routes or fare['currency'] != 'CNY'
                    or type(fare['price']) not in (int, float) or not math.isfinite(price) or not 0 < price <= cap
                    or not first <= date <= last or not fresh or type(stops) is not int or stops < 0
                    or (config['direct_only'] and stops != 0)):
                continue
            k=key(fare)
            if k not in cheapest or price<cheapest[k]['price']:
                cheapest[k]=fare
        except (KeyError,ValueError,TypeError,OverflowError):
            continue
    available=sorted(cheapest.values(),key=lambda f:f['price'])
    if not config.get('mode'):return available
    homes=config['homes'];destinations=config['destinations'];mode=config['mode']
    outbound=[f for f in available if f['origin'] in homes and f['destination'] in destinations and f['date']<=config['depart_end']]
    if mode=='out':return outbound
    if mode=='back':return [f for f in available if f['origin'] in destinations and f['destination'] in homes and f['date']<=config['depart_end']]
    by_route = defaultdict(list)
    for fare in available:
        by_route[fare['origin'], fare['destination']].append(fare)
    pairs=[]
    for a in outbound:
        for b in by_route[a['destination'], a['origin']]:
            days=(dt.date.fromisoformat(b['date'])-dt.date.fromisoformat(a['date'])).days
            if config['min_stay']<=days<=config['max_stay'] and a['price']+b['price']<=config['budget_cny']:
                pairs.append(dict(a,price=a['price']+b['price'],outbound_price=a['price'],returnFare=b))
    return sorted(pairs,key=lambda f:f['price'])

def single_leg_candidates(fares, watch, direct_only, now):
    # Constrain the route set up front. Without a trip mode, candidates()
    # evaluates each directional fare independently.
    config = dict(budget_cny=watch['budget_cny'], horizon_days=watch['horizon_days'],
                  direct_only=direct_only)
    return candidates(fares, config, set(directions(watch)), now)

def opportunity_order(fare):
    back = fare.get('returnFare', {})
    found = dt.datetime.fromisoformat(fare['found_at'].replace('Z', '+00:00')).timestamp()
    if back:
        found = min(found, dt.datetime.fromisoformat(back['found_at'].replace('Z', '+00:00')).timestamp())
    return (fare['price'], fare['stops'] + back.get('stops', 0), -found,
            fare['date'], fare['origin'], fare['destination'], back.get('date', ''))

def select(fares, channel, config, today, stats=None):
    if stats is None:
        stats = {}
    stats.update(repeated=0, cooldown=0)
    if channel.get('day')==today and channel.get('digests',0)>=config['max_digests_per_day']:
        return []
    sent = channel.get('sent', {})
    best_by_day = {}
    previous_by_day = {}
    for fare in sorted(fares, key=opportunity_order):
        group = day_key(fare)
        best_by_day.setdefault(group, fare)
        # Read both the old exact-itinerary records and the new day records.
        for record in (sent.get(group), sent.get(key(fare))):
            if record:
                previous_by_day[group] = min(previous_by_day.get(group, math.inf), record['price'])
    by_route = defaultdict(list)
    per_route = config.get('max_per_route', config['max_items_per_digest'])
    for group, fare in best_by_day.items():
        previous = previous_by_day.get(group)
        if previous is not None and previous - fare['price'] < min(config['min_drop_cny'], previous * 0.10):
            stats['repeated'] += 1
            continue
        route = (fare['origin'], fare['destination'], bool(fare.get('returnFare')))
        if len(by_route[route]) < per_route:
            by_route[route].append(dict(fare, alert_drop=previous - fare['price']) if previous is not None else fare)
    pool = [f for rows in by_route.values() for f in rows]
    if config.get('balance_regions'):
        return balanced(pool, channel, config['max_items_per_digest'], today, catalog(), stats)
    picked = []
    for level in range(per_route):
        for group in by_route.values():
            if level < len(group):
                picked.append(group[level])
                if len(picked) >= config['max_items_per_digest']:
                    return picked
    return picked

def market(f):
    outbound = f['origin'] in ('HGH', 'SHA', 'PVG')
    city = f['destination'] if outbound else f['origin']
    return city, 'round' if f.get('returnFare') else 'out' if outbound else 'back'


def balanced(pool, channel, limit, today, cities, stats=None):
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=7)).isoformat()
    recent = channel.get('last_jeju', '') > cutoff
    options = {}
    for f in sorted(pool, key=opportunity_order):
        city, kind = market(f)
        if city == 'CJU' and recent and not f.get('alert_drop'):
            if stats is not None:
                stats['cooldown'] += 1
            continue
        options.setdefault((city, kind), f)
    def is_japan(city):
        return cities.get(city, {}).get('region') == '日本'

    chosen, regions, kinds, used = [], set(), set(), {}
    counts = {k: sum(kind == k for _, kind in options) for k in ('out', 'back')}
    while options and len(chosen) < limit:
        # Reserve the last slot for an eligible Hangzhou fare when Japan
        # already leads the digest and Hong Kong/Korea is also available.
        prefer_hangzhou = (len(chosen) == limit - 1 and '日本' in regions
                           and not regions.intersection(('香港', '韩国')))

        def rank(pair):
            city, kind = pair
            region = cities.get(city, {}).get('region')
            home = options[pair]['destination'] if kind == 'back' else options[pair]['origin']
            priority = 0 if is_japan(city) else 1
            if prefer_hangzhou and home == 'HGH' and region in ('香港', '韩国'):
                priority = -1
            return (priority, kind not in counts or kind in kinds, region in regions,
                    city == 'CJU', counts.get(kind, 0) != 1, kind in kinds,
                    city in used, opportunity_order(options[pair]))
        city, kind = min(options, key=rank)
        f = options.pop((city, kind))
        if city in used and (city == 'CJU' or kind in kinds or kind == 'round'
                             or used[city] == 'round'):
            continue
        chosen.append(f)
        regions.add(cities.get(city, {}).get('region'))
        kinds.add(kind)
        used[city] = kind
    return sorted(chosen, key=lambda fare: (
        not is_japan(market(fare)[0]), opportunity_order(fare)
    ))


def mark(channel, fares, today):
    count=channel.get('digests',0) if channel.get('day')==today else 0
    sent={k:v for k,v in channel.get('sent',{}).items() if v['date']>=today}
    for f in fares:
        if market(f)[0] == 'CJU':
            channel['last_jeju'] = today
        record = dict(price=f['price'], date=f['date'])
        sent[key(f)] = sent[day_key(f)] = record
    channel.update(day=today,digests=count+1,sent=sent)

def google_link(origin,destination,date,return_date=None):
    def var(n):
        a=[]
        while n>127:a.append((n&127)|128);n>>=7
        return bytes(a+[n])
    def msg(k,b):return var(k*8+2)+var(len(b))+b
    def string(k,t):return msg(k,t.encode())
    # SHA denotes Shanghai metro in provider data; include Pudong and Hongqiao.
    def place(code):return b'\x08\x03'+string(2,'/m/06wjf') if code=='SHA' else b'\x08\x01'+string(2,code)
    def leg(a,b,d):return msg(3,string(2,d)+msg(13,place(a))+msg(14,place(b)))
    data=b'\x08\x1c\x10\x02'+leg(origin,destination,date)+(leg(destination,origin,return_date) if return_date else b'')+bytes([64,1,72,1,152,1,1 if return_date else 2])
    return 'https://www.google.com/travel/flights/search?'+urllib.parse.urlencode(dict(tfs=base64.urlsafe_b64encode(data).decode().rstrip('='),hl='zh-CN',curr='CNY',gl='CN'))

def search_link(fare):
    city, mode = market(fare)
    home = fare['destination'] if mode == 'back' else fare['origin']
    params = dict(mode=mode, home=home, query=city, start=fare['date'], end=fare['date'], group='all')
    if mode == 'round':
        params['lo'] = params['hi'] = (dt.date.fromisoformat(fare['returnFare']['date']) -
                                       dt.date.fromisoformat(fare['date'])).days
    return 'https://hufeng825.github.io/fare-radar/?' + urllib.parse.urlencode(params)


def watch_summary(eligible, watch, direct_only, now):
    # Evaluate both directions before applying the price cap, for the gap display.
    options = single_leg_candidates(eligible, dict(watch, budget_cny=math.inf), direct_only, now)
    matches = [f for f in options if f['price'] <= watch['budget_cny']]
    summary = dict(matches=len({day_key(f) for f in matches}), lows={})
    for f in sorted(options, key=opportunity_order):
        kind = market(f)[1]
        summary['lows'].setdefault(kind, {k: f[k] for k in ('origin', 'destination', 'date', 'price', 'stops')})
    return matches, summary


def message(fares,cities,test=False,markdown=True):
    if test:
        return '候鸟机票雷达 · 通道测试','这是一条推送通道测试消息，不含真实机票报价。\n收到后请回到 Codex 确认邮件/微信实际送达。'
    best=fares[0]
    arrow='⇄' if best.get('returnFare') else '→'
    title=f"¥{best['price']:g} {cities[best['origin']]['name']}{arrow}{cities[best['destination']]['name']} · {len(fares)}条低价"
    def link(label, url):
        return f'[{label}]({url})' if markdown else f'{label}：{url}'
    def stops(fare):
        return '直飞' if fare['stops'] == 0 else f"{fare['stops']} 次中转"
    def local_time(fare):
        found = dt.datetime.fromisoformat(fare['found_at'].replace('Z', '+00:00'))
        return found.astimezone(TZ).strftime('%m-%d %H:%M')
    lines = ['人民币 / 成人经济舱 · 搜索缓存，机场、含税实付和余票待核实']
    for f in fares:
        a, b = cities[f['origin']]['name'], cities[f['destination']]['name']
        back = f.get('returnFare')
        reason = f"降价 ¥{f['alert_drop']:g}" if f.get('alert_drop') else '新发现'
        route = f"{a} {'⇄' if back else '→'} {b} · ¥{f['price']:g} · {reason}"
        lines.append('### ' + route if markdown else route)
        out_link = google_link(f['origin'], f['destination'], f['date'])
        if back:
            stay = (dt.date.fromisoformat(back['date']) - dt.date.fromisoformat(f['date'])).days
            lines.extend([
                f"{f['date']} 去 / {back['date']} 回 · {stay} 晚 · 两张独立单程",
                f"去程 ¥{f['outbound_price']:g}（{stops(f)}） · 返程：¥{back['price']:g}（{stops(back)}）",
                ' · '.join((link('查往返', google_link(f['origin'], f['destination'], f['date'], back['date'])),
                           link('核实去程', out_link), link('核实返程', google_link(back['origin'], back['destination'], back['date'])))),
                f'缓存发现（北京时间） 去 {local_time(f)} / 回 {local_time(back)}'
            ])
        else:
            cap = f" · 上限 ¥{f['watch_budget']:g}" if 'watch_budget' in f else ''
            lines.extend([f"{f['date']} 出发 · 单程 · {stops(f)}{cap} · 缓存发现 {local_time(f)}（北京时间）",
                          link('核实单程', out_link)])
        lines.append(link('查看当天同路线报价', search_link(f)))
    lines.append(link('查看各地低价排行', 'https://hufeng825.github.io/fare-radar/'))
    return title,'\n\n'.join(lines)

def send_email(title,body):
    msg=EmailMessage()
    msg['Subject']=title
    msg['From']=os.environ['SMTP_USER']
    msg['To']=os.environ['EMAIL_TO']
    msg.set_content(body)
    with smtplib.SMTP_SSL(os.getenv('SMTP_HOST','smtp.qq.com'),int(os.getenv('SMTP_PORT','465')),timeout=30,context=ssl.create_default_context()) as server:
        server.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD'])
        refused=server.send_message(msg)
        if refused: raise RuntimeError('Recipient refused')

def send_wechat(title,body):
    token=os.environ['SERVERCHAN_SENDKEY']
    if not re.fullmatch(r'SCT[A-Za-z0-9]+',token):
        raise ValueError('Expect ServerChan Turbo SCT SendKey')
    payload=urllib.parse.urlencode(dict(title=title[:32],desp=body,short=title[:32])).encode()
    req=urllib.request.Request('https://sctapi.ftqq.com/'+token+'.send',data=payload,method='POST')
    with urllib.request.urlopen(req,timeout=30) as response:
        result=json.load(response)
    if result.get('code')!=0: raise RuntimeError('Provider rejected notification')

class State:
    def __init__(self,path=None):
        self.path=Path(path) if path else None
        self.repo=os.getenv('GITHUB_REPOSITORY')
        self.token=os.getenv('GITHUB_TOKEN')
        self.sha=None
        if not self.path and not (self.repo and self.token):
            raise RuntimeError('State requires --state path or GitHub repository credentials')
    def api(self,path,method='GET',data=None):
        req=urllib.request.Request('https://api.github.com/repos/'+self.repo+'/'+path,data=json.dumps(data).encode() if data is not None else None,method=method,headers={'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=30) as response: return json.load(response)
    def load(self):
        if self.path:
            return json.loads(self.path.read_text()) if self.path.exists() else {'version':1,'channels':{}}
        try: self.api('git/ref/heads/'+BRANCH)
        except urllib.error.HTTPError as exc:
            if exc.code!=404: raise
            base=self.api('git/ref/heads/'+os.getenv('GITHUB_DEFAULT_BRANCH','main'))['object']['sha']
            self.api('git/refs','POST',dict(ref='refs/heads/'+BRANCH,sha=base))
        try:
            result=self.api('contents/'+STATE_PATH+'?ref='+BRANCH)
        except urllib.error.HTTPError as exc:
            if exc.code==404: return {'version':1,'channels':{}}
            raise
        self.sha=result['sha']
        return json.loads(base64.b64decode(result['content']))
    def save(self,state):
        content=json.dumps(state,ensure_ascii=False,indent=2)
        if self.path:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            tmp=self.path.with_suffix('.tmp');tmp.write_text(content);tmp.replace(self.path)
        else:
            payload=dict(message='Persist notification deduplication state',content=base64.b64encode(content.encode()).decode(),branch=BRANCH)
            if self.sha: payload['sha']=self.sha
            result=self.api('contents/'+STATE_PATH,'PUT',payload)
            self.sha=result['content']['sha']

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--state',help='Local persistent state file; never put under public/')
    parser.add_argument('--test',action='store_true',help='Send a channel test, no fabricated fares')
    args=parser.parse_args()
    cfg=json.loads((ROOT/'notifications.json').read_text())
    routecfg=json.loads((ROOT/'public/data/config.json').read_text())
    known = catalog()
    routecfg=expand_config(routecfg,cfg,known)
    watches = load_watches(ROOT, known)
    for watch in watches:
        routecfg = expand_config(routecfg, watch, known)
    allowed_routes = {tuple(route) for route in routecfg['routes']}
    cities = {**known, **routecfg['cities']}
    now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(TZ).date().isoformat()
    report = {'checked_at': now.isoformat(), 'status': 'checking', 'matches': 0, 'channels': {}}
    if watches:
        report['one_way'] = [
            {'name': watch['name'], 'budget_cny': watch['budget_cny'], 'days': watch['horizon_days'],
             'homes': watch['homes'], 'destinations': watch['destinations'],
             'direct_only': cfg['direct_only'], 'priority': '日本' in watch['regions'], 'matches': None, 'wechat_items': 0}
            for watch in watches
        ]
    def report_status(status):
        if not args.test:
            report['status'] = status
            path = ROOT/'public/data/alerts.json'
            temp = path.with_suffix('.tmp')
            temp.write_text(json.dumps(report, ensure_ascii=False))
            temp.replace(path)

    if not cfg.get('enabled',True):
        report_status('paused')
        print('Monitoring paused by saved policy.');return
    enabled=[]
    if cfg.get('email_enabled',True) and all(os.getenv(k) for k in ['SMTP_USER','SMTP_PASSWORD','EMAIL_TO']):
        enabled.append(('email',digest(os.environ['EMAIL_TO']+os.environ['SMTP_USER']),send_email))
    if cfg.get('wechat_enabled',True) and os.getenv('SERVERCHAN_SENDKEY'):
        enabled.append(('wechat',digest(os.environ['SERVERCHAN_SENDKEY']),send_wechat))
    if not enabled:
        report_status('unconfigured')
        print('No notification channels configured; skipped.');return
    report['channels'] = {name: {'status': 'checking'} for name, _, _ in enabled}
    report_status('checking')
    store=State(args.state);state=store.load()
    if state.get('version')!=1 or not isinstance(state.get('channels'),dict):
        raise RuntimeError('Invalid state; refusing to reset and duplicate notifications')
    if args.test: fares=[]
    else:
        snapshot=json.loads((ROOT/'public/data/fares.json').read_text())
        if snapshot.get('status') not in ['ok','partial']:
            report_status('no_snapshot')
            print('No configured fare snapshot; skipped.');return
        updated=dt.datetime.fromisoformat(snapshot['updated_at'].replace('Z','+00:00'))
        if not 0<=(now-updated).total_seconds()<=24*3600:
            report_status('stale')
            print('Snapshot stale; skipped.');return
        eligible = [fare for fare in snapshot['fares']
                    if isinstance(fare, dict) and route_allowed(fare.get('origin'), fare.get('destination'), cities)]
        fares = candidates(eligible, cfg, allowed_routes, now)
        for watch, summary in zip(watches, report.get('one_way', [])):
            rows, details = watch_summary(eligible, watch, cfg['direct_only'], now)
            summary.update(details)
            fares.extend(dict(fare, watch_budget=watch['budget_cny'], watch_name=watch['name']) for fare in rows)

            # Rolling round trips follow the same home cities as their single-leg watch.
            rolling = dict(cfg, homes=watch['homes'], destinations=watch['destinations'], mode='round',
                           depart_start=today, depart_end=deadline(dt.date.fromisoformat(today), watch).isoformat(),
                           budget_cny=1000, per_leg_budget_cny=1000, min_stay=3, max_stay=14)
            fares.extend(candidates(eligible, rolling, allowed_routes, now))
        report['matches'] = len({day_key(fare) for fare in fares})
    if not args.test:
        report['snapshot_at'] = snapshot['updated_at']
    failures=0
    verified_state = False
    for name,target,send in enabled:
        channel=state['channels'].setdefault(name+':'+target,{})
        stats = report['channels'][name]
        stats['digests_today'] = channel.get('digests', 0) if channel.get('day') == today else 0
        stats['daily_limit'] = cfg['max_digests_per_day']
        picked=select(fares,channel,dict(cfg, balance_regions=True),today,stats)
        limited=channel.get('day')==today and channel.get('digests',0)>=cfg['max_digests_per_day']
        if limited or (not picked and not args.test):
            report['channels'][name]['status'] = ('daily_limit' if limited else 'cooldown' if stats['cooldown'] else 'already_seen' if fares else 'no_match')
            print(name+': no new eligible opportunities or daily limit reached.');continue
        # Verify persistence before the first send. A later write failure stops subsequent sends.
        if not verified_state:
            store.save(state)
            verified_state = True
        title,body=message(picked,routecfg['cities'],args.test,markdown=name=='wechat')
        try: send(title,body)
        except Exception:
            failures+=1
            report['channels'][name]['status'] = 'failed'
            print(name+': delivery failed; state not marked, inspect channel configuration.');continue
        mark(channel,picked,today)
        store.save(state)
        stats.update(status='accepted', count=len(picked), digests_today=channel['digests'])
        if name == 'wechat':
            for summary in report.get('one_way', []):
                summary['wechat_items'] = sum(fare.get('watch_name') == summary['name'] for fare in picked)
        print(name+': provider accepted notification; confirm receipt on your device.')
    report_status('failed' if failures else 'checked')
    if failures: raise SystemExit(1)

if __name__=='__main__':
    try: main()
    except Exception:
        # Exceptions can contain SendKey URLs, SMTP addresses or auth details.
        raise SystemExit('Notification failed; no sensitive exception details logged. Check configuration/state permissions.')
