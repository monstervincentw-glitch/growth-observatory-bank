"""The accepted CPI estimate must unblock continuation without changing raw vintages."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'performance'))
from market_inputs import cpi_reference, weekly_macro, continuation_macro_basis
from primary_live import replay_funding
from equity_ab import grouped_macro


class CpiContinuationTests(unittest.TestCase):
    available = '2026-11-19T13:36:12.033615Z'

    def values(self):
        return pd.Series([324.245, 325.063], index=pd.to_datetime(['2025-09-01', '2025-11-01']))

    def estimate(self, values=None, day='2026-12-04', target='2025-10-01', enabled=True):
        return cpi_reference(self.values() if values is None else values, pd.Timestamp(target),
                             pd.Timestamp(day), self.available if enabled else None)

    def test_matches_accepted_same_series_geometric_interpolation(self):
        values = self.values(); original = values.copy()
        value, evidence = self.estimate(values)
        self.assertAlmostEqual(value, 324.65374237023667)
        self.assertEqual(evidence['dataStatus'], 'ESTIMATED_INTERPOLATED')
        self.assertIsNone(evidence['officialValue'])
        self.assertEqual(evidence['seasonalAdjustment'], 'SA')
        pd.testing.assert_series_equal(values, original)

    def test_default_historical_mode_and_pre_adoption_vintages_stay_unfilled(self):
        for kwargs in [dict(enabled=False), dict(day='2026-11-19'), dict(target='2025-08-01')]:
            value, evidence = self.estimate(**kwargs)
            self.assertTrue(pd.isna(value)); self.assertIsNone(evidence)

    def test_missing_neighbour_and_official_observation_are_not_overwritten(self):
        self.assertIsNone(self.estimate(self.values().iloc[:1])[1])
        official = self.values(); official.loc[pd.Timestamp('2025-10-01')] = 324.
        self.assertEqual(self.estimate(official), (324., None))

    def test_december_fourth_funding_uses_estimate_and_retains_raw_blank(self):
        rows = {
            'CPIAUCSL': [('2025-09-01',324.245), ('2025-10-01',''), ('2025-11-01',325.063),
                         ('2026-07-01',332.813), ('2026-10-01',337.476)],
            'FEDFUNDS': [('2026-08-01',3.63), ('2026-11-01',3.88)],
            'DFII10': [('2026-09-04',2.43), ('2026-12-03',2.95)],
            'NFCI': [('2026-08-28',-.543), ('2026-11-27',-.407)],
        }
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for series, entries in rows.items():
                (root/f'{series}_20261204.csv').write_text(
                    f'observation_date,{series}_20261204\n'+''.join(f'{d},{v}\n' for d,v in entries))
            original = {p.name:p.read_bytes() for p in root.iterdir()}
            empty = pd.DataFrame({'macro_vintage_date':pd.to_datetime([]),
                                  'credit_spread':pd.Series(dtype=float),
                                  'credit_90d_change':pd.Series(dtype=float)})
            official, _ = weekly_macro(root, empty)
            cfg = dict(entry_max_macro_stress=1, exit_macro_stress=2)
            self.assertIsNone(replay_funding(grouped_macro(official,'base').set_index('macro_vintage_date').iloc[-1],cfg))
            accepted, evidence = weekly_macro(root, empty, cpi_estimate_available_at=self.available)
            macro = grouped_macro(accepted,'base').set_index('macro_vintage_date').iloc[-1]
            self.assertEqual(replay_funding(macro,cfg)['score'], 1)
            self.assertAlmostEqual(macro.cpi_yoy, 337.476/np.sqrt(324.245*325.063)-1)
            self.assertEqual(macro.cpi_data_status, 'ESTIMATED_INTERPOLATED')
            basis = continuation_macro_basis(evidence, [pd.Timestamp('2026-12-04')])
            self.assertEqual(basis['dataBasis'], 'RESEARCH_ESTIMATED')
            self.assertEqual(len(basis['researchEstimates']), 1)
            json.dumps(basis, allow_nan=False)
            self.assertEqual(original, {p.name:p.read_bytes() for p in root.iterdir()})


if __name__ == '__main__':
    unittest.main()
