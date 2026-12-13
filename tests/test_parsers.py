"""來源改版時要明確失敗，不能靜默回 0 筆。"""
import datetime as dt
import json
import tempfile
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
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
    def test_osint_sources(self):
        data = json.loads(fixture("osint_feed.json"))
        data["items"][2]["source_metadata"]["handle"] = "andrewyng"
        rows, parsed = run(json.dumps(data), collect.osint_x, None, NOW)
        self.assertEqual(parsed, 5)
        self.assertEqual({r["handle"] for r in rows}, {"@karpathy", "@hwchase17", "@AndrewYNg", "@soumithchintala", "@DrJimFan"})
        self.assertTrue(any(r["title"].startswith("RT @someone:") for r in rows))
        title = " ".join(data["items"][0]["summary"]["original"].split())
        self.assertEqual(rows[0]["title"], title[:80] + "…")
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
