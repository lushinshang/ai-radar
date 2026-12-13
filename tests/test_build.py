import os
import json
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import build  # noqa: E402
import collect  # noqa: E402
import rules  # noqa: E402
from test_pipeline import NEWS, put, read, run, sandbox  # noqa: E402

TODAY = build.dt.datetime.now(build.TPE).date().isoformat()


def built(rows):
    d = sandbox()
    for name in ("templates", ".github"):
        build.shutil.copytree(os.path.join(ROOT, name), os.path.join(d, name))
    build.shutil.copy(os.path.join(ROOT, "build.py"), d)
    if rows:
        put(d, [{**NEWS, "date": TODAY, "id": f"https://a/{i}", "url": f"https://a/{i}", **r} for i, r in enumerate(rows)])
        assert run(d, "export.py", "incoming").returncode == 0
    r = run(d, "build.py", "--repo", "a/b")
    assert r.returncode == 0, r.stderr
    return lambda name: read(os.path.join(d, "_site", name))


class Build(unittest.TestCase):
    def test_load_includes_papers_and_registers_group(self):
        with tempfile.TemporaryDirectory() as d:
            for kind, source in (("news", "OpenAI"), ("papers", "HF Daily Papers")):
                os.mkdir(os.path.join(d, kind))
                with open(os.path.join(d, kind, "2020-01.jsonl"), "w", encoding="utf-8") as f:
                    f.write(json.dumps({**NEWS, "date": "2020-01-01", "source": source}) + "\n")
            rows = build.load(d)
            self.assertEqual({r["source"] for r in rows}, {"OpenAI", "HF Daily Papers"})
            self.assertIn('id="g-papers"', build.group_html(rows))
            self.assertEqual(build.info("HF Daily Papers"), ("papers", "國際", "JSON API"))

    def test_every_source_is_registered(self):
        self.assertEqual(set(collect.SOURCES), set(build.SOURCE_INFO))
        self.assertEqual(set(collect.SOURCES), set(build.NAMES))
        self.assertEqual(build.info("GitHub Trending"), ("open", "國際", "解析網頁"))
        self.assertEqual(build.info("UK AI Security Institute"), ("safety", "國際", "解析網頁"))
        self.assertEqual(build.info("李宏毅（YouTube）"), ("blog", "臺灣", "解析網頁"))
        self.assertEqual(build.info("陳縕儂（YouTube）"), ("blog", "臺灣", "解析網頁"))
        self.assertEqual(build.GROUPS[build.GROUPS.index(("blog", "部落格與社群")) + 1], ("social", "社群"))

    def test_social_registration(self):
        for handle in collect.X_HANDLES:
            self.assertEqual(build.KEY_OF[f"X（@{handle}）"], "osint_x")
        for subreddit in ("LocalLLaMA", "MachineLearning"):
            self.assertEqual(build.KEY_OF[f"Reddit r/{subreddit}"], "osint_reddit")
        self.assertIn('href="#g-social"', built([])("index.html"))
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "social"))
            with open(os.path.join(d, "social", "2026-12.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps(NEWS) + "\n")
            self.assertEqual(build.load(d), [NEWS])

    def test_social_is_grouped_by_person_with_retweets_folded(self):
        older = (build.dt.date.fromisoformat(TODAY) - build.dt.timedelta(days=1)).isoformat()
        x = {"kind": "social", "source": "X（@karpathy）", "handle": "@karpathy"}
        page = built([{**x, "title": "ZZOLD", "date": older}, {**x, "title": "RT @a: ZZRT"}, {**x, "title": "ZZNEW"},
                      {"kind": "social", "source": "Reddit r/NewSub", "handle": "r/NewSub", "title": "RT @b: ZZONLYRT"},
                      {"title": "ZZNEWS", "source": "OpenAI"}])
        index = page("index.html")
        social = index.split('id="g-social"')[1].split("</main>")[0]
        self.assertNotIn("ZZNEWS", social)
        karpathy = social.split("<span>@karpathy</span>")[1].split("<span>r/NewSub</span>")[0]
        self.assertTrue(karpathy.startswith('<span class="n">3</span>'))
        own, rts = karpathy.split("<span>轉推</span>")
        self.assertLess(own.index("ZZNEW"), own.index("ZZOLD"))
        self.assertNotIn("ZZRT", own)
        self.assertIn("ZZRT", rts)
        self.assertIn('<span>r/NewSub</span><span class="n">1</span></summary><details class="day">', social)
        self.assertNotIn(" open", social.split("<article")[0])
        self.assertIn(f"<span>{build.md(TODAY)}</span>", index.split('id="g-official"')[1].split('id="g-social"')[0])
        # apply() 會更新每個 summary 的 .n，少一個就整段 JS 中斷
        summaries = build.re.findall(r"<summary>.*?</summary>", index)
        self.assertTrue(summaries and all('class="n"' in s for s in summaries))
        self.assertIn("'social'", page("history.html"))

    def test_schedule_times_from_cron(self):
        self.assertEqual(build.schedule_times("- cron: '0 23 * * *' # x\n- cron: '30 3 * * *'"), ["07:00", "11:30"])
        self.assertRaises(ValueError, build.schedule_times, "- cron: '*/5 * * * *'")

    def test_empty_data_builds_all_pages(self):
        page = built([])
        self.assertIn("目前沒有資料", page("index.html"))
        self.assertIn("07:00、11:00、15:00、19:00", page("docs.html"))
        self.assertIn('href="https://github.com/a/b/issues"', page("docs.html"))
        for name in ("index.html", "history.html", "docs.html"):
            self.assertNotIn("{{", page(name), name)
            self.assertIsNone(rules.LEAK.search(page(name)), name)

    def test_title_is_escaped_and_not_expanded(self):
        page = built([{"title": 'AI <img src=x onerror=alert(1)> {{BUILT}} "q"'}])("index.html")
        self.assertNotIn("<img", page)
        self.assertIn("{{BUILT}}", page)

    def test_incidents_are_weekly_and_tags_filter_without_js(self):
        page = built([{"title": "ZZINCIDENT", "source": build.INCIDENTS}, {"title": "ZZNEWS 開源 Agent", "source": "OpenAI"}])("index.html")
        news, weekly = page.split('id="g-incidents"')
        self.assertIn("ZZNEWS", news)
        self.assertNotIn("ZZINCIDENT", news)
        self.assertIn("ZZINCIDENT", weekly)
        self.assertIn('#tag-agent:target ~ .page .card:not([data-t~="agent"])', page)
        self.assertIn('id="tag-open"', page)
        self.assertNotIn('id="tag-chip"', page)


if __name__ == "__main__":
    unittest.main()
