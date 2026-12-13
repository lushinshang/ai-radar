"""來源改版時要明確失敗，不能靜默回 0 筆。"""
import datetime as dt
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import collect  # noqa: E402


def fixture(name):
    with open(os.path.join(ROOT, "tests", "fixtures", name), encoding="utf-8") as f:
        return f.read()


def run(text, fn, *args):
    with patch.object(collect, "get", return_value=text):
        return fn(*args)


NOW = dt.datetime(2026, 12, 13, 2, 0, tzinfo=collect.TPE)


class Parsers(unittest.TestCase):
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
