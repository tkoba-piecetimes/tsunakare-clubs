# -*- coding: utf-8 -*-
"""全日本大学選手権大会（男子・女子）の組み合わせ・日程・結果を日本ラクロス協会（JLA）の大会ページから取得し、
data/tournaments/national-2026.json に保存する。

データ出典: JLA 大会ページ https://www.lacrosse.gr.jp/national/62684/ （1ページに男女の日程・対戦・スコアが載る）。
続く全日本選手権大会A1（大学王者とクラブ王者の対戦）は https://www.lacrosse.gr.jp/national/63502/ を1回読む。

失敗したとき（接続できない・形式が変わった・内容が食い違う・結果が前回より減った）は、
既存のJSONを書き換えずに非0で終了する。
ページには最後に取得できた内容と、その確認日時（as_of）が表示される。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path

from report import report_failure

JST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; LacrosseManiaBot/1.0)"
MAIN_URL = "https://www.lacrosse.gr.jp/national/62684/"
A1_URL = "https://www.lacrosse.gr.jp/national/63502/"
OVERVIEW_URL = "https://www.lacrosse.gr.jp/news/60970/"
OUT = Path(__file__).resolve().parent.parent / "data" / "tournaments" / "national-2026.json"

SOURCES = [
    {"label": "日本ラクロス協会 日清食品 presents 第17回ラクロス全日本大学選手権大会（試合日程・結果）", "url": MAIN_URL},
    {"label": "日本ラクロス協会 日清食品 presents 第36回ラクロス全日本選手権大会 A1", "url": A1_URL},
    {"label": "日本ラクロス協会 2026年度 全日本大学選手権大会ほか 大会概要", "url": OVERVIEW_URL},
]
ROUND_NAMES = {"1回戦": "1回戦", "準決勝戦": "準決勝", "決勝戦": "決勝"}
GENDERS = ("男子", "女子")
REGION_ORDER = ["北海道", "東北", "関東", "東海", "関西", "中四国", "九州"]
NOTES = {
    "1回戦": "全国4会場で、7地区のリーグ戦優勝校と、前年度優勝校の地区の準優勝校（ワイルドカード）が対戦する1試合制のトーナメント。",
    "準決勝": "京都会場（11月29日）と東京会場（12月6日）の2会場。勝者が決勝に進む。",
    "決勝": "京都会場の勝者と東京会場の勝者が対戦する（男女とも同じ会場・同じ日）。",
}


def fetch(url, retries=2):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                raw = res.read()
            time.sleep(1)
            return raw.decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt == retries - 1:
                raise
            print(f"[warn] fetch failed ({e}), retrying...", file=sys.stderr)
            time.sleep(10 * (attempt + 1))


def to_lines(html):
    """タグを改行に置き換えて、空行を除いた行の一覧にする。"""
    html = re.sub(r"<(script|style)\b.*?</\1>", "", html, flags=re.S)
    text = unescape(re.sub(r"<[^>]+>", "\n", html)).replace(" ", " ").replace("　", " ")
    return [ln.strip() for ln in text.split("\n") if ln.strip()]


DATE_RE = re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日（.）$")
TIME_RE = re.compile(r"^(男子|女子)：(\d{1,2}:\d{2})\s*(?:ドロー|フェイスオフ)")
TEAM_RE = re.compile(r"^(\S+?大学)（(.+)）$")
SUMMARY_RE = re.compile(r"(\d+)\s*[–−\-－]\s*(\d+)\s*で(\S+?)の勝利")
VENUE_RE = re.compile(r"^(.+?)会場：(.+)$")
LABEL_RE = re.compile(r"^(.+?)学生(\d)位(?:（(.+)）)?$")


def parse_side(text):
    """「広島大学（中四国学生1位）」→ (校名, 枠の説明)。「東京会場（12/6） 勝者」のような未確定の枠は (None, 文字列)。"""
    text = text.strip()
    m = TEAM_RE.match(text)
    if m:
        return m.group(1), m.group(2)
    return None, text


def parse_result(lines, i):
    """「【女子】」の次の行から得点表を読む。(home, away, home_score, away_score, extra_time, 次の位置)。"""
    j = i
    header = []
    while j < len(lines) and lines[j] != "計":
        header.append(lines[j])
        j += 1
    if not header or header[0] != "チーム":
        raise ValueError(f"得点表の見出しが想定と違います: {header[:4]}")
    cols = len(header) - 1 + 1  # 「計」を含む列数（チーム列を除く）
    j += 1
    rows = []
    for _ in range(2):
        name = lines[j]
        vals = lines[j + 1:j + 1 + cols]
        if len(vals) != cols or not all(v.isdigit() for v in vals):
            raise ValueError(f"得点表の数値が想定と違います: {name} {vals}")
        rows.append((name, [int(v) for v in vals]))
        j += 1 + cols
    (hn, hv), (an, av) = rows
    if sum(hv[:-1]) != hv[-1] or sum(av[:-1]) != av[-1]:
        raise ValueError(f"各クォーターの合計と計が合いません: {hn} {hv} / {an} {av}")
    m = SUMMARY_RE.search(lines[j])
    if not m:
        raise ValueError(f"勝敗の行が見つかりません: {lines[j]}")
    w_score, l_score, winner = int(m.group(1)), int(m.group(2)), m.group(3)
    got = {hn: hv[-1], an: av[-1]}
    if got.get(winner) != w_score or sorted(got.values()) != sorted([w_score, l_score]):
        raise ValueError(f"得点表と勝敗の行が食い違います: {got} / {lines[j]}")
    return hn, an, hv[-1], av[-1], "延長" in header, j + 1


def parse_matches(lines):
    """試合日程・会場案内の部分から全試合を作る。"""
    try:
        start = max(i for i, ln in enumerate(lines) if ln == "試合日程・会場案内")
        end = next(i for i in range(start, len(lines)) if lines[i].startswith("ラクマガ特集記事"))
    except (ValueError, StopIteration):
        raise ValueError("試合日程・会場案内の見出しが見つかりません")
    seg = lines[start + 1:end]
    out, rnd, no, i = [], None, 0, 0
    while i < len(seg):
        ln = seg[i]
        if ln in ROUND_NAMES:
            rnd = ROUND_NAMES[ln]
            i += 1
            continue
        vm = VENUE_RE.match(ln)
        if not vm or rnd is None:
            i += 1
            continue
        venue = re.sub(r"（[^）]*）$", "", vm.group(2).strip())
        i += 1
        # 日時
        d, times = None, {}
        while i < len(seg) and seg[i] != "対戦カード":
            dm = DATE_RE.match(seg[i])
            if dm and d is None and seg[i - 1] == "日時":
                d = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"
            tm = TIME_RE.match(seg[i])
            if tm:
                times[tm.group(1)] = tm.group(2)
            i += 1
        if d is None or set(times) != set(GENDERS):
            raise ValueError(f"{vm.group(0)}: 日付・時刻を読めません")
        # 対戦カード
        i += 1
        cards = {}
        while i < len(seg) and seg[i] not in ("入場料",):
            g = re.match(r"^(男子|女子)：(.*)$", seg[i])
            if g:
                text = g.group(2).strip()
                if not text:
                    i += 1
                    text = seg[i]
                cards[g.group(1)] = text
            i += 1
        if set(cards) != set(GENDERS):
            raise ValueError(f"{vm.group(0)}: 対戦カードを読めません")
        # 試合結果（ある場合）
        results = {}
        while i < len(seg) and VENUE_RE.match(seg[i]) is None and seg[i] not in ROUND_NAMES:
            if seg[i] == "試合結果":
                i += 1
                while i < len(seg) and seg[i] in ("【女子】", "【男子】"):
                    g = seg[i][1:3]
                    results[g] = parse_result(seg, i + 1)
                    i = results[g][5]
                    while i < len(seg) and seg[i].startswith("→"):
                        i += 1
                break
            i += 1
        for g in sorted(GENDERS, key=lambda x: times[x]):
            parts = cards[g].split(" vs ")
            if len(parts) != 2:
                raise ValueError(f"対戦カードの形式が想定と違います: {cards[g]}")
            (hn, hl), (an, al) = parse_side(parts[0]), parse_side(parts[1])
            no += 1
            m = {"no": no, "stage": g, "category": g, "group": None, "date": d, "time": times[g], "venue": venue,
                 "home": hn, "home_label": hl, "away": an, "away_label": al,
                 "home_score": None, "away_score": None, "extra_time": False, "pk": None, "round": rnd}
            if g in results:
                rh, ra, hs, as_, ext, _ = results[g]
                if (rh, ra) != (hn, an):
                    raise ValueError(f"対戦カードと得点表のチームが違います: {hn}-{an} / {rh}-{ra}")
                m.update(home_score=hs, away_score=as_, extra_time=ext)
            out.append(m)
    return out


def build_entrants(matches):
    """1回戦の対戦カードにある「中四国学生1位」などの枠から出場校を作る。"""
    ents = []
    for m in matches:
        if m["round"] != "1回戦":
            continue
        for side in ("home", "away"):
            lm = LABEL_RE.match(m[f"{side}_label"] or "")
            if not m[side] or not lm:
                raise ValueError(f"出場校の枠を読めません: {m[side]} {m[f'{side}_label']}")
            ents.append({"team": m[side], "category": m["category"], "region": lm.group(1),
                         "slot": f'{m["category"]} {m[f"{side}_label"]}',
                         "qualification": f'{lm.group(1)}学生リーグ戦{lm.group(2)}位' + ("（ワイルドカード）" if lm.group(3) else ""),
                         "start_round": "1回戦"})
    ents.sort(key=entrant_order)
    return ents


def entrant_order(e):
    """地域順 → 男子・女子 → 地区の順位（1位が先）。"""
    place = LABEL_RE.match(e["slot"].split(" ", 1)[1])
    return (REGION_ORDER.index(e["region"]) if e["region"] in REGION_ORDER else 99,
            GENDERS.index(e["category"]), int(place.group(2)) if place else 9)


def parse_a1(html):
    """全日本選手権大会A1（大学王者 対 クラブ王者）の日程と出場チーム。読めない項目は None。"""
    lines = to_lines(html)
    text = "\n".join(lines)
    name = re.search(r"■ 大会名：(.+)", text)
    day = re.search(r"■ 日程：(\d{4})年(\d{1,2})月(\d{1,2})日", text)
    place = re.search(r"■ 場所：(.+)", text)
    times = re.search(r"男子\s*\n?(\d{1,2}:\d{2})\s*\n?／女子\s*\n?(\d{1,2}:\d{2})", text)
    if not (name and day and place and times):
        raise ValueError("全日本選手権A1のページの形式が想定と違います")
    teams = {}
    try:
        i = lines.index("クラブ王者")
        # 表は2つの形がある。「クラブ王者 大学王者」の見出し → 女子 クラブ 大学 → 男子 クラブ 大学
        # それ以前の形: 決定日 → 女子 大学 クラブ 日付 → 男子 大学 クラブ 日付
        club_first = lines[i + 1] == "大学王者"
        k, width = (i + 2, 3) if club_first else (lines.index("決定日", i) + 1, 4)
        for g in ("女子", "男子"):
            if lines[k] != g:
                raise ValueError("順番が違います")
            c, u = (lines[k + 1], lines[k + 2]) if club_first else (lines[k + 2], lines[k + 1])
            teams[g] = {"university": None if "決定次第" in u else u, "club": None if "決定次第" in c else c}
            k += width
    except (ValueError, IndexError):
        teams = {}
    place_name = re.sub(r"（[^）]*）$", "", place.group(1).strip())
    return {"name": name.group(1).strip(), "url": A1_URL,
            "date": f"{int(day.group(1)):04d}-{int(day.group(2)):02d}-{int(day.group(3)):02d}",
            "venue": place_name, "times": {"男子": times.group(1), "女子": times.group(2)},
            "teams": teams}


def build(now, previous=None):
    lines = to_lines(fetch(MAIN_URL))
    flat = parse_matches(lines)
    if len(flat) != 14:
        raise ValueError(f"試合数が想定（男女各7試合）と違います: {len(flat)}")
    entrants = build_entrants(flat)
    if len(entrants) != 16:
        raise ValueError(f"出場校が16チームではありません: {len(entrants)}")
    rounds = []
    for name in ("1回戦", "準決勝", "決勝"):
        ms = [{k: v for k, v in m.items() if k != "round"} for m in flat if m["round"] == name]
        rounds.append({"id": {"1回戦": "round1", "準決勝": "semifinal", "決勝": "final"}[name], "name": name,
                       "note": NOTES[name], "groups": [], "knockout": ms})
    after, a1_error = None, None
    try:
        after = parse_a1(fetch(A1_URL))
        if not after["teams"]:
            a1_error = "出場チームの表を読めません"
    except Exception as e:  # 続く大会の読み取りは補助。失敗しても本体の更新は続ける
        a1_error = f"ページを読めません（前回の内容を使います）: {e}"
        after = (previous or {}).get("after")
    data = {
        "id": "national-2026",
        "name": "ラクロス全日本大学選手権大会",
        "nickname": "全日本大学選手権",
        "full_name": "日清食品 presents 第17回ラクロス全日本大学選手権大会",
        "edition": "第17回", "year": 2026, "sport": "Lacrosse",
        "organizer": "公益社団法人日本ラクロス協会",
        "entrant_unit": "チーム", "start_word": "開始",
        "as_of": now.isoformat(timespec="seconds"),
        "sources": SOURCES,
        "rounds": rounds,
        "entrants": entrants,
        "after": after,
    }
    if a1_error:
        data["a1_error"] = a1_error   # main() が取り出して失敗として出す（JSONには書かない）
    return data


def finished(data):
    """A1の出場チームまで決まった後は再取得しない（決勝が終わっただけでは続ける）。"""
    try:
        last = data["rounds"][-1]["knockout"]
        done = all(m.get("home_score") is not None for m in last)
        teams = (data.get("after") or {}).get("teams") or {}
        return done and all(v.get("university") for v in teams.values()) and len(teams) == 2
    except Exception:
        return False


def scored(data):
    return sum(1 for r in data.get("rounds", []) for m in r["knockout"] if m.get("home_score") is not None)


def main(now=None):
    previous = None
    if OUT.exists():
        try:
            previous = json.loads(OUT.read_text(encoding="utf-8"))
        except ValueError:
            previous = None
    if previous and finished(previous):
        print("[national] 全日本選手権A1の出場校まで確定済みのため取得を省略")
        return
    now = now or datetime.now(JST)
    try:
        data = build(now, previous)
        # 結果の見出しが変わると、例外にならず全試合が結果なしになる
        if previous and scored(data) < scored(previous):
            raise ValueError(f"結果のある試合が{scored(previous)}件から{scored(data)}件に減りました")
    except Exception as e:  # 取得・解析の失敗時は既存のJSONを残す
        report_failure("ラクロス全日本大学選手権の取り込み失敗", f"全日本大学選手権のデータ取得に失敗。前回の内容を残します: {e}")
        return 1
    # A1の出場校の表が読めなくなったときは、前回の出場校を消さない
    old_teams = ((previous or {}).get("after") or {}).get("teams")
    if old_teams and data.get("after") and not data["after"].get("teams"):
        data["after"]["teams"] = old_teams
    OUT.parent.mkdir(parents=True, exist_ok=True)
    a1_error = data.pop("a1_error", None)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    played = sum(1 for r in data["rounds"] for m in r["knockout"] if m["home_score"] is not None)
    print(f"[national] 14試合（結果あり{played}）・出場{len(data['entrants'])}チームを保存（確認 {data['as_of']}）")
    if a1_error:
        report_failure("全日本選手権A1の取り込み失敗", a1_error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
