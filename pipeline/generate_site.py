# -*- coding: utf-8 -*-
"""data/leagues/ の正規化JSONから静的サイト「ラクロスマニア」（site/）を生成する。

URL構造:
  site/index.html                     ポータルトップ（全リーグ一覧・全国の最新結果）
  site/<league>/index.html            リーグトップ（最新結果・日程・順位ダイジェスト）
  site/<league>/schedule/ 等          リーグ別の日程・順位表・チーム一覧・記録室
  site/<league>/clubs/<slug>/         チームページ
  site/<league>/matches/<id>/         試合ページ
  site/articles/ glossary/ videos/    全リーグ共通コンテンツ
  旧URL（リーグ接頭辞なし）→ /kanto-m/ へのリダイレクトスタブを生成
"""
import subprocess
import json
import re
import shutil
from datetime import date, datetime
from html import escape
from pathlib import Path
import clubhouse
import archive
import experience
import lastmod
import postprocess
import related
import seo_overrides
import standings_nav
import tournament

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SITE = ROOT / "site"
ASSETS = ROOT / "assets"
CONTENT = ROOT / "content" / "articles"
DIAGRAMS = ASSETS / "diagrams"          # 記事内SVG図（![キャプション](diagram:slug)）
GLOSSARY_FILE = DATA / "glossary.json"  # 用語辞典（自動説明）。無ければ機能オフ
GLOSSARY_MAX_PER_ARTICLE = 20

SITE_BASE = "https://lacrossemania.jp/"
GA_MEASUREMENT_ID = "G-Y5MQZBL9RE"

# ---- ツナカレ接続導線（部活メディア→ツナカレPF接続設計 2026-08 参照）
UTM_SOURCE = "lacrossemania"
SPORT_NAME = "ラクロス"  # 学生向け資料DL等、競技名入りの文言に使う
TUNAKARE_SPONSOR_SEARCH = "https://tunakare.jp/"
TUNAKARE_LISTING_LP = "https://lp.tunakare.jp/s01/"
TUNAKARE_MEDIA_CONTACT = "https://media.tunakare.jp/contact/student/"
TUNAKARE_SHUKATSU = "https://shukatsu.tunakare.jp/"
TUNAKARE_CAREER = "https://career.tunakare.jp/"
TUNAKARE_BIZ_GUIDE = "https://career.tunakare.jp/biz/guide"
TUNAKARE_GAKUCHIKA = "https://shukatsu.tunakare.jp/download/gakuchika-template"
SHUKATSU_REGISTER_URL = "https://shukatsu.tunakare.jp/register?utm_source=lacrossemania&utm_medium=cta&utm_campaign=shukatsu_band"  # 就活相談の登録ページ
# 順位表ページの「目的別の入口」（2026-12-04）。リンク先・文言は既存の就活相談の帯・記事の協賛の帯と同じで、utm_campaign だけ変える
SHUKATSU_ENTRY_URL = SHUKATSU_REGISTER_URL.replace("utm_campaign=shukatsu_band", "utm_campaign=standings_entry")
SHUKATSU_BAND_SUB = "体育会の学生のための就活相談です。45分のオンラインで、無料で相談できます。"
SHUKATSU_BAND_LABEL = "無料で就活相談を始める"

# ---- お問い合わせ（中立リレーAPI経由・運営元秘匿。メディアSNS統合要件定義_2026-08 §3-1）
CONTACT_MEDIA_KEY = "lacrosse"
CONTACT_RELAY_URL = "https://mania-contact.vercel.app/api/contact"

# ---- 関連記事（pipeline/related.py）のサイト固有設定
# 結果まとめ（日付つき速報記事）: review-<リーグ>-YYYYMMDD。シーズン記録（season-*）は一般の記事として扱うが、データページの自動選定からは外す。
RELATED_NEWS_RE = r"^review-(?P<key>[a-z]+-[mw])-(?P<ymd>\d{8})$"
# データページ種別ごとの定番ガイド。(slug, "MM-DD", "MM-DD") は期間内だけ先頭に出す季節もの。
# 存在しないslug・比較中ページ（pipeline/holdout.json）・別地区/別性別のガイドは自動で無視される。
RELATED_PINS = {
    "home": ["lacrosse-spectator-guide", "video-analysis"],
    "league": [("lacrosse-national-championship-2026-schedule-guide", "11-15", "12-21"),
               "lacrosse-league-system-guide", "lacrosse-region-league-guide", "lacrosse-spectator-guide"],
    "standings": ["lacrosse-league-system-guide", "lacrosse-win-rate-ranking-2021-2025",
                  "lacrosse-men-university-strong-teams-2026", "lacrosse-women-university-strong-teams-2026",
                  "lacrosse-region-league-guide", "lacrosse-final-appearance-ranking-2021-2025"],
    "schedule": [("lacrosse-national-championship-2026-schedule-guide", "11-15", "12-21"),
                 "lacrosse-schedule-results-guide", "lacrosse-university-annual-schedule", "lacrosse-spectator-guide"],
    "match": ["lacrosse-spectator-guide", "lacrosse-rules-guide", "lacrosse-rule-kaisei-latest-guide", "video-analysis"],
    "team": ["lacrosse-club-gakuchika-guide", "lacrosse-university-strength-guide",
             "lacrosse-university-club-choice", "lacrosse-club-selection-guide"],
}
# 順位表の自動選定は「順位」だけの語（「優先順位」など）を拾わないよう、順位表・勝点・入替戦・ランキングの語にする。
RELATED_KIND_TERMS = {**related.KIND_TERMS,
                      "standings": ["順位表", "勝ち点", "勝点", "入れ替え", "入替", "昇格", "降格", "リーグの仕組み", "ランキング"]}
related.configure(news_re=RELATED_NEWS_RE, holdout_file=Path(__file__).resolve().parent / "holdout.json",
                  pins=RELATED_PINS, kind_terms=RELATED_KIND_TERMS, skip_categories=("シーズン記録",))


def tunakare_url(base, campaign):
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}utm_source={UTM_SOURCE}&utm_medium=referral&utm_campaign={campaign}"


def tunakare_link(url, campaign, event, label, *, cls="", pr=True, position="sponsor_block"):
    """ツナカレ系の外部リンクを共通仕様（UTM・PRラベル・rel=sponsored・CVイベント）で生成する。

    data-cta/data-position は CTA表示計測（IntersectionObserver, page()内スクリプト）が
    参照する。position は呼び出し元の設置箇所（sponsor_block/cta_band/sticky等）を表す。
    """
    href = tunakare_url(url, campaign)
    badge = '<span class="pr-badge">PR</span>' if pr else ""
    cls_attr = f' class="{escape(cls)}"' if cls else ""
    return (f'<a href="{href}"{cls_attr} target="_blank" rel="noopener sponsored" '
            f'data-cta="{escape(event)}" data-position="{escape(position)}" '
            + experience.gtag_onclick(event, position) + f">{badge}{escape(label)}</a>")

WEEKDAYS_JP = ["月", "火", "水", "木", "金", "土", "日"]
LEAGUE_ORDER = [
    "kanto-m", "kanto-w", "kansai-m", "kansai-w", "tokai-m", "tokai-w",
    "hokkaido-m", "hokkaido-w", "tohoku-m", "tohoku-w",
    "chushikoku-m", "chushikoku-w", "kyushu-m", "kyushu-w",
]
RECORDS_MIN_PLAYED = 30  # 記録室を生成する最低試合数（データが薄いリーグは非表示）
HIGHLIGHTS_MIN_PLAYED = 3  # 「今節の見どころ」をフル生成する最低消化試合数（未満は控えめな定型文）

_sitemap_paths: list[str] = []


# ---------------------------------------------------------------- data loading

def load_leagues():
    leagues = []
    historical = archive.load(DATA)
    for code in LEAGUE_ORDER:
        d = DATA / "leagues" / code
        if not (d / "matches.json").exists():
            continue
        lg = {
            "code": code,
            "matches": json.loads((d / "matches.json").read_text(encoding="utf-8")),
            "standings": json.loads((d / "standings.json").read_text(encoding="utf-8")),
            "teams": json.loads((d / "teams.json").read_text(encoding="utf-8")),
            "meta": json.loads((d / "meta.json").read_text(encoding="utf-8")),
            "hist": [],
        }
        hdir = d / "history"
        if hdir.exists():
            lg["hist"] = [json.loads(f.read_text(encoding="utf-8"))
                          for f in sorted(hdir.glob("*.json"), reverse=True)]
        by_year = {h['year']: h for h in lg['hist']}
        for h in historical['seasons']:
            if h['code'] == code:
                by_year[h['year']] = {**h, 'standings': h.get('standings') or by_year.get(h['year'], {}).get('standings', {})}
        lg['hist'] = [by_year[y] for y in sorted(by_year, reverse=True)]
        lg["matches_by_year"] = ([(lg["meta"]["season_year"], lg["matches"])]
                                 + [(h["year"], h["matches"]) for h in lg["hist"]])
        lg["played_total"] = sum(1 for _, ms in lg["matches_by_year"]
                                 for m in ms if m["status"] == "played")
        lg["has_records"] = lg["played_total"] >= RECORDS_MIN_PLAYED
        lg["label"] = f'{lg["meta"]["region"]}・{lg["meta"]["gender"]}'
        leagues.append(lg)
    return leagues


def load_articles():
    if not CONTENT.exists():
        return []
    arts = []
    for f in sorted(CONTENT.glob("*.md")):
        raw = f.read_text(encoding="utf-8")
        _, fm, body = raw.split("---", 2)
        a = {"slug": f.stem, "body": body.strip()}
        for line in fm.strip().splitlines():
            k, _, v = line.partition(":")
            a[k.strip()] = v.strip()
        arts.append(a)
    arts.sort(key=lambda a: (a.get("date", ""), a["slug"]), reverse=True)
    return arts


# ---------------------------------------------------------------- text helpers

def date_jp(iso, with_year=False):
    d = date.fromisoformat(iso)
    wd = WEEKDAYS_JP[d.weekday()]
    return (f"{d.year}年" if with_year else "") + f"{d.month}月{d.day}日（{wd}）"


def score_str(m):
    return f'{m["home_score"]} - {m["away_score"]}' if m["status"] == "played" else "—"


def club_label(team, gender):
    if "大学" in team:
        return f"{team}{gender}ラクロス部"
    return f"{team}（{gender}ラクロス）"


def match_headline(m):
    if m["status"] != "played":
        d = f'（{date_jp(m["date"])}）' if m["date"] else ""
        return f'【{m["category"]}】{m["home"]} vs {m["away"]}{d}'
    hs, as_ = m["home_score"], m["away_score"]
    if hs == as_:
        return f'【{m["category"]}】{m["home"]} {hs}-{as_} {m["away"]} 引き分け'
    winner = m["home"] if hs > as_ else m["away"]
    return f'【{m["category"]}】{winner} 勝利　{m["home"]} {hs}-{as_} {m["away"]}'


def match_report(m, standings, league_name):
    d = date_jp(m["date"], with_year=True) if m["date"] else "日程未定"
    if m["status"] != "played":
        t = f'、{m["time"]}フェイスオフ予定' if m["time"] != "未定" else ""
        return (f'{d}、{m["venue"]}にて{league_name} {m["category"]}の'
                f'{m["home"]}対{m["away"]}が行われる予定です{t}。')
    hs, as_ = m["home_score"], m["away_score"]
    base = (f'{d}、{m["venue"]}にて{league_name} {m["category"]}の'
            f'{m["home"]}対{m["away"]}が行われました。')
    if hs == as_:
        result = f'試合は両者譲らず{hs}-{as_}の引き分けに終わりました。'
    else:
        winner = m["home"] if hs > as_ else m["away"]
        loser = m["away"] if hs > as_ else m["home"]
        result = f'試合は{winner}が{max(hs, as_)}-{min(hs, as_)}で{loser}を下しました。'
    ctx = ""
    for e in standings.get(m["category"], []):
        if hs != as_ and e["team"] == (m["home"] if hs > as_ else m["away"]):
            ctx = f'この結果、{e["team"]}は{m["category"]}で{e["rank"]}位（勝ち点{e["points"]}）につけています。'
    return base + result + ctx


def h2h_list(a, b, matches_by_year):
    out = []
    for year, ms in matches_by_year:
        for m in ms:
            if m["status"] == "played" and {m["home"], m["away"]} == {a, b}:
                out.append((year, m))
    out.sort(key=lambda ym: ym[1]["date"] or "", reverse=True)
    return out


def recent_results(team, matches, n=3):
    ms = [m for m in matches
          if m["status"] == "played" and team in (m["home"], m["away"])]
    return list(reversed(ms))[:n]


def result_mark(m, team):
    gf = m["home_score"] if m["home"] == team else m["away_score"]
    ga = m["away_score"] if m["home"] == team else m["home_score"]
    return "○" if gf > ga else ("△" if gf == ga else "●")


def badge(mark):
    cls = {"○": "w", "△": "d", "●": "l"}[mark]
    return f'<span class="mk mk-{cls}">{mark}</span>'


def jsonld_sports_event(m, league_name, gender):
    data = {
        "@context": "https://schema.org",
        "@type": "SportsEvent",
        "name": f'{league_name} {m["category"]} {m["home"]} vs {m["away"]}',
        "startDate": m["date"],
        "location": {"@type": "Place", "name": m["venue"]},
        "homeTeam": {"@type": "SportsTeam", "name": club_label(m["home"], gender)},
        "awayTeam": {"@type": "SportsTeam", "name": club_label(m["away"], gender)},
        "sport": "Lacrosse",
    }
    return ('<script type="application/ld+json">'
            + json.dumps(data, ensure_ascii=False) + "</script>")


# ---------------------------------------------------------------- markdown

def md_inline(s):
    s = escape(s, quote=False)
    s = s.replace("&lt;!-- index-lane-link --&gt;", "<!-- index-lane-link -->")
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


DIAGRAM_RE = re.compile(r"^!\[([^\]]*)\]\(diagram:([a-z0-9][a-z0-9-]*)\)$")


def svg_size(slug, article=""):
    """assets/diagrams/<slug>.svg の viewBox から (幅, 高さ) を返す。無ければビルド失敗。"""
    f = DIAGRAMS / f"{slug}.svg"
    if not f.exists():
        raise ValueError(f"図 diagram:{slug} が見つかりません（{f}）記事: {article or '(不明)'}")
    head = f.read_text(encoding="utf-8")[:2000]
    m = re.search(r'viewBox\s*=\s*"\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)\s*"', head)
    if not m:
        return None
    fmt = lambda v: str(int(float(v))) if float(v) == int(float(v)) else v
    return fmt(m.group(1)), fmt(m.group(2))


def diagram_figure(caption, slug, rel, article=""):
    size = svg_size(slug, article)
    wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
    cap = escape(caption)
    return (f'<figure class="diagram"><img src="{rel}assets/diagrams/{slug}.svg" alt="{cap}" '
            f'loading="lazy"{wh}><figcaption>{cap}</figcaption></figure>')


def load_glossary_terms():
    """data/glossary.json の terms。ファイルが無ければ None（機能オフ）。"""
    if not GLOSSARY_FILE.exists():
        return None
    return json.loads(GLOSSARY_FILE.read_text(encoding="utf-8")).get("terms", [])


_TAG_RE = re.compile(r"<[^>]*>")
_VOID = {"img", "br", "hr", "input", "meta", "link", "wbr"}
_SKIP_ANCESTORS = {"h1", "h2", "h3", "h4", "h5", "h6", "a", "th", "svg", "script", "style", "button"}
_TEXT_ANCESTORS = {"p", "li", "td", "figcaption"}
_KATA = re.compile(r"[ァ-ヺーヽヾ]")  # 中黒「・」や「゠」は区切りなので含めない
_ALNUM = re.compile(r"[A-Za-z0-9]")


def _edge_ok(text, start, end):
    """カタカナ/英数字の語は、前後が同種の文字なら別の語の一部とみなしてマッチさせない。"""
    first, last = text[start], text[end - 1]
    prev = text[start - 1] if start > 0 else ""
    nxt = text[end] if end < len(text) else ""
    for ch, nb in ((first, prev), (last, nxt)):
        if not nb:
            continue
        if _KATA.match(ch) and _KATA.match(nb):
            return False
        if _ALNUM.match(ch) and _ALNUM.match(nb):
            return False
    return True


def _term_span(t, article="", link=False):
    tip = escape(t["short"], quote=False)
    img = ""
    if t.get("diagram"):
        size = svg_size(t["diagram"], article or f'glossary:{t["id"]}')
        wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
        img = (f'<img src="{{rel}}assets/diagrams/{t["diagram"]}.svg" alt="" loading="lazy"{wh}>')
    more = (f'<a class="term-more" href="{{rel}}glossary/#term-{escape(t["id"])}">用語辞典で見る</a>'
            if link else "")
    return (f'<span class="term" tabindex="0" role="button" aria-expanded="false" data-term="{escape(t["id"])}">'
            f'{{text}}<span class="term-tip" role="tooltip">{tip}{img}{more}</span></span>')


def apply_glossary(html, terms, rel="", max_terms=GLOSSARY_MAX_PER_ARTICLE, article="", glossary_link=False):
    """本文HTML中、各用語の最初の出現1か所だけを .term で包む。"""
    if not terms:
        return html
    by_form = {}
    for t in terms:
        for form in [t["term"], *t.get("aliases", [])]:
            by_form.setdefault(escape(form, quote=False), t)
    forms = sorted(by_form, key=len, reverse=True)
    pat = re.compile("|".join(re.escape(f) for f in forms))
    used, stack, out, pos = set(), [], [], 0

    def convert(text):
        res, last = [], 0
        for m in pat.finditer(text):
            t = by_form[m.group(0)]
            if t["id"] in used or len(used) >= max_terms or not _edge_ok(text, m.start(), m.end()):
                continue
            used.add(t["id"])
            span = _term_span(t, article, glossary_link).replace("{rel}", rel)
            res.append(text[last:m.start()])
            res.append(span.replace("{text}", m.group(0)))
            last = m.end()
        res.append(text[last:])
        return "".join(res)

    for m in _TAG_RE.finditer(html):
        text = html[pos:m.start()]
        if text:
            ok = any(x in _TEXT_ANCESTORS for x in stack) and not any(x in _SKIP_ANCESTORS for x in stack)
            out.append(convert(text) if ok else text)
        tag = m.group(0)
        out.append(tag)
        pos = m.end()
        tm = re.match(r"<(/?)([A-Za-z][A-Za-z0-9]*)", tag)
        if tm:
            name = tm.group(2).lower()
            if tm.group(1):
                if name in stack:
                    while stack and stack.pop() != name:
                        pass
            elif name not in _VOID and not tag.endswith("/>"):
                stack.append(name)
    out.append(html[pos:])
    return "".join(out)


def md_to_html(md, rel="", article=""):
    out, para = [], []
    in_ul = in_ol = in_table = in_raw = False

    def close_blocks():
        nonlocal in_ul, in_ol, in_table
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False

    def flush_para():
        nonlocal para
        if para:
            out.append("<p>" + md_inline(" ".join(para)) + "</p>")
            para = []

    for line in md.splitlines():
        s = line.strip()
        # raw HTML passthrough（インラインSVG図など）: 行頭が "<タグ" で始まる行から
        # 空行までを未エスケープでそのまま出力する。既存記事は行頭"<"を使わないため
        # 後方互換（記事本文中に "<" 始まりの行は元々存在しない）。
        if in_raw:
            if not s:
                in_raw = False
            else:
                out.append(line)
            continue
        if re.match(r"^<[a-zA-Z]", s):
            flush_para(); close_blocks()
            out.append(line)
            in_raw = True
            continue
        dm = DIAGRAM_RE.match(s)
        if dm:
            flush_para(); close_blocks()
            out.append(diagram_figure(dm.group(1), dm.group(2), rel, article))
            continue
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            flush_para()
            if in_ul or in_ol:
                close_blocks()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r"[-: ]+", c) for c in cells):
                continue
            if not in_table:
                out.append('<div class="tbl"><table><thead><tr>'
                           + "".join(f"<th>{md_inline(c)}</th>" for c in cells)
                           + "</tr></thead><tbody>")
                in_table = True
            else:
                out.append("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False
        if not s:
            flush_para()
            close_blocks()
        elif s.startswith("### "):
            flush_para(); close_blocks()
            out.append(f"<h3>{md_inline(s[4:])}</h3>")
        elif s.startswith("## "):
            flush_para(); close_blocks()
            out.append(f"<h2>{md_inline(s[3:])}</h2>")
        elif s.startswith("- "):
            flush_para()
            if not in_ul:
                close_blocks()
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{md_inline(s[2:])}</li>")
        elif re.match(r"^\d+\.\s", s):
            flush_para()
            if not in_ol:
                close_blocks()
                out.append("<ol>")
                in_ol = True
            item = re.sub(r"^\d+\.\s", "", s)
            out.append(f"<li>{md_inline(item)}</li>")
        else:
            para.append(s)
    flush_para()
    close_blocks()
    return "\n".join(out)


# ---------------------------------------------------------------- page shell

NAV_ITEMS = [
    ("index.html", "トップ"),
    ("articles/index.html", "読みもの"),
    ("glossary/index.html", "用語辞典"),
    ("videos/index.html", "動画"),
    ("contact/index.html", "お問い合わせ"),
]

# CTA表示計測（D）: [data-cta] を持つ全要素をIntersectionObserverで監視し、
# 画面に50%以上入った時に一度だけ gtag('event','cta_view', {...}) を送る。
# スティッキーバー（C）の閉じるボタン・sessionStorage記憶もここでまとめて配線する。
CTA_VIEW_SCRIPT = """<script>
(function(){
  try {
    if (sessionStorage.getItem('gakuchika_sticky_dismissed') === '1') {
      var dismissed = document.getElementById('sticky-cta');
      if (dismissed) { dismissed.style.display = 'none'; document.body.classList.remove('has-sticky-cta'); }
    }
  } catch (e) {}
  var closeBtn = document.getElementById('sticky-cta-close');
  if (closeBtn) {
    closeBtn.addEventListener('click', function () {
      var bar = document.getElementById('sticky-cta');
      if (bar) bar.style.display = 'none';
      document.body.classList.remove('has-sticky-cta');
      try { sessionStorage.setItem('gakuchika_sticky_dismissed', '1'); } catch (e) {}
    });
  }
  if ('IntersectionObserver' in window) {
    var seen = new WeakSet();
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting && !seen.has(entry.target)) {
          seen.add(entry.target);
          var el = entry.target;
          window.gtag && gtag('event', 'cta_view', {cta: el.dataset.cta, position: el.dataset.position || el.dataset.ctaLocation, page_type: document.body.dataset.pageType});
        }
      });
    }, {threshold: 0.5});
    document.querySelectorAll('[data-cta]').forEach(function (el) { io.observe(el); });
  }
})();
</script>"""


def league_subnav(lg, L):
    items = [("index.html", "リーグトップ"), ("schedule/index.html", "日程・結果"),
             ("standings/index.html", "順位表"), ("teams/index.html", "チーム")]
    if lg["has_records"]:
        items.append(("records/index.html", "記録室"))
    links = "".join(f'<a href="{L}{href}">{label}</a>' for href, label in items)
    links += f'<a href="/archive/?league={lg["code"]}&year=all">2021年〜の記録</a>'
    return ('<div class="league-nav"><div class="league-nav-inner">'
            f'<span class="league-name">{escape(lg["label"])}</span>{links}</div></div>')


def page(rel, title, body, meta, *, path="", desc="", extra_head="", og_type="website",
         subnav="", sitemap=True, sticky="", page_type="other"):
    body = experience.enhance(path, body, meta)
    ov = seo_overrides.get(path)
    if ov:
        title = ov['title'] + ('' if path == '' else seo_overrides.SITE)
        desc = ov['desc']
        body = seo_overrides.apply_body(body, ov)
    if sitemap:
        _sitemap_paths.append(path)
    else:
        extra_head = '<meta name="robots" content="noindex, nofollow">\n' + extra_head
    desc = desc or "大学ラクロスの試合結果・日程・順位表・チーム戦績を毎日更新する情報メディア。全国7地区の学生リーグを掲載。"
    url = SITE_BASE + path
    og_image = ""
    if (ASSETS / "ogp.png").exists():
        og_image = (f'<meta property="og:image" content="{SITE_BASE}assets/ogp.png">\n'
                    '<meta name="twitter:card" content="summary_large_image">\n')
    ga = ""
    if GA_MEASUREMENT_ID:
        ga = (f'<script async src="https://www.googletagmanager.com/gtag/js?id={GA_MEASUREMENT_ID}"></script>'
              '<script>window.dataLayer=window.dataLayer||[];function gtag(){if(location.hostname==="lacrossemania.jp")dataLayer.push(arguments);}'
              f"gtag('js',new Date());gtag('config','{GA_MEASUREMENT_ID}');</script>")
    nav = "".join(f'<a href="{rel}{href}">{label}</a>' for href, label in NAV_ITEMS)
    body_cls = ' class="has-sticky-cta"' if sticky else ""
    # サイト内リンクのクリック計測（nav_click）。比較中のページ（holdout）は期限まで HTML を変えないので入れない（期限後は自動で入る）
    nav_click = "" if standings_nav.in_holdout(path, related.holdout()) else "\n" + standings_nav.NAV_CLICK_SCRIPT
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<meta name="description" content="{escape(desc)}">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(desc)}">
<meta property="og:type" content="{og_type}">
<meta property="og:url" content="{escape(url)}">
<meta property="og:site_name" content="ラクロスマニア">
{og_image}<link rel="icon" href="{rel}assets/favicon.svg" type="image/svg+xml">
<link rel="canonical" href="{escape(url)}">
{extra_head}{ga}
<link rel="stylesheet" href="{rel}style.css">
<link rel="stylesheet" href="{rel}assets/clubhouse.css">
<link rel="stylesheet" href="{rel}assets/production.css">
<link rel="stylesheet" href="{rel}assets/support-cards.css">
<link rel="stylesheet" href="{rel}assets/archive.css">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700;800&family=Noto+Sans+JP:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{rel}assets/field-notes.css">
<link rel="stylesheet" href="{rel}assets/experience.css">
<script src="{rel}assets/experience-core.js" defer></script>
<script src="{rel}assets/experience.js" defer></script>
</head>
<body{body_cls} data-page-type="{page_type}">
{experience.header(meta)}
{subnav}
<main class="production-main" id="main" tabindex="-1" data-page="{escape(path or 'results')}">
{body}
</main>
<footer class="site-footer">
  <div class="footer-inner">
    <p class="footer-brand">ラクロスマニア</p>
    <nav class="footer-nav">{nav}</nav>
    <p>試合データ出典: <a href="{escape(meta['source_url'])}">{escape(meta['source'])}</a>
    （連盟データ更新日: {escape(meta['source_updated_at'])} / 情報更新日: {escape(meta['fetched_at'][:10])}）</p>
    <p>ラクロスマニアは大学ラクロスの情報メディアです。順位・成績の出典と集計範囲は各表に記載しています。確定情報は連盟公式の発表をご確認ください。</p>
    <p>運営：株式会社PieceTimes</p>
  </div>
</footer>
{experience.mobile_nav()}
{sticky}
{CTA_VIEW_SCRIPT}{nav_click}
</body>
</html>"""


def write_page(path, html):
    out = SITE / path / "index.html" if path else SITE / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")


# ---------------------------------------------------------------- components

def match_row(m, L, league_label=None, league_code=None):
    link = f'{L}matches/{m["id"]}/index.html' if league_code is None else f'{league_code}/matches/{m["id"]}/index.html'
    lg_cell = f'<td><span class="cat">{escape(league_label)}</span></td>' if league_label else ""
    d = date_jp(m["date"]) if m["date"] else "未定"
    return (f'<tr><td>{d}</td>{lg_cell}<td>{escape(m["time"])}</td>'
            f'<td><span class="cat">{escape(m["category"])}</span></td>'
            f'<td><a href="{link}">{escape(m["home"])} vs {escape(m["away"])}</a></td>'
            f'<td class="score">{score_str(m)}</td>'
            f'<td class="venue">{escape(m["venue"])}</td></tr>')


def match_table(rows, with_league=False):
    lg_th = "<th>リーグ</th>" if with_league else ""
    return (f'<div class="tbl"><table><thead><tr><th>日付</th>{lg_th}<th>時間</th>'
            '<th>カテゴリ</th><th>対戦</th><th>スコア</th><th>会場</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def standings_table(block, entries, L):
    rows = "".join(
        f'<tr><td class="rank">{e["rank"]}</td>'
        f'<td><a href="{L}clubs/{e["slug"]}/index.html">{escape(e["team"])}</a></td>'
        f'<td><strong>{e["points"]}</strong></td><td>{e["games"]}</td>'
        f'<td>{e["wins"]}-{e["draws"]}-{e["losses"]}</td>'
        f'<td>{escape(str(e["goal_diff"]))}</td></tr>'
        for e in entries)
    return (f'<h3>{escape(block)}</h3>'
            '<div class="tbl"><table><thead><tr><th>順位</th><th>チーム</th><th>勝点</th>'
            '<th>試合</th><th>勝-分-敗</th><th>得失</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def article_card(a, rel):
    return (f'<div class="digest-card"><p class="cat-line"><span class="cat">{escape(a["category"])}</span>'
            f' <span class="note">{escape(a["date"])}</span></p>'
            f'<h3><a href="{rel}articles/{a["slug"]}/index.html">{escape(a["title"])}</a></h3>'
            f'<p class="note">{escape(a["description"])}</p></div>')


def sponsor_block():
    """Audience-specific support cards; links retain campaign and conversion tracking."""
    sponsor = tunakare_link(
        "https://tunakare.jp/sponsorship/search?activity=%E3%83%A9%E3%82%AF%E3%83%AD%E3%82%B9",
        "sponsor", "cv_sponsor_click", "協賛募集を見る", cls="sc-action sc-primary", pr=False, position="sponsor_block_sponsor")
    guide = tunakare_link(TUNAKARE_BIZ_GUIDE, "biz-guide", "cv_guide_click",
                          "体育会学生の採用ガイド", cls="sc-secondary", pr=False, position="sponsor_block_guide")
    listing = tunakare_link(TUNAKARE_LISTING_LP, "listing", "cv_listing_click",
                            "協賛募集を掲載する", cls="sc-action", pr=False, position="sponsor_block_listing")
    interview = tunakare_link(TUNAKARE_MEDIA_CONTACT, "media-pr", "cv_media_pr_click",
                              "取材を依頼する", cls="sc-secondary", pr=False, position="sponsor_block_media")
    gakuchika = tunakare_link(TUNAKARE_GAKUCHIKA, "gakuchika-template", "cv_gakuchika_click",
                              "ガクチカの書き方を見る", cls="sc-resource-link", pr=False, position="sponsor_block_gakuchika")
    career = tunakare_link(TUNAKARE_SHUKATSU, "shukatsu", "cv_shukatsu_click",
                           "部活と両立できる就活相談", cls="sc-resource-link", pr=False, position="sponsor_block_shukatsu")
    return f'''<section class="support-cards" aria-labelledby="support-cards-title">
      <div class="sc-heading">
        <div><h2 id="support-cards-title"><span>ラクロス部の挑戦を、</span><wbr><span>支える。</span></h2>
        <p class="sc-intro">協賛・取材を通じて、部活の活動を広げませんか。</p></div>
        <span class="sc-pr">PR ｜ ツナカレ</span>
      </div>
      <div class="sc-grid">
        <div class="sc-option">
          <p class="sc-audience">部活を応援したい企業・団体の方</p>
          <h3>応援するチームを探す</h3>
          <p class="sc-description">ラクロス部の活動内容や条件を見て、協賛先を探せます。</p>
          {sponsor}{guide}
        </div>
        <div class="sc-option">
          <p class="sc-audience">主将・マネージャー・部の関係者の方</p>
          <h3>自分たちの活動を広げる</h3>
          <p class="sc-description">協賛募集の掲載や取材を通じて、部の取り組みを届けられます。</p>
          {listing}{interview}
        </div>
      </div>
      <details class="sc-extra">
        <summary>部員向けの就活サポート</summary>
        <div class="sc-resources">
          <div class="sc-resource">{gakuchika}<p>無料PDF・テンプレートと例文</p></div>
          <div class="sc-resource">{career}<p>無料・メールで回答</p></div>
        </div>
      </details>
    </section>'''


# cta frontmatter値 → 記事フッターCTA帯の内容（D3）
# "shukatsu" キーは2026-09-09の改訂でガクチカ資料DL（競技名入り）に置き換え済み。
# "media-pr" はfrontmatter値としては使わないが、sponsor記事の副帯（取材募集）に使う内部設定。
CTA_BANDS = {
    "shukatsu": {
        "title": f"{SPORT_NAME}部のガクチカ、うまく言葉にできていますか？",
        "text": f"{SPORT_NAME}部での経験を強みとして伝えるための書き方テンプレート＆例文集を無料でダウンロードできます。",
        "label": f"{SPORT_NAME}部のガクチカテンプレ＆例文集を受け取る（無料PDF）",
        "url": TUNAKARE_GAKUCHIKA, "campaign": "gakuchika-template", "event": "cv_gakuchika_click",
    },
    "career": {
        "title": "体育会出身の転職・キャリアを考えている方へ",
        "text": "競技で培った強みをキャリアに生かす転職相談を、ツナカレキャリアで受け付けています。",
        "label": "キャリア相談をする",
        "url": TUNAKARE_CAREER, "campaign": "career", "event": "cv_career_click",
    },
    "listing": {
        "title": "遠征費・運営資金にお悩みの主務・会計の方へ",
        "text": "協賛募集はツナカレに無料で掲載できます。",
        "label": "協賛募集を掲載する（無料）",
        "url": TUNAKARE_LISTING_LP, "campaign": "listing", "event": "cv_listing_click",
    },
    "sponsor": {
        "title": "このチーム・この競技を応援したい方へ",
        "text": "ツナカレでは大学の部活・団体への協賛先を探せます。",
        "label": "応援できる部活を探す",
        "url": TUNAKARE_SPONSOR_SEARCH, "campaign": "sponsor", "event": "cv_sponsor_click",
    },
    "media-pr": {
        "title": "取材してほしい部活を募集中",
        "text": "頑張っている部活・団体を、ツナカレ運営メディアが取材でご紹介します。",
        "label": "取材を依頼する",
        "url": TUNAKARE_MEDIA_CONTACT, "campaign": "media-pr", "event": "cv_media_pr_click",
    },
}


# 部員（選手・マネージャー・スタッフ）が読む記事の分類。cta: sponsor の記事でも、
# 応援者向けの帯ではなく学生向けのガクチカ資料の帯を出す（frontmatter は変えず分類で決める）。
PLAYER_CATEGORIES = frozenset({"コンディショニング", "トレーニング", "ポジション", "基礎スキル", "怪我予防", "用具", "部員向け", "学生生活"})


# cta: の値から計測の position（cta_band_<種類>）に使う種類名への対応。値が違うものだけ書く。
_CTA_BAND_KINDS = {"shukatsu": "gakuchika"}


def article_cta_band(cta_key, category=None):
    """記事frontmatterのcta値に応じたCTA帯（D3、2026-09-09改訂）。

    cta: sponsor の記事（自動生成の部活記事）は読者の大半が学生・保護者・OBのため、
    sponsor帯の直後に「取材してほしい部活を募集中」の副帯（outlineスタイル）を必ず追加する
    （就活相談の副帯は廃止）。cta: shukatsu はガクチカ資料DLの主帯になる。
    分類が PLAYER_CATEGORIES（部員が読む記事）の cta: sponsor は、協賛の帯の代わりにガクチカ資料の帯を出す。
    計測の position は「cta_band_<種類>」で帯ごとに分ける。
    """
    cfg = CTA_BANDS.get(cta_key)
    if not cfg:
        return ""
    position = f"cta_band_{_CTA_BAND_KINDS.get(cta_key, cta_key)}"
    if cta_key == "sponsor" and category in PLAYER_CATEGORIES:
        cfg = CTA_BANDS["shukatsu"]
        position = "cta_band_gakuchika_player"
    link = tunakare_link(cfg["url"], cfg["campaign"], cfg["event"], cfg["label"],
                          cls="cta", position=position)
    band = (f'<section class="article-cta"><h2>{escape(cfg["title"])}</h2>'
            f'<p>{escape(cfg["text"])}</p><p>{link}</p></section>')
    if cta_key == "sponsor":
        s_cfg = CTA_BANDS["media-pr"]
        s_link = tunakare_link(s_cfg["url"], s_cfg["campaign"], s_cfg["event"], s_cfg["label"],
                                cls="cta cta-outline", position="cta_band_media")
        band += (f'<section class="article-cta cta-band-sub"><h2>{escape(s_cfg["title"])}</h2>'
                 f'<p>{escape(s_cfg["text"])}</p><p>{s_link}</p></section>')
    return band


def shukatsu_cta_band(position="shukatsu_cta_band"):
    """記事末尾とチームページ末尾に表示する、就活相談の登録ページへの導線CTA帯。

    記事では article_cta_band()（記事frontmatterのcta値に応じた既存CTA帯）とは独立・常時表示で、
    その直後に置く。チームページでは本文末尾（既存CTA群の後）に1つ置き、
    position を "shukatsu_cta_band_team" にして記事と計測を分ける。
    既存の箱型CTA（article-cta等）が使う左の縦線装飾（border-left）はあえて使わず、
    紺地の帯＋白文字で視覚的に区別する。
    2026-11-15決定: 記事末尾とチームページ末尾の帯は就活相談の登録
    """
    heading = "部活を続けながら、就活も進めたい方へ"
    sub = SHUKATSU_BAND_SUB
    return (f'<section class="shukatsu-cta-band">'
            '<span class="pr-badge pr-badge-light">PR</span>'
            f'<p class="shukatsu-cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="cta" href="{escape(SHUKATSU_REGISTER_URL)}" rel="noopener" '
            f'data-cta="cv_shukatsu_click" data-position="{position}" '
            + experience.gtag_onclick("cv_shukatsu_click", position) + f'>{SHUKATSU_BAND_LABEL} →</a></section>')


SHUKATSU_BANNER_URL_TMPL = "https://shukatsu.tunakare.jp/register?utm_source=lacrossemania&utm_medium=banner&utm_campaign=shukatsu_banner_{kind}"
SHUKATSU_BANNER_ALT = {
    "player": "PR ツナカレ就活　ラクロス部の学生へ　部活も、就活も、あきらめない。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "career": "PR ツナカレ就活　就活が気になりはじめた大学生へ　ガクチカも自己PRも、無料で相談。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "manage": "PR ツナカレ就活　主務・幹部・マネージャーの学生へ　運営した経験を、ガクチカに。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "general": "PR ツナカレ就活　ラクロスが好きな大学生へ　部活に入っていなくても大丈夫。　45分・オンライン・日時を選んで予約　無料で就活相談する",
}

BANNER_CAREER_WORDS = ("就活", "キャリア", "引退")
BANNER_MANAGE_WORDS = ("運営", "資金調達", "マネージャー", "マネジメント", "スタッフ", "新歓")
BANNER_PLAYER_WORDS = ("技術", "怪我", "ポジション", "トレーニング", "栄養", "道具", "用具", "練習", "戦術",
                       "コンディショ", "生活", "メンタル", "基礎スキル", "分析", "部員向け", "体調", "安全",
                       "入部準備", "学生生活", "部活ライフ", "遠征", "合宿")


def banner_kind(category):
    """記事のカテゴリから、記事の終わりに出す就活相談バナーの種類を決める（設計書7章）。
    上から順に見て、どれにも当たらなければ general（結果・記録・観戦・ルール・進路など）。"""
    c = category or ""
    if any(w in c for w in BANNER_CAREER_WORDS):
        return "career"
    if any(w in c for w in BANNER_MANAGE_WORDS):
        return "manage"
    if any(w in c for w in BANNER_PLAYER_WORDS):
        return "player"
    return "general"


def shukatsu_banner(rel, kind):
    """記事末尾の就活相談の画像バナー（PR）。rel はそのページから見たサイトの根元への相対パス。kind は banner_kind() の値。
    チームページの帯は shukatsu_cta_band("shukatsu_cta_band_team") のまま。"""
    pos = f"shukatsu_banner_{kind}"
    return (f'<aside class="shukatsu-banner" data-cta="cv_shukatsu_click" data-position="{pos}" aria-label="PR 就活相談のご案内">'
            f'<a href="{escape(SHUKATSU_BANNER_URL_TMPL.format(kind=kind))}" rel="noopener" '
            + experience.gtag_onclick("cv_shukatsu_click", pos) + '>'
            f'<picture><source media="(max-width: 600px)" srcset="{rel}assets/shukatsu-banner-{kind}-sp.webp" width="1080" height="720">'
            f'<img src="{rel}assets/shukatsu-banner-{kind}-pc.webp" width="1440" height="360" alt="{escape(SHUKATSU_BANNER_ALT[kind])}" loading="lazy" decoding="async">'
            '</picture></a></aside>')


def sticky_bar():
    """スマホ専用の画面下固定バー（C、2026-09-09追加）。

    768px未満のときのみCSS側で表示する（STYLE内 `.sticky-cta` 参照）。閉じた状態は
    sessionStorage（page()内のCTA_VIEW_SCRIPT）で記憶し、同一セッション中は再表示しない。
    """
    label = f"{SPORT_NAME}部のガクチカ テンプレ＆例文集（無料PDF）"
    link = tunakare_link(TUNAKARE_GAKUCHIKA, "gakuchika-template", "cv_gakuchika_click",
                          "受け取る", cls="cta", position="sticky")
    return (f'<div class="sticky-cta" id="sticky-cta">'
            f'<span class="sticky-cta-text">{escape(label)}</span>'
            f'{link}'
            f'<button type="button" class="sticky-cta-close" id="sticky-cta-close" '
            f'aria-label="閉じる">&times;</button>'
            f'</div>')


def gakuchika_data_band(kind):
    """データページ（トップ・リーグトップ・順位表・日程・試合）の学生向け帯。1ページに1つ、主データの直後に置く。
    見た目は就活相談の帯（shukatsu_cta_band）と同じ。kind: home / league / standings / schedule / match。
    クリックは cv_gakuchika_click（position=data_<kind>）。"""
    heading = f"{SPORT_NAME}部の学生の方へ"
    sub = "入力は1分。送信後、その場でダウンロードできます。"
    label = f"{SPORT_NAME}部のガクチカ、書き方テンプレ＆例文集（無料PDF）を受け取る"
    url = tunakare_url(TUNAKARE_GAKUCHIKA, "gakuchika-data")
    return (f'<section class="shukatsu-cta-band data-cta-band">'
            '<span class="pr-badge pr-badge-light">PR</span>'
            f'<p class="shukatsu-cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="cta" href="{escape(url)}" target="_blank" rel="noopener sponsored" '
            f'data-cta="cv_gakuchika_click" data-position="data_{kind}" '
            + experience.gtag_onclick("cv_gakuchika_click", f"data_{kind}") + f'>{escape(label)} →</a></section>')


def build_support_section():
    """トップページ支援セクション（D4）。リーグ一覧の下に3カードを設置。"""
    cards = [
        ("部活を応援する", "気になる大学・チームを協賛で応援できます。",
         TUNAKARE_SPONSOR_SEARCH, "sponsor", "cv_sponsor_click", "応援できる部活を探す"),
        ("自分の部活を強くする", "遠征費・運営資金の協賛募集を無料で掲載できます。",
         TUNAKARE_LISTING_LP, "listing", "cv_listing_click", "協賛募集を掲載する（無料）"),
        ("取材してほしい部活を募集中", "頑張っている部活・団体を取材でご紹介します。",
         TUNAKARE_MEDIA_CONTACT, "media-pr", "cv_media_pr_click", "取材を依頼する"),
    ]
    cards_html = "".join(
        f'<div class="digest-card"><h3>{escape(title)}</h3>'
        f'<p class="note">{escape(desc)}</p>'
        f'<p>{tunakare_link(url, campaign, event, label, cls="cta", position=f"support_{event[3:-6]}")}</p></div>'
        for title, desc, url, campaign, event, label in cards)
    return f'<section class="support"><h2>部活を応援する・強くする</h2><div class="digest">{cards_html}</div></section>'


def h2h_section(m, matches_by_year):
    pair = [(y, x) for y, x in h2h_list(m["home"], m["away"], matches_by_year)
            if x["id"] != m["id"]]
    if not pair:
        return ""
    a = m["home"]
    wins = sum(1 for _, x in pair if result_mark(x, a) == "○")
    draws = sum(1 for _, x in pair if result_mark(x, a) == "△")
    losses = len(pair) - wins - draws
    rows = "".join(
        f'<tr><td>{y}年</td><td>{date_jp(x["date"]) if x["date"] else "—"}</td>'
        f'<td>{escape(x["home"])} {x["home_score"]} - {x["away_score"]} {escape(x["away"])}</td>'
        f'<td>{badge(result_mark(x, a))}</td></tr>'
        for y, x in pair[:6])
    return ('<section><h2>過去の対戦</h2>'
            f'<p>直近の直接対決は{escape(a)}から見て'
            f'<strong>{wins}勝{draws}分{losses}敗</strong>（過去{len(pair)}試合）。</p>'
            '<div class="tbl"><table><thead><tr><th>年度</th><th>日付</th><th>結果</th>'
            f'<th>{escape(a)}</th></tr></thead><tbody>{rows}</tbody></table></div></section>')


def preview_sections(m, matches, standings):
    body = ""
    rows = ""
    for t in (m["home"], m["away"]):
        e = next((x for x in standings.get(m["category"], []) if x["team"] == t), None)
        if e:
            rows += (f'<tr><td>{escape(t)}</td><td>{e["rank"]}位</td>'
                     f'<td>{e["points"]}</td><td>{e["wins"]}-{e["draws"]}-{e["losses"]}</td>'
                     f'<td>{escape(str(e["goal_diff"]))}</td></tr>')
    if rows:
        body += ('<section><h2>両チームの今季成績</h2>'
                 '<div class="tbl"><table><thead><tr><th>チーム</th><th>順位</th><th>勝点</th>'
                 '<th>勝-分-敗</th><th>得失</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></section>')
    for t in (m["home"], m["away"]):
        rec = recent_results(t, matches)
        if not rec:
            continue
        rows = "".join(
            f'<tr><td>{date_jp(x["date"])}</td><td>{badge(result_mark(x, t))}</td>'
            f'<td>{escape(x["home"])} {x["home_score"]} - {x["away_score"]} {escape(x["away"])}</td></tr>'
            for x in rec)
        body += (f'<section><h2>{escape(t)}の直近の試合</h2>'
                 '<div class="tbl"><table><thead><tr><th>日付</th><th>勝敗</th><th>結果</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></section>')
    return body


# ---------------------------------------------------------------- matchday highlights
#
# 「今節の見どころ」= リーグトップページの順位表の上に置く3〜5文の解説ブロック。
# LLMは使わず、その日のstandings/matches.jsonから機械的に文章を組み立てる（テンプレート生成）。
# 対象は最上位ティア（例: 関東男子なら「1部」、A/Bブロック両方）のみに絞り、
# 首位・勝ち点差・直近の注目結果・次節の上位対決という素材が揃う分だけ文を積む。
# データが薄い（消化試合がHIGHLIGHTS_MIN_PLAYED未満）場合は無理に断定せず、
# 開幕前/開幕直後向けの控えめな定型文にフォールバックする。書ける材料が何もなければ
# ブロックごと省略する（空虚な文章は出さない）。ツナカレの協賛募集状況には一切触れない。

def _tier_label(block):
    """ブロック名の先頭トークンをティア名とみなす（例:「1部 Aブロック」→「1部」）。"""
    return block.split(" ", 1)[0]


def _block_suffix(block):
    """ブロック名からティア名を除いた部分（例:「1部 Aブロック」→「Aブロック」、「1部」→""）。"""
    parts = block.split(" ", 1)
    return parts[1] if len(parts) > 1 else ""


def _top_tier_blocks(standings):
    """standings.jsonのキー順（連盟データの並び=上位ティアが先頭）から最上位ティアのブロック名一覧を返す。"""
    blocks = list(standings.keys())
    if not blocks:
        return [], ""
    top = _tier_label(blocks[0])
    return [b for b in blocks if _tier_label(b) == top], top


def _wdl_str(e):
    if e.get("draws"):
        return f'{e["wins"]}勝{e["draws"]}分{e["losses"]}敗'
    return f'{e["wins"]}勝{e["losses"]}敗'


def matchday_highlights(lg, today_iso):
    standings, matches, teams = lg["standings"], lg["matches"], lg["teams"]
    tier_blocks, top_tier = _top_tier_blocks(standings)
    if not tier_blocks:
        return ""
    tier_disp = "" if top_tier == "リーグ" else top_tier
    league_name = lg["meta"]["league"]
    subject = f'{league_name}の{tier_disp}' if tier_disp else league_name
    td = date.fromisoformat(today_iso)
    today_label = f'{td.month}月{td.day}日'

    def is_top_team(team, category):
        e = next((x for x in standings.get(category, []) if x["team"] == team), None)
        return bool(e) and e["rank"] <= 2 and e["games"] > 0

    tier_matches = [m for m in matches if m["category"] in tier_blocks]
    played_in_tier = [m for m in tier_matches if m["status"] == "played"]

    leaders = [(b, standings[b][0]) for b in tier_blocks
               if standings.get(b) and standings[b][0]["games"] > 0]
    multi_display = len(leaders) > 1

    def leader_clause(block, e):
        prefix = f'{_block_suffix(block)}は' if multi_display and _block_suffix(block) else ''
        return f'{prefix}{e["team"]}が{_wdl_str(e)}（勝ち点{e["points"]}）'

    sentences = []

    if len(played_in_tier) < HIGHLIGHTS_MIN_PLAYED:
        if not leaders:
            upcoming_real = sorted(
                (m for m in tier_matches if m["status"] == "scheduled" and m["date"]
                 and m["home"] in teams and m["away"] in teams),
                key=lambda m: m["date"])
            if not upcoming_real:
                return ""
            first = upcoming_real[0]
            sentences = [
                f'{today_label}時点、{subject}はまだシーズン開幕前です。',
                f'{date_jp(first["date"])}に{first["home"]} vs {first["away"]}などの試合が予定されており、'
                '開幕後は結果に応じて順位表・見どころを毎日更新します。',
            ]
        else:
            parts = [leader_clause(b, e) for b, e in leaders]
            sentences = [
                f'{today_label}時点、{subject}は開幕から日が浅く、' + "、".join(parts)
                + 'で暫定的に首位に立っています。',
                f'ここまで{len(played_in_tier)}/{len(tier_matches)}試合が終了しています。',
                '星取りはまだ浅く、今後の結果次第で順位が大きく動く可能性があります。',
            ]
    else:
        parts = [leader_clause(b, e) for b, e in leaders]
        if multi_display:
            sentences.append(f'{today_label}時点、{subject}は、' + "、".join(parts)
                              + 'で、それぞれ首位に立っています。')
        else:
            sentences.append(f'{today_label}時点、{subject}は{parts[0]}で首位に立っています。')

        sentences.append(f'ここまで{len(played_in_tier)}/{len(tier_matches)}試合が終了しています。')

        gap_parts = []
        for block, top in leaders:
            entries = standings.get(block, [])
            if len(entries) < 2 or entries[1]["games"] <= 0:
                continue
            second = entries[1]
            diff = top["points"] - second["points"]
            prefix = f'{_block_suffix(block)}は' if multi_display and _block_suffix(block) else ''
            if diff <= 0:
                gap_parts.append(f'{prefix}2位の{second["team"]}と勝ち点で並んでおり、混戦模様です')
            else:
                gap_parts.append(f'{prefix}2位の{second["team"]}と勝ち点{diff}差です')
        if gap_parts:
            # 各要素は「〜です」で終わる完結節のため読点でなく句点でつなぐ
            sentences.append("。".join(gap_parts) + "。")

        dated = [m for m in played_in_tier if m["date"]]
        if dated:
            latest_date = max(m["date"] for m in dated)
            candidates = [m for m in dated if m["date"] == latest_date]
            topclashes = [m for m in candidates
                          if is_top_team(m["home"], m["category"]) and is_top_team(m["away"], m["category"])]
            if topclashes:
                m = topclashes[0]
                hs, as_ = m["home_score"], m["away_score"]
                if hs == as_:
                    sentences.append(f'{date_jp(m["date"])}には上位対決の{m["home"]} {hs}-{as_} '
                                      f'{m["away"]}が引き分けに終わりました。')
                else:
                    winner = m["home"] if hs > as_ else m["away"]
                    sentences.append(f'{date_jp(m["date"])}には上位対決となった{m["home"]} {hs}-{as_} '
                                      f'{m["away"]}を{winner}が制しました。')
            else:
                m = max(candidates, key=lambda x: abs(x["home_score"] - x["away_score"]))
                hs, as_ = m["home_score"], m["away_score"]
                diff = abs(hs - as_)
                if diff == 0:
                    sentences.append(f'{date_jp(m["date"])}には{m["home"]} {hs}-{as_} '
                                      f'{m["away"]}が引き分けに終わりました。')
                else:
                    winner = m["home"] if hs > as_ else m["away"]
                    if diff >= 5:
                        margin_phrase = f'{diff}点差で快勝しました'
                    elif diff <= 2:
                        margin_phrase = f'{diff}点差の接戦を制しました'
                    else:
                        margin_phrase = f'{diff}点差で勝利しました'
                    sentences.append(f'{date_jp(m["date"])}には{m["home"]} {hs}-{as_} {m["away"]}の一戦があり、'
                                      f'{winner}が{margin_phrase}。')

        upcoming = sorted(
            (m for m in tier_matches if m["status"] == "scheduled" and m["date"] and m["date"] >= today_iso
             and m["home"] in teams and m["away"] in teams),
            key=lambda m: m["date"])
        if upcoming:
            next_date = upcoming[0]["date"]
            topclash_next = [m for m in upcoming if m["date"] == next_date
                              and is_top_team(m["home"], m["category"]) and is_top_team(m["away"], m["category"])]
            if topclash_next:
                m = topclash_next[0]
                sentences.append(f'次節は{date_jp(m["date"])}に上位対決となる{m["home"]} vs '
                                  f'{m["away"]}が予定されています。')

    if not sentences:
        return ""
    text = "".join(sentences)
    return f'<section class="highlights"><h2>今節の見どころ</h2><p class="report">{escape(text)}</p></section>'


# ---------------------------------------------------------------- 全国大会（組み合わせ・日程・結果）
# data/tournaments/<id>.json があれば /<id>/ にページを作り、ナビ・リーグ一覧・リーグトップから案内する。
TOURNAMENTS = [
    {"id": "national-2026", "nav": "全国大会", "label": "全日本大学選手権2026",
     "guide": "lacrosse-national-championship-2026-schedule-guide",
     "title": "ラクロス全日本大学選手権2026 組み合わせ・日程・結果（男子・女子）"},
]
_tournaments = []   # 読み込めた大会（main() で設定）。要素: {"conf":..., "data":...}
_standings_leagues = []   # 順位表ページを持つリーグ（main() で設定）。ほかのリーグの順位表の一覧に使う
_team_pages = {}    # (チーム名（正規化）, 男子|女子) → チームページの相対パス（<リーグ>/clubs/<slug>/index.html）


def _team_key(name):
    """「慶應義塾大学」と「慶應義塾大」のような表記の違いを同じ学校として扱う。"""
    return re.sub(r"大学$", "大", name.strip())


def load_tournaments(leagues):
    _tournaments.clear()
    _team_pages.clear()
    for lg in leagues:
        for t in lg["teams"].values():
            _team_pages.setdefault((_team_key(t["team"]), lg["meta"]["gender"]), f'{lg["code"]}/clubs/{t["slug"]}/index.html')
    for conf in TOURNAMENTS:
        base = DATA / "tournaments"
        data = tournament.load(base / f'{conf["id"]}.json')
        if data:
            _tournaments.append({"conf": conf, "data": data})
    NAV_ITEMS[:] = [x for x in NAV_ITEMS if not x[0].startswith(tuple(t["conf"]["id"] for t in _tournaments))]
    for t in _tournaments:
        NAV_ITEMS.insert(-1, (f'{t["conf"]["id"]}/index.html', t["conf"]["nav"]))
    experience.tournament_links = [(f'/{t["conf"]["id"]}/', t["conf"]["nav"]) for t in _tournaments]


TOURNAMENT_LISTED_DAYS = 14   # 順位表ページの案内は、大会の最終日からこの日数を過ぎたら出さない


def _tournament_listed(t, today):
    """大会の最終日から TOURNAMENT_LISTED_DAYS 日以内か（最終日が分からなければ出す）。"""
    final = tournament._final(t["data"])
    if not final or not final.get("date"):
        return True
    return (date.fromisoformat(today) - date.fromisoformat(final["date"])).days <= TOURNAMENT_LISTED_DAYS


def tournament_note(path, R="/", *, page=None, today=None, position=None):
    """リーグ一覧・リーグトップから全国大会ページへの案内。比較中のページ（related.holdout() の対象）には出さない。
    path: 'leagues' / 'kanto-m' など（先頭・末尾の / なし）。
    page を渡すと順位表ページ用（例 "/kanto-m/standings/"）: そのページが比較中かを見て、大会の最終日から14日たった大会は出さない
    （today は 'YYYY-MM-DD'）。position を渡すとリンクに data-position を付ける。"""
    if page:
        if standings_nav.in_holdout(page, related.holdout()):
            return ""
    elif f"/{path}/" in related.holdout():
        return ""
    items = [t for t in _tournaments if not page or _tournament_listed(t, today or related.today_jst().isoformat())]
    if not items:
        return ""
    pos = f' data-position="{position}"' if position else ""
    links = "、".join(f'<a href="{R}{t["conf"]["id"]}/"{pos}>{escape(t["conf"]["label"])}の組み合わせ・日程・結果</a>'
                      for t in items)
    return f'<p class="source-note tournament-note">全国大会の最新情報は{links}で確認できます。</p>'


def standings_extras(lg, today):
    """順位表ページの回遊ブロック C（直近の結果と次の試合）・D（ほかのリーグの順位表）・G（目的別の入口）。
    共通部品 standings_nav にこのサイトのデータを正規化して渡す。入替戦・プレーオフ・全国など、順位表のブロックに入らない
    試合（category が順位表のブロック名と違う、または片方が別ブロックのチーム）は渡さない。"""
    code = lg["code"]
    standings = {b: es for b, es in lg["standings"].items() if es}
    teams, ms = [], []
    for block, entries in standings.items():
        slugs = {e["slug"] for e in entries}
        teams += [{"slug": e["slug"], "name": e["team"], "url": f'/{code}/clubs/{e["slug"]}/'} for e in entries]
        for m in lg["matches"]:
            if m.get("category") != block or m["home_slug"] not in slugs or m["away_slug"] not in slugs:
                continue
            played = m["status"] == "played" and m.get("home_score") is not None and m.get("away_score") is not None
            ms.append({"date": m.get("date") or None, "home": m["home_slug"], "away": m["away_slug"],
                       "home_score": m.get("home_score"), "away_score": m.get("away_score"),
                       "status": "played" if played else "scheduled" if m["status"] != "played" else "void",
                       "url": f'/{code}/matches/{m["id"]}/', "label": None,
                       "tag": block if len(standings) > 1 else None})   # 複数ブロックのリーグだけ、行に部・ブロック名を添える（日程ページと同じ）
    recent = standings_nav.recent_html(teams, ms, today, f"/{code}/schedule/")
    others = [{"label": f'{o["label"]}リーグ', "url": f'/{o["code"]}/standings/',
               "family": o["meta"]["region"], "self": o["code"] == code}   # 同じ地区（男女の別リーグ）を先頭に
              for o in _standings_leagues]
    switch = standings_nav.league_switch_html(others)
    shukatsu = (f'<p>{escape(SHUKATSU_BAND_SUB)}</p><p>'
                f'<a class="cta" href="{escape(SHUKATSU_ENTRY_URL)}" rel="noopener" '
                f'data-cta="cv_shukatsu_click" data-position="{standings_nav.POS_ENTRY_SHUKATSU}" '
                + experience.gtag_onclick("cv_shukatsu_click", standings_nav.POS_ENTRY_SHUKATSU)
                + f'><span class="pr-badge">PR</span>{SHUKATSU_BAND_LABEL} →</a></p>')
    cfg = CTA_BANDS["sponsor"]   # 記事の協賛の帯と同じ文言・リンク先（utm_campaign だけ standings_entry）
    sponsor = '<p>' + tunakare_link(cfg["url"], "standings_entry", cfg["event"], cfg["label"], cls="cta",
                                    position=standings_nav.POS_ENTRY_SPONSOR) + '</p>'
    entry = standings_nav.entry_html(teams, shukatsu, sponsor)
    return recent, switch, entry


def after_html(after, now, team_link):
    """大学選手権の勝者が進む全日本選手権（A1）の日程。出場チームは公式の掲載後に校名が入る。"""
    if not after or not after.get("date"):
        return ""
    teams = after.get("teams") or {}
    rows = ""
    for g in ("男子", "女子"):
        t = after.get("times", {}).get(g)
        u = (teams.get(g) or {}).get("university")
        c = (teams.get(g) or {}).get("club")
        link = (lambda n: team_link(n, g)) if team_link else None
        uni = (f'<a href="{escape(link(u))}">{escape(u)}</a>' if u and link and link(u) else escape(u or "大学選手権の優勝校（未定）"))
        club = escape(c or "クラブ選手権の優勝チーム（未定）")
        rows += (f'<tr><td class="when">{escape(tournament.date_jp(after["date"]))}<br><span class="note">{escape(t or "未定")}</span></td>'
                 f'<td class="vs">{uni} vs {club}</td><td class="stage">{g}</td>'
                 f'<td class="venue">{escape(after.get("venue") or "会場未定")}</td></tr>')
    return ('<section><h2>優勝校が進む全日本選手権（A1）</h2>'
            f'<p class="note">大学選手権の優勝校と、全日本クラブ選手権の優勝チームが対戦する男女各1試合です'
            f'（<a href="{escape(after["url"])}" rel="noopener">{escape(after["name"])}</a>）。'
            '出場チームは両大会の決勝後に公式サイトで発表されます。</p>'
            '<div class="tbl tour"><table><thead><tr><th>日付・時間</th><th>対戦</th><th>区分</th><th>会場</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div></section>')


def build_tournaments(articles, meta):
    R = "../"
    for t in _tournaments:
        conf, data = t["conf"], t["data"]
        now = datetime.now(tournament.JST)
        canonical = f'{SITE_BASE}{conf["id"]}/'

        def link(name, category=None):
            key = (_team_key(name), category)
            return R + _team_pages[key] if key in _team_pages else None

        finals = tournament._finals(data)
        fin_txt = ""
        if finals and finals[0].get("date"):
            fin_txt = (f'決勝は{tournament.date_jp(finals[0]["date"])}、会場は{finals[0]["venue"]}。'
                       if finals[0].get("venue") else f'決勝は{tournament.date_jp(finals[0]["date"])}。')
        done = sum(1 for m in tournament.iter_matches(data) if m.get("home_score") is not None)
        desc = (f'{data["edition"]}{data["name"]}（男子・女子）{data["year"]}年度の組み合わせ・日程・結果・出場{len(data.get("entrants", []))}チームを、'
                f'日本ラクロス協会の公式発表で確かめて更新。{fin_txt}')
        guide = next((a for a in articles if a["slug"] == conf["guide"]), None)
        crumb = f'全日本大学選手権{data["year"]}'
        body = (f'<p class="breadcrumb"><a href="{R}leagues/">リーグ・順位表</a> › {escape(crumb)}</p>')
        body += '<h1>ラクロス全日本大学選手権2026 組み合わせ・日程・結果</h1>'
        body += (f'<p class="lead">{escape(data["full_name"])}。日本ラクロス協会の公式発表で確かめた内容を、'
                 f'{escape(tournament.as_of_jp(data["as_of"]))}時点で掲載しています（結果が出た試合{done}/{sum(1 for _ in tournament.iter_matches(data))}）。</p>')
        body += tournament.next_html(data, now, link)
        body += tournament.results_html(data, now, link)
        body += after_html(data.get("after"), now, link)
        body += tournament.overview_html(data)
        body += tournament.entrants_html(data, link)
        body += experience.data_band("tournament")
        if guide:
            body += (f'<p class="note">チケット・配信・直近5年の優勝校などは'
                     f'<a href="{R}articles/{guide["slug"]}/index.html">{escape(guide["title"])}</a>にまとめています。</p>')
        body += experience.related("match", None, ["全日本大学選手権", "全国"], related.linked_slugs(body))
        body += tournament.sources_html(data)
        body += experience.contact_cta(R, "tournament")
        tmeta = dict(meta, sources=data["sources"], fetched_at=data["as_of"])
        write_page(conf["id"],
                   page(R, f'{conf["title"]} | ラクロスマニア', body, tmeta, path=f'{conf["id"]}/', desc=desc,
                        extra_head=(tournament.jsonld(data, SITE_BASE, canonical, team_label=club_label) + "\n"
                                    + tournament.breadcrumb_jsonld([("リーグ・順位表", SITE_BASE + "leagues/"), (crumb, canonical)]) + "\n"),
                        page_type="tournament"))


# ---------------------------------------------------------------- portal

def build_portal(leagues, articles, meta):
    body = clubhouse.portal(leagues, articles, meta, article_card)
    write_page("", page("", "ラクロスマニア | 大学ラクロスの試合結果・順位・データ", body, meta, page_type="home"))


# ---------------------------------------------------------------- league pages

def build_league(lg, articles):
    code = lg["code"]
    meta, matches, standings = lg["meta"], lg["matches"], lg["standings"]
    league_name = meta["league"]
    gender = meta["gender"]
    today = related.today_jst().isoformat()

    # ---- league top
    R, L = "../", ""
    sub = league_subnav(lg, L)
    played = [m for m in matches if m["status"] == "played"]
    scheduled = [m for m in matches if m["status"] == "scheduled"]
    upcoming = [m for m in scheduled if m["date"] and m["date"] >= today][:8]
    awaiting = [m for m in scheduled if m["date"] and m["date"] < today]
    recent = list(reversed([m for m in played if m["date"]]))[:8]

    body = f'<h1>{escape(league_name)}</h1>'
    body += f'<p class="lead">試合結果・日程・順位表を毎日更新。チーム{len(lg["teams"])}・全{len(matches)}試合。</p>'
    if recent:
        body += ('<section><h2>最新の試合結果</h2>'
                 + match_table("".join(match_row(m, L) for m in recent))
                 + f'<p class="more"><a class="cta" href="{L}schedule/index.html">全試合の日程・結果 →</a></p></section>')
    if upcoming:
        body += ('<section><h2>今後の試合</h2>'
                 + match_table("".join(match_row(m, L) for m in upcoming)) + '</section>')
    if awaiting:
        body += ('<section><h2>結果反映待ちの試合</h2>'
                 '<p class="note">連盟の公表データにまだスコアが入っていない日程（延期の可能性あり）。</p>'
                 + match_table("".join(match_row(m, L) for m in awaiting)) + '</section>')
    body += matchday_highlights(lg, today)
    body += '<section><h2>順位表ダイジェスト</h2><div class="digest">'
    for block, entries in standings.items():
        rows = "".join(
            f'<tr><td class="rank">{e["rank"]}</td>'
            f'<td><a href="{L}clubs/{e["slug"]}/index.html">{escape(e["team"])}</a></td>'
            f'<td>{e["points"]}</td></tr>'
            for e in entries[:3])
        body += (f'<div class="digest-card"><h3>{escape(block)}</h3>'
                 '<div class="tbl"><table><thead><tr><th>順位</th><th>チーム</th><th>勝点</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></div>')
    body += (f'</div><p class="more"><a class="cta" href="{L}standings/index.html">全ブロックの順位表 →</a></p></section>')
    write_page(code, page(R, f'{league_name} 試合結果・日程・順位表 | ラクロスマニア', body, meta,
                          path=f"{code}/",
                          desc=f'{league_name}の試合結果・日程・順位表・チーム戦績を毎日更新。',
                          subnav=sub, page_type="league"))

    # ---- schedule / standings / teams
    R, L = "../../", "../"
    sub = league_subnav(lg, L)
    body = f'<h1>試合日程・結果</h1><p class="lead">{escape(league_name)}</p>'
    upcoming_all = [m for m in scheduled if m["date"] and m["date"] >= today]
    if upcoming_all:
        body += ('<section><h2>今後の試合</h2>'
                 + match_table("".join(match_row(m, L) for m in upcoming_all)) + "</section>")
    body += ('<section><h2>試合結果</h2>'
             + match_table("".join(match_row(m, L) for m in reversed(played))) + "</section>")
    if awaiting:
        body += ('<section><h2>結果反映待ちの試合</h2>'
                 + match_table("".join(match_row(m, L) for m in awaiting)) + "</section>")
    body += experience.contact_cta(R, "schedule")
    write_page(f"{code}/schedule",
               page(R, f'試合日程・結果 | {league_name} | ラクロスマニア', body, meta,
                    path=f"{code}/schedule/", desc=f'{league_name}の全試合日程と結果の一覧。',
                    subnav=sub, page_type="schedule"))

    body = f'<h1>順位表</h1><p class="lead">{escape(league_name)}</p>'
    for block, entries in standings.items():
        body += standings_table(block, entries, L)
    body += '<p class="note">※順位はブロック内リーグ戦の結果から編集部が算出した参考値です。</p>'
    body += experience.contact_cta(R, "standings")
    write_page(f"{code}/standings",
               page(R, f'順位表 | {league_name} | ラクロスマニア', body, meta,
                    path=f"{code}/standings/", desc=f'{league_name}の順位表。勝点・得失点差を毎日更新。',
                    subnav=sub, page_type="standings"))

    blocks: dict[str, list] = {}
    for info in lg["teams"].values():
        blocks.setdefault(info["block"], []).append(info)
    body = f'<h1>チーム一覧</h1><p class="lead">{escape(league_name)}</p><div class="digest">'
    for block in sorted(blocks):
        links = "".join(
            f'<li><a href="{L}clubs/{t["slug"]}/index.html">{escape(t["team"])}</a></li>'
            for t in sorted(blocks[block], key=lambda x: x["team"]))
        body += f'<div class="digest-card"><h3>{escape(block)}</h3><ul class="team-list">{links}</ul></div>'
    body += "</div>"
    write_page(f"{code}/teams",
               page(R, f'チーム一覧 | {league_name} | ラクロスマニア', body, meta,
                    path=f"{code}/teams/", desc=f'{league_name}参加全チームの一覧。',
                    subnav=sub, page_type="teams"))

    # ---- club pages
    R, L = "../../../", "../../"
    sub = league_subnav(lg, L)
    for team, info in lg["teams"].items():
        slug, block = info["slug"], info["block"]
        name = club_label(team, gender)
        my_matches = [m for m in matches if team in (m["home"], m["away"])]
        my_played = [m for m in my_matches if m["status"] == "played"]
        my_upcoming = [m for m in my_matches if m["status"] == "scheduled"]
        entry = next((e for e in standings.get(block, []) if e["team"] == team), None)

        body = (f'<p class="breadcrumb"><a href="{R}index.html">トップ</a> › '
                f'<a href="{L}index.html">{escape(lg["label"])}</a> › {escape(name)}</p>')
        body += f'<h1>{escape(name)}</h1>'
        body += f'<p class="lead">{escape(league_name)} {escape(block)} 所属。</p>'
        if entry:
            body += ('<section><h2>現在の戦績</h2><div class="stat-row">'
                     f'<div class="stat"><span class="num">{entry["rank"]}</span>位</div>'
                     f'<div class="stat"><span class="num">{entry["points"]}</span>勝ち点</div>'
                     f'<div class="stat"><span class="num">{entry["wins"]}-{entry["draws"]}-{entry["losses"]}</span>勝-分-敗</div>'
                     f'<div class="stat"><span class="num">{escape(str(entry["goal_diff"]))}</span>得失点差</div>'
                     '</div></section>')
        if my_played:
            body += ('<section><h2>試合結果</h2>'
                     + match_table("".join(match_row(m, L) for m in reversed(my_played)))
                     + "</section>")
        if my_upcoming:
            body += ('<section><h2>今後の日程</h2>'
                     + match_table("".join(match_row(m, L) for m in my_upcoming))
                     + "</section>")
        body += archive.team_history(lg, team)
        if articles:
            art_links = "".join(
                f'<li><a href="{R}articles/{a["slug"]}/index.html">{escape(a["title"])}</a></li>'
                for a in articles[:3])
            body += (f'<section><h2>読みもの</h2><ul>{art_links}</ul>'
                     f'<p class="more"><a href="{R}articles/index.html">読みもの一覧へ →</a></p></section>')
        body += ('<section class="placeholder"><h2>Instagram</h2>'
                 '<p class="todo">（部活公式アカウントの公開投稿の公式埋め込みをここに配置）</p></section>')
        body += sponsor_block()
        write_page(f"{code}/clubs/{slug}",
                   page(R, f'{name} 試合結果・日程・戦績 | ラクロスマニア', body, meta,
                        path=f"{code}/clubs/{slug}/",
                        desc=f'{name}の試合結果・今後の日程・戦績。{league_name} {block}所属。',
                        subnav=sub, sticky=sticky_bar(), page_type="team"))

    # ---- match pages
    for m in matches:
        report = match_report(m, standings, league_name)
        body = (f'<p class="breadcrumb"><a href="{R}index.html">トップ</a> › '
                f'<a href="{L}index.html">{escape(lg["label"])}</a> › '
                f'<a href="{L}schedule/index.html">日程・結果</a> › {escape(m["category"])}</p>')
        body += f'<h1>{escape(match_headline(m))}</h1>'
        body += f'<p class="report">{escape(report)}</p>'
        if m["status"] == "scheduled":
            body += preview_sections(m, matches, standings)
        body += h2h_section(m, lg["matches_by_year"])
        body += f'<p><a href="{escape(archive.link(code, year="all", team=m["home"], opponent=m["away"], view="h2h"))}">2021年からの直接対決をすべて見る →</a></p>'
        d = date_jp(m["date"], with_year=True) if m["date"] else "未定"
        body += ('<div class="tbl"><table class="detail"><tbody>'
                 f'<tr><th>日付</th><td>{d}</td></tr>'
                 f'<tr><th>時間</th><td>{escape(m["time"])}</td></tr>'
                 f'<tr><th>カテゴリ</th><td>{escape(m["category"])}</td></tr>'
                 f'<tr><th>会場</th><td>{escape(m["venue"])}</td></tr>'
                 f'<tr><th>スコア</th><td>{score_str(m)}</td></tr>'
                 '</tbody></table></div>')
        body += ('<p class="links">'
                 f'<a href="{L}clubs/{m["home_slug"]}/index.html">{escape(m["home"])}のページ</a> / '
                 f'<a href="{L}clubs/{m["away_slug"]}/index.html">{escape(m["away"])}のページ</a></p>')
        body += ('<p class="note">この試合の映像を探す: '
                 '<a href="https://www.lacrosselive.jp/">Japan Lacrosse Live</a> / '
                 '<a href="https://www.youtube.com/channel/UCpOxINAZ422HSX17E7T84aA">JLA公式YouTube</a>'
                 f'　|　<a href="{R}videos/index.html">動画インデックス</a></p>')
        write_page(f"{code}/matches/{m['id']}",
                   page(R, match_headline(m) + f' | {lg["label"]} | ラクロスマニア', body, meta,
                        path=f"{code}/matches/{m['id']}/", desc=report[:120], og_type="article",
                        extra_head=jsonld_sports_event(m, league_name, gender),
                        subnav=sub, page_type="match"))

    # ---- records
    if lg["has_records"]:
        build_records(lg)


def build_records(lg):
    code, meta = lg["code"], lg["meta"]
    R, L = "../../", "../"
    sub = league_subnav(lg, L)
    all_played = [(y, m) for y, ms in lg["matches_by_year"] for m in ms if m["status"] == "played"]
    total_goals = sum(m["home_score"] + m["away_score"] for _, m in all_played)

    def match_label(m):
        return f'{m["home"]} {m["home_score"]} - {m["away_score"]} {m["away"]}'

    body = (f'<h1>記録室</h1>'
            f'<p class="lead">{escape(lg["label"])}リーグ 過去{len(lg["matches_by_year"])}シーズン・'
            f'全{len(all_played)}試合（総得点{total_goals}）のデータから記録を集計しています。</p>')

    high = sorted(all_played, key=lambda ym: ym[1]["home_score"] + ym[1]["away_score"], reverse=True)[:5]
    rows = "".join(
        f'<tr><td>{y}年</td><td>{date_jp(m["date"]) if m["date"] else "—"}</td><td>{escape(m["category"])}</td>'
        f'<td>{escape(match_label(m))}</td><td class="score">{m["home_score"] + m["away_score"]}</td></tr>'
        for y, m in high)
    body += ('<section><h2>最多合計得点試合 TOP5</h2>'
             '<div class="tbl"><table><thead><tr><th>年度</th><th>日付</th><th>カテゴリ</th>'
             f'<th>試合</th><th>合計</th></tr></thead><tbody>{rows}</tbody></table></div></section>')

    blow = sorted(all_played, key=lambda ym: abs(ym[1]["home_score"] - ym[1]["away_score"]), reverse=True)[:5]
    rows = "".join(
        f'<tr><td>{y}年</td><td>{date_jp(m["date"]) if m["date"] else "—"}</td><td>{escape(m["category"])}</td>'
        f'<td>{escape(match_label(m))}</td><td class="score">{abs(m["home_score"] - m["away_score"])}</td></tr>'
        for y, m in blow)
    body += ('<section><h2>最大得点差試合 TOP5</h2>'
             '<div class="tbl"><table><thead><tr><th>年度</th><th>日付</th><th>カテゴリ</th>'
             f'<th>試合</th><th>点差</th></tr></thead><tbody>{rows}</tbody></table></div></section>')

    rec: dict[str, dict] = {}
    for _, m in all_played:
        for team, gf, ga in ((m["home"], m["home_score"], m["away_score"]),
                             (m["away"], m["away_score"], m["home_score"])):
            e = rec.setdefault(team, {"games": 0, "wins": 0, "draws": 0, "losses": 0,
                                      "gf": 0, "ga": 0})
            e["games"] += 1
            e["gf"] += gf
            e["ga"] += ga
            if gf > ga:
                e["wins"] += 1
            elif gf == ga:
                e["draws"] += 1
            else:
                e["losses"] += 1
    ranked = sorted(
        ((t, e) for t, e in rec.items() if e["games"] >= 10),
        key=lambda te: te[1]["wins"] / te[1]["games"], reverse=True)[:15]
    rows = ""
    for i, (t, e) in enumerate(ranked, 1):
        name = (f'<a href="{L}clubs/{lg["teams"][t]["slug"]}/index.html">{escape(t)}</a>'
                if t in lg["teams"] else escape(t))
        rows += (f'<tr><td class="rank">{i}</td><td>{name}</td><td>{e["games"]}</td>'
                 f'<td>{e["wins"]}-{e["draws"]}-{e["losses"]}</td>'
                 f'<td><strong>{e["wins"] / e["games"]:.3f}</strong></td>'
                 f'<td>{e["gf"]} - {e["ga"]}</td></tr>')
    if rows:
        body += ('<section><h2>通算勝率ランキング（10試合以上）</h2>'
                 '<div class="tbl"><table><thead><tr><th>#</th><th>チーム</th><th>試合</th>'
                 '<th>勝-分-敗</th><th>勝率</th><th>総得点-総失点</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></section>')

    rows = ""
    for h in lg["hist"]:
        for block, entries in h["standings"].items():
            top = next((e for e in entries if e["rank"] == 1), None)
            if top:
                name = (f'<a href="{L}clubs/{lg["teams"][top["team"]]["slug"]}/index.html">{escape(top["team"])}</a>'
                        if top["team"] in lg["teams"] else escape(top["team"]))
                rows += (f'<tr><td>{h["year"]}年</td><td>{escape(block)}</td><td>{name}</td>'
                         f'<td>{top["wins"]}-{top["draws"]}-{top["losses"]}</td></tr>')
    if rows:
        body += ('<section><h2>年度別ブロック1位</h2>'
                 '<div class="tbl"><table><thead><tr><th>年度</th><th>ブロック</th><th>チーム</th>'
                 f'<th>成績</th></tr></thead><tbody>{rows}</tbody></table></div>'
                 '<p class="note">※順位はブロック内リーグ戦の結果から編集部が算出した参考値です。'
                 'プレーオフ・入替戦の結果は含みません。公式記録は'
                 '<a href="https://www.lacrosse.gr.jp/">日本ラクロス協会</a>をご確認ください。</p></section>')

    rows = "".join(
        f'<tr><td>{escape(block)}</td>'
        f'<td><a href="{L}clubs/{entries[0]["slug"]}/index.html">{escape(entries[0]["team"])}</a></td>'
        f'<td>{entries[0]["points"]}</td></tr>'
        for block, entries in lg["standings"].items() if entries)
    body += ('<section><h2>今シーズンの首位（進行中）</h2>'
             '<div class="tbl"><table><thead><tr><th>ブロック</th><th>首位</th><th>勝点</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div></section>')

    write_page(f"{code}/records",
               page(R, f'記録室（歴代記録・通算成績） | {lg["label"]} | ラクロスマニア', body, meta,
                    path=f"{code}/records/",
                    desc=f'{meta["league"]}の歴代記録。最多得点試合、通算勝率ランキング、年度別ブロック1位を試合データから集計。',
                    subnav=sub))


# ---------------------------------------------------------------- global pages

def build_articles(articles, meta):
    rel = "../"
    cards = "".join(article_card(a, rel) for a in articles)
    body = ('<h1>読みもの</h1>'
            '<p class="lead">戦術・練習・チーム運営・分析 ― 大学ラクロスの現場で使える知見をまとめています。</p>'
            f'<div class="digest">{cards}</div>')
    write_page("articles",
               page(rel, "読みもの（戦術・練習・チーム運営・分析） | ラクロスマニア", body, meta,
                    path="articles/",
                    desc="大学ラクロスの戦術・練習メニュー・チーム運営・映像分析の実践的なノウハウ記事。",
                    page_type="article_index"))
    rel = "../../"
    glossary_terms = load_glossary_terms()
    for a in articles:
        others = related.pick(a, articles, n=6)
        related_html = "".join(
            f'<li><a href="../{x["slug"]}/index.html">{escape(x["title"])}</a></li>'
            for x in others)
        body = (f'<p class="breadcrumb"><a href="{rel}index.html">トップ</a> › '
                f'<a href="{rel}articles/index.html">読みもの</a> › {escape(a["category"])}</p>')
        body += (f'<p class="cat-line"><span class="cat">{escape(a["category"])}</span>'
                 f' <span class="note">{escape(a["date"])}</span></p>')
        body += f'<h1>{escape(a["title"])}</h1>'
        if a.get("level") == "入門":
            body += '<p class="level-badge">はじめての方向け</p>'
        art_html = md_to_html(a["body"], rel, a["slug"])
        if glossary_terms and a.get("glossary", "").lower() != "off":
            art_html = apply_glossary(art_html, glossary_terms, rel, article=a["slug"], glossary_link=True)
        body += f'<div class="article">{art_html}</div>'
        if 'class="term"' in art_html:
            body += TERM_TIP_SCRIPT
        body += article_cta_band(a.get("cta", "none"), a.get("category"))
        body += shukatsu_banner(rel, banner_kind(a.get("category")))
        body += f'<section><h2>あわせて読む</h2><ul>{related_html}</ul></section>'
        jsonld = postprocess.article_jsonld(
            a, site_name="ラクロスマニア", site_url=SITE_BASE, canonical=f'{SITE_BASE}articles/{a["slug"]}/',
            image=f"{SITE_BASE}assets/ogp.png" if (ASSETS / "ogp.png").exists() else None)
        write_page(f"articles/{a['slug']}",
                   page(rel, f'{a["title"]} | ラクロスマニア', body, meta,
                        path=f'articles/{a["slug"]}/', desc=a["description"], og_type="article",
                        extra_head=jsonld + "\n", sticky=sticky_bar(), page_type="article"))


def build_videos(meta):
    rel = "../"
    vids = []
    vfile = DATA / "videos.json"
    if vfile.exists():
        vids = json.loads(vfile.read_text(encoding="utf-8"))
    cats: dict[str, list] = {}
    for v in vids:
        cats.setdefault(v["category"], []).append(v)
    body = ('<h1>動画インデックス</h1>'
            '<p class="lead">大学ラクロスの試合映像・配信を公式ソースから探せるリンク集です。'
            '映像はすべて権利元の公式プラットフォーム上で視聴します。</p>')
    for cat, items in cats.items():
        cards = "".join(
            f'<div class="digest-card"><h3><a href="{escape(v["url"])}">{escape(v["title"])}</a></h3>'
            f'<p class="note">{escape(v["note"])}</p>'
            f'<p class="cat-line"><span class="cat">{escape(v["source"])}</span></p></div>'
            for v in items)
        body += f'<h2>{escape(cat)}</h2><div class="digest">{cards}</div>'
    body += ('<section><h2>自チームの映像分析に</h2>'
             '<p>集めた映像をチーム強化に生かす方法は'
             '<a href="../articles/video-analysis/index.html">試合映像の分析入門</a>で解説しています。</p></section>')
    write_page("videos",
               page(rel, "動画インデックス（試合映像・ライブ配信） | ラクロスマニア", body, meta,
                    path="videos/",
                    desc="大学ラクロスの試合映像・ライブ配信を公式ソース（JLA・Japan Lacrosse Live）から探せるリンク集。"))


def _glossary_entries():
    """用語辞典ページ用の (分類, アンカーid, 用語, 説明, 図slug) 一覧。
    data/glossary.json（新形式）優先、無ければ content/glossary.json（旧形式）。"""
    terms = load_glossary_terms() or []
    gfile = ROOT / "content" / "glossary.json"
    old = json.loads(gfile.read_text(encoding="utf-8")) if gfile.exists() else []
    if not terms:
        return [(t["category"], t.get("id", ""), t["term"], t["def"], None) for t in old]
    # 新形式を優先し、旧形式にしか無い語は旧の分類のまま残す。
    # 旧アンカーid（記事から glossary/index.html#clear 等でリンクされている）は extra_ids で維持する。
    entries, by_name = [], {}
    for t in terms:
        e = [t.get("category") or "用語", "term-" + t["id"], t["term"], t["short"], t.get("diagram"), []]
        entries.append(e)
        for name in [t["term"], *t.get("aliases", [])]:
            by_name[name] = e
    for o in old:
        hit = by_name.get(o["term"])
        if hit:
            if o.get("id"):
                hit[5].append(o["id"])
        else:
            entries.append([o["category"], o.get("id", ""), o["term"], o["def"], None, []])
    return [tuple(e) for e in entries]


def build_glossary(meta):
    entries = _glossary_entries()
    if not entries:
        return
    rel = "../"
    cats: dict[str, list] = {}
    for e in entries:
        cats.setdefault(e[0], []).append(e)
    body = ('<h1>ラクロス用語辞典</h1>'
            f'<p class="lead">試合観戦や部活動で使われるラクロス用語{len(entries)}語を分野別にまとめました。'
            'ルール全体の流れは<a href="../articles/lacrosse-rules-guide/index.html">'
            'ラクロスのルール完全ガイド</a>でも図解つきで解説しています。</p>')
    for cat, items in cats.items():
        rows = ""
        for _, anchor, term, desc, diagram, *extra in items:
            img = ""
            if diagram:
                size = svg_size(diagram, f"glossary:{anchor}")
                wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
                img = (f'<img class="gloss-fig" src="{rel}assets/diagrams/{diagram}.svg" '
                       f'alt="{escape(term)}の図" loading="lazy"{wh}>')
            aid = f' id="{escape(anchor)}"' if anchor else ""
            olds = "".join(f'<span id="{escape(i)}"></span>' for i in (extra[0] if extra else []))
            rows += f'<tr{aid}><th>{olds}{escape(term)}</th><td>{escape(desc)}{img}</td></tr>'
        body += (f'<section><h2>{escape(cat)}</h2>'
                 f'<div class="tbl"><table class="detail"><tbody>{rows}</tbody></table></div></section>')
    body += ('<p class="note">用語の定義・ルールの詳細は'
             '<a href="https://worldlacrosse.sport/">World Lacrosse</a>および'
             '<a href="https://www.lacrosse.gr.jp/">日本ラクロス協会</a>の公表情報に基づきます。'
             'ルールは年度により改定される場合があります。</p>')
    write_page("glossary",
               page(rel, "ラクロス用語辞典（ルール・ポジション・技術用語） | ラクロスマニア", body, meta,
                    path="glossary/",
                    desc="フェイスオフ、クリア、ライド、FOGOなどラクロスの用語を分野別に解説。観戦・新入生・保護者向けの用語集。"))


# ---------------------------------------------------------------- contact

CONTACT_FORM_HTML = """<noscript><p class="form-message">このフォームのご利用にはJavaScriptの有効化が必要です。</p></noscript>
<form id="contact-form" class="contact-form">
  <div class="form-row">
    <label for="cf-name">お名前<span class="req">必須</span></label>
    <input type="text" id="cf-name" name="name" required autocomplete="name">
  </div>
  <div class="form-row">
    <label for="cf-affiliation">ご所属</label>
    <input type="text" id="cf-affiliation" name="affiliation" autocomplete="organization">
  </div>
  <div class="form-row">
    <label for="cf-email">メールアドレス<span class="req">必須</span></label>
    <input type="email" id="cf-email" name="email" required autocomplete="email">
  </div>
  <div class="form-row">
    <label for="cf-type">種別<span class="req">必須</span></label>
    <select id="cf-type" name="type" required>
      <option value="">選択してください</option>
      <option value="取材・情報提供">取材・情報提供</option>
      <option value="掲載・広告のご相談">掲載・広告のご相談</option>
      <option value="その他">その他</option>
    </select>
  </div>
  <div class="form-row">
    <label for="cf-body">内容<span class="req">必須</span></label>
    <textarea id="cf-body" name="body" rows="7" required></textarea>
  </div>
  <div class="hp-field" aria-hidden="true">
    <label for="cf-website">ウェブサイト</label>
    <input type="text" id="cf-website" name="website" tabindex="-1" autocomplete="off">
  </div>
  <button type="submit" id="cf-submit" class="cta">送信する</button>
</form>
<p id="cf-message" class="form-message" role="status" aria-live="polite"></p>"""

CONTACT_OFFER_HTML = """<div class="contact-offer">
<h2>部・チームの紹介記事を無料で作成します</h2>
<p>部員・マネージャー・OBOGの方からのご依頼を受け付けています。いただいた情報をもとに編集部が紹介記事を作成し、当サイトに掲載します。費用はかかりません。ご依頼は順次対応します。</p>
<p class="note">下のフォームで種別『取材・情報提供』を選び、大学名・部名と『紹介記事希望』とお書きください。</p>
</div>"""

CONTACT_FORM_JS = """<script>
(function () {
  var form = document.getElementById('contact-form');
  if (!form) return;
  var msg = document.getElementById('cf-message');
  var offerFeature = false;
  try { offerFeature = new URLSearchParams(window.location.search).get('type') === 'feature'; } catch (e) {}
  if (offerFeature) {
    form.type.value = '取材・情報提供';
    if (!form.body.value) { form.body.value = '【紹介記事希望】\\n大学名・部名：\\n'; }
  }
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var payload = {
      mediaKey: '__MEDIA_KEY__',
      name: form.name.value,
      affiliation: form.affiliation.value,
      email: form.email.value,
      type: form.type.value,
      body: form.body.value,
      website: form.website.value
    };
    var elements = form.elements;
    var i;
    for (i = 0; i < elements.length; i++) { elements[i].disabled = true; }
    var submitBtn = document.getElementById('cf-submit');
    var submitLabel = submitBtn ? submitBtn.textContent : '';
    if (submitBtn) { submitBtn.textContent = '送信中…'; }
    msg.textContent = '';
    msg.className = 'form-message';
    fetch('__RELAY_URL__', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().catch(function () { return { ok: false }; });
    }).then(function (data) {
      if (data && data.ok) {
        if (typeof gtag === 'function') {
          var lead = { form: 'contact', inquiry_type: payload.type };
          if (offerFeature) { lead.offer = 'feature'; }
          gtag('event', 'generate_lead', lead);
        }
        form.style.display = 'none';
        msg.textContent = '送信しました。3営業日以内にご返信します。';
        msg.className = 'form-message form-message-ok';
      } else {
        throw new Error('failed');
      }
    }).catch(function () {
      if (typeof gtag === 'function') { gtag('event', 'contact_submit_error'); }
      msg.textContent = '送信に失敗しました。時間をおいてお試しください。';
      msg.className = 'form-message form-message-error';
      for (i = 0; i < elements.length; i++) { elements[i].disabled = false; }
      if (submitBtn) { submitBtn.textContent = submitLabel; }
    });
  });
})();
</script>"""


def build_contact(meta):
    rel = "../"
    body = ('<h1>お問い合わせ</h1>'
            '<p class="lead">取材・情報提供、掲載・広告のご相談を受け付けています。'
            '3営業日以内にメールでご返信します。</p>')
    body += CONTACT_OFFER_HTML
    body += CONTACT_FORM_HTML
    body += CONTACT_FORM_JS.replace("__MEDIA_KEY__", CONTACT_MEDIA_KEY).replace("__RELAY_URL__", CONTACT_RELAY_URL)
    write_page("contact",
               page(rel, "お問い合わせ | ラクロスマニア", body, meta,
                    path="contact/",
                    desc="ラクロスマニアへの取材・情報提供、掲載・広告のご相談はこちらから。"))


DASHBOARD_PATH = "dash-lm-ops"  # 非公開運用ダッシュボード（noindex・sitemap非掲載）


def build_dashboard(leagues, articles, meta):
    from datetime import datetime, timedelta
    rel = "../"
    today = related.today_jst()
    week_ago = (today - timedelta(days=7)).isoformat()

    total_teams = sum(len(lg["teams"]) for lg in leagues)
    total_matches = sum(len(lg["matches"]) for lg in leagues)
    total_played = sum(1 for lg in leagues for m in lg["matches"] if m["status"] == "played")
    recent_results = sum(1 for lg in leagues for m in lg["matches"]
                         if m["status"] == "played" and m["date"] and m["date"] >= week_ago)
    n_terms = len(_glossary_entries())
    vfile = DATA / "videos.json"
    n_videos = len(json.loads(vfile.read_text(encoding="utf-8"))) if vfile.exists() else 0

    body = ('<h1>運営ダッシュボード</h1>'
            f'<p class="lead">ラクロスマニアの定点観測。毎朝の自動更新で最新化されます。'
            f'ビルド: {today.isoformat()} / データ取得: {escape(meta["fetched_at"][:16].replace("T", " "))}</p>')

    body += ('<section><h2>サイト全体</h2><div class="stat-row">'
             f'<div class="stat"><span class="num">{len(_sitemap_paths)}</span>公開ページ</div>'
             f'<div class="stat"><span class="num">{len(leagues)}</span>リーグ</div>'
             f'<div class="stat"><span class="num">{total_teams}</span>チーム</div>'
             f'<div class="stat"><span class="num">{total_played}/{total_matches}</span>消化試合</div>'
             f'<div class="stat"><span class="num">{recent_results}</span>直近7日の結果</div>'
             '</div></section>')

    mfile = DATA / "metrics.json"
    if mfile.exists():
        mx = json.loads(mfile.read_text(encoding="utf-8"))
        ga = mx.get("ga", {})
        gsc = mx.get("gsc", {})
        body += (f'<section><h2>リリース後の実績（{escape(mx.get("release_date", ""))}〜）</h2>'
                 '<div class="stat-row">'
                 f'<div class="stat"><span class="num">{ga.get("total_users", "—")}</span>ユーザー</div>'
                 f'<div class="stat"><span class="num">{ga.get("total_pageviews", "—")}</span>ページビュー</div>'
                 f'<div class="stat"><span class="num">{ga.get("total_sessions", "—")}</span>セッション</div>'
                 f'<div class="stat"><span class="num">{gsc.get("total_clicks", "—")}</span>検索クリック</div>'
                 f'<div class="stat"><span class="num">{gsc.get("total_impressions", "—")}</span>検索表示回数</div>'
                 '</div>')
        ga_by_date = {d["date"][:4] + "-" + d["date"][4:6] + "-" + d["date"][6:]: d
                      for d in ga.get("daily", []) if len(d.get("date", "")) == 8}
        gsc_by_date = {d["date"]: d for d in gsc.get("daily", [])}
        all_dates = sorted(set(ga_by_date) | set(gsc_by_date), reverse=True)[:14]
        if all_dates:
            rows = ""
            for dt in all_dates:
                g = ga_by_date.get(dt, {})
                s = gsc_by_date.get(dt, {})
                rows += (f'<tr><td>{escape(dt)}</td><td>{g.get("users", "—")}</td>'
                         f'<td>{g.get("pageviews", "—")}</td>'
                         f'<td>{s.get("clicks", "—")}</td>'
                         f'<td>{s.get("impressions", "—")}</td></tr>')
            body += ('<div class="tbl"><table><thead><tr><th>日付</th><th>ユーザー</th>'
                     '<th>PV</th><th>検索クリック</th><th>検索表示</th></tr></thead>'
                     f'<tbody>{rows}</tbody></table></div>')
        tq = gsc.get("top_queries", [])
        if tq:
            rows = "".join(
                f'<tr><td>{escape(q["query"])}</td><td>{q["clicks"]}</td>'
                f'<td>{q["impressions"]}</td></tr>' for q in tq)
            body += ('<h3>検索クエリ TOP10</h3>'
                     '<div class="tbl"><table><thead><tr><th>クエリ</th><th>クリック</th>'
                     f'<th>表示</th></tr></thead><tbody>{rows}</tbody></table></div>')
        body += (f'<p class="note">GA4・Search Console APIから自動取得（最終取得: {escape(mx.get("updated_at", ""))}）。'
                 'GSCのデータは2〜3日遅れで反映されます。</p></section>')
    else:
        body += ('<section><h2>リリース後の実績</h2>'
                 '<p class="note">GA4/Search Console API未連携（GCP_SA_KEY未設定）。'
                 '連携が完了すると、ユーザー数・PV・検索クリック数がここに表示されます。</p></section>')

    rows = ""
    for lg in leagues:
        played = sum(1 for m in lg["matches"] if m["status"] == "played")
        total = len(lg["matches"])
        pct = round(played / total * 100) if total else 0
        upd = lg["meta"]["source_updated_at"] or "—"
        stale = ""
        try:
            days = (today - date.fromisoformat(upd)).days
            if days > 21:
                stale = f' <span class="mk mk-l">⚠{days}日前</span>'
            elif days > 10:
                stale = f' <span class="mk mk-d">{days}日前</span>'
            else:
                stale = f' <span class="mk mk-w">{days}日前</span>'
        except ValueError:
            pass
        rows += (f'<tr><td><a href="{rel}{lg["code"]}/index.html">{escape(lg["label"])}</a></td>'
                 f'<td>{len(lg["teams"])}</td><td>{played}/{total}（{pct}%）</td>'
                 f'<td>{escape(upd)}{stale}</td></tr>')
    body += ('<section><h2>リーグ別の状況</h2>'
             '<div class="tbl"><table><thead><tr><th>リーグ</th><th>チーム</th>'
             '<th>消化試合</th><th>連盟データ更新</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div>'
             '<p class="note">連盟データ更新が3週間以上止まっているリーグは⚠表示（シーズンオフの可能性もあり）。</p></section>')

    body += ('<section><h2>コンテンツ資産</h2><div class="stat-row">'
             f'<div class="stat"><span class="num">{len(articles)}</span>記事</div>'
             f'<div class="stat"><span class="num">{n_terms}</span>用語辞典</div>'
             f'<div class="stat"><span class="num">{n_videos}</span>動画リンク</div>'
             '</div></section>')

    body += ('<section><h2>外部ツール（クリックで開く）</h2><ul>'
             '<li><a href="https://search.google.com/search-console?resource_id=sc-domain:lacrossemania.jp">'
             'Search Console ― 検索流入・表示回数・インデックス状況</a></li>'
             '<li><a href="https://analytics.google.com/">GA4 ― アクセス数・リアルタイム（プロパティ: ラクロスマニア）</a></li>'
             '<li><a href="https://github.com/tkoba-piecetimes/tsunakare-clubs/actions">GitHub Actions ― 自動更新の実行履歴</a></li>'
             '</ul>'
             '<p class="note">検索クエリ・PVの数値をこのページに直接埋め込む対応（API連携）は拡張予定。</p></section>')

    write_page(DASHBOARD_PATH,
               page(rel, "運営ダッシュボード | ラクロスマニア", body, meta,
                    path=f"{DASHBOARD_PATH}/", desc="運営用の内部ダッシュボード。",
                    sitemap=False))


# ---------------------------------------------------------------- misc output

def write_redirects(leagues):
    """旧関東男子URLと名称変更前のチームURLを現在のページへ転送。"""
    kanto = next((lg for lg in leagues if lg["code"] == "kanto-m"), None)
    redirects = []
    if kanto:
        targets = ["schedule/", "standings/", "teams/", "records/"]
        targets += [f'clubs/{info["slug"]}/' for info in kanto["teams"].values()]
        targets += [f'matches/{m["id"]}/' for m in kanto["matches"]]
        redirects += [(t, "kanto-m/" + t) for t in targets]
    redirects += [
        ("kansai-w/clubs/goudou1/", "kansai-w/clubs/goudouchiimu1/"),
        ("kansai-w/clubs/goudou2/", "kansai-w/clubs/goudouchiimu2/"),
        # 2026-10 公式データの表記統一（慶應大学→慶應義塾大学）で keiou → keio
        ("clubs/keiou/", "clubs/keio/"),
        ("kanto-m/clubs/keiou/", "kanto-m/clubs/keio/"),
        ("kanto-m/matches/2026-09-13-waseda-vs-keiou/", "kanto-m/matches/2026-09-13-waseda-vs-keio/"),
        ("matches/2026-09-13-waseda-vs-keiou/", "kanto-m/matches/2026-09-13-waseda-vs-keio/"),
        # 対戦未定だった枠が確定してチーム名入りのURLになったもの
        ("hokkaido-m/clubs/mitei/", "hokkaido-m/teams/"),
        ("hokkaido-m/matches/2026-10-17-mitei-vs-mitei/", "hokkaido-m/matches/2026-10-17-hokkaido-vs-hokkai-gakuen/"),
    ]
    # 公式データの表記変更・対戦確定で試合/チームURLが消えたら、リーグの日程/チーム一覧へ自動転送
    # （手動追記が追いつかずデプロイが止まった 10-09・10-13 の再発防止）
    try:
        baseline = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "HEAD", "site"],
            cwd=SITE.parent, text=True).splitlines()
    except Exception:
        baseline = []
    for p in baseline:
        parts = p.split("/")
        if len(parts) == 5 and parts[4] == "index.html" and parts[2] in ("matches", "clubs"):
            if not (SITE.parent / p).exists():
                dest = "schedule/" if parts[2] == "matches" else "teams/"
                redirects.append((f"{parts[1]}/{parts[2]}/{parts[3]}/", f"{parts[1]}/{dest}"))
        # 旧関東男子URL（リーグ接頭辞なしの matches/・clubs/）も同様に関東男子の一覧へ（10-23 停止の再発防止）
        elif len(parts) == 4 and parts[3] == "index.html" and parts[1] in ("matches", "clubs"):
            if not (SITE.parent / p).exists():
                dest = "schedule/" if parts[1] == "matches" else "teams/"
                redirects.append((f"{parts[1]}/{parts[2]}/", f"kanto-m/{dest}"))
    n = 0
    for old_path, new_path in redirects:
        new_url = SITE_BASE + new_path
        out = SITE / old_path / "index.html"
        if out.exists() or not (SITE / new_path / "index.html").exists():
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            '<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8">'
            f'<meta http-equiv="refresh" content="0; url={new_url}">'
            f'<link rel="canonical" href="{new_url}">'
            f'<title>移転しました</title></head><body>'
            f'<p>ページは移転しました: <a href="{new_url}">{new_url}</a></p></body></html>',
            encoding="utf-8")
        n += 1
    return n


def write_sitemap_and_robots(articles=(), initial_dates=None):
    """sitemap.xml を書く。lastmod は、ページの中身が変わった日（pipeline/lastmod.py の記録で決める）。"""
    paths = list(dict.fromkeys(_sitemap_paths))
    today = related.today_jst()
    fixed = {}
    for a in articles:
        d = lastmod.article_date(a, today)
        if d:
            fixed[f'articles/{a["slug"]}/'] = d
    dates, stats = lastmod.resolve_with_stats(
        SITE, paths, state_path=DATA / "lastmod.json", today=today, fixed_dates=fixed,
        initial_dates=initial_dates, baseline_url=SITE_BASE + "lastmod.json")
    print(lastmod.summary_line(stats))
    urls = "".join(
        f"<url><loc>{SITE_BASE}{p}</loc><lastmod>{dates[p]}</lastmod></url>"
        for p in paths)
    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + urls + "</urlset>", encoding="utf-8")
    (SITE / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {SITE_BASE}sitemap.xml\n", encoding="utf-8")


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="14" fill="#071a33"/>
<rect x="10" y="40" width="44" height="8" rx="4" fill="#90b43e"/>
<text x="32" y="36" font-family="Arial, sans-serif" font-size="26" font-weight="bold"
 fill="#ffffff" text-anchor="middle">LM</text>
</svg>
"""

TERM_TIP_SCRIPT = """<script>
(function(){
 'use strict';
 var terms=[].slice.call(document.querySelectorAll('.term')); if(!terms.length)return;
 var mobile=matchMedia('(max-width:640px)');
 function place(t){
  var tip=t.querySelector('.term-tip'); if(!tip||mobile.matches)return;
  t.style.setProperty('--term-shift','0px');
  var r=tip.getBoundingClientRect(),w=document.documentElement.clientWidth,m=8,shift=0;
  if(r.right>w-m)shift=w-m-r.right; if(r.left+shift<m)shift=m-r.left;
  t.style.setProperty('--term-shift',shift+'px');
 }
 function close(t){t.classList.remove('is-open');t.setAttribute('aria-expanded','false');}
 function closeAll(except){terms.forEach(function(t){if(t!==except)close(t);});}
 function open(t){closeAll(t);t.classList.add('is-open');t.setAttribute('aria-expanded','true');place(t);}
 function toggle(t){t.classList.contains('is-open')?close(t):open(t);}
 terms.forEach(function(t){
  t.addEventListener('click',function(e){if(e.target.closest('.term-tip'))return;toggle(t);});
  t.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();toggle(t);}});
  t.addEventListener('mouseenter',function(){place(t);});
  t.addEventListener('focus',function(){place(t);});
 });
 document.addEventListener('click',function(e){if(!e.target.closest('.term'))closeAll();});
 document.addEventListener('keydown',function(e){if(e.key==='Escape')closeAll();});
})();
</script>"""


STYLE = """
:root {
  --navy:#071a33; --navy-2:#1d3a63; --accent:#90b43e; --accent-dark:#718f2b;
  --accent-soft:#eff3df; --ink:#0f1f33; --sub:#5b6b7b; --line:#dfe5ec;
  --bg:#f8f8f6; --surface:#fff;
  --win:#15803d; --draw:#b45309; --loss:#b91c1c;
}
* { box-sizing:border-box; }
body { margin:0; font-family:"Hiragino Kaku Gothic ProN","Yu Gothic",Meiryo,sans-serif;
  color:var(--ink); background:var(--bg); line-height:1.7; }
a { color:var(--navy-2); }
a:hover { color:var(--accent-dark); }

.site-header { background:var(--surface); border-bottom:1px solid var(--line); }
.header-inner { max-width:960px; margin:0 auto; padding:.7rem 1rem .5rem;
  display:flex; flex-wrap:wrap; align-items:center; gap:.3rem 1.5rem; }
.brand { display:flex; align-items:baseline; gap:.5rem; font-weight:800;
  color:var(--navy); text-decoration:none; font-size:1.25rem; letter-spacing:.02em; }
.brand-tick { width:.55em; height:.55em; background:var(--accent);
  border-radius:2px; align-self:center; }
.brand-sub { font-size:.6rem; color:var(--accent); font-weight:700; letter-spacing:.15em;
  text-transform:uppercase; }
.global-nav { display:flex; gap:.2rem; overflow-x:auto; margin-left:auto; }
.global-nav a { color:var(--navy); text-decoration:none; font-size:.85rem; font-weight:600;
  padding:.35em .7em; border-radius:6px; white-space:nowrap;
  border-bottom:2px solid transparent; }
.global-nav a:hover { border-bottom-color:var(--accent); }

.league-nav { background:var(--navy); }
.league-nav-inner { max-width:960px; margin:0 auto; padding:.3rem 1rem;
  display:flex; gap:.15rem; align-items:center; overflow-x:auto; }
.league-nav .league-name { color:#fff; font-weight:700; font-size:.85rem;
  margin-right:.6rem; white-space:nowrap; }
.league-nav a { color:#d7e0ea; text-decoration:none; font-size:.8rem;
  padding:.3em .6em; border-radius:6px; white-space:nowrap; }
.league-nav a:hover { background:var(--accent); color:var(--navy); }

.hero { max-width:960px; margin:0 auto; padding:1.6rem 1rem 0; }
.hero-img { width:100%; height:auto; display:block; border-radius:12px; margin-bottom:1.1rem; }
.hero-text { padding-bottom:1.8rem; }
.hero-kicker { color:var(--accent); font-weight:700; font-size:.85rem;
  letter-spacing:.2em; text-transform:uppercase; margin:0 0 .4rem; }
.hero h1 { font-size:1.5rem; line-height:1.45; margin:0 0 .6rem; color:var(--navy);
  font-weight:900; }
.hero-sub { color:var(--sub); font-size:.85rem; margin:0; }

main { max-width:960px; margin:0 auto; padding:0 1rem 3rem; }
h1 { font-size:1.35rem; line-height:1.45; }
h2 { font-size:1.08rem; border-left:4px solid var(--accent); padding-left:.55em;
  margin-top:2.4em; color:var(--navy); }
h3 { font-size:.95rem; margin-top:1.6em; }

.tbl { overflow-x:auto; background:var(--surface); border:1px solid var(--line);
  border-radius:12px; box-shadow:0 1px 3px rgba(7,26,51,.06); }
table { width:100%; border-collapse:collapse; font-size:.85rem; }
th, td { border-bottom:1px solid var(--line); padding:.5em .7em; text-align:left;
  white-space:nowrap; }
tbody tr:last-child td { border-bottom:none; }
thead th { background:var(--navy); color:#fff; font-weight:600; font-size:.78rem; }
tbody tr:nth-child(even) { background:var(--bg); }
tbody tr:hover { background:var(--accent-soft); }
td.score { font-weight:700; color:var(--navy); }
td.venue { color:var(--sub); font-size:.78rem; max-width:16em; overflow:hidden;
  text-overflow:ellipsis; }
td.rank { font-weight:700; text-align:center; }
.cat { background:var(--accent-soft); color:var(--navy-2); font-size:.72rem; font-weight:700;
  padding:.15em .5em; border-radius:999px; }
table.detail th { background:#eef2f6; color:var(--ink); width:9em; white-space:normal; }
table.detail td { white-space:normal; }

.mk { font-weight:700; }
.mk-w { color:var(--win); }
.mk-d { color:var(--draw); }
.mk-l { color:var(--loss); }

.breadcrumb { font-size:.8rem; color:var(--sub); margin-top:1rem; }
.breadcrumb a { color:var(--sub); }
.lead { color:var(--sub); }
.note { color:var(--sub); font-size:.8rem; }
.contact-cta { margin:1.4rem 0 .6rem; padding:.55rem .8rem; border:1px solid var(--line); border-radius:6px; font-size:.8rem; color:var(--sub); }
.contact-cta a { margin-left:.5em; white-space:nowrap; }
.contact-offer { margin:1.2rem 0; padding:.7rem .9rem; border:1px solid var(--line); border-radius:6px; font-size:.9rem; }
.contact-offer h2 { font-size:1rem; margin:0 0 .4rem; }
.contact-offer p { margin:.3rem 0; }
.more { margin:.9rem 0 0; }
.cta { display:inline-block; background:var(--accent); color:var(--navy); font-weight:700;
  font-size:.85rem; text-decoration:none; padding:.5em 1.1em; border-radius:8px; }
.cta:hover { background:var(--accent-dark); color:#fff; }
.cta-outline { background:transparent; color:var(--navy-2); border:1.5px solid var(--navy-2); }
.cta-outline:hover { background:var(--navy-2); color:#fff; }
.pr-badge { display:inline-block; background:#eef2f6; color:var(--sub); font-size:.62rem;
  font-weight:700; letter-spacing:.04em; padding:.1em .4em; border-radius:4px;
  margin-right:.4em; vertical-align:.1em; }
.cta .pr-badge { background:rgba(7,26,51,.15); color:var(--navy); }
.cta-outline .pr-badge { background:transparent; color:var(--navy-2); border:1px solid var(--navy-2); }

.stat-row { display:flex; gap:.8rem; flex-wrap:wrap; }
.stat { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:.7rem 1.1rem; font-size:.75rem; color:var(--sub); min-width:100px;
  text-align:center; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.stat .num { display:block; font-size:1.35rem; font-weight:800; color:var(--navy); }

.report { background:var(--surface); border:1px solid var(--line);
  border-left:4px solid var(--accent); border-radius:12px; padding:1rem 1.2rem;
  box-shadow:0 1px 3px rgba(7,26,51,.06); }

.digest { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr));
  gap:1rem; }
.digest-card { background:var(--surface); border:1px solid var(--line);
  border-radius:12px; padding:.9rem 1rem 1rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.digest-card h3 { margin:.1em 0 .6em; }
.digest-card h3 a { text-decoration:none; color:var(--navy); }
.digest-card h3 a:hover { color:var(--accent-dark); }
.digest-card .tbl { border:none; box-shadow:none; }
.team-list { list-style:none; margin:0; padding:0; columns:2; font-size:.9rem; }
.team-list li { margin:.25em 0; break-inside:avoid; }

.placeholder .todo { color:var(--sub); background:var(--surface);
  border:1px dashed var(--line); border-radius:12px; padding:.8rem; font-size:.85rem; }
.sponsor p { margin:.7em 0; }
.standings-entry-row { margin:.8rem 0; }
.standings-entry-row p { margin:.3rem 0; }
.standings-recent ul { margin:.3rem 0 .8rem; padding-left:1.2rem; }
.article-cta { background:var(--surface); border:1px solid var(--line);
  border-left:4px solid var(--navy-2); border-radius:12px; padding:1.1rem 1.3rem; margin-top:1.6rem;
  box-shadow:0 1px 3px rgba(7,26,51,.06); }
.article-cta h2 { margin-top:0; border-left:none; padding-left:0; font-size:1rem; }
.article-cta p:last-child { margin-bottom:0; }

.shukatsu-cta-band { display:flex; flex-wrap:wrap; align-items:center; gap:.6rem 1.2rem;
  background:var(--navy); border-radius:12px; padding:1.1rem 1.3rem; margin-top:1.6rem; }
.shukatsu-cta-band-text { margin:0; font-size:.85rem; flex:1 1 220px; color:#fff; }
.shukatsu-banner{max-width:720px;margin:1.6rem auto 0}
.shukatsu-banner a{display:block;border-radius:8px}
.shukatsu-banner a:focus-visible{outline:3px solid #0a7f4f;outline-offset:3px}
.shukatsu-banner img{display:block;width:100%;height:auto;border-radius:8px}
.shukatsu-banner a:hover img{opacity:.92}
@media (max-width:600px){.shukatsu-banner{max-width:none}}
.pr-badge-light { background:var(--accent); color:var(--navy); }
.support .digest-card p:last-of-type { margin-top:.8em; margin-bottom:0; }

.cat-line { font-size:.8rem; margin:.4rem 0; }
.article { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:1.4rem 1.6rem 1.6rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.article h2 { margin-top:1.8em; }
.article h2:first-child { margin-top:.4em; }
.article li { margin:.3em 0; }
.court-diagram { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:1rem 1.2rem 1.2rem; margin:1.1rem 0 1.4rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.court-diagram svg { width:100%; height:auto; display:block; }
.court-diagram figcaption { margin:.7rem 0 0; color:var(--sub); font-size:.78rem; line-height:1.6; }
.court-diagram figcaption a { color:var(--navy-2); }

.site-footer { background:var(--navy); color:#9fb2c8; font-size:.75rem;
  margin-top:3rem; }
.footer-inner { max-width:960px; margin:0 auto; padding:1.4rem 1rem 2rem; }
.footer-brand { color:#fff; font-weight:800; font-size:.95rem; margin:0 0 .3rem; }
.footer-nav { display:flex; gap:1rem; margin:.2rem 0 .8rem; }
.footer-nav a { color:#c3d1e0; text-decoration:none; }
.site-footer a { color:#c3d1e0; }

.contact-form { max-width:32rem; margin-top:1.2rem; }
.form-row { margin-bottom:1.1rem; display:flex; flex-direction:column; gap:.35rem; }
.form-row label { font-weight:700; font-size:.85rem; color:var(--navy); }
.form-row .req { display:inline-block; margin-left:.4em; font-size:.68rem; font-weight:700;
  color:#fff; background:var(--accent-dark); border-radius:4px; padding:.05em .4em; vertical-align:middle; }
.form-row input, .form-row select, .form-row textarea {
  font:inherit; padding:.55em .7em; border:1px solid var(--line); border-radius:8px;
  background:var(--surface); color:var(--ink); width:100%; }
.form-row textarea { resize:vertical; }
.form-row input:focus, .form-row select:focus, .form-row textarea:focus {
  outline:2px solid var(--accent); outline-offset:1px; }
.hp-field { position:absolute; left:-9999px; top:-9999px; width:1px; height:1px; overflow:hidden; }
button.cta { border:none; font:inherit; cursor:pointer; }
button.cta:disabled { opacity:.55; cursor:default; }
.form-message { margin-top:1rem; font-weight:700; }
.form-message-ok { color:var(--win, #15803d); }
.form-message-error { color:var(--loss, #b91c1c); }

.data-cta-band { padding:.8rem 1.1rem; margin:1.4rem 0 0; }
.data-cta-band .cta { max-width:100%; }

.sticky-cta { display:none; }

@media (max-width:768px) {
  .hero { padding:1.2rem 1rem 0; }
  body.has-sticky-cta { padding-bottom:4.4rem; }
  .sticky-cta { display:flex; align-items:center; gap:.6rem; position:fixed; left:0; right:0;
    bottom:0; z-index:1000; background:var(--navy); color:#fff; padding:.6rem .8rem;
    box-shadow:0 -2px 10px rgba(7,26,51,.25); }
  .sticky-cta-text { flex:1 1 auto; font-size:.76rem; font-weight:700; line-height:1.35; color:#fff; }
  .sticky-cta .cta { flex:0 0 auto; font-size:.8rem; padding:.5em .9em; }
  .sticky-cta .pr-badge { background:rgba(255,255,255,.2); color:#fff; }
  .sticky-cta-close { flex:0 0 auto; background:none; border:none; color:#fff; font-size:1.3rem;
    line-height:1; padding:.2em .4em; cursor:pointer; }
  body.has-sticky-cta .sticky-cta { bottom:0; }
}
/* 640px以下は画面下のナビ（高さ57px＋安全領域）の上に置き、本文末尾・フッターが隠れない余白をとる */
@media (max-width:640px) {
  body.has-sticky-cta { padding-bottom:calc(57px + env(safe-area-inset-bottom, 0px) + 4.4rem); }
  body.has-sticky-cta .sticky-cta { bottom:calc(57px + env(safe-area-inset-bottom, 0px)); }
  body.has-sticky-cta #toast { bottom:calc(57px + env(safe-area-inset-bottom, 0px) + 4.4rem); }
}

/* ---- 読者レベル配慮: 図・用語の自動説明・入門バッジ ---- */
.level-badge { display:inline-block; margin:0 0 10px; padding:3px 12px; border-radius:999px;
  background:var(--accent-soft); color:var(--accent-dark); border:1px solid var(--accent);
  font-size:.75rem; font-weight:800; letter-spacing:.04em; }
.article figure.diagram { margin:1.4em auto; text-align:center; }
.article figure.diagram img { max-width:100%; height:auto; display:block; margin:0 auto;
  border:1px solid var(--line); border-radius:6px; background:#fff; }
.article figure.diagram figcaption { margin-top:6px; font-size:.78rem; color:var(--sub); line-height:1.6; }
.term { position:relative; border-bottom:1px dotted var(--accent-dark); color:inherit; cursor:help; text-decoration:none; }
.term:hover, .term.is-open { background:var(--accent-soft); }
.term:focus-visible { outline:2px solid var(--accent-dark); outline-offset:2px; }
.term-tip { display:none; position:absolute; z-index:1000; left:var(--term-shift,0); top:calc(100% + 6px);
  width:min(300px,calc(100vw - 24px)); padding:10px 12px; background:var(--surface); color:var(--ink);
  border:1px solid var(--line); border-radius:8px; box-shadow:0 6px 20px rgba(7,26,51,.18);
  font-size:.82rem; font-weight:400; line-height:1.7; text-align:left; cursor:auto; }
.term-tip img { display:block; max-width:100%; height:auto; margin-top:8px; border:1px solid var(--line); border-radius:4px; }
.term-more { display:block; margin-top:8px; font-size:.75rem; font-weight:700; color:var(--accent-dark); text-decoration:underline; }
.term.is-open > .term-tip { display:block; }
@media (hover:hover) { .term:hover > .term-tip, .term:focus-visible > .term-tip { display:block; } }
@media (max-width:640px) {
  .term { position:static; }
  .term-tip { position:fixed; left:12px; right:12px; top:auto; bottom:62px; width:auto; max-height:50vh;
    overflow:auto; z-index:1000; font-size:.9rem; }
}
.gloss-fig { display:block; max-width:260px; width:100%; height:auto; margin-top:8px;
  border:1px solid var(--line); border-radius:4px; background:#fff; }
tr[id^="term-"] { scroll-margin-top:80px; }
tr[id^="term-"]:target { background:var(--accent-soft); }
/* 全国大会ページの表: 日付・対戦・スコアをスマホの最初の画面に収める（対戦は折り返す） */
.production-main .tour th, .production-main .tour td { padding:.5em .45em; font-size:.85rem; }
.production-main .tour td.when { white-space:nowrap; line-height:1.4; }
.production-main .tour td.vs { white-space:normal; min-width:9em; }
.production-main .tour td.score { white-space:normal; min-width:4.2em; }
.production-main .tour td.stage { white-space:normal; min-width:6em; }
.production-main .tour td.venue { white-space:normal; min-width:8em; max-width:none; }
.production-main .tour-st td:nth-child(2) { white-space:normal; min-width:7em; }
"""


def main():
    initial_dates = lastmod.read_sitemap_dates(SITE / "sitemap.xml", SITE_BASE)
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir(parents=True)
    _sitemap_paths.clear()

    leagues = load_leagues()
    articles = load_articles()
    if not leagues:
        raise SystemExit("リーグデータがありません（fetch_jla.pyを先に実行）")
    global_meta = dict(leagues[0]["meta"])
    global_meta["fetched_at"] = max(lg["meta"]["fetched_at"] for lg in leagues)
    global_meta["source_updated_at"] = max(lg["meta"]["source_updated_at"] for lg in leagues)
    global_meta["source_url"] = "https://www.lacrosse.gr.jp/event/2026-collegiate-leagues/"

    (SITE / "style.css").write_text(STYLE, encoding="utf-8")
    (SITE / "assets").mkdir()
    (SITE / "assets" / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    if ASSETS.exists():
        for f in ASSETS.iterdir():
            if f.is_dir():
                shutil.copytree(f, SITE / "assets" / f.name)
            else:
                shutil.copy(f, SITE / "assets" / f.name)

    experience.configure(leagues, articles, SITE)
    experience.shukatsu_cta_band = shukatsu_cta_band
    experience.gakuchika_data_band = gakuchika_data_band
    clubhouse.export_data(SITE, leagues)
    load_tournaments(leagues)
    experience.tournament_note = tournament_note
    experience.standings_extras = standings_extras
    _standings_leagues[:] = list(leagues)
    build_portal(leagues, articles, global_meta)
    for route, name in [('leagues', 'リーグ・順位表'), ('my-teams', 'マイチーム')]:
        write_page(route, page('../', name + ' | ラクロスマニア', '', global_meta, path=route+'/'))
    archive.build(SITE, leagues, global_meta, page, write_page)
    for lg in leagues:
        build_league(lg, articles)
    build_articles(articles, global_meta)
    build_tournaments(articles, global_meta)
    build_videos(global_meta)
    build_glossary(global_meta)
    build_contact(global_meta)
    build_dashboard(leagues, articles, global_meta)
    n_redirects = write_redirects(leagues)
    postprocess.run(SITE, site_base=SITE_BASE)
    write_sitemap_and_robots(articles, initial_dates)
    if articles:
        print(related.report(articles))

    print(f"OK: {len(_sitemap_paths)} pages + {n_redirects} redirects "
          f"({len(leagues)} leagues) in {SITE}")


if __name__ == "__main__":
    main()
