"""由 data/ 產生靜態網站到 _site/。資料目錄是空的也能產生。

用法：python3 build.py [--data data] [--out _site] [--repo owner/name]
"""
import argparse
import datetime as dt
import glob
import html
import json
import os
import re
import shutil
from zoneinfo import ZoneInfo

import collect
import rules

ROOT = os.path.dirname(os.path.abspath(__file__))
TPE = ZoneInfo("Asia/Taipei")
HOME_DAYS = 14  # 首頁列出最近幾天；更早的到歷史查詢頁
INCIDENTS = "AI Incident Database"  # 只做週彙整，不混進新聞清單

GROUPS = (("official", "官方與研究"), ("papers", "論文"), ("media", "國際媒體"), ("tw", "臺灣媒體"), ("blog", "部落格與電子報"), ("social", "社群（X、Reddit）"), ("open", "開源專案"), ("safety", "安全與治理"))
_TW, _GL = "臺灣", "國際"
_RSS, _MAP, _WEB = "RSS／Atom", "網站地圖", "解析網頁"
# 來源代號 -> (分類, 地區, 取得方式)。新增來源要登記這張表，測試會比對 collect.SOURCES
SOURCE_INFO = {
    "hfpapers": ("papers", _GL, "JSON API"),
    **{k: ("official", _GL, _RSS) for k in ("openai", "deepmind", "googleai", "gresearch", "msresearch", "nvidia", "huggingface", "awsml")},
    "openai_dev": ("official", _GL, _WEB), "anthropic": ("official", _GL, _WEB),
    **{k: ("media", _GL, _RSS) for k in ("mittr", "techcrunch", "ieee", "techxplore", "verge", "arstechnica", "wired")},
    **{k: ("tw", _TW, _RSS) for k in ("technews", "ithome", "techorange")},
    "cna": ("tw", _TW, _MAP), "isec": ("tw", _TW, _WEB),
    **{k: ("blog", _GL, _RSS) for k in ("simonw", "karpathy", "raschka", "interconnects", "lilian", "hamel", "eugeneyan",
                                        "latentspace", "mollick", "dwarkesh", "importai", "zvi", "aihero", "hn", "bsky_mollick", "bsky_mitchell")},
    "ihower": ("blog", _TW, _RSS), "israynot": ("blog", _TW, _RSS), "bsky_audreyt": ("blog", _TW, _RSS),
    "yt_hungyi": ("blog", _TW, _WEB), "yt_vivian": ("blog", _TW, _WEB),
    "apify_x": ("social", _GL, "Apify"),
    "osint_x": ("social", _GL, "JSON feed"), "osint_reddit": ("social", _GL, "JSON feed"),
    "ghtrending": ("open", _GL, _WEB),
    "aisi": ("safety", _GL, _WEB),
    **{k: ("safety", _GL, _RSS) for k in ("cais", "embracethered", "thn", "unit42", "nist", "owasp_genai", "alignment", "aiid")},
    "trendtw": ("safety", _TW, _RSS),
}
NAMES = {key: name for key, name, _, _ in collect.FEEDS}
NAMES.update({key: name for key, name, _ in collect.BLUESKY})
NAMES.update({key: name for key, name, _ in collect.YOUTUBE})
NAMES.update({"apify_x": "X（Apify）", "osint_x": "X", "osint_reddit": "Reddit", "openai_dev": "OpenAI Developers", "aisi": "UK AI Security Institute", "anthropic": "Anthropic", "technews": "科技新報", "ithome": "iThome",
              "isec": "資安人", "cna": "中央社", "hfpapers": "HF Daily Papers", "ghtrending": "GitHub Trending"})
ALIASES = {"科技新報 AI": "technews"}  # 同一個收集器產出的另一個顯示名稱
ALIASES.update({f"X（@{h}）": "osint_x" for h in collect.X_HANDLES})
ALIASES.update({f"X（@{h}）": "apify_x" for h in collect.APIFY_HANDLES})
ALIASES.update({f"Reddit r/{s}": "osint_reddit" for s in ("LocalLLaMA", "MachineLearning")})
KEY_OF = {**{name: key for key, name in NAMES.items()}, **ALIASES}


def esc(s):
    return html.escape(str(s), quote=True)


def load(data):
    rows = []
    for path in sorted(p for kind in ("news", "papers", "social") for p in glob.glob(os.path.join(data, kind, "*.jsonl"))):
        with open(path, encoding="utf-8") as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return sorted(rows, key=lambda r: (r["date"], r.get("seen", ""), r["id"]), reverse=True)


def info(source):
    return SOURCE_INFO.get(KEY_OF.get(source), ("media", _GL, _RSS))


def tags_of(title, source=""):
    defaults = {"HF Daily Papers": "research", "GitHub Trending": "open"}
    return [key for key, _, rx in rules.TAGS
            if rx.search(title) or (key in ("org", "kol") and rx.search(source)) or defaults.get(source) == key]


def md(date):
    return f"{int(date[5:7])}/{int(date[8:10])}"


def group_of(r):
    if r["source"] == INCIDENTS:
        return "incidents"
    return "social" if "handle" in r else info(r["source"])[0]


def timeline_html(rows, today):
    groups = (("today", "今天"), ("yesterday", "昨天"), ("earlier", "更早"))
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    buckets = {key: [] for key, _ in groups}
    for r in rows:
        key = "today" if r["date"] == today.isoformat() else "yesterday" if r["date"] == yesterday else "earlier"
        buckets[key].append(r)
    return "".join(f'<section class="timeline" data-period="{key}"><h2>{label}</h2><div class="cards">'
                   + "".join(map(card, buckets[key])) + '</div><button class="show-all" type="button" hidden></button></section>'
                   for key, label in groups if buckets[key])


def range_label(rows, today):
    if rows:
        earliest = min(dt.date.fromisoformat(r["date"]) for r in rows)
        if (today - earliest).days < HOME_DAYS:
            return earliest.strftime("%m/%d 起")
    return f"近 {HOME_DAYS} 天"


def card(r):
    tag_keys = tags_of(r["title"], r["source"])
    labels = {key: label for key, label, _ in rules.TAGS}
    badges = "".join(f'<span class="card-tag">{esc(labels[key])}</span>' for key in tag_keys[:2])
    return (f'<article class="card" data-d="{esc(r["date"])}" data-r="{"tw" if info(r["source"])[1] == _TW else "intl"}"'
            f' data-g="{group_of(r)}" data-t="{" ".join(tag_keys)}" data-seen="{esc(r.get("seen", ""))}">'
            f'<p class="meta"><span class="src">{esc(r["source"])}</span><time datetime="{esc(r["date"])}">{md(r["date"])}</time></p>'
            f'<a class="title" href="{esc(r["url"])}" target="_blank" rel="noopener noreferrer">{esc(r["title"])}<span class="ext" aria-hidden="true">↗</span></a>'
            f'<div class="card-tags">{badges}</div></article>')


def day_html(rows):
    """依日期收合，新到舊。"""
    days = {}
    for r in rows:
        days.setdefault(r["date"], []).append(r)
    return "".join(
        f'<details class="day"><summary><span>{md(d)}</span><span class="n">{len(v)}</span></summary>'
        f'<div class="cards">{"".join(map(card, v))}</div></details>'
        for d, v in sorted(days.items(), reverse=True))


def cards_html(rows):
    return f'<div class="cards">{"".join(map(card, rows))}</div>' if rows else ""


def people_html(rows):
    """依 handle 收合（最近有貼文的排前面），轉推另外收在該人底下。rows 須已由新到舊排好。"""
    people = {}
    for r in rows:
        people.setdefault(r["handle"], []).append(r)
    out = []
    for handle, mine in people.items():
        own = [r for r in mine if not r["title"].startswith("RT @")]
        rts = [r for r in mine if r["title"].startswith("RT @")]
        sub = (f'<details class="day"><summary><span>轉推</span><span class="n">{len(rts)}</span></summary>'
               f'{cards_html(rts)}</details>') if rts else ""
        out.append(f'<details class="day"><summary><span>{esc(handle)}</span><span class="n">{len(mine)}</span></summary>'
                   f'{cards_html(own)}{sub}</details>')
    return "".join(out)


def group_html(rows):
    """分類 -> 日期兩層收合；社群是分類 -> 人（-> 轉推）。"""
    out = []
    for key, label in GROUPS:
        # 有 handle 的就是社群貼文：Reddit 的 source 名稱來自 feed，不一定登記過
        mine = [r for r in rows if ("social" if "handle" in r else info(r["source"])[0]) == key]
        if not mine:
            continue
        inner = people_html(mine) if key == "social" else day_html(mine)
        out.append(f'<details class="group" id="g-{key}"><summary><h2>{label}</h2><span class="n">{len(mine)}</span></summary>{inner}</details>')
    return "".join(out) or '<p class="empty">目前沒有資料。</p>'


def incidents_html(rows):
    """AI Incident Database 依週（週一起算）彙整。"""
    weeks = {}
    for r in rows:
        d = dt.date.fromisoformat(r["date"])
        weeks.setdefault((d - dt.timedelta(days=d.weekday())).isoformat(), []).append(r)
    if not weeks:
        return ""
    inner = "".join(
        f'<details class="day"><summary><span>{md(w)} 起的一週</span><span class="n">{len(v)}</span></summary>'
        f'<div class="cards">{"".join(map(card, v))}</div></details>'
        for w, v in sorted(weeks.items(), reverse=True))
    return f'<details class="group" id="g-incidents"><summary><h2>AI 事件週彙整</h2><span class="n">{len(rows)}</span></summary>{inner}</details>'


def tag_parts(rows):
    """無 JavaScript 時以 :target 提供單一標籤篩選。"""
    anchors, chips, css = [], [], []
    for key, label, _ in rules.TAGS:
        n = sum(key in tags_of(r["title"], r["source"]) for r in rows)
        if not n:
            continue
        anchors.append(f'<span class="anchor" id="tag-{key}"></span>')
        chips.append(f'<a class="chip" href="#tag-{key}" data-tag="{key}" aria-label="{label}，{n} 則"><span class="check" aria-hidden="true">✓</span>{label}<span class="n">{n}</span></a>')
        css.append(f'html:not(.js) #tag-{key}:target ~ .page .card:not([data-t~="{key}"]){{display:none}}'
                   f'html:not(.js) #tag-{key}:target ~ .page .chip[href="#tag-{key}"]{{border-color:var(--active);background:var(--pill)}}'
                   f'html:not(.js) #tag-{key}:target ~ .page .timeline:not(:has(.card[data-t~="{key}"])){{display:none}}')
    return "".join(anchors), "".join(chips), "".join(css)


def schedule_times(workflow_text):
    """update.yml 的每日 cron（UTC）→ 臺北時間清單。有看不懂的 cron 寫法就丟例外，避免說明頁漏列。"""
    out = []
    for line in re.findall(r"cron:\s*'([^']+)'", workflow_text):
        m = re.fullmatch(r"(\d+) (\d+) \* \* \*", line)
        if not m:
            raise ValueError(f"看不懂的 cron：{line}")
        out.append(f"{(int(m[2]) + 8) % 24:02d}:{int(m[1]):02d}")
    return sorted(out)


def source_rows(data_dir, rows):
    """說明頁的來源清單：清單以 collect.SOURCES 為準，健康狀態取自 status.json，最新一則取自資料。"""
    try:
        with open(os.path.join(data_dir, "status.json"), encoding="utf-8") as f:
            status = json.load(f)
    except FileNotFoundError:
        status = {}
    latest = {}
    for r in rows:
        key = KEY_OF.get(r["source"])
        latest[key] = max(latest.get(key, ""), r["date"])
    out = []
    for key in collect.SOURCES:
        group, region, method = SOURCE_INFO[key]
        s = status.get(key, {})
        health = "尚未收集" if not s else "本次失敗" if not s["ok"] else "筆數異常" if s.get("low") else "正常"
        out.append((NAMES[key], dict(GROUPS)[group], region, method, health, s.get("last_ok", ""), latest.get(key, "")))
    return out



def usage_html(data_dir):
    """說明頁的 Apify 餘額與用量；還沒查到過就不顯示。"""
    try:
        with open(os.path.join(data_dir, "status.json"), encoding="utf-8") as f:
            u = json.load(f)["apify_x"]["usage"]
        used = float(u["used"])
        if isinstance(u.get("limit"), (int, float)):
            limit = float(u["limit"])
            balance = f"剩餘 <strong>US${max(0.0, limit - used):.3f}</strong>（已用 US${used:.3f}／每月額度 US${limit:.2f}）"
        else:
            balance = f"本期已用 US${used:.3f}"
        return (f"<h2>Apify 餘額</h2><p>{balance}；目前累積上限 US${float(u['cap']):.2f}"
                f"（週期開始起每天 US$0.16，超過就暫停抓取）。週期 {esc(u['start'])} 至 {esc(u['end'])}，查詢時間 {esc(u['at'])}（臺北）。</p>")
    except (FileNotFoundError, KeyError, TypeError, ValueError):
        return ""


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def fill(template, values):
    """一次替換完所有 {{名稱}}，標題裡剛好出現同樣字串也不會被二次替換。"""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], template)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.path.join(ROOT, "data"))
    ap.add_argument("--out", default=os.path.join(ROOT, "_site"))
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    a = ap.parse_args()
    now = dt.datetime.now(TPE)
    today = now.date()
    since = (today - dt.timedelta(days=HOME_DAYS - 1)).isoformat()
    rows = load(a.data)
    home = [r for r in rows if since <= r["date"] <= today.isoformat()]
    news = [r for r in home if r["source"] != INCIDENTS]
    anchors, chips, tag_css = tag_parts(news)
    times = schedule_times(read(".github", "workflows", "update.yml"))
    repo = a.repo
    takedown = (f'內容有誤或需要下架，請<a href="https://github.com/{esc(repo)}/issues">開 GitHub issue</a>，7 天內處理。'
                if repo else "內容有誤或需要下架，請聯絡維護者，7 天內處理。")
    common = {"STYLE": read("templates", "style.css"), "BUILT": now.strftime("%Y-%m-%d %H:%M"),
              "BUILT_ISO": now.isoformat(timespec="minutes"), "TAKEDOWN": takedown}
    pages = {
        "index.html": {
            "TAG_CSS": tag_css, "ANCHORS": anchors, "CHIPS": chips,
            "TOTAL": str(len(news)), "TODAY": str(sum(r["date"] == today.isoformat() for r in news)),
            "SOURCES": str(len(collect.SOURCES)), "RANGE": range_label(news, today),
            "GROUPNAV": "".join(f'<button type="button" data-group="{k}" aria-pressed="false">{v}</button>' for k, v in (*GROUPS, ("incidents", "AI 事件週彙整"))),
            "TIMELINE": timeline_html(home, today),
        },
        "history.html": {
            "GROUPNAV": "".join(f'<button type="button" data-group="{k}" aria-pressed="false">{v}</button>' for k, v in (*GROUPS, ("incidents", "AI 事件週彙整"))),
            "SOURCE_MAP": json.dumps({name: [info(name)[0], "tw" if info(name)[1] == _TW else "intl"] for name in KEY_OF}, ensure_ascii=True).replace("<", "\\u003c"),
        },
        "docs.html": {
            "USAGE": usage_html(a.data),
            "TIMES": "、".join(times), "COUNT": str(len(collect.SOURCES)),
            "ROWS": "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>" for row in source_rows(a.data, rows)),
            "RULES": (f'<a href="https://github.com/{esc(repo)}/blob/main/rules.py">rules.py</a>' if repo else "rules.py"),
        },
    }
    shutil.rmtree(a.out, ignore_errors=True)
    os.makedirs(a.out)
    for name, values in pages.items():
        with open(os.path.join(a.out, name), "w", encoding="utf-8") as f:
            f.write(fill(read("templates", name), {**common, **values}))
    if os.path.isdir(a.data):  # 歷史查詢頁依月份讀取
        shutil.copytree(a.data, os.path.join(a.out, "data"))
    if os.path.isdir(os.path.join(ROOT, "docs")):
        shutil.copytree(os.path.join(ROOT, "docs"), os.path.join(a.out, "docs"))
    print(f"首頁 {len(home)} 則，全部 {len(rows)} 則")


if __name__ == "__main__":
    main()
