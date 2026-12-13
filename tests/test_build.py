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
        self.assertNotIn("marcus", collect.SOURCES)
        self.assertNotIn("marcus", build.SOURCE_INFO)
        self.assertEqual(build.info("科技新報"), build.info("科技新報 AI"))
        self.assertEqual(build.info("科技新報 AI"), build.SOURCE_INFO["technews"])
        self.assertEqual(build.info("GitHub Trending"), ("open", "國際", "解析網頁"))
        self.assertEqual(build.info("UK AI Security Institute"), ("safety", "國際", "解析網頁"))
        self.assertEqual(build.info("李宏毅（YouTube）"), ("blog", "臺灣", "解析網頁"))
        self.assertEqual(build.info("陳縕儂（YouTube）"), ("blog", "臺灣", "解析網頁"))
        self.assertEqual(build.GROUPS[build.GROUPS.index(("blog", "部落格與電子報")) + 1], ("social", "社群（X、Reddit）"))

    def test_social_registration(self):
        for handle in collect.X_HANDLES:
            self.assertEqual(build.KEY_OF[f"X（@{handle}）"], "osint_x")
        for subreddit in ("LocalLLaMA", "MachineLearning"):
            self.assertEqual(build.KEY_OF[f"Reddit r/{subreddit}"], "osint_reddit")
        self.assertIn('data-group="social"', built([])("index.html"))
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "social"))
            with open(os.path.join(d, "social", "2026-12.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps(NEWS) + "\n")
            self.assertEqual(build.load(d), [NEWS])

    def test_timeline_groups_and_social_classification(self):
        yesterday = (build.dt.date.fromisoformat(TODAY) - build.dt.timedelta(days=1)).isoformat()
        page = built([{"kind": "social", "source": "Reddit r/NewSub", "handle": "r/NewSub", "title": "ZZSOCIAL"},
                      {"title": "ZZOLD", "date": yesterday, "source": "OpenAI"}])("index.html")
        self.assertIn('data-period="today"', page)
        self.assertIn('data-period="yesterday"', page)
        self.assertNotIn('data-period="earlier"', page)
        self.assertIn('data-g="social"', page)
        self.assertNotIn('<details class="group"', page)
        for key, label in (*build.GROUPS, ("incidents", "AI 事件週彙整")):
            self.assertIn(f'data-group="{key}" aria-pressed="false">{label}', page)

    def test_card_badges_and_external_link(self):
        card = build.card({**NEWS, "date": TODAY, "title": "Claude Agent security 開源"})
        self.assertIn('<div class="card-tags"><span class="card-tag">模型</span><span class="card-tag">Agent</span></div>', card)
        self.assertIn('data-t="model agent security open"', card)
        self.assertIn('data-seen="2026-01-01 10:00"', build.card({**NEWS, "date": TODAY, "seen": "2026-01-01 10:00"}))
        self.assertIn('data-seen=""', build.card({**NEWS, "date": TODAY, "seen": ""}))
        self.assertIn('data-seen="&quot;&lt;"', build.card({**NEWS, "date": TODAY, "seen": '"<'}))
        self.assertIn('<span class="ext" aria-hidden="true">↗</span>', card)
        self.assertNotIn('<span class="card-tag">資安與安全</span>', card)
        self.assertIn('<div class="card-tags"></div>', build.card({**NEWS, "date": TODAY, "title": "普通標題"}))

    def test_tag_defaults_and_extended_rules(self):
        self.assertIn("research", build.tags_of("A new approach", "HF Daily Papers"))
        self.assertIn("open", build.tags_of("A new approach", "GitHub Trending"))
        for title, expected in (("LLM fine-tuning", "model"), ("Claude Code", "agent"),
                                ("power grid", "chip"), ("copyright trial", "policy"),
                                ("SynthID risk", "security"), ("SageMaker SDK", "dev"),
                                ("Video transcription", "media"), ("OpenAI", "org"),
                                ("Andrew Ng", "kol")):
            with self.subTest(title=title):
                self.assertIn(expected, build.tags_of(title))
        self.assertIn("org", build.tags_of("ordinary title", "OpenAI"))
        self.assertIn("kol", build.tags_of("ordinary title", "李宏毅（YouTube）"))
        card = build.card({**NEWS, "source": "GitHub Trending", "title": "Codex Video"})
        self.assertIn('data-t="agent open dev media"', card)
        self.assertEqual(card.count('class="card-tag"'), 2)

    def test_home_select_controls(self):
        page = built([{"title": "Codex", "source": "GitHub Trending"}])("index.html")
        for fragment in ('id="sourceSelect" aria-label="篩選來源"',
                         'id="tagSelect" aria-label="篩選主題標籤"',
                         '全部來源', '全部主題', 'optgroup',
                         'params.get("src")', 'params.get("tag")',
                         "window.addEventListener('popstate'", 'html.js .chips{display:none}'):
            self.assertIn(fragment, page)
        self.assertIn('data-tag="dev"', page)
        self.assertIn('function tagOptions(word)', page)
        self.assertNotIn('expandedSources.add(key); expanded.add(section)', page)

    def test_total_and_today_exclude_incidents(self):
        page = built([{"title": "AI news", "source": "OpenAI"},
                      {"title": "Incident 1", "source": build.INCIDENTS}])("index.html")
        self.assertIn('<button type="button" id="today" aria-pressed="false"><span>今日</span><strong>1</strong></button>', page)
        self.assertIn('<strong>1</strong></div>', page)

    def test_docs_shows_apify_balance_when_present(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
                json.dump({"apify_x": {"usage": {"used": 0.25, "limit": 5, "cap": 0.48, "start": "2026-12-11", "end": "2027-01-10", "at": "2026-12-13 23:57"}}}, f)
            html = build.usage_html(d)
            self.assertIn("<h2>Apify 餘額</h2>", html)
            self.assertIn("剩餘 <strong>US$4.750</strong>（已用 US$0.250／每月額度 US$5.00）", html)

    def test_date_range_label(self):
        today = build.dt.date.fromisoformat(TODAY)
        self.assertEqual(build.range_label([{"date": TODAY}], today), today.strftime("%m/%d 起"))
        older = (today - build.dt.timedelta(days=14)).isoformat()
        self.assertEqual(build.range_label([{"date": older}], today), "近 14 天")

    def test_schedule_times_from_cron(self):
        self.assertEqual(build.schedule_times("- cron: '0 23 * * *' # x\n- cron: '30 3 * * *'"), ["07:00", "11:30"])
        self.assertRaises(ValueError, build.schedule_times, "- cron: '*/5 * * * *'")

    def test_empty_data_builds_all_pages(self):
        page = built([])
        self.assertIn("目前沒有符合條件的消息", page("index.html"))
        self.assertIn("07:00、11:00、15:00、19:00", page("docs.html"))
        self.assertIn('href="https://github.com/a/b/issues"', page("docs.html"))
        for name in ("index.html", "history.html", "docs.html"):
            self.assertNotIn("{{", page(name), name)
            self.assertIsNone(rules.LEAK.search(page(name)), name)

    def test_history_controls_and_source_classification(self):
        page = built([])("history.html")
        for fragment in ('href="#results"', 'id="skeleton"', 'prefers-reduced-motion:reduce',
                         'data-group="social"', 'data-region="tw"', 'id="q-clear"',
                         'id="clear"', 'new URLSearchParams', '"OpenAI": ["official", "intl"]',
                         '"iThome": ["tw", "tw"]', "'news', 'papers', 'social'", "a.title:visited"):
            self.assertIn(fragment, page)

    def test_title_is_escaped_and_not_expanded(self):
        page = built([{"title": 'AI <img src=x onerror=alert(1)> {{BUILT}} "q"'}])("index.html")
        self.assertNotIn("<img", page)
        self.assertIn("{{BUILT}}", page)

    def test_incidents_and_tags_filter_without_js(self):
        page = built([{"title": "ZZINCIDENT", "source": build.INCIDENTS}, {"title": "ZZNEWS 開源 Agent", "source": "OpenAI"}])("index.html")
        self.assertIn('data-g="incidents"', page)
        self.assertIn('data-g="official"', page)
        self.assertIn('#tag-agent:target ~ .page .card:not([data-t~="agent"])', page)
        self.assertIn('id="tag-open"', page)
        self.assertNotIn('id="fold"', page)
        self.assertIn("c.dataset.g !== 'incidents'", page)
        self.assertIn('role="group" aria-label="分類"', page)
        self.assertIn('id="count" aria-live="polite"', page)
        self.assertIn('id="clear"', page)
        self.assertNotIn("Apify 用量", built([])("docs.html"))


if __name__ == "__main__":
    unittest.main()
