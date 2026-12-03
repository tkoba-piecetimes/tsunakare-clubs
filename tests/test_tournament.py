import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import fetch_national
import tournament

JST = tournament.JST


def match(no, home, away, cat="男子", date="2026-12-01", time="14:00", hs=None, as_=None, **kw):
    m = {"no": no, "stage": cat, "category": cat, "group": None, "date": date, "time": time, "venue": "会場",
         "home": home, "home_label": None, "away": away, "away_label": None,
         "home_score": hs, "away_score": as_, "extra_time": False, "pk": None}
    m.update(kw)
    return m


def sample():
    return {
        "id": "x-2026", "name": "全国大会", "nickname": "全国", "full_name": "第1回 全国大会", "edition": "第1回",
        "year": 2026, "sport": "Lacrosse", "as_of": "2026-12-04T02:21:48+09:00",
        "entrant_unit": "チーム", "start_word": "開始",
        "sources": [{"label": "公式", "url": "https://example.com/"}],
        "rounds": [
            {"id": "r1", "name": "準決勝", "note": "", "groups": [], "knockout": [
                match(1, "A大学", "B大学", "女子", time="11:00", hs=9, as_=3),
                match(2, "A大学", "C大学", "男子", hs=4, as_=10, extra_time=True)]},
            {"id": "r2", "name": "決勝", "note": "", "groups": [], "knockout": [
                match(3, None, "B大学", "女子", date="2026-12-20", time="11:00", home_label="東京会場 勝者", venue="決勝会場"),
                match(4, None, "C大学", "男子", date="2026-12-20", time="15:00", home_label="東京会場 勝者", venue="決勝会場")]},
        ],
        "entrants": [{"team": "A大学", "region": "関東", "slot": "男子 関東学生1位", "qualification": "x", "start_round": "準決勝", "category": "男子"},
                     {"team": "A大学", "region": "関東", "slot": "女子 関東学生1位", "qualification": "x", "start_round": "準決勝", "category": "女子"}],
    }


class Render(unittest.TestCase):
    now = datetime(2026, 12, 4, 20, 0, tzinfo=JST)

    def test_team_link_receives_category(self):
        calls = []

        def link(name, category=None):
            calls.append((name, category))
            return f"../{category}/{name}/"
        html = tournament.render_sections(sample(), self.now, team_link=link)
        self.assertIn('<a href="../女子/A大学/">A大学</a>', html)
        self.assertIn('<a href="../男子/A大学/">A大学</a>', html)
        self.assertTrue(all(c in ("男子", "女子") for _, c in calls))

    def test_sections_order_next_results_overview_entrants(self):
        html = tournament.render_sections(sample(), self.now)
        heads = [html.index(f"<h2>{h}") for h in ("次の試合", "結果", "大会の概要", "出場校")]
        self.assertEqual(heads, sorted(heads))

    def test_team_link_without_category_keeps_single_argument(self):
        data = sample()
        for m in tournament.iter_matches(data):
            m.pop("category")
        for e in data["entrants"]:
            e.pop("category")
        html = tournament.render_sections(data, self.now, team_link=lambda n: f"../{n}/")
        self.assertIn('<a href="../A大学/">A大学</a>', html)

    def test_overview_lists_both_finals_with_start_word_and_unit(self):
        html = tournament.overview_html(sample())
        self.assertIn("女子11:00・男子15:00開始・決勝会場", html)
        self.assertIn("2チーム（関東2）", html)

    def test_overview_single_final_keeps_kickoff_wording(self):
        data = sample()
        del data["start_word"], data["entrant_unit"]
        data["rounds"][1]["knockout"] = data["rounds"][1]["knockout"][:1]
        html = tournament.overview_html(data)
        self.assertIn("11:00キックオフ", html)
        self.assertIn("2校（", html)

    def test_unresolved_slot_shows_label_and_score_formats(self):
        html = tournament.render_sections(sample(), self.now)
        self.assertIn("東京会場 勝者", html)
        self.assertIn("4 - 10（延長）", html)
        self.assertIn("9 - 3", html)

    def test_past_match_without_score_waits_for_result(self):
        data = sample()
        data["rounds"][1]["knockout"][0]["date"] = "2026-12-04"
        data["rounds"][1]["knockout"][0]["time"] = "11:00"
        self.assertIn("結果反映待ち", tournament.results_html(data, self.now, None))
        self.assertNotIn("11:00", tournament.next_html(data, self.now, None).split("<tbody>")[1].split("12月20日")[0])

    def test_jsonld_uses_category_label(self):
        ld = tournament.jsonld(sample(), "https://s.jp/", "https://s.jp/x/", team_label=lambda n, c=None: f"{n}{c or ''}")
        body = json.loads(ld[len('<script type="application/ld+json">'):-len("</script>")])
        names = {e["homeTeam"]["name"] for e in body["subEvent"]}
        self.assertEqual(names, {"A大学女子", "A大学男子"})

    def test_breadcrumb_jsonld(self):
        ld = tournament.breadcrumb_jsonld([("一覧", "https://s.jp/a/"), ("大会", "https://s.jp/b/")])
        body = json.loads(ld[len('<script type="application/ld+json">'):-len("</script>")])
        self.assertEqual([i["position"] for i in body["itemListElement"]], [1, 2])


def block(rnd, venue, date, times, cards, results=()):
    """JLAの大会ページの試合日程・会場案内を、タグを除いた行にした最小の断片。"""
    return [rnd, f"{venue}会場：{venue}競技場", date, "日時", date, f"女子：{times[0]} ドロー", f"男子：{times[1]} フェイスオフ",
            "対戦カード", "女子：", cards[0], "男子：", cards[1], "入場料", "学生：前売 1,100円"] + list(results)


class NationalParser(unittest.TestCase):
    def lines(self, with_result=True, summary="3 – 2 で広島大学の勝利：準決勝戦に進出", home_total=2):
        res = ["試合結果", "【男子】", "チーム", "1Q", "2Q", "計", "岡山大学", "1", "1", str(home_total), "広島大学", "2", "1", "3",
               summary, "→BOX SCORE"] if with_result else []
        return (["x", "試合日程・会場案内"]
                + block("1回戦", "広島", "2026年11月14日（土）", ("10:00", "13:00"),
                        ["広島大学（中四国学生1位） vs 関西学院大学（関西学生1位）",
                         "岡山大学（中四国学生1位） vs 広島大学（関西学生2位（ワイルドカード））"], res)
                + block("決勝戦", "東京", "2026年12月20日（日）", ("11:00", "15:00"),
                        ["東京会場（12/6） 勝者 vs 関西学院大学（関西学生1位）",
                         "東京会場（12/6） 勝者 vs 早稲田大学（関東学生2位（ワイルドカード））"])
                + ["ラクマガ特集記事&配信情報"])

    def parse(self, **kw):
        return fetch_national.parse_matches(self.lines(**kw))

    def test_matches_dates_times_scores_and_placeholders(self):
        ms = self.parse()
        self.assertEqual(len(ms), 4)
        women, men, final_w, final_m = ms
        self.assertEqual((women["category"], women["time"], women["date"], women["round"]), ("女子", "10:00", "2026-11-14", "1回戦"))
        self.assertIsNone(women["home_score"])                        # 結果が載っていない試合
        self.assertEqual((men["home"], men["away"]), ("岡山大学", "広島大学"))
        self.assertEqual((men["home_score"], men["away_score"]), (2, 3))
        self.assertEqual(men["venue"], "広島競技場")
        self.assertIsNone(final_w["home"])                            # 前のラウンドの結果待ちの枠は校名を入れない
        self.assertEqual(final_w["home_label"], "東京会場（12/6） 勝者")
        self.assertEqual(final_w["away"], "関西学院大学")
        self.assertEqual((final_m["time"], final_m["round"]), ("15:00", "決勝"))

    def test_teams_need_university_suffix(self):
        self.assertEqual(fetch_national.parse_side("広島大学（中四国学生1位）"), ("広島大学", "中四国学生1位"))
        self.assertEqual(fetch_national.parse_side("京都産業大学（関西学生2位（ワイルドカード））"),
                         ("京都産業大学", "関西学生2位（ワイルドカード）"))
        self.assertEqual(fetch_national.parse_side("東京会場（12/6） 勝者"), (None, "東京会場（12/6） 勝者"))

    def test_result_and_extra_time(self):
        lines = ["チーム", "1Q", "2Q", "延長", "計", "名古屋大学", "2", "2", "0", "4", "酪農学園大学", "1", "2", "1", "4",
                 "延長戦の末、4 – 4 で酪農学園大学の勝利"]
        lines[-1] = "延長戦の末、5 – 4 で酪農学園大学の勝利"
        lines[11:15] = ["2", "2", "1", "5"]
        h, a, hs, as_, ext, _ = fetch_national.parse_result(lines, 0)
        self.assertEqual((h, a, hs, as_, ext), ("名古屋大学", "酪農学園大学", 4, 5, True))

    def test_inconsistent_score_is_rejected(self):
        with self.assertRaises(ValueError):
            self.parse(summary="9 – 2 で広島大学の勝利：準決勝戦に進出")
        with self.assertRaises(ValueError):
            self.parse(home_total=5)

    def test_unknown_layout_is_rejected(self):
        with self.assertRaises(ValueError):
            fetch_national.parse_matches(["見出しがない"])

    def test_a1(self):
        html = ("<p>■ 大会名：全日本選手権 A1</p><p>■ 日程：2027年1月17日（日）</p><p>■ 場所：大井ホッケー競技場 メインピッチ（東京都品川区）</p>"
                "<p>2027年1月17日（日）　男子 <b>12:15</b>／女子 <b>17:15</b> 試合開始予定</p>"
                "<div>クラブ王者</div><div>決定日</div><div>女子</div><div>決定次第掲載</div><div>MISTRAL</div><div>大学：12/20</div>"
                "<div>男子</div><div>決定次第掲載</div><div>決定次第掲載</div><div>大学：12/20</div>")
        a = fetch_national.parse_a1(html)
        self.assertEqual((a["date"], a["venue"], a["times"]), ("2027-01-17", "大井ホッケー競技場 メインピッチ", {"男子": "12:15", "女子": "17:15"}))
        self.assertEqual(a["teams"]["女子"], {"university": None, "club": "MISTRAL"})
        with self.assertRaises(ValueError):
            fetch_national.parse_a1("<p>別の形式</p>")


class FetchFailure(unittest.TestCase):
    def test_failure_keeps_previous_file(self):
        with TemporaryDirectory() as d:
            out = Path(d) / "national-2026.json"
            out.write_text('{"keep": true, "rounds": []}', encoding="utf-8")
            orig_out, orig_build = fetch_national.OUT, fetch_national.build
            fetch_national.OUT = out
            fetch_national.build = lambda now, previous=None: (_ for _ in ()).throw(OSError("接続できません"))
            try:
                fetch_national.main()
            finally:
                fetch_national.OUT, fetch_national.build = orig_out, orig_build
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["keep"], True)

    def test_format_change_keeps_previous_file(self):
        with TemporaryDirectory() as d:
            out = Path(d) / "national-2026.json"
            out.write_text('{"keep": true, "rounds": []}', encoding="utf-8")
            orig_out, orig_fetch = fetch_national.OUT, fetch_national.fetch
            fetch_national.OUT = out
            fetch_national.fetch = lambda url, retries=2: "<html>別の形式</html>"
            try:
                fetch_national.main()
            finally:
                fetch_national.OUT, fetch_national.fetch = orig_out, orig_fetch
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["keep"], True)


class RelatedReads(unittest.TestCase):
    def test_tournament_page_has_related_reads_without_holdout_slugs(self):
        import json
        import generate_site as gs
        import related
        hold = related.holdout_slugs()
        articles = [{"slug": f"a{i}", "title": f"全国大会の見どころ{i}", "category": "観戦ガイド", "date": "2026-11-01",
                     "description": "全国大会", "tags": []} for i in range(6)]
        articles += [{"slug": s, "title": "全国大会の比較中記事", "category": "観戦ガイド", "date": "2026-11-01",
                      "description": "全国大会", "tags": []} for s in hold]
        gs.experience.ARTICLES = articles
        html = gs.experience.related("match", None, ["全国"], set())
        self.assertIn("context-reading", html)
        self.assertIn("articles/a", html)
        for s in hold:
            self.assertNotIn(f"articles/{s}/", html)


if __name__ == "__main__":
    unittest.main()
