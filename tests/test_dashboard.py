import asyncio
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import daily_market
import dashboard


class RefreshTest(unittest.TestCase):
    def test_public_pages_archive_and_source_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'data.sqlite'
            site = root / 'site'
            site.mkdir()
            day = '2000-01-03'
            with sqlite3.connect(path) as conn:
                conn.execute(daily_market.DDL)
                conn.execute('INSERT INTO daily_close VALUES(?,?)', (day, json.dumps({'vix': [20, 'Test source']})))
            q = {'symbol':'TEST', 'name':'合成标的', 'unit':'点', 'fetchFailed':False,
                 'quote':{'value':120, 'at':946900000}}
            failed = {**q, 'fetchFailed':True, 'quote':None}
            async def run():
                with (patch.object(dashboard, 'SITE', site), patch.object(dashboard, 'DB', path),
                      patch.object(daily_market, 'refresh'),
                      patch.object(dashboard.liquidity, 'STORAGE', root),
                      patch.object(dashboard.liquidity, 'data', side_effect=[
                          ({}, [], datetime.now(daily_market.ET)), RuntimeError('offline')]),
                      patch.object(dashboard.yahoo_quotes, 'macro_snapshot', new=AsyncMock(side_effect=[
                          {'rows':[q]}, {'rows':[failed]}])),
                      patch.object(dashboard.social_heat, 'snapshot', new=AsyncMock(return_value=None)),
                      patch.object(dashboard.macro_news, 'snapshot', new=AsyncMock(return_value={'feeds':[]}))):
                    await dashboard.refresh()
                    first = (site / 'liquidity.html').read_text()
                    await dashboard.refresh()
                    self.assertEqual(first, (site / 'liquidity.html').read_text())
            asyncio.run(run())
            html = (site / 'index.html').read_text()
            self.assertIn('120.00 点', html)
            self.assertIn('部分宏观行情未更新', html)
            self.assertIn('day-2000-01-03.html', html)
            self.assertIn('20.00</output>', (site / ('day-' + day + '.html')).read_text())
