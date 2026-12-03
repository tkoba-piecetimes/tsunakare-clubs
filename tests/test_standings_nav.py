import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pipeline'))
import standings_nav as sn

TEAMS = [{"slug": "a", "name": "A大", "url": "../clubs/a/"},
         {"slug": "b", "name": "B大", "url": "../clubs/b/"},
         {"slug": "c", "name": "C大", "url": None}]


def m(mid, date, home, away, hs=None, as_=None, status="played", url="auto", label=None):
    return {"date": date, "home": home, "away": away, "home_score": hs, "away_score": as_, "status": status,
            "url": f"../matches/{mid}/" if url == "auto" else url, "label": label}


def table(matches, teams=TEAMS):
    return sn.hoshitori_html([{"name": None, "teams": teams, "matches": matches}])


class Hoshitori(unittest.TestCase):
    def test_played_cell_is_mark_and_score_from_row_view(self):
        html = table([m("x", "2026-11-01", "a", "b", 24, 17)])
        self.assertIn('<a href="../matches/x/" data-position="standings_hoshitori">○ 24–17</a>', html)
        self.assertIn('<a href="../matches/x/" data-position="standings_hoshitori">● 17–24</a>', html)

    def test_draw_mark(self):
        self.assertIn('△ 10–10', table([m("x", "2026-11-01", "a", "b", 10, 10)]))

    def test_unplayed_shows_date_and_undated_shows_mitei(self):
        html = table([m("x", "2026-12-06", "a", "b", status="scheduled"), m("y", None, "a", "c", status="scheduled")])
        self.assertIn('>12/6</a>', html)
        self.assertIn('>未定</a>', html)

    def test_self_cell_and_header(self):
        html = table([])
        self.assertEqual(html.count("<td>―</td>"), 3)
        self.assertIn("<h2>星取表</h2>", html)
        self.assertIn('<a href="../clubs/a/" data-position="standings_hoshitori">A大</a>', html)
        self.assertIn("未掲載", html)  # 試合データが無い組み合わせ

    def test_no_url_is_plain_text(self):
        html = table([m("x", "2026-11-01", "a", "b", 24, 17, url=None)])
        self.assertIn("<td>○ 24–17</td>", html)
        self.assertNotIn("../matches/x/", html)
        self.assertIn("<th scope=\"row\">C大</th>", html)  # チームページが無いチームも文字だけ

    def test_two_meetings_stack_by_date(self):
        html = table([m("late", "2026-12-06", "b", "a", status="scheduled"),
                      m("early", "2026-10-04", "a", "b", 7, 14)])
        self.assertIn('>● 7–14</a><br><a href="../matches/late/" data-position="standings_hoshitori">12/6</a>', html)

    def test_void_match_uses_label(self):
        html = table([m("x", "2026-10-24", "a", "b", status="void", label="中止")])
        self.assertIn('>中止</a>', html)

    def test_blocks_get_h3_only_when_split(self):
        one = sn.hoshitori_html([{"name": "総合", "teams": TEAMS, "matches": []}])
        self.assertNotIn("<h3>", one)
        two = sn.hoshitori_html([{"name": "Aブロック", "teams": TEAMS[:2], "matches": []},
                                 {"name": "Bブロック", "teams": TEAMS[1:], "matches": []}])
        self.assertIn("<h3>Aブロック</h3>", two)
        self.assertIn("<h3>Bブロック</h3>", two)
        self.assertEqual(two.count("<table"), 2)


class Recent(unittest.TestCase):
    def rec(self, matches, today="2026-12-04"):
        return sn.recent_html(TEAMS, matches, today, "../schedule/")

    def test_results_newest_first_max_three_and_next_soonest_first(self):
        ms = [m(f"p{i}", f"2026-11-0{i}", "a", "b", i, 0) for i in range(1, 5)]
        ms += [m("n2", "2026-12-20", "a", "c", status="scheduled"), m("n1", "2026-12-06", "b", "c", status="scheduled")]
        html = self.rec(ms)
        self.assertIn("<h2>直近の結果と次の試合</h2>", html)
        self.assertLess(html.index("p4"), html.index("p3"))
        self.assertNotIn("../matches/p1/", html)
        self.assertLess(html.index("n1"), html.index("n2"))
        self.assertIn("11/4 A大 4–0 B大", html)
        self.assertIn("12/6 B大 vs C大", html)
        self.assertIn("日程・結果をすべて見る →", html)
        self.assertIn('href="../schedule/"', html)

    def test_finished_league_shows_last_round_results_only(self):
        html = self.rec([m("p1", "2026-11-01", "a", "b", 1, 0)])
        self.assertIn("<h2>最終節の結果</h2>", html)
        self.assertNotIn("次の試合", html)

    def test_no_results_shows_next_only(self):
        html = self.rec([m("n", "2026-12-06", "a", "b", status="scheduled")])
        self.assertIn("<h2>次の試合</h2>", html)
        self.assertNotIn("<h3>", html)

    def test_nothing_to_show(self):
        self.assertEqual(self.rec([]), "")
        self.assertEqual(self.rec([m("x", "2026-10-01", "a", "b", status="void", label="中止")]), "")

    def test_past_dated_scheduled_is_not_next(self):
        html = self.rec([m("p", "2026-11-01", "a", "b", 1, 0), m("w", "2026-11-20", "a", "c", status="scheduled")])
        self.assertNotIn("../matches/w/", html)
        self.assertNotIn("最終節", html)  # 結果待ちが残っているので「最終節」とは言わない

    def test_link_less_next_game_is_text(self):
        html = self.rec([m("p", "2026-11-01", "a", "b", 1, 0), m("n", "2026-12-06", "a", "c", status="scheduled", url=None)])
        self.assertIn("<li>12/6 A大 vs C大</li>", html)

    def test_other_leagues_teams_are_ignored(self):
        self.assertEqual(self.rec([m("z", "2026-11-01", "a", "zzz", 1, 0)]), "")


class SwitchEntryHoldout(unittest.TestCase):
    def test_switch_excludes_self_and_puts_family_first(self):
        ls = [{"label": "L1", "url": "../l1/", "family": "x", "self": False},
              {"label": "L2", "url": "../l2/", "family": "y", "self": True},
              {"label": "L3", "url": "../l3/", "family": "y", "self": False}]
        html = sn.league_switch_html(ls)
        self.assertNotIn("L2", html)
        self.assertLess(html.index("L3"), html.index("L1"))
        self.assertEqual(sn.league_switch_html([ls[1]]), "")

    def test_entry_has_two_labeled_rows_and_top3_teams(self):
        html = sn.entry_html(TEAMS + [{"slug": "d", "name": "D大", "url": "../clubs/d/"}], "<p>S</p>", "<p>P</p>")
        self.assertIn("部員・マネージャーの方へ", html)
        self.assertIn("企業・OB・OGの方へ", html)
        self.assertIn("各チームのページでは、戦績とあわせて部ごとの案内を掲載しています。", html)
        self.assertIn('data-position="standings_entry_team">A大</a>', html)
        self.assertNotIn("D大", html)

    def test_holdout_path_forms(self):
        paths = ["/kansai-a/standings/", "kanto-league-1/standings/index.html", "/kansai-b/standings"]
        self.assertTrue(sn.in_holdout("/kansai-a/standings/", paths))
        self.assertTrue(sn.in_holdout("kansai-a/standings/index.html", paths))
        self.assertTrue(sn.in_holdout("/kanto-league-1/standings/", paths))
        self.assertTrue(sn.in_holdout("/kansai-b/standings/", paths))
        self.assertFalse(sn.in_holdout("/kanto-league-2/standings/", paths))
        self.assertFalse(sn.in_holdout("/kansai-a/", paths))
        self.assertFalse(sn.in_holdout("/kansai-a/standings/", []))


class RecentTag(unittest.TestCase):
    def test_block_name_is_added_after_the_link_only_when_given(self):
        ms = [m("x", "2026-11-01", "a", "b", 3, 1)]
        ms[0]["tag"] = "1部 Aブロック"
        html = sn.recent_html(TEAMS, ms, "2026-12-04", "../schedule/")
        self.assertIn('</a> <span class="cat">1部 Aブロック</span></li>', html)
        ms[0].pop("tag")
        self.assertNotIn('class="cat"', sn.recent_html(TEAMS, ms, "2026-12-04", "../schedule/"))


class SiteIntegration(unittest.TestCase):
    """ラクロスサイト側の組み込み（大会の案内の期限・戻り道・星取表の計測属性）。"""

    def setUp(self):
        import generate_site as gs
        import experience as ex
        self.gs, self.ex = gs, ex
        self._saved = list(gs._tournaments)
        gs._tournaments[:] = [{"conf": {"id": "cup", "label": "全国大会"},
                               "data": {"rounds": [{"knockout": [{"date": "2027-01-10", "time": "13:00", "no": 1}]}]}}]

    def tearDown(self):
        self.gs._tournaments[:] = self._saved

    def test_tournament_note_expires_14_days_after_final_on_standings_only(self):
        gs = self.gs
        page = "/zz-no-holdout/standings/"
        self.assertIn('data-position="standings_tournament"',
                      gs.tournament_note("zz", "/", page=page, today="2027-01-24", position="standings_tournament"))
        self.assertEqual(gs.tournament_note("zz", "/", page=page, today="2027-01-25"), "")
        self.assertNotIn("data-position", gs.tournament_note("zz"))   # リーグトップの案内は今までどおり（期限なし・属性なし）

    def test_tournament_note_not_shown_on_holdout_standings(self):
        gs = self.gs
        with unittest.mock.patch.object(gs.related, "holdout", return_value={"/zz/standings/"}):
            self.assertEqual(gs.tournament_note("zz", "/", page="/zz/standings/", today="2027-01-01"), "")

    def test_back_link_added_once_and_not_when_present_or_holdout(self):
        ex = self.ex
        lg = {"code": "zz"}
        body = '<p class="bread">x</p><h1>t</h1>'
        out = ex.back_to_standings(lg, body, "match", "zz/matches/m1/")
        self.assertIn('href="/zz/standings/" data-position="match_to_standings">順位表を見る →</a>', out)
        self.assertEqual(ex.back_to_standings(lg, out, "match", "zz/matches/m1/"), out)
        self.assertIn('data-position="team_to_standings"', ex.back_to_standings(lg, body, "team", "zz/clubs/a/"))
        with unittest.mock.patch.object(ex.related_picks, "holdout", return_value={"/zz/clubs/a/"}):
            self.assertEqual(ex.back_to_standings(lg, body, "team", "zz/clubs/a/"), body)

    def test_existing_matrix_only_gains_data_position_when_tracked(self):
        ex = self.ex
        lg = {"code": "zz", "standings": {"1部": [{"slug": "a", "team": "A大"}, {"slug": "b", "team": "B大"}]},
              "matches": [{"id": "m1", "category": "1部", "home_slug": "a", "away_slug": "b", "status": "played",
                           "home_score": 5, "away_score": 3, "date": "2026-11-01"}]}
        plain, tracked = ex.matrices(lg), ex.matrices(lg, True)
        self.assertNotIn("data-position", plain)
        self.assertEqual(tracked.replace(' data-position="standings_hoshitori"', ""), plain)
        self.assertEqual(tracked.count('data-position="standings_hoshitori"'), 4)


if __name__ == '__main__':
    unittest.main()
