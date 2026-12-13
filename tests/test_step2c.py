import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import collect
import export
import rules


class CleaningTests(unittest.TestCase):
    def test_social_title(self):
        self.assertEqual(collect.social_title("  Look  https://t.co/abc  through http://t.co/xyz today "), "Look through today")
        self.assertEqual(collect.social_title("Look through interesting content", 16), "Look through…")
        self.assertEqual(collect.social_title("中文標題沒有空格的內容", 5), "中文標題沒…")

    def test_url_cleanup(self):
        self.assertEqual(rules.clean_url("https://e.test/?utm_source=x&v=a%2Fb&UTM_medium=y&id=2#part"),
                         "https://e.test/?v=a%2Fb&id=2#part")
        self.assertEqual(collect.rec("s", "2026-12-12", "t", "https://e.test/?utm_campaign=x")["id"], "https://e.test/")
        self.assertEqual(rules.clean_url("https://e.test/?channel_id=abc&utm_x=z"), "https://e.test/?channel_id=abc")

    def test_existing_tracking_id_deduplicates(self):
        with tempfile.TemporaryDirectory() as d:
            data, incoming = os.path.join(d, "data"), os.path.join(d, "in")
            os.makedirs(os.path.join(data, "news"))
            os.mkdir(incoming)
            old_url = "https://e.test/article?id=42&utm_source=old"
            row = {"id": old_url, "url": old_url, "date": "2026-12-12", "source": "s", "title": "old"}
            path = os.path.join(data, "news", "2026-12.jsonl")
            with open(path, "w") as f:
                f.write(json.dumps(row) + "\n")
            with open(os.path.join(incoming, "news.jsonl"), "w") as f:
                f.write(json.dumps({**row, "id": "https://e.test/article?id=42&utm_medium=new", "url": "https://e.test/article?id=42&utm_medium=new", "title": "new", "kind": "news"}) + "\n")
            with patch.object(export, "DATA", data), patch.object(export, "START", ""):
                self.assertEqual(export.merge(incoming), 0)
            with open(path) as f:
                rows = [json.loads(line) for line in f]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], old_url)
            self.assertEqual(rows[0]["title"], "new")

    def test_general_news_filter(self):
        titles = ["Gemini 太陽黑子相撞累積磁能", "AI 模型預測太陽黑子活動", "Gemini 推出新的 AI 模型", "輝達股價上漲"]
        xml = "".join(f"<url><loc>https://e.test/{i}</loc><news:title>{t}</news:title><news:publication_date>2026-12-12</news:publication_date></url>" for i, t in enumerate(titles))
        with patch.object(collect, "get", return_value=xml):
            rows, total = collect.sitemap("中央社", "url")
        self.assertEqual(total, 4)
        self.assertEqual([r["title"] for r in rows], titles[1:3])
        today = dt.datetime.now(collect.TPE).strftime("%a, %d %b %Y %H:%M:%S %z")
        feed = "".join(f"<item><link>https://e.test/{i}</link><title>{t}</title><pubDate>{today}</pubDate></item>" for i, t in enumerate(titles[:3]))
        with patch.object(collect, "get", return_value=feed):
            rows, _ = collect.feed("general", "url", rules.AI)
        self.assertEqual([r["title"] for r in rows], titles[1:3])
