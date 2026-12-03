import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'pipeline'))
import generate_articles as ga


def match(day, status="played", cat="1部", n=0):
    played = status == "played"
    return {"id": f"{day}-{n}", "date": day, "category": cat, "status": status,
            "home": "A", "away": "B", "home_slug": "a", "away_slug": "b", "home_score": 1 if played else None, "away_score": 0 if played else None}


def league(matches):
    teams = {"A": {"slug": "a"}, "B": {"slug": "b"}}
    meta = {"league": "テストリーグ", "source": "テスト協会", "source_url": "https://example.com/", "fetched_at": "2026-12-01T00:00:00"}
    return {"code": "test-m", "matches": matches, "standings": {"1部": []}, "teams": teams, "meta": meta, "history": []}


class ReviewCandidates(unittest.TestCase):
    TODAY = date(2026, 12, 4)

    def slugs(self, matches, today=None):
        return [c["slug"] for c in ga.review_candidates(league(matches), today or self.TODAY)]

    def test_latest_cluster_is_published_when_nothing_pending_nearby(self):
        ms = [match("2026-11-21", n=i) for i in range(3)] + [match("2026-12-12", "scheduled")]
        self.assertEqual(self.slugs(ms), ["review-test-m-20261121"])

    def test_pending_match_in_the_same_weekend_blocks(self):
        ms = [match("2026-11-21", n=1), match("2026-11-21", n=2), match("2026-11-22", n=3),
              match("2026-11-23", "scheduled")]
        self.assertEqual(self.slugs(ms), [])

    def test_pending_match_three_days_later_does_not_block(self):
        ms = [match("2026-11-21", n=1), match("2026-11-21", n=2), match("2026-11-22", n=3),
              match("2026-11-25", "scheduled")]
        self.assertEqual(self.slugs(ms), ["review-test-m-20261121"])

    def test_two_match_cluster_needs_to_be_recent(self):
        recent = [match("2026-11-21", n=1), match("2026-11-22", n=2)]
        old = [match("2026-09-26", n=1), match("2026-09-27", n=2)]
        self.assertEqual(self.slugs(recent), ["review-test-m-20261121"])
        self.assertEqual(self.slugs(old), [])
        self.assertEqual(self.slugs(old + recent), ["review-test-m-20261121"])

    def test_single_match_is_never_published(self):
        self.assertEqual(self.slugs([match("2026-11-21")]), [])

    def test_three_match_cluster_is_published_even_if_old(self):
        ms = [match("2026-09-26", n=i) for i in range(3)]
        self.assertEqual(self.slugs(ms), ["review-test-m-20260926"])

    def test_undated_scheduled_match_blocks(self):
        ms = [match("2026-11-21", n=i) for i in range(3)] + [match(None, "scheduled")]
        self.assertEqual(self.slugs(ms), [])


if __name__ == "__main__":
    unittest.main()
