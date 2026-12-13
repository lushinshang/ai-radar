"""把 collect.py 的輸出併進公開資料：data/news/<YYYY-MM>.jsonl，只留白名單欄位。

同一個 id 全站只留一筆；保留最早的日期與首次收錄時間。
沒再出現的舊資料不刪除；某來源本次失敗就沿用舊資料。同一輸入跑兩次，月檔內容相同。

用法：python3 export.py incoming
"""
import datetime as dt
import glob
import json
import os
import re
import sys
import urllib.parse
from zoneinfo import ZoneInfo

import rules

BASE = ("id", "date", "source", "title", "url")
FIELDS = {"news": BASE + ("seen",), "papers": BASE + ("seen", "upvotes"), "social": BASE + ("seen", "handle")}
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DATE = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)
LOW_RATIO = 0.3
# 起收日（臺北）：更早的一律不收。測試用 RADAR_START="" 關掉
START = os.environ.get("RADAR_START", "2026-12-11")
DAILY_CAP = {"中央社": 3, "科技新報 AI": 10}  # 每個來源每天最多收幾則
TECHNEWS_PATH = re.compile(r"/(\d{4}/\d{2}/\d{2}/[^/]+)/?", re.ASCII)
TECHNEWS_HOSTS = {"technews.tw", "finance.technews.tw"}
TECHNEWS_SOURCES = {"科技新報", "科技新報 AI"}


# 轉貼／彙整型來源：連到別人的原文，同一網址時不能蓋掉原出處
AGGREGATORS = {"Hacker News", "AI Incident Database"}


def news_key(row):
    """計算新聞在記憶體中的去重鍵；公開資料的 id 與 url 維持實際收錄網址。"""
    u = urllib.parse.urlparse(rules.clean_url(row["url"]))
    if (row["source"] in TECHNEWS_SOURCES and u.scheme in ("http", "https") and u.netloc in TECHNEWS_HOSTS
            and not u.query and not u.fragment):
        m = TECHNEWS_PATH.fullmatch(u.path)
        if m:
            return ("technews", m.group(1), row["date"], row["title"])
    return ("id", id_key(row["id"]))


def id_key(ident):
    try:
        return rules.clean_url(ident) if ident.startswith(("http://", "https://")) else ident
    except ValueError:
        return ident


def valid_date(s):
    """YYYY-MM-DD 而且是真的存在的日期。"""
    if not DATE.fullmatch(s):
        return False
    try:
        dt.date.fromisoformat(s)
    except ValueError:
        return False
    return True


def valid_url(s):
    """http／https 且解析得出主機；畸形網址只丟那一筆，不能讓整次匯出中止。"""
    try:
        u = urllib.parse.urlparse(s)
    except ValueError:
        return False
    return s.startswith(("https://", "http://")) and bool(u.netloc) and len(s) <= 600


def load(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def dump(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)
    os.replace(path + ".tmp", path)


def put(rows, ids, row):
    """寫入或更新一筆。

    同一網址或同篇新聞（科技新報同路徑）不會「變新」：保留較早日期與最早首次收錄時間。
    """
    k = ids.get(id_key(row["id"])) or news_key(row)  # 同一 id 改了標題或日期也只留一筆
    old = rows.get(k)
    if old:
        merged = {**row, "id": old["id"], "url": old["url"], "date": min(old["date"], row["date"])}
        if {old["source"], row["source"]} <= TECHNEWS_SOURCES:
            if "科技新報 AI" in (old["source"], row["source"]):
                merged["source"] = "科技新報 AI"
        elif old["source"] != row["source"] and not (old["source"] in AGGREGATORS and row["source"] not in AGGREGATORS):
            merged.update(source=old["source"], title=old["title"])  # 來源與標題以先收到的原出處為準
        if "seen" in old and "seen" in row:
            merged["seen"] = min(old["seen"], row["seen"])
        elif "seen" in old:
            merged["seen"] = old["seen"]
        else:
            merged.pop("seen", None)
        row = merged
    rows[k] = row
    ids[id_key(row["id"])] = k


def capped(rows):
    """超過每日上限的依首次收錄時間、id 淘汰。要在合併之後做，日期或來源被改過的舊列才算得到。"""
    count, out = {}, {}
    for k, r in sorted(rows.items(), key=lambda x: (x[1].get("seen", ""), x[1]["id"])):
        day = (r["source"], r["date"])
        count[day] = count.get(day, 0) + 1
        if count[day] <= DAILY_CAP.get(r["source"], float("inf")):
            out[k] = r
    return out


def merge(incoming):
    fresh = {kind: {} for kind in FIELDS}
    ids = {kind: {} for kind in FIELDS}
    latest = (dt.datetime.now(ZoneInfo("Asia/Taipei")).date() + dt.timedelta(days=1)).isoformat()  # 更晚的是來源寫錯
    for path in sorted(glob.glob(os.path.join(incoming, "*.jsonl"))):
        for r in load(path):
            row = {k: r[k] for k in FIELDS[r["kind"]] if k in r}
            row["title"] = " ".join(row["title"].split())[:300]
            # 日期會拿來組檔名、網址會放進頁面：外部來源給的值，格式不符就丟掉
            values = [v for k, v in row.items() if k not in ("id", "url")]
            if (not valid_date(str(row["date"])) or not valid_url(str(row["url"]))
                    or any(isinstance(x, str) and len(x) > 300 for x in values)
                    or rules.LEAK.search(json.dumps(row, ensure_ascii=False))):
                print(f"[warn] 丟掉格式不符的一筆：{r['source']} date={str(row['date'])[:20]!r}")
                continue
            if row["date"] < START or row["date"] > latest:
                continue
            original = row["url"]
            row["url"] = rules.clean_url(original)
            if row["id"] == original:
                row["id"] = row["url"]
            put(fresh[r["kind"]], ids[r["kind"]], row)
    return sum(store(rows, kind) for kind, rows in fresh.items() if rows)


def store(fresh, kind="news"):
    """併進各月檔，只寫有變動的檔案。回傳新增筆數。"""
    rows, ids, before, existing = {}, {}, {}, []
    for path in sorted(glob.glob(os.path.join(DATA, kind, "*.jsonl"))):
        before[path] = load(path)
        existing.extend(before[path])
    # 無 seen 舊列優先、其次依最早 seen／日期／id 排序，確保重複合併結果確定且不補 seen
    existing.sort(key=lambda r: (0 if "seen" not in r else 1, r.get("seen", ""), r["date"], r["id"]))
    for r in existing:
        put(rows, ids, r)
    known = set(rows)
    now = dt.datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M")
    for row in sorted(fresh.values(), key=lambda r: (r["date"], r.get("seen", now), r["id"])):
        if (ids.get(id_key(row["id"])) or news_key(row)) not in rows:
            row = {**row, "seen": row.get("seen", now)}
        put(rows, ids, row)
    rows = capped(rows)
    added = len(set(rows) - known)
    months = {}
    for r in rows.values():
        months.setdefault(os.path.join(DATA, kind, r["date"][:7] + ".jsonl"), []).append(r)
    for path in sorted(set(before) | set(months)):
        after = sorted(months.get(path, []), key=lambda r: (r["date"], r["id"]))
        if not after:
            os.remove(path)
        elif after != before.get(path):
            dump(path, after)
    return added


def update_status(incoming):
    path = os.path.join(incoming, "status.json")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        new = json.load(f)
    out = os.path.join(DATA, "status.json")
    status = {}
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            status = json.load(f)
    for name, s in new.items():
        cur = status.get(name, {})
        cur.update({"ok": s["ok"], "at": s["at"]})
        if s["ok"]:
            usual = cur.get("usual", cur.get("parsed"))
            # 解析到 0 筆，或低於平常三成就標示
            low = s["parsed"] == 0 or (bool(usual) and s["parsed"] < usual * LOW_RATIO)
            cur.update({"last_ok": s["at"], "parsed": s["parsed"], "kept": s["kept"], "low": low,
                        "usual": usual if low and usual else s["parsed"]})
            cur.pop("error", None)
        else:
            cur["error"] = s["error"].split(":")[0]  # 公開頁只放錯誤類型
        if "usage" in s:  # 只有 apify_x 有；這次沒查到就保留上次的
            cur["usage"] = s["usage"]
        status[name] = cur
    os.makedirs(DATA, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1, sort_keys=True)


def manifest():
    out = {kind: sorted(os.path.basename(p)[:-6] for p in glob.glob(os.path.join(DATA, kind, "*.jsonl")))
           for kind in FIELDS}
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)


def main():
    incoming = sys.argv[1]
    added = merge(incoming)
    update_status(incoming)
    manifest()
    print(f"新增 {added} 筆")


if __name__ == "__main__":
    main()
