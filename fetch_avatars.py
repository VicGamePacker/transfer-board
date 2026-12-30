"""從 Leaguepedia 抓選手 96px 頭像到 avatars/，對照表寫進 avatars.json；
比對到的選手頁名稱寫進 players.json（看板上的名字連到那一頁）。
用法：python -I fetch_avatars.py          只抓還沒有的人
圖片是外部下載檔，只存進 avatars/，檔名用雜湊，不用對方給的字串。
"""
import hashlib, html, json, re, sys, tempfile, time, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = "https://lol.fandom.com/api.php"
UA = {"User-Agent": "transfer-board-avatar/1.0"}
CACHE = Path(tempfile.gettempdir()) / "transfer-board-avatar-cache"
POS = ["上", "野", "中", "下", "輔"]
ROLE = {"上": "Top", "野": "Jungle", "中": "Mid", "下": "Bot", "輔": "Support"}


def get(url, data=None):
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=UA), timeout=40) as r:
                return r.read()
        except Exception as e:
            print("  重試", e, flush=True)
            time.sleep(10 * (i + 1))
    raise SystemExit("連不上：" + url[:80])


def api(**kw):
    CACHE.mkdir(exist_ok=True)
    f = CACHE / (hashlib.sha1(json.dumps(kw, sort_keys=True).encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    for i in range(12):
        d = json.loads(get(API, urllib.parse.urlencode({"format": "json", **kw}).encode()))
        time.sleep(4)
        if d.get("error", {}).get("code") != "ratelimited":
            if "error" in d:
                raise SystemExit(d["error"])
            f.write_text(json.dumps(d), encoding="utf-8")
            return d
        print("  被限流，等一下", flush=True)
        time.sleep(min(30 * (i + 1), 120))
    raise SystemExit("一直被限流，晚點重跑，查過的有快取")


def quote(v):
    return "'" + v.replace("\\", "").replace("'", "\\'") + "'"


def cargo(label, col, values, size, extra="", **kw):
    out = []
    for i in range(0, len(values), size):
        where = f"{col} IN (" + ",".join(map(quote, values[i:i + size])) + ")" + extra
        off = 0
        while True:
            rows = api(action="cargoquery", where=where, limit=500, offset=off, **kw)["cargoquery"]
            out += [{k: html.unescape(v) if isinstance(v, str) else v for k, v in r["title"].items()} for r in rows]
            if len(rows) < 500:
                break
            off += 500
        print(f"  {label} {min(i + size, len(values))}/{len(values)}", flush=True)
    return out


def wanted():
    """看板上出現過的 (隊, 名字, 位置)。"""
    d = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))
    clubs = {t["name"].casefold() for lg in d["leagues"] for t in lg["teams"]}
    seen = {}
    for lg in d["leagues"]:
        for t in lg["teams"]:
            rows = [(p["n"], p["r"]) for p in t["players"]]
            for p in t["players"]:
                nx = p.get("next")
                for x in ([nx] if isinstance(nx, dict) else nx or []):
                    if x.get("n") and x["n"].casefold() not in clubs:
                        rows.append((x["n"], x.get("r") or p["r"]))
            rows += [(j["n"], j["r"]) for j in t.get("joins") or []]
            for n, r in rows:
                if r in POS:
                    seen.setdefault(f'{t["name"]}|{n}', (t["name"], n, r))
    return seen


def affiliations():
    """每個名字在看板上出現過的所有隊（含轉入前的隊），同一個人轉隊也認得。"""
    d = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))
    out = {}
    for lg in d["leagues"]:
        for t in lg["teams"]:
            for p in t["players"]:
                out.setdefault(p["n"].casefold(), set()).add(t["name"])
            for j in t.get("joins") or []:
                out.setdefault(j["n"].casefold(), set()).update(x for x in (t["name"], j.get("from")) if x)
            for p in t["players"]:
                nx = p.get("next")
                for x in ([nx] if isinstance(nx, dict) else nx or []):
                    if x.get("n"):
                        out.setdefault(x["n"].casefold(), set()).add(t["name"])
    return out


def on_team(team_on_wiki, teams):
    w = (team_on_wiki or "").casefold()
    return any(w.startswith(t.split()[0].casefold()) for t in teams)


def pick_page(teams, role, cands):
    """同名的人很多：先看隊伍，再看位置，仍分不出來就放棄（寧可用人形，不放錯臉）。"""
    cands = list({c["OverviewPage"]: c for c in cands}.values())
    if len(cands) == 1:
        return cands[0]["OverviewPage"]
    for f in (lambda c: on_team(c.get("Team"), teams) and c.get("Role") == ROLE[role],
              lambda c: on_team(c.get("Team"), teams),
              lambda c: c.get("Role") == ROLE[role] and c.get("Team")):
        hit = [c for c in cands if f(c)]
        if len(hit) == 1:
            return hit[0]["OverviewPage"]
    return None


def main():
    out_file = ROOT / "avatars.json"
    have = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    pages_file = ROOT / "players.json"
    pages = json.loads(pages_file.read_text(encoding="utf-8")) if pages_file.exists() else {}
    want = {k: v for k, v in wanted().items() if k not in have or k not in pages}
    print("要找", len(want), "人次", flush=True)
    if not want:
        return
    names = sorted({v[1] for v in want.values()})
    rows = cargo("選手資料", "R.AllName", names, 40, tables="PlayerRedirects=R,Players=P",
                 join_on="R.OverviewPage=P.OverviewPage", fields="R.AllName=AllName,P.OverviewPage=OverviewPage,P.Team=Team,P.Role=Role")
    # 同名多人的 ID（Doran、Zeka）在別名表查不到，要直接用 ID 查
    rows += cargo("選手ID", "ID", names, 40, tables="Players", fields="ID=AllName,OverviewPage,Team,Role")
    by_name = {}
    for r in rows:
        by_name.setdefault(r["AllName"].casefold(), []).append(r)
    teams = affiliations()
    page, unknown, unsure = {}, [], []
    for k, (team, name, role) in want.items():
        cands = by_name.get(name.casefold(), [])
        p = pick_page(teams.get(name.casefold(), {team}), role, cands)
        if not p:
            (unsure if cands else unknown).append(k)
        if p:
            page[k] = p
    print("對到選手頁", len(page), "查無此名", len(unknown), "同名分不出", len(unsure), flush=True)
    print("同名分不出：", " ".join(unsure))
    pages.update(page)
    pages_file.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
    page = {k: p for k, p in page.items() if k not in have}
    imgs = {}
    # 只要 2024 年以後的照片：舊照多半是同名的退役選手
    recent = " AND (" + " OR ".join(f"FileName LIKE '%{y}%'" for y in (2024, 2025, 2026, 2027)) + ")"
    for r in cargo("照片", "Link", sorted(set(page.values())), 25, recent, tables="PlayerImages", fields="FileName,Link,Team,SortDate"):
        imgs.setdefault(r["Link"].casefold(), []).append(r)

    def score(r, team):
        year = max((int(y) for y in re.findall(r"20[12]\d", r["FileName"] or "")), default=0)
        same = on_team(r.get("Team"), [team])
        return (year, same, r.get("SortDate") or "")

    best = {k: max(imgs[p.casefold()], key=lambda r: score(r, want[k][0]))["FileName"] for k, p in page.items() if p.casefold() in imgs}
    files = sorted(set(best.values()))
    url = {}
    for i in range(0, len(files), 40):
        q = api(action="query", titles="|".join("File:" + f for f in files[i:i + 40]), prop="imageinfo", iiprop="url", iiurlwidth=96)["query"]
        norm = {n["to"]: n["from"] for n in q.get("normalized", [])}
        for pg in q["pages"].values():
            if pg.get("imageinfo"):
                url[norm.get(pg["title"], pg["title"])[5:]] = pg["imageinfo"][0]["thumburl"]
        print(f"  網址 {min(i + 40, len(files))}/{len(files)}", flush=True)
    (ROOT / "avatars").mkdir(exist_ok=True)
    for n, (k, f) in enumerate(best.items(), 1):
        u = url.get(f) or url.get(f.replace("_", " "))
        if not u or urllib.parse.urlparse(u).hostname != "static.wikia.nocookie.net":
            continue
        stem = hashlib.sha1(f.encode()).hexdigest()[:12]
        old = next((ROOT / "avatars").glob(stem + ".*"), None)
        if not old:
            b = get(u)
            time.sleep(0.2)
            ext = "webp" if b[8:12] == b"WEBP" else "png" if b[:4] == b"\x89PNG" else "jpg" if b[:2] == b"\xff\xd8" else None
            if not ext or len(b) > 80_000:
                continue
            old = ROOT / "avatars" / f"{stem}.{ext}"
            old.write_bytes(b)
        have[k] = "avatars/" + old.name
        if n % 40 == 0:
            out_file.write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"  下載 {n}/{len(best)}", flush=True)
    out_file.write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
    missing = [k for k in wanted() if k not in have]
    print("完成，有頭像", len(have), "缺", len(missing), flush=True)
    print(" ".join(missing))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
