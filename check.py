"""推送前檢查：data/ 只能有白名單欄位。任何一項不符就以非零碼結束。

用法：python3 check.py [資料目錄]
"""
import json
import os
import re
import sys

from export import DATA, FIELDS, valid_date
from rules import LEAK

MAX_LEN = 300
MAX_URL = 600  # 網址（也是 id）可以比標題長
STATUS_FIELDS = {"ok", "at", "last_ok", "parsed", "kept", "error", "seconds", "low", "usual", "usage"}


def check(root):
    errors = []
    for dirpath, _, files in os.walk(root):
        for name in files:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            if rel in ("manifest.json", "status.json"):
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                if LEAK.search(text):
                    errors.append(f"{rel}: 含不該公開的字串")
                obj = json.loads(text)
                if rel == "status.json":
                    for name, s in obj.items():
                        if set(s) - STATUS_FIELDS or any(len(str(v)) > MAX_LEN for v in s.values()):
                            errors.append(f"{rel}: {name} 有不該公開的欄位")
                elif set(obj) - set(FIELDS) or not all(re.fullmatch(r"\d{4}-\d\d", m) for v in obj.values() for m in v):
                    errors.append(f"{rel}: 內容不是月份清單")
                continue
            m = re.fullmatch(r"(\w+)/\d{4}-\d\d\.jsonl", rel)
            if not m or m.group(1) not in FIELDS:
                errors.append(f"{rel}: 不在白名單的檔案")
                continue
            allowed = set(FIELDS[m.group(1)])
            with open(path, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    r = json.loads(line)
                    where = f"{rel}:{n}"
                    if set(r) - allowed:
                        errors.append(f"{where}: 多出欄位 {sorted(set(r) - allowed)}")
                    if {"id", "date", "source", "title", "url"} - set(r):
                        errors.append(f"{where}: 缺必要欄位")
                    for k, v in r.items():
                        values = v if isinstance(v, list) else [v]
                        limit = MAX_URL if k in ("id", "url") else MAX_LEN
                        if any(isinstance(x, str) and len(x) > limit for x in values):
                            errors.append(f"{where}: 欄位 {k} 超過 {limit} 字")
                    if not valid_date(str(r.get("date", ""))):
                        errors.append(f"{where}: 日期格式不符")
                    if not str(r.get("url", "")).startswith(("https://", "http://")):
                        errors.append(f"{where}: url 不是網址")
                    if LEAK.search(line):
                        errors.append(f"{where}: 含不該公開的字串")
    return errors


if __name__ == "__main__":
    errs = check(sys.argv[1] if len(sys.argv) > 1 else DATA)
    for e in errs[:30]:
        print(e)
    print(f"check: {len(errs)} 個問題")
    sys.exit(1 if errs else 0)
