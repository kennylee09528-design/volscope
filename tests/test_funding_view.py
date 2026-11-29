import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from funding_view import RATE_KEYS, classify, summary


def market(base, last):
    db = {k: {} for k in RATE_KEYS}
    day = date(2026, 10, 15)
    for repo, tri, eff, tail in [base]*20 + last:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        for key, val in zip(RATE_KEYS, (4+repo/100, 4, 4+tri/100, 4+eff/100, 4+(repo+tail)/100)):
            db[key][day.isoformat()] = val
        day += timedelta(days=1)
    return db, day


class TestFundingReadings(unittest.TestCase):
    def test_directions_and_persistence(self):
        norm, tight, easy = (1,0,-2,8), (5,2,0,11), (-1,-2,-2,8)
        for last, expected in (
            ([norm, norm, norm], '中性'), ([norm, norm, tight], '局部偏紧'),
            ([tight, tight, tight], '偏紧'), ([easy, easy, easy], '边际转松'),
        ):
            with self.subTest(expected=expected):
                db, day = market(norm, last)
                self.assertEqual(classify(db, day)[0], expected)

    def test_current_snapshot_and_stale_or_incomplete_data(self):
        recent=[(2,0,-2,7), (0,-2,-2,8), (1,-2,-2,7)]
        db, day = market((2,0,-2,8), recent)
        result = classify(db, day)
        self.assertEqual(result[0], '中性')
        self.assertEqual(result[2], (1,-2,-2,7))
        self.assertIsNone(classify(db, day+timedelta(days=10)))
        del db['SOFR99']
        self.assertIsNone(classify(db, day))
        self.assertIn('暂缓判断',summary(db, day, Path('missing.sqlite')))

    def test_stock_observation_separate_from_funding_direction(self):
        db, day = market((2,0,-2,8), [(1,-2,-2,7)]*3)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'quotes.sqlite'
            with sqlite3.connect(path) as conn:
                conn.execute('CREATE TABLE daily_close(day TEXT, rows TEXT)')
                conn.execute('INSERT INTO daily_close VALUES(?,?)',
                             (day.isoformat(),json.dumps({'vix':[32.00,'Cboe']})))
            html=summary(db, day, path)
            self.assertIn('美元隔夜融资 · 中性',html)
            self.assertIn('VIX 32.00',html)
            self.assertIn('判断依据',html)
