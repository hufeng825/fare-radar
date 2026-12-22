import datetime as dt
from pathlib import Path
import unittest

from scripts import collect, destinations, notify, oneway


ROOT = Path(__file__).resolve().parents[1]
NOW = dt.datetime(2026, 12, 13, 5, tzinfo=dt.timezone.utc)
TODAY = NOW.date()
WATCHES = oneway.load_watches(ROOT, destinations.catalog())


def fare(origin, destination, price, days=100, stops=0):
    return dict(origin=origin, destination=destination, price=price, stops=stops,
                date=(TODAY + dt.timedelta(days=days)).isoformat(), currency='CNY',
                found_at=NOW.isoformat())


class SingleLegTests(unittest.TestCase):
    def test_exact_caps_both_directions_no_pairing_and_rolling_horizon(self):
        rows = [
            fare('SHA', 'OSA', 800), fare('OSA', 'HGH', 750, days=365),
            fare('HGH', 'OSA', 801), fare('HGH', 'OSA', 600, days=366),
            fare('HGH', 'HKG', 500), fare('CJU', 'HGH', 490),
            fare('HGH', 'TAE', 480), fare('HGH', 'PUS', 501),
            fare('SEL', 'HGH', 410, stops=1), fare('SHA', 'SEL', 410),
            fare('HGH', 'FUK', 350)
        ]
        matches = {(r['origin'], r['destination']) for watch in WATCHES
                   for r in notify.single_leg_candidates(rows, watch, True, NOW)}
        self.assertEqual(matches, {('HGH','TAE'), ('CJU','HGH'), ('HGH','HKG'), ('HGH','FUK')})
        self.assertTrue(any(r['origin']=='SEL' for w in WATCHES for r in notify.single_leg_candidates(rows,w,False,NOW)))
        self.assertEqual(len({pair for w in WATCHES for pair in oneway.directions(w)}),318)

    def test_blocked_routes_cannot_return_through_either_watch_or_airport_alias(self):
        cities = destinations.catalog()
        blocked = {('SHA','HKG'), ('HKG','SHA'), ('SHA','SEL'), ('SEL','SHA'),
                   ('PVG','ICN'), ('GMP','PVG')}
        config = {'cities':cities, 'routes':list(blocked)}
        policy = dict(enabled=True, mode='round', homes=['SHA','HGH'], destinations=['HKG','SEL','OSA'],
                      depart_end='2027-10-01', max_stay=14)
        expanded = destinations.expand_config(config,policy,cities)
        self.assertTrue(blocked.isdisjoint(map(tuple,expanded['routes'])))
        ends = collect.route_ends(config['routes'],policy,TODAY,TODAY+dt.timedelta(days=180),WATCHES,cities=cities)
        self.assertTrue(blocked.isdisjoint(ends))
        self.assertTrue({('HGH','HKG'), ('SEL','HGH'), ('SHA','OSA'), ('OSA','SHA')} <= ends.keys())

    def test_extends_both_directions_without_truncating_existing_roundtrip_request(self):
        policy = dict(enabled=True, mode='round', homes=['SHA'], destinations=['OSA'],
                      depart_end='2027-12-31', max_stay=14)
        base_end = TODAY + dt.timedelta(days=180)
        year_end = TODAY + dt.timedelta(days=365)
        ends = collect.route_ends([('HGH','HKG'), ('HGH','TYO')], policy, TODAY, base_end, WATCHES)
        for direction in [('HGH','HKG'), ('HKG','HGH'), ('HGH','TAE'), ('TAE','HGH')]:
            self.assertEqual(ends[direction], year_end)
        self.assertEqual(ends['OSA','SHA'], dt.date.fromisoformat(policy['depart_end']) + dt.timedelta(days=policy['max_stay']))
        paused = collect.route_ends([('HGH','HKG')], dict(policy, enabled=False), TODAY, base_end, WATCHES)
        self.assertEqual(paused, {('HGH','HKG'): base_end})

    def test_single_leg_alert_shares_dedup_history_but_has_its_own_trip_type(self):
        single = fare('HGH','HKG', 495)
        summary = dict(single, watch_budget=500, watch_name=WATCHES[1]['name'])
        title, message = notify.message([summary], {'HGH':{'name':'杭州'},'HKG':{'name':'香港'}})
        self.assertIn('杭州→香港', title)
        self.assertIn('单程 · 直飞 · 上限 ¥500', message)
        self.assertNotEqual(notify.day_key(single), notify.day_key(dict(single, returnFare=single)))
