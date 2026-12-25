"""來源改版時要明確失敗，不能靜默回 0 筆。"""
import datetime as dt
import contextlib
import io
import json
import tempfile
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import build  # noqa: E402
import check  # noqa: E402
import collect  # noqa: E402
import export  # noqa: E402


def fixture(name):
    with open(os.path.join(ROOT, "tests", "fixtures", name), encoding="utf-8") as f:
        return f.read()


def run(text, fn, *args):
    with patch.object(collect, "get", return_value=text):
        return fn(*args)


NOW = dt.datetime(2026, 12, 13, 2, 0, tzinfo=collect.TPE)


class Parsers(unittest.TestCase):
    def test_technews_ai_feed_filters_titles(self):
        today = dt.datetime.now(collect.TPE).date().isoformat()
        titles = ["科技產業新消息", "太陽黑子引發磁能爆發", "AI 研究太陽黑子", "AI 色情內容"]
        xml = "<rss><channel>" + "".join(
            f"<item><title>{title}</title><link>https://technews.tw/{i}</link><pubDate>{today}T00:00:00+08:00</pubDate></item>"
            for i, title in enumerate(titles)
        ) + "</channel></rss>"
        with patch.object(collect, "get", return_value=xml) as get:
            rows, total = collect.technews(None)
        get.assert_called_once_with("https://technews.tw/category/ai/feed/")
        self.assertEqual(total, 4)
        self.assertEqual([r["title"] for r in rows], [titles[0], titles[2]])
        self.assertTrue(all(r["source"] == "科技新報 AI" for r in rows))

    def test_osint_sources(self):
        data = json.loads(fixture("osint_feed.json"))
        data["items"][2]["source_metadata"]["handle"] = "andrewyng"
        rows, parsed = run(json.dumps(data), collect.osint_x, None, NOW)
        self.assertEqual(parsed, 5)
        self.assertEqual({r["handle"] for r in rows}, {"@karpathy", "@hwchase17", "@AndrewYNg", "@soumithchintala", "@DrJimFan"})
        self.assertTrue(any(r["title"].startswith("RT @someone:") for r in rows))
        title = " ".join(data["items"][0]["summary"]["original"].split())
        self.assertEqual(rows[0]["title"], collect.social_title(title))
        self.assertEqual(rows[0]["id"], rows[0]["url"])
        self.assertEqual(rows[2]["source"], "X（@AndrewYNg）")
        self.assertTrue(any(r["date"] < "2026-12-01" for r in rows))
        reddit, parsed = run(json.dumps(data), collect.osint_reddit, None, NOW)
        self.assertEqual(parsed, 2)
        self.assertEqual({r["handle"] for r in reddit}, {"r/LocalLLaMA", "r/MachineLearning"})
        self.assertEqual(reddit[0]["title"], "Sample local model thread")

    def test_osint_invalid_feed(self):
        original = json.loads(fixture("osint_feed.json"))
        for change in (lambda d: d.update(schema_version="2.0"),
                       lambda d: d.pop("generated_at"),
                       lambda d: d.update(generated_at="2026-12-01T00:00:00Z"),
                       lambda d: d.update(items=[])):
            data = json.loads(json.dumps(original))
            change(data)
            for fn in (collect.osint_x, collect.osint_reddit):
                with self.subTest(fn=fn.__name__, data=data), self.assertRaises(ValueError):
                    run(json.dumps(data), fn, None, NOW)
        for item in original["items"]:
            if item.get("source_id") == "x-leaders":
                item["published_at"] = None
        with self.assertRaises(ValueError):
            run(json.dumps(original), collect.osint_x, None, NOW)

    def test_osint_export_whitelist_and_idempotence(self):
        rows, _ = run(fixture("osint_feed.json"), collect.osint_reddit, None, NOW)
        with tempfile.TemporaryDirectory() as d:
            incoming = os.path.join(d, "incoming")
            os.mkdir(incoming)
            with open(os.path.join(incoming, "social.jsonl"), "w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps({**row, "kind": "social", "private": "隱藏"}) + "\n")
            with patch.object(export, "DATA", os.path.join(d, "data")), patch.object(export, "START", ""):
                self.assertEqual(export.merge(incoming), 2)
                path = os.path.join(d, "data", "social", "2026-12.jsonl")
                with open(path, encoding="utf-8") as f:
                    first = f.read()
                self.assertEqual(export.merge(incoming), 0)
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(f.read(), first)
                self.assertEqual(set(json.loads(first.splitlines()[0])), set(export.FIELDS["social"]))

    def test_apify_collection_and_security(self):
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 0}, "monthlyUsageCycle": {"startAt": today}}})
        tweet = {"id": "123", "text": "  測試  " + "a" * 90, "createdAt": "Sat Dec 12 18:26:32 +0000 2026"}
        calls = []
        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            if url == collect.APIFY_LIMITS:
                return limits
            body = json.loads(kwargs["data"])
            if "start_urls" in body:
                handle = body["start_urls"][0]["url"].rsplit("/", 1)[-1]
            elif "twitterHandles" in body:
                handle = body["twitterHandles"][0]
            else:
                handle = body["searchTerms"][0].split()[0][5:]
            if handle == "poteto":
                raise RuntimeError("secret_token")
            return json.dumps([{"noResults": True}, {"type": "mock_tweet"}, {"isReply": True}, tweet])
        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.dict(os.environ, {"APIFY_TOKEN": " secret_token "}), patch.object(collect, "get", side_effect=fake_get), contextlib.redirect_stdout(io.StringIO()) as output:
            rows, parsed = collect.apify_x(None)
            self.assertEqual(parsed, 2)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["date"], "2026-12-13")
            self.assertEqual(rows[0]["id"], "https://x.com/thsottiaux/status/123")
            self.assertEqual(rows[0]["title"], "測試…")
            self.assertNotIn("secret_token", output.getvalue())
            for url, kwargs in calls:
                self.assertNotIn("secret_token", url)
                self.assertEqual(kwargs["headers"]["Authorization"], "Bearer secret_token")
                self.assertEqual(kwargs["tries"], 1)
                if url == collect.APIFY_ACTOR:
                    self.assertEqual(kwargs["timeout"], 180)
            os.makedirs(os.path.join(d, "social"))
            with open(os.path.join(d, "social", "test.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"handle": "@thsottiaux", "date": "2026-12-15"}) + "\n")
            self.assertEqual(collect.apify_since("thsottiaux"), "2026-12-14")
            self.assertEqual(collect.apify_since("poteto"), "2026-12-10")

    def test_apify_gate_and_token(self):
        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.object(collect, "get") as get, contextlib.redirect_stdout(io.StringIO()):
            with patch.dict(os.environ, {"APIFY_TOKEN": "bad\nsecret"}):
                with self.assertRaises(ValueError) as error:
                    collect.apify_x(None)
                self.assertNotIn("bad", str(error.exception))
            with patch.dict(os.environ, {"APIFY_TOKEN": "valid"}):
                get.return_value = "{}"
                with self.assertRaises(ValueError):
                    collect.apify_x(None)
                self.assertEqual(get.call_count, 1)

    def test_apify_empty_results_and_status_secrecy(self):
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 0}, "monthlyUsageCycle": {"startAt": dt.datetime.now(dt.timezone.utc).date().isoformat()}}})
        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.dict(os.environ, {"APIFY_TOKEN": "secret_token"}), contextlib.redirect_stdout(io.StringIO()) as output:
            with patch.object(collect, "get", side_effect=lambda url, **kwargs: limits if url == collect.APIFY_LIMITS else '[{"noResults": true}, {"isReply": true}]'):
                with self.assertRaises(ValueError):  # since 會重抓最新一則，三帳號全空＝抓取壞了
                    collect.apify_x(None)
            out = os.path.join(d, "out")
            with patch.object(collect, "get", side_effect=RuntimeError("secret_token")), patch.object(sys, "argv", ["collect.py", "--out", out, "--only", "apify_x"]):
                self.assertEqual(collect.main(), 1)
            with open(os.path.join(out, "status.json"), encoding="utf-8") as f:
                self.assertNotIn("secret_token", f.read())
            self.assertNotIn("secret_token", output.getvalue())

    def test_apify_invalid_items_and_empty_results(self):
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 0}, "monthlyUsageCycle": {"startAt": dt.datetime.now(dt.timezone.utc).date().isoformat()}}})
        def fake_get(url, **kwargs):
            return limits if url == collect.APIFY_LIMITS else json.dumps([{"id": "1", "text": "x", "createdAt": "Sat Dec 12 02:26:32 +0000 2026", "url": "https://evil.example/"}])
        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.dict(os.environ, {"APIFY_TOKEN": "valid"}), patch.object(collect, "get", side_effect=fake_get), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):
                collect.apify_x(None)
        self.assertEqual(collect.feed_date("Sat Dec 12 02:26:32 +0000 2026"), "2026-12-12")

    def test_apify_usage_remains_in_status(self):
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 9.5}, "limits": {"maxMonthlyUsageUsd": 5},
                             "monthlyUsageCycle": {"startAt": dt.datetime.now(dt.timezone.utc).date().isoformat(), "endAt": "2027-01-10T00:00:00Z"}}})
        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.dict(os.environ, {"APIFY_TOKEN": "secret_token"}), contextlib.redirect_stdout(io.StringIO()):
            incoming, data = os.path.join(d, "in"), os.path.join(d, "data")
            with patch.object(collect, "get", return_value=limits), patch.object(sys, "argv", ["collect.py", "--out", incoming, "--only", "apify_x"]):
                collect.main()  # 超過預算也要記下用量
            with patch.object(export, "DATA", data):
                export.update_status(incoming)
            with open(os.path.join(data, "status.json"), encoding="utf-8") as f:
                status = json.load(f)
            self.assertEqual(status["apify_x"]["usage"]["used"], 9.5)
            self.assertNotIn("secret_token", json.dumps(status))
            self.assertEqual(check.check(data), [])

    def test_apify_mostly_unreadable_account_fails(self):
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 0}, "monthlyUsageCycle": {"startAt": dt.datetime.now(dt.timezone.utc).date().isoformat()}}})
        good = {"id": "1", "text": "x", "createdAt": "Sat Dec 12 02:26:32 +0000 2026"}
        items = json.dumps([good, {"id": "2"}, {"id": "3"}])
        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.dict(os.environ, {"APIFY_TOKEN": "valid"}), patch.object(collect, "get", side_effect=lambda url, **kw: limits if url == collect.APIFY_LIMITS else items), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):
                collect.apify_x(None)

    def test_apify_fallback_actor(self):
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 0}, "monthlyUsageCycle": {"startAt": today}}})
        tweet = {"id": "456", "text": "fallback ok", "createdAt": "2026-12-12T18:26:32Z",
                 "url": "https://x.com/thsottiaux/status/456"}
        seen = []

        def fake_get(url, **kwargs):
            if url == collect.APIFY_LIMITS:
                return limits
            body = json.loads(kwargs["data"])
            seen.append((url, body))
            if "gentle_cloud~" in url:
                raise urllib.error.HTTPError(url, 400, "Bad Request", None, None)
            return json.dumps([tweet])

        with tempfile.TemporaryDirectory() as d, patch.object(collect, "APIFY_DATA", d), patch.dict(os.environ, {"APIFY_TOKEN": "valid"}), patch.object(collect, "get", side_effect=fake_get), contextlib.redirect_stdout(io.StringIO()) as output:
            rows, parsed = collect.apify_x(None)
            self.assertEqual(parsed, 3)
            self.assertEqual(len(rows), 3)
            self.assertEqual(seen[0][1]["result_count"], "20")
            self.assertIn("feedminer~", seen[1][0])
            self.assertEqual(seen[1][1]["twitterHandles"], ["thsottiaux"])
            self.assertEqual(seen[1][1]["tweetLanguage"], "en")
            self.assertFalse(seen[1][1]["includeReplies"])
            self.assertIn("改試 feedminer", output.getvalue())

    def test_authorization_is_not_forwarded_on_redirect(self):
        seen = []

        def fake_urlopen(req, timeout):
            seen.append(req)
            return io.BytesIO(b"ok")

        with patch.object(collect.urllib.request, "urlopen", fake_urlopen), patch.object(collect, "DELAY", 0):
            collect.get("https://api.apify.com/x", headers={"Authorization": "Bearer t"}, tries=1)
        self.assertEqual(seen[0].unredirected_hdrs.get("Authorization"), "Bearer t")
        self.assertNotIn("Authorization", seen[0].headers)

    def test_svg_path_is_not_read_as_description(self):
        page = fixture("gh_trending.html").replace('aria-label="Sponsor @acme">Sponsor', 'aria-label="Sponsor @acme"><svg><path d="M8 0"></path></svg>Copilot')
        rows, _ = run(page, collect.ghtrending, None)
        self.assertEqual([r["title"] for r in rows], ["acme/agent-kit", "acme/LLM-bench"])

    def test_changed_layout_raises(self):
        cases = (
            (fixture("gh_trending.html").replace("<h2", "<h3").replace("</h2>", "</h3>"), collect.ghtrending, (None,)),
            (fixture("gh_trending.html").replace("<p ", "<div ").replace("</p>", "</div>"), collect.ghtrending, (None,)),
            (fixture("hf_papers.json"), collect.hfpapers, (None,)),  # 每個查詢日都回同一天＝?date= 失效
            (fixture("youtube.html").replace('"contentId"', '"videoId"'), collect.youtube, ("S", "u", NOW)),
            (fixture("youtube.html").replace('"title": {"content"', '"title": {"runs"'), collect.youtube, ("S", "u", NOW)),
            (fixture("aisi.html").replace('href="/blog/', 'href="/research/'), collect.aisi, (None,)),
            (fixture("aisi.html").replace("Dec ", "December "), collect.aisi, (None,)),
            (fixture("bsky.xml").replace("description>", "encoded>"), collect.bluesky, ("S", "u")),
        )
        for i, (page, fn, args) in enumerate(cases):
            with self.subTest(i), self.assertRaises(ValueError):
                run(page, fn, *args)

    def test_youtube_non_text_title_and_premiere(self):
        page = fixture("youtube.html")
        rows, _ = run(page.replace('"content": "今天的影片"', '"content": {"a": 1}'), collect.youtube, "S", "u", NOW)
        self.assertTrue(all(isinstance(r["title"], str) for r in rows))
        for prefix in ("Premiered ", "Streamed live "):
            rows, _ = run(page.replace("5h ago", prefix + "5h ago"), collect.youtube, "S", "u", NOW)
            self.assertIn("今天的影片", [r["title"] for r in rows], prefix)


if __name__ == "__main__":
    unittest.main()
