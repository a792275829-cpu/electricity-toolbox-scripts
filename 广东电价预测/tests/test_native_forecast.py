from datetime import date
import os
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

import update_gdfire_data as update
from gd_price_forecast.calendar_features import calendar_features
from gd_price_forecast.data import TARGET, split_labeled_prediction_dates, validate_quarter_hour_grain
from toolbox_shared import native_compute
from toolbox_shared.native_excel import native_binary


def run(mode, function, *args):
    with patch.dict(os.environ, TOOLBOX_FEATURE_BACKEND=mode):
        return function(*args)


def master():
    frame = update.empty_time_frame("2024-02-27", "2024-03-04")
    frame[TARGET] = 0.
    frame["日前统调负荷(MW)"] = np.nan
    return frame


class BackendSelectionTests(unittest.TestCase):
    def test_small_auto_batches_do_not_start_a_process(self):
        with patch.object(native_compute, "native_binary", side_effect=AssertionError("unexpected process")):
            frame = master()
            self.assertEqual(run("auto", update.missing_dates, frame, "2024-03-04"), [])
            run("auto", split_labeled_prediction_dates, frame)
            run("auto", calendar_features, frame["日期"])
            run("auto", update.build_increment, "2024-03-01", "2024-03-01", {"data": {}}, {"data": {}})

    def test_malformed_native_replies_only_fall_back_in_auto(self):
        frame = update.empty_time_frame("2024-01-01", "2024-06-30")
        frame[TARGET] = 1.
        cases = [
            (update.missing_dates, (frame, "2024-06-30"), {"stats": [[0, 0, 0]]}),
            (calendar_features, (frame["日期"],), {"rows": [[0]]}),
            (split_labeled_prediction_dates, (frame,), {"stats": [[96, 97, 0]]}),
            (update.build_increment, ("2024-01-01", "2024-01-01", {"data": {}},
                {"data": {"preAvgNodePriceDTOList": [{"date": "2024-01-01", "avgNodePrice": [0]*96}]*128}}),
                {"plans": [[], []]}),
        ]
        for fn, args, reply in cases:
            with self.subTest(fn=fn.__name__), patch.object(native_compute, "native_binary", return_value="old"), \
                    patch.object(native_compute, "call", return_value=reply):
                with self.assertWarns(RuntimeWarning):
                    run("auto", fn, *args)
                with self.assertRaises(ValueError):
                    run("rust", fn, *args)


@unittest.skipUnless(native_binary(), "build native/price-xlsx first")
class ForecastParityTests(unittest.TestCase):
    def test_missing_dates_strict_slots_published_curves_and_inclusive_end(self):
        frame = master()
        frame["实际风电(MW)"] = "20.1"
        frame.loc[0, "时刻"] = "0:00"
        frame.loc[96, "时刻"] = "00:15"
        frame.loc[192, TARGET] = np.inf
        frame.loc[288, "实际风电(MW)"] = "未发布"
        frame = frame[frame["日期"] != "2024-03-02"].sample(frac=1, random_state=5)
        original = frame.copy()
        for mode in ("python", "rust"):
            actual = run(mode, update.missing_dates, frame, "2024-03-05")
            self.assertEqual(actual, [*pd.date_range("2024-02-27", "2024-03-02").date, date(2024, 3, 5)])
            self.assertEqual(run(mode, update.missing_dates, frame, "2024-02-26"), [])
            self.assertEqual(len(run(mode, update.missing_dates, frame.drop(columns=TARGET), "2024-03-03")), 6)
        assert_frame_equal(frame, original, check_exact=True)

    def test_split_counts_presence_instead_of_finiteness(self):
        frame = master()
        frame.loc[0, TARGET] = np.inf
        frame.loc[frame["日期"] == "2024-03-03", TARGET] = np.nan
        frame["时刻"] += ":00"
        frame = frame.sample(frac=1, random_state=6)
        reference = run("python", split_labeled_prediction_dates, frame)
        actual = run("rust", split_labeled_prediction_dates, frame)
        for a, b in zip(reference, actual, strict=True):
            assert_frame_equal(a, b, check_exact=True)
        self.assertEqual([len(x) for x in actual], [576, 96])
        self.assertEqual(actual[0]["时刻"].iloc[:2].tolist(), ["00:00", "00:15"])
        self.assertTrue(np.isinf(actual[0][TARGET].iloc[0]))
        frame.loc[[4, 200], TARGET] = np.nan
        messages = []
        for mode in ("python", "rust"):
            with self.assertRaisesRegex(ValueError, "部分缺失日期") as raised:
                run(mode, split_labeled_prediction_dates, frame)
            messages.append(str(raised.exception))
        self.assertEqual(*messages)

    def test_time_normalization_keeps_duplicate_detection(self):
        frame = master()
        frame.loc[0, "时刻"] = "00:15:59"
        with self.assertRaisesRegex(ValueError, "重复记录"):
            validate_quarter_hour_grain(frame)
        frame.loc[0, "时刻"] = "bad"
        with self.assertRaisesRegex(ValueError, "无法解析"):
            validate_quarter_hour_grain(frame)

    def test_calendar_matches_every_day_across_published_years_and_unknown_dates(self):
        for start, end in (("2023-12-01", "2028-02-01"), ("2026-01-01", "2026-12-31")):
            dates = pd.Series(pd.date_range(start, end, freq="12h"), name="日期").sample(frac=1, random_state=9)
            dates.index = pd.Index(np.arange(len(dates)) // 2, name="重复索引")
            expected = run("python", calendar_features, dates)
            actual = run("rust", calendar_features, dates)
            assert_frame_equal(expected, actual, check_exact=True)

    def test_increment_keeps_version_order_price_order_and_duplicate_curve_updates(self):
        first, last = "2024-02-29", "2024-03-01"

        def load(day, value, version=1, published="v1"):
            return dict(date=day, loadVal=[value] * 96, versionNo=version, versionDate=published)

        loads = {"data": {"dataNetLoadDTOList": [
            {"loadType": "4", "forecastPeriodList": [
                load(first, 1, 10), load(first, 2, 2), load(first, 3, 10),
                load(last, 4, 11), load(last, 5, 1, "v2"), {"date": first, "loadVal": [99] * 95}],
             "actualPeriodList": [load(last, None)]},
            {"loadType": "6", "forecastPeriodList": [load(first, 10), load(last, 12)]},
            {"loadType": "6", "forecastPeriodList": [load(last, 13)]},
            {"loadType": "unknown", "forecastPeriodList": [load(first, 88)]},
        ]}}
        prices = {"data": {"preAvgNodePriceDTOList": [
            {"date": first + " 21:00", "avgNodePrice": [5] * 96},
            {"date": first, "avgNodePrice": [-50, None] * 48},
            {"date": last, "avgNodePrice": [0] * 96},
        ]}}
        args = first, last, loads, prices
        reference = run("python", update.build_increment, *args)
        with patch.object(update, "apply_period_list", side_effect=AssertionError("numeric curve fallback")), \
                patch.object(update, "apply_price_list", side_effect=AssertionError("numeric price fallback")):
            actual = run("rust", update.build_increment, *args)
        assert_frame_equal(reference, actual, check_exact=True)
        self.assertEqual(actual[update.COMBINED_CAPACITY].iloc[[0, 96]].tolist(), [13., 18.])
        self.assertEqual(actual[TARGET].iloc[0], -50)
        self.assertTrue(pd.isna(actual[TARGET].iloc[1]))
        self.assertEqual(actual[TARGET].iloc[96], 0)

    def test_mixed_price_cells_keep_original_types(self):
        prices = {"data": {"preAvgNodePriceDTOList": [
            {"date": "2024-03-01", "avgNodePrice": ["1.20", None] * 48},
        ]}}
        args = "2024-03-01", "2024-03-01", {"data": {}}, prices
        for overwritten in (False, True):
            if overwritten:
                prices["data"]["preAvgNodePriceDTOList"].append({"date": "2024-03-01", "avgNodePrice": [2] * 96})
            assert_frame_equal(run("python", update.build_increment, *args),
                               run("rust", update.build_increment, *args), check_exact=True)
