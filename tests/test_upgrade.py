import datetime as dt
import unittest
from scripts import notify
from scripts.compare import compare

NOW = dt.datetime.fromisoformat('2026-12-22T04:00:00+00:00')
FARE = dict(origin='HGH', destination='CJU', date='2027-03-01', price=470, currency='CNY',
            found_at=NOW.isoformat(), stops=0, source_id='matrix')


class Upgrade(unittest.TestCase):
    def test_previous_only_for_comparable_recent_quotes(self):
        before = dict(status='partial', updated_at=NOW.isoformat(), fares=[
            dict(FARE, price=500), dict(FARE, price=1, stops=1), dict(FARE, price=2, source_id='other'),
            dict(FARE, price=3, currency='USD'), dict(FARE, price=4, date='2027-03-02')])
        current = dict(updated_at=(NOW + dt.timedelta(hours=6)).isoformat(), fares=[FARE.copy()])
        compare(current, before)
        self.assertEqual(current['fares'][0]['previous_price'], 500)
        current = dict(updated_at=(NOW + dt.timedelta(hours=25)).isoformat(), fares=[FARE.copy()])
        compare(current, before)
        self.assertNotIn('compared_at', current)

    def test_lows_do_not_raise_budget_or_send_repeats(self):
        back = dict(FARE, origin='CJU', destination='HGH', price=510)
        watch = dict(budget_cny=500, homes=['HGH'], destinations=['CJU'], horizon_days=365)
        rows, report = notify.watch_summary([FARE, back], watch, False, NOW)
        self.assertEqual(rows, [FARE])
        self.assertEqual(report['lows']['back']['price'], 510)
        config = dict(balance_regions=True, min_drop_cny=50, max_items_per_digest=5, max_digests_per_day=4)
        stats = {}
        channel = dict(last_jeju='2026-12-20')
        self.assertFalse(notify.select(rows, channel, config, '2026-12-22', stats))
        self.assertEqual(stats['cooldown'], 1)
        notify.mark(channel, rows, '2026-12-22')
        self.assertFalse(notify.select(rows, channel, config, '2026-12-22', stats))
        self.assertEqual(stats['repeated'], 1)
        self.assertIn('mode=back', notify.search_link(back))
        link = notify.search_link(dict(FARE, returnFare=dict(back, date='2027-03-05')))
        self.assertIn('lo=4', link)
        self.assertIn('hi=4', link)
