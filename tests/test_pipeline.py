import datetime as dt
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import check  # noqa: E402
import collect  # noqa: E402
import rules  # noqa: E402


def sandbox():
    """複製程式到暫存目錄，不碰真正的 data/。"""
    d = tempfile.mkdtemp()
    for name in ("export.py", "check.py", "rules.py", "collect.py"):
        shutil.copy(os.path.join(ROOT, name), d)
    os.mkdir(os.path.join(d, "incoming"))
    return d


def put(d, rows):
    with open(os.path.join(d, "incoming", "x.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def run(d, *args, start=""):
    return subprocess.run([sys.executable, *args], cwd=d, capture_output=True, text=True, env={**os.environ, "RADAR_START": start})


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


NEWS = {"kind": "news", "id": "https://a/1", "date": "2026-12-01", "source": "s", "title": "資安", "url": "https://a/1"}


class Pipeline(unittest.TestCase):
    def test_youtube_channels_and_relative_dates(self):
        fixture = read(os.path.join(ROOT, "tests", "fixtures", "youtube.html"))
        now = dt.datetime(2026, 12, 13, 2, 0, tzinfo=collect.TPE)
        with patch.object(collect, "get", return_value=fixture) as get:
            collect_youtube = collect.youtube
            for key, name, url in collect.YOUTUBE:
                kind, fn = collect.SOURCES[key]
                with patch.object(collect, "youtube", wraps=lambda source, page: collect_youtube(source, page, now)):
                    rows, parsed = fn(None)
                self.assertEqual((kind, parsed), ("news", 4))
                self.assertEqual([(r["title"], r["date"]) for r in rows],
                                 [("今天的影片", "2026-12-12"), ("三天前", "2026-12-10")])
                self.assertEqual(rows[0]["url"], "https://www.youtube.com/watch?v=vid00000001")
                self.assertTrue(all(r["source"] == name for r in rows))
                get.assert_called_with(url, headers={"Accept-Language": "en-US,en"})

            for value, expected in (("5 hours ago", "2026-12-12"), ("3 days ago", "2026-12-10"),
                                    ("6 days ago", "2026-12-07"), ("7d ago", None),
                                    ("1 minute ago", "2026-12-13"), ("1s ago", "2026-12-13"),
                                    ("1 year ago", None), ("6 months ago", None)):
                get.return_value = fixture.replace("5h ago", value)
                rows, parsed = collect.youtube("S", "u", now)
                self.assertEqual(parsed, 4)
                first = next((r for r in rows if r["title"] == "今天的影片"), None)
                self.assertEqual(first["date"] if first else None, expected, value)
            get.return_value = fixture.replace("5h ago", "LIVE").replace("Streamed 3d ago", "Upcoming").replace("1w ago", "LIVE").replace("6mo ago", "Upcoming")
            with self.assertRaises(ValueError):
                collect.youtube("S", "u", now)
            get.return_value = "<html></html>"
            with self.assertRaises(ValueError):
                collect.youtube("S", "u", now)

    def test_aisi_cards(self):
        class FixedDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 13, tzinfo=tz)

        fixture = read(os.path.join(ROOT, "tests", "fixtures", "aisi.html"))
        with patch.object(collect.dt, "datetime", FixedDateTime), patch.object(collect, "get", return_value=fixture) as get:
            kind, fn = collect.SOURCES["aisi"]
            rows, parsed = fn(None)
            get.assert_called_once_with("https://www.aisi.gov.uk/blog")
            self.assertEqual((kind, parsed), ("news", 2))
            self.assertEqual([(r["title"], r["date"], r["url"], r["source"]) for r in rows], [
                ("First post & findings", "2026-12-10", "https://www.aisi.gov.uk/blog/first-post", "UK AI Security Institute"),
                ("Second post", "2026-12-08", "https://www.aisi.gov.uk/blog/second-post", "UK AI Security Institute"),
            ])
            self.assertEqual(fn(None, days=3)[1], 2)
            self.assertEqual([r["date"] for r in fn(None, days=3)[0]], ["2026-12-10"])
            get.return_value = "<html></html>"
            self.assertRaises(ValueError, fn, None)
            get.return_value = fixture.replace('fs-list-field="date"', 'fs-list-field="missing"', 2)
            self.assertRaises(ValueError, fn, None)
            get.return_value = fixture.replace('fs-list-field="title"', 'fs-list-field="missing"', 1)
            self.assertEqual(fn(None)[1], 2)

    def test_hf_papers_seven_days_and_errors(self):
        class FixedDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2020, 1, 7, tzinfo=tz)

        fixture = read(os.path.join(ROOT, "tests", "fixtures", "hf_papers.json"))
        def response(url):
            if "2020-01-07" in url:
                raise collect.urllib.error.HTTPError(url, 400, "not ready", {}, None)
            return fixture.replace("2026-12-11", "2020-01-06") if "2020-01-06" in url else "[]"

        with patch.object(collect.dt, "datetime", FixedDateTime), patch.object(collect, "get", side_effect=response) as get:
            kind, fn = collect.SOURCES["hfpapers"]
            rows, parsed = fn(None)
            self.assertEqual((kind, parsed, len(rows)), ("papers", 3, 2))
            self.assertEqual([r["upvotes"] for r in rows], [42, 10])
            self.assertEqual((rows[0]["title"], rows[0]["date"], rows[0]["url"]),
                             ("A Popular Paper", "2020-01-06", "https://huggingface.co/papers/2612.00001"))
            self.assertEqual([c.args[0] for c in get.call_args_list],
                             [f"https://huggingface.co/api/daily_papers?date=2020-01-{day:02d}&limit=100" for day in range(7, 0, -1)])
        with patch.object(collect, "get", return_value="[]"):
            self.assertRaises(ValueError, collect.hfpapers, None)
        error = collect.urllib.error.HTTPError("url", 500, "error", {}, None)
        with patch.object(collect, "get", side_effect=error):
            self.assertRaises(collect.urllib.error.HTTPError, collect.hfpapers, None)

    def test_papers_and_news_export_separately(self):
        d = sandbox()
        paper_url = "https://huggingface.co/papers/2612.00001"
        paper = {"kind": "papers", "id": paper_url, "url": paper_url, "date": "2020-01-06",
                 "source": "HF Daily Papers", "title": "A Popular Paper", "upvotes": 42}
        put(d, [{**NEWS, "date": "2020-01-06"}, paper])
        result = run(d, "export.py", "incoming")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("新增 2 筆", result.stdout)
        paths = [os.path.join(d, "data", kind, "2020-01.jsonl") for kind in ("news", "papers")]
        first = [read(path) for path in paths]
        self.assertEqual(json.loads(first[1])["upvotes"], 42)
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        self.assertEqual(first, [read(path) for path in paths])
        self.assertEqual(check.check(os.path.join(d, "data")), [])
        put(d, [{**NEWS, "date": "2020-01-06"}])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        self.assertEqual(first, [read(path) for path in paths])

    def test_openai_dev_blog_infers_year_from_order(self):
        today = dt.datetime.now(collect.TPE).date()
        def card(slug, d, title):
            return f'<a class="x" href="/blog/{slug}"><div><img alt="i"></div><div>{d.strftime("%b")} {d.day}</div><div><div>{title}</div></div></a>'
        recent, older, last_year = today - dt.timedelta(days=3), today - dt.timedelta(days=200), today - dt.timedelta(days=330)
        page = '<a href="/blog/nav">導覽連結</a>' + card("a", recent, "New &amp; now") + card("b", older, "Mid") + card("c", last_year, "Old")
        real = collect.get
        try:
            collect.get = lambda *a, **k: page
            rows, parsed = collect.openai_dev(None)
            self.assertEqual(parsed, 3)  # 第三篇的月日比第二篇「新」很多，要算成前一年而不是 35 天後
            self.assertEqual([(r["title"], r["date"], r["url"]) for r in rows],
                             [("New & now", recent.isoformat(), "https://developers.openai.com/blog/a")])
            collect.get = lambda *a, **k: "<html>改版</html>"
            self.assertRaises(ValueError, collect.openai_dev, None)
        finally:
            collect.get = real

    def test_anthropic_embedded_data(self):
        today = dt.datetime.now(collect.TPE).date().isoformat()
        def page(*objs):
            body = json.dumps({"posts": list(objs)}, ensure_ascii=False)
            return "<script>self.__next_f.push([1,%s])</script>" % json.dumps(body)
        a = {"_type": "article", "publishedOn": today, "slug": {"current": "a"}, "title": "New \"quoted\" model"}
        b = {"title": "Product", "linkedUrl": "/claude-x", "slug": {"current": "b"}, "publishedOn": today}
        old = {"title": "Old", "slug": {"current": "c"}, "publishedOn": "2020-01-01"}
        pages = {"sitemap.xml": "<loc>https://www.anthropic.com/research/a</loc>", "news": page(a, b, old), "research": page(a)}
        real = collect.get
        try:
            collect.get = lambda u, *x, **k: pages[u.rsplit("/", 1)[1]]
            rows, parsed = collect.anthropic(None)
            self.assertEqual(parsed, 3)
            self.assertEqual(sorted((r["title"], r["url"]) for r in rows),
                             [('New "quoted" model', "https://www.anthropic.com/research/a"), ("Product", "https://www.anthropic.com/claude-x")])
            pages["research"] = "<html>改版</html>"
            self.assertRaises(ValueError, collect.anthropic, None)
        finally:
            collect.get = real

    def test_export_is_deterministic_and_drops_extra_fields(self):
        d = sandbox()
        put(d, [{**NEWS, "body": "不可公開"}])
        month = os.path.join(d, "data", "news", "2026-12.jsonl")
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        first = read(month)
        run(d, "export.py", "incoming")
        self.assertEqual(first, read(month))
        self.assertNotIn("不可公開", first)

    def test_export_rejects_bad_date_and_url(self):
        d = sandbox()
        put(d, [{**NEWS, "date": "../../x/y"}, {**NEWS, "url": "javascript:alert(1)"}])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(d, "data", "news")))

    def test_long_url_kept_but_long_title_dropped(self):
        d = sandbox()
        long_url = "https://a.example/" + "x" * 400
        put(d, [{"kind": "news", "id": long_url, "date": "2026-12-01", "source": "s", "title": "標題", "url": long_url},
                {"kind": "news", "id": "u2", "date": "2026-12-01", "source": "s", "title": "標", "url": "https://a/" + "y" * 700}])
        run(d, "export.py", "incoming")
        out = read(os.path.join(d, "data", "news", "2026-12.jsonl"))
        self.assertIn("x" * 400, out)
        self.assertNotIn("y" * 700, out)

    def test_check_rejects_body(self):
        d = tempfile.mkdtemp()
        os.mkdir(os.path.join(d, "news"))
        with open(os.path.join(d, "news", "2026-12.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({**{k: v for k, v in NEWS.items() if k != "kind"}, "body": "x"}) + "\n")
        self.assertTrue(check.check(d))

    def test_same_url_kept_once_across_months(self):
        d = sandbox()
        put(d, [{**NEWS, "date": "2026-11-30"}])
        run(d, "export.py", "incoming")
        put(d, [{**NEWS, "date": "2026-12-01"}])
        run(d, "export.py", "incoming")
        self.assertIn('"2026-11-30"', read(os.path.join(d, "data", "news", "2026-11.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(d, "data", "news", "2026-12.jsonl")))

    def test_unusually_few_rows_are_flagged(self):
        d = sandbox()
        for parsed, expected in ((1000, False), (100, True), (100, True), (900, False)):
            with open(os.path.join(d, "incoming", "status.json"), "w") as f:
                json.dump({"cna": {"ok": True, "at": "2026-12-01 07:00", "parsed": parsed, "kept": 1}}, f)
            run(d, "export.py", "incoming")
            self.assertEqual(json.loads(read(os.path.join(d, "data", "status.json")))["cna"]["low"], expected, parsed)

    def test_first_seen_is_kept(self):
        d = sandbox()
        month = os.path.join(d, "data", "news", "2026-12.jsonl")
        put(d, [{**NEWS, "seen": "2026-12-01 07:00"}])
        run(d, "export.py", "incoming")
        put(d, [NEWS])
        run(d, "export.py", "incoming")
        self.assertEqual(json.loads(read(month))["seen"], "2026-12-01 07:00")
        put(d, [{**NEWS, "id": "https://a/2", "url": "https://a/2"}])
        run(d, "export.py", "incoming")
        self.assertTrue(all("seen" in json.loads(l) for l in read(month).splitlines()))

    def test_failed_source_keeps_old_data_and_last_ok(self):
        d = sandbox()
        put(d, [NEWS])
        status = os.path.join(d, "incoming", "status.json")
        with open(status, "w") as f:
            json.dump({"cna": {"ok": True, "at": "2026-12-01 07:00", "parsed": 1, "kept": 1}}, f)
        run(d, "export.py", "incoming")
        os.remove(os.path.join(d, "incoming", "x.jsonl"))
        with open(status, "w") as f:
            json.dump({"cna": {"ok": False, "at": "2026-12-02 07:00", "error": "URLError: x"}}, f)
        run(d, "export.py", "incoming")
        s = json.loads(read(os.path.join(d, "data", "status.json")))["cna"]
        self.assertEqual((s["ok"], s["last_ok"], s["error"]), (False, "2026-12-01 07:00", "URLError"))
        self.assertIn("資安", read(os.path.join(d, "data", "news", "2026-12.jsonl")))

    def feed_from(self, name, **kw):
        real = collect.get
        with open(os.path.join(ROOT, "tests", "fixtures", name), encoding="utf-8") as f:
            text = f.read()
        collect.get = lambda *a, **k: text
        try:
            return collect.feed("S", "https://x/", days=3650, **kw)
        finally:
            collect.get = real

    def test_feed_formats_and_taipei_dates(self):
        # 各站日期寫法不同：兩位數年份、CDATA 標題、無「:」時區、Atom；日期要換算成臺北日
        rows, n = self.feed_from("cisa.xml")
        self.assertEqual((n, rows[0]["date"]), (3, "2026-12-01"))
        rows, _ = self.feed_from("twcert.xml")
        self.assertIn("｜", rows[0]["title"])
        self.assertNotIn("CDATA", rows[0]["title"])
        rows, _ = self.feed_from("crowdstrike.xml")
        self.assertEqual(rows[0]["date"], "2026-12-01")  # Dec 01 00:00 -0600 = 臺北 12/01 14:00
        rows, _ = self.feed_from("atom_sample.xml")
        self.assertEqual(rows[0]["url"], "https://github.com/mitre-attack/attack-stix-data/releases/tag/v20.1")
        self.assertEqual(rows[0]["title"], "ATT&CK version 20.1")
        rows, _ = self.feed_from("thn.xml")
        self.assertTrue(all(r["url"].startswith("https://") for r in rows))

    def test_bluesky_feed(self):
        class FixedDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 13, tzinfo=tz)

        fixture = read(os.path.join(ROOT, "tests", "fixtures", "bsky.xml"))
        with patch.object(collect.dt, "datetime", FixedDateTime), patch.object(collect, "get", return_value=fixture) as get:
            for key, name, url in collect.BLUESKY:
                kind, fn = collect.SOURCES[key]
                rows, parsed = fn(None)
                self.assertEqual((kind, parsed, len(rows)), ("news", 3, 2))
                self.assertEqual((rows[0]["source"], rows[0]["date"]), (name, "2026-12-13"))
                self.assertEqual(rows[0]["title"], 'First line about AI "agents", long enough to be cut off because it keeps going…')
                self.assertEqual(rows[1]["title"], "短貼文")
                get.assert_called_with(url)
            rows, parsed = collect.bluesky("S", "u", days=1)
            self.assertEqual((parsed, len(rows)), (3, 1))

            item = '<item><link>https://x</link><description>' + 'x' * 80 + '</description><pubDate>12 Dec 2026 18:45 +0000</pubDate></item>'
            get.return_value = item
            self.assertEqual(collect.bluesky("S", "u")[0][0]["title"], 'x' * 80)
            get.return_value = item + '<item><description>缺連結</description></item>'
            self.assertEqual(collect.bluesky("S", "u")[1], 2)
            get.return_value += '<item><link>https://x/2</link><description>缺日期</description></item>'
            with self.assertRaises(ValueError):
                collect.bluesky("S", "u")
            get.return_value = '<rss></rss>'
            with self.assertRaises(ValueError):
                collect.bluesky("S", "u")

    def test_github_trending(self):
        fixture = read(os.path.join(ROOT, "tests", "fixtures", "gh_trending.html"))
        with patch.object(collect, "get", return_value=fixture) as get:
            kind, fn = collect.SOURCES["ghtrending"]
            rows, parsed = fn(None)
        get.assert_called_once_with("https://github.com/trending")
        self.assertEqual((kind, parsed), ("news", 4))
        self.assertEqual([r["title"] for r in rows], ["acme/agent-kit", "acme/LLM-bench"])
        for row in rows:
            self.assertEqual(set(row), {"id", "date", "source", "title", "url"})
            self.assertEqual(row["url"], "https://github.com/" + row["title"])
            self.assertEqual(row["source"], "GitHub Trending")
            self.assertEqual(row["date"], dt.datetime.now(collect.TPE).date().isoformat())
        with patch.object(collect, "get", return_value="<html></html>"):
            with self.assertRaises(ValueError):
                fn(None)

    def test_adult_rule_boundaries(self):
        for text in ("NSFW", "pornography", "HENTAI", "xxx", "adult content", "nude", "nudify", "undress", "色情", "成人內容"):
            self.assertTrue(rules.ADULT.search(text), text)
        for text in ("denude", "nudely", "adult education", "classical", "textbook"):
            self.assertFalse(rules.ADULT.search(text), text)

    def test_gzip_body_is_decoded_even_if_not_requested(self):
        self.assertEqual(collect.decode(gzip.compress("<item>中文</item>".encode())), "<item>中文</item>")
        self.assertEqual(collect.decode("\ufeff<a>x</a>".encode()), "<a>x</a>")
        bomb = gzip.compress(b"a" * 100_000)  # 壓縮後很小、解壓後超過上限
        self.assertLess(len(bomb), 1000)
        with self.assertRaises(ValueError):
            collect.decode(bomb, limit=10_000)

    def test_ai_rule_has_word_boundaries(self):
        for t in ["Gmail 推新功能", "He said it", "storage fragment", "imagination", "AIRBUS 訂單", "Dubai ransomware", "Thai hackers",
                  "Ai Weiwei exhibition", "rag doll", "xClaude", "MyOpenAI", "FOOAI", "Sorare"]:
            self.assertFalse(rules.AI.search(t), t)
        for t in ["AI駭客攻破百站", "New LLM released", "OpenAI遭竊密", "使用 MCP 協定", "AI-powered phishing", "Anthropic 發表", "LLMs are"]:
            self.assertTrue(rules.AI.search(t), t)

    def test_feed_date_without_timezone_is_utc(self):
        self.assertEqual(collect.feed_date("2026-12-01T20:00:00"), "2026-12-02")  # 無時區視為 UTC → 臺北隔天

    def test_feed_date_crosses_midnight_in_taipei(self):
        self.assertEqual(collect.feed_date("Tue, 01 Dec 2026 22:20:26 +0530"), "2026-12-02")
        self.assertEqual(collect.feed_date("2026-12-01T20:00:00Z"), "2026-12-02")
        self.assertEqual(collect.feed_date("Tue, 01 Dec 26 12:00:00 +0000"), "2026-12-01")
        self.assertEqual(collect.feed_date("Dec 01, 2026 20:00:00-0600"), "2026-12-02")
        self.assertEqual(collect.feed_date("not a date"), "")

    def test_feed_window_filter_and_format_change(self):
        rows, n = self.feed_from("cisa.xml", keep=rules.AI)
        self.assertEqual(len(rows), 0)  # keep 沒命中就不留，但 parsed 仍算 3
        real = collect.get
        try:
            collect.get = lambda *a, **k: open(os.path.join(ROOT, "tests", "fixtures", "cisa.xml"), encoding="utf-8").read()
            self.assertEqual(collect.feed("S", "u", days=0)[0], [])  # 早於今天的不留（fixture 都是 12/01 以前，之後只會更舊）
            collect.get = lambda *a, **k: "<rss><item><name>x</name></item><item><name>y</name></item></rss>"
            with self.assertRaises(ValueError):
                collect.feed("S", "u")
            collect.get = lambda *a, **k: "<html>not a feed</html>"
            with self.assertRaises(ValueError):
                collect.feed("S", "u")
        finally:
            collect.get = real

    def test_technews_cross_subdomain_upgrades_ai_and_never_downgrades(self):
        d = sandbox()
        u_main = "https://technews.tw/2026/12/07/sample-ai/"
        u_fin = "https://finance.technews.tw/2026/12/07/sample-ai/"
        u_sec = "https://infosecu.technews.tw/2026/12/07/sample-ai/"
        put(d, [{"kind": "news", "id": u_main, "date": "2026-12-07", "source": "科技新報", "title": "IBM 前執行長談治理", "url": u_main, "seen": "2026-12-07 10:28"}])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        put(d, [{"kind": "news", "id": u_fin, "date": "2026-12-07", "source": "科技新報 AI", "title": "IBM 前執行長談治理", "url": u_fin, "seen": "2026-12-07 12:02"}])
        p2 = run(d, "export.py", "incoming")
        self.assertEqual(p2.returncode, 0)
        self.assertIn("新增 0 筆", p2.stdout)
        month = os.path.join(d, "data", "news", "2026-12.jsonl")
        rows = [json.loads(l) for l in read(month).splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["id"], rows[0]["url"], rows[0]["source"], rows[0]["seen"]), (u_main, u_main, "科技新報 AI", "2026-12-07 10:28"))
        # 之後只收到一般 feed 不得降回「科技新報」；不同子網域或不同標題不合併
        put(d, [
            {"kind": "news", "id": u_main, "date": "2026-12-07", "source": "科技新報", "title": "IBM 前執行長談治理", "url": u_main},
            {"kind": "news", "id": u_sec, "date": "2026-12-07", "source": "科技新報", "title": "IBM 前執行長談治理", "url": u_sec},
            {"kind": "news", "id": u_fin, "date": "2026-12-07", "source": "科技新報 AI", "title": "不同標題", "url": u_fin},
        ])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        rows2 = {r["id"] + "|" + r["title"]: r for r in map(json.loads, read(month).splitlines())}
        self.assertEqual(len(rows2), 3)
        self.assertEqual(rows2[u_main + "|IBM 前執行長談治理"]["source"], "科技新報 AI")
        self.assertEqual(rows2[u_main + "|IBM 前執行長談治理"]["seen"], "2026-12-07 10:28")
        self.assertEqual(run(d, "check.py").returncode, 0)

    def test_start_date_drops_older_rows(self):
        d = sandbox()
        put(d, [{**NEWS, "date": "2026-12-10"}, {**NEWS, "id": "https://a/2", "url": "https://a/2", "date": "2026-12-11"}])
        self.assertEqual(run(d, "export.py", "incoming", start="2026-12-11").returncode, 0)
        rows = [json.loads(l) for l in read(os.path.join(d, "data", "news", "2026-12.jsonl")).splitlines()]
        self.assertEqual([r["date"] for r in rows], ["2026-12-11"])

    def test_cna_daily_cap_holds_across_runs(self):
        d = sandbox()
        month = os.path.join(d, "data", "news", "2026-12.jsonl")
        row = lambda i: {**NEWS, "id": f"https://c/{i}", "url": f"https://c/{i}", "source": "中央社", "date": "2026-12-12"}
        put(d, [row(1), row(2)])
        run(d, "export.py", "incoming")
        put(d, [row(1), row(2), row(3), row(4), {**row(5), "date": "2026-12-13"}])
        r = run(d, "export.py", "incoming")
        self.assertIn("新增 2 筆", r.stdout)
        got = [json.loads(l)["id"] for l in read(month).splitlines()]
        self.assertEqual(got, ["https://c/1", "https://c/2", "https://c/3", "https://c/5"])

    def test_technews_daily_cap_holds_across_runs(self):
        d = sandbox()
        row = lambda i, day: {**NEWS, "id": f"https://a/{i}", "url": f"https://a/{i}", "source": "科技新報 AI", "date": day}
        put(d, [row(i, "2026-12-12") for i in range(8)])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        put(d, [row(i, "2026-12-12") for i in range(12)] + [row(20, "2026-12-13")])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        rows = self.stored(d)
        self.assertEqual(sum(r["date"] == "2026-12-12" for r in rows), 10)
        self.assertEqual(sum(r["date"] == "2026-12-13" for r in rows), 1)

    def test_general_sources_filtered_and_chip_only_titles_skipped(self):
        def site(t):
            return f"<url><loc>https://c/{len(t)}</loc><news:title>{t}</news:title><news:publication_date>2026-12-12T08:00:00+08:00</news:publication_date></url>"
        real = collect.get
        try:
            collect.get = lambda *a, **k: site("輝達股價大漲創高") + site("輝達發表新的 AI 模型服務") + site("今天天氣很好")
            rows, parsed = collect.sitemap("中央社", "u")
        finally:
            collect.get = real
        self.assertEqual((parsed, [r["title"] for r in rows]), (3, ["輝達發表新的 AI 模型服務"]))

    def stored(self, d):
        news = os.path.join(d, "data", "news")
        return [json.loads(l) for p in sorted(os.listdir(news)) for l in read(os.path.join(news, p)).splitlines()]

    def test_daily_cap_holds_when_a_stored_row_moves_date(self):
        d = sandbox()
        row = lambda i, day: {**NEWS, "id": f"https://c/{i}", "url": f"https://c/{i}", "source": "中央社", "date": day}
        put(d, [row(1, "2026-12-12"), row(2, "2026-12-12"), row(3, "2026-12-12"), row(4, "2026-12-13")])
        run(d, "export.py", "incoming")
        put(d, [row(4, "2026-12-12")])
        self.assertEqual(run(d, "export.py", "incoming").returncode, 0)
        self.assertEqual(len([r for r in self.stored(d) if r["date"] == "2026-12-12"]), 3)

    def test_same_technews_url_with_new_title_stays_one_row(self):
        d = sandbox()
        row = {**NEWS, "source": "科技新報", "id": "https://technews.tw/2026/12/12/x/", "url": "https://technews.tw/2026/12/12/x/", "date": "2026-12-12"}
        put(d, [{**row, "title": "原標題"}])
        run(d, "export.py", "incoming")
        put(d, [{**row, "title": "改過的標題"}])
        run(d, "export.py", "incoming")
        self.assertEqual([r["title"] for r in self.stored(d)], ["改過的標題"])

    def test_malformed_url_and_impossible_date_only_drop_that_row(self):
        d = sandbox()
        put(d, [{**NEWS, "id": "https://[", "url": "https://["}, {**NEWS, "id": "https://a/3", "url": "https://a/3", "date": "2026-12-99"}, NEWS])
        r = run(d, "export.py", "incoming")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x["id"] for x in self.stored(d)], [NEWS["id"]])
        self.assertEqual(run(d, "check.py").returncode, 0)

    def test_aggregator_never_takes_over_source_and_title(self):
        orig = {**NEWS, "source": "Anthropic", "title": "原標題"}
        agg = {**NEWS, "source": "Hacker News", "title": "HN 標題"}
        other = {**NEWS, "source": "TechCrunch", "title": "轉載標題"}
        for first, second, want in ((orig, agg, "Anthropic"), (agg, orig, "Anthropic"), (orig, other, "Anthropic")):
            d = sandbox()
            put(d, [first])
            run(d, "export.py", "incoming")
            put(d, [second])
            run(d, "export.py", "incoming")
            self.assertEqual([r["source"] for r in self.stored(d)], [want], (first["source"], second["source"]))
        d = sandbox()
        put(d, [{**agg, "source": "AI Incident Database"}, other])
        run(d, "export.py", "incoming")
        self.assertEqual([(r["source"], r["title"]) for r in self.stored(d)], [("TechCrunch", "轉載標題")])

    def test_future_dates_are_dropped(self):
        d = sandbox()
        put(d, [{**NEWS, "id": "https://a/f", "url": "https://a/f", "date": "2999-01-01"}, NEWS])
        run(d, "export.py", "incoming")
        self.assertEqual([r["id"] for r in self.stored(d)], [NEWS["id"]])


if __name__ == "__main__":
    unittest.main()
