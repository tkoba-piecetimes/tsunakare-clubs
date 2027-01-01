# -*- coding: utf-8 -*-
"""取り込みの失敗が成功扱いにならないことの確認（通信しない）。"""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import fetch_jla
import fetch_national


@mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "GITHUB_STEP_SUMMARY": ""})
class League(unittest.TestCase):
    def test_fetch_failure_returns_nonzero(self):
        with TemporaryDirectory() as d, \
                mock.patch.object(fetch_jla, "DATA_DIR", Path(d)), \
                mock.patch.object(fetch_jla, "fetch_csv", side_effect=OSError("down")):
            self.assertEqual(fetch_jla.main(), 1)

    def test_zero_matches_keeps_previous_file(self):
        with TemporaryDirectory() as d:
            out = Path(d) / "kanto-m"
            out.mkdir()
            (out / "matches.json").write_text("[{}, {}]", encoding="utf-8")
            with mock.patch.object(fetch_jla, "DATA_DIR", Path(d)), \
                    mock.patch.object(fetch_jla, "fetch_csv", return_value=[]):
                self.assertEqual(fetch_jla.main(), 1)
            self.assertEqual((out / "matches.json").read_text(encoding="utf-8"), "[{}, {}]")

    def test_lost_scores_are_reported(self):
        with TemporaryDirectory() as d:
            out = Path(d)
            (out / "matches.json").write_text(json.dumps([{"home_score": 1}] * 10), encoding="utf-8")
            self.assertIn("結果", fetch_jla.shrink_reason(out, [{"home_score": None}] * 10))


@mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "GITHUB_STEP_SUMMARY": ""})
class National(unittest.TestCase):
    def test_a1_table_with_club_column_first(self):
        cells = ["■ 大会名：A1", "■ 日程：2027年1月17日", "■ 場所：競技場", "男子", "12:15", "／女子", "17:15",
                 "カテゴリ", "クラブ王者", "大学王者", "女子", "クラブW", "大学W", "男子", "クラブM", "大学M"]
        teams = fetch_national.parse_a1("".join(f"<p>{c}</p>" for c in cells))["teams"]
        self.assertEqual(teams["女子"], {"university": "大学W", "club": "クラブW"})
        self.assertEqual(teams["男子"], {"university": "大学M", "club": "クラブM"})

    def test_lost_results_keep_previous_file(self):
        data = lambda score: {"rounds": [{"knockout": [{"home_score": score}]}]}
        with TemporaryDirectory() as d:
            out = Path(d) / "n.json"
            before = json.dumps(data(3))
            out.write_text(before, encoding="utf-8")
            with mock.patch.object(fetch_national, "OUT", out), \
                    mock.patch.object(fetch_national, "build", lambda now, previous=None: data(None)):
                self.assertEqual(fetch_national.main(), 1)
            self.assertEqual(out.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
