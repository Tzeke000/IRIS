#!/usr/bin/env python3
"""freesound.py — search + download licence-safe sounds from Freesound for LUMEN (built 2026-11-15, 7B sound pass).

Why: the 7B/6C sound lists (state/helpers/d7b_rest_1115.full.md §Missing sounds) need ~35 real sounds; helpers hold no
secrets, so the fetch is mine. Credentials live ONLY in ~/.iris_private.env (FREESOUND_CLIENT_SECRET = API key for
search; FREESOUND_ACCESS_TOKEN / REFRESH_TOKEN = OAuth2 for ORIGINAL downloads). Nothing secret is ever printed.

  freesound.py search "pistol slide lock" [--n 8] [--max-dur 4] [--cc0]       ranked candidates (id, name, licence, dur, rating, dl)
  freesound.py get ID [ID...] --out DIR [--tag pistol_slide_lock]           original file (OAuth) or the HQ preview fallback
                                                                            + DIR/CREDITS.tsv row (id, file, title, author, licence, url)
  freesound.py pick "query" --out DIR --tag NAME [--max-dur 4] [--cc0]       search + get the best-ranked one
Licences allowed: CC0 and CC-BY (credit required → CREDITS.tsv → ASSETS.md). CC-BY-NC / Sampling+ are REFUSED (LUMEN may be
sold: Zeke's sell plan). Ranking: Freesound relevance rank, nudged by avg_rating × log(downloads); duration ≤ --max-dur.
You can't hear them from here: `pick` takes rank 1 — Zeke judges in the headset; swap with `get ID` after a `search`.
"""
import argparse, json, math, os, re, sys, time, urllib.parse, urllib.request

ENV = os.path.expanduser("~/.iris_private.env")
API = "https://freesound.org/apiv2"
OK_LIC = ("creativecommons.org/publicdomain/zero", "creativecommons.org/licenses/by/")


def env():
    d = {}
    for ln in open(ENV):
        m = re.match(r"\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)=(.*)", ln)
        if m:
            d[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return d


def save_env(upd):
    lines = open(ENV).read().splitlines()
    done = set()
    for i, ln in enumerate(lines):
        m = re.match(r"\s*(export\s+)?([A-Z_][A-Z0-9_]*)=", ln)
        if m and m.group(2) in upd:
            lines[i] = "%s%s=%s" % (m.group(1) or "", m.group(2), upd[m.group(2)]); done.add(m.group(2))
    for k, v in upd.items():
        if k not in done:
            lines.append("%s=%s" % (k, v))
    tmp = ENV + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o600); os.replace(tmp, ENV)


def http(url, data=None, headers=None, raw=False, timeout=60):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    req.add_header("User-Agent", "lumen-soundpass/1.0")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
        return b if raw else json.loads(b.decode())


def licence_ok(lic):
    return any(k in (lic or "") for k in OK_LIC) and "/by-nc" not in lic and "sampling" not in lic.lower()


def search(q, n=8, max_dur=6.0, cc0=False):
    e = env()
    filt = 'duration:[0.05 TO %s]' % max_dur
    filt += ' license:"Creative Commons 0"' if cc0 else ' (license:"Creative Commons 0" OR license:"Attribution")'
    qs = urllib.parse.urlencode({"query": q, "filter": filt, "page_size": 30, "token": e["FREESOUND_CLIENT_SECRET"],
                                 "fields": "id,name,license,username,duration,avg_rating,num_ratings,num_downloads,url,previews,type"})
    res = http(API + "/search/text/?" + qs)["results"]
    res = [r for r in res if licence_ok(r["license"])]
    for rank, r in enumerate(res):   # Freesound's own RELEVANCE order is the backbone; quality only re-ranks near neighbours
        r["score"] = 1.0 / (1 + 0.35 * rank) * (r.get("avg_rating") or 2.5) * (0.5 + min(r.get("num_ratings") or 0, 20) / 40) * math.log10(10 + (r.get("num_downloads") or 0))
    res.sort(key=lambda r: -r["score"])
    return res[:n]


def oauth_token():
    e = env()
    exp = float(e.get("FREESOUND_TOKEN_EXPIRES") or 0)
    if e.get("FREESOUND_ACCESS_TOKEN") and exp > time.time() + 120:
        return e["FREESOUND_ACCESS_TOKEN"]
    if not e.get("FREESOUND_REFRESH_TOKEN"):
        return None
    try:
        body = urllib.parse.urlencode({"client_id": e["FREESOUND_CLIENT_ID"], "client_secret": e["FREESOUND_CLIENT_SECRET"],
                                       "grant_type": "refresh_token", "refresh_token": e["FREESOUND_REFRESH_TOKEN"]}).encode()
        t = http(API + "/oauth2/access_token/", data=body)
    except Exception as ex:   # noqa: BLE001 — fall back to previews, never print the token
        print("· oauth refresh failed (%s) — using HQ previews" % type(ex).__name__, file=sys.stderr)
        return None
    save_env({"FREESOUND_ACCESS_TOKEN": t["access_token"], "FREESOUND_REFRESH_TOKEN": t.get("refresh_token", e["FREESOUND_REFRESH_TOKEN"]),
              "FREESOUND_TOKEN_EXPIRES": str(int(time.time() + int(t.get("expires_in", 86400))))})
    return t["access_token"]


def get(ids, out, tag=None):
    os.makedirs(out, exist_ok=True)
    e = env(); tok = oauth_token(); got = []
    cred = os.path.join(out, "CREDITS.tsv")
    if not os.path.exists(cred):
        open(cred, "w").write("freesound_id\tfile\ttitle\tauthor\tlicence\turl\n")
    for i, sid in enumerate(ids):
        meta = http(API + "/sounds/%s/?%s" % (sid, urllib.parse.urlencode({"token": e["FREESOUND_CLIENT_SECRET"],
                    "fields": "id,name,license,username,url,type,previews"})))
        if not licence_ok(meta["license"]):
            print("✗ %s refused: licence %s" % (sid, meta["license"])); continue
        base = re.sub(r"[^a-z0-9]+", "_", (tag or meta["name"]).lower()).strip("_") + ("_%d" % (i + 1) if tag and len(ids) > 1 else "")
        data, ext, how = None, None, ""
        if tok:
            try:
                data = http(API + "/sounds/%s/download/" % sid, headers={"Authorization": "Bearer " + tok}, raw=True, timeout=120)
                ext, how = meta.get("type") or "wav", "original"
            except Exception as ex:   # noqa: BLE001
                print("· %s original download failed (%s) — preview" % (sid, type(ex).__name__), file=sys.stderr)
        if data is None:
            data = http(meta["previews"]["preview-hq-ogg"], raw=True); ext, how = "ogg", "hq preview"
        fn = "%s.%s" % (base, ext)
        open(os.path.join(out, fn), "wb").write(data)
        with open(cred, "a") as f:
            f.write("%s\t%s\t%s\t%s\t%s\t%s\n" % (sid, fn, meta["name"].replace("\t", " "), meta["username"], meta["license"], meta["url"]))
        print("✓ %s ← #%s %r by %s (%s, %s, %d KB)" % (fn, sid, meta["name"], meta["username"],
              "CC0" if "zero" in meta["license"] else "CC-BY", how, len(data) // 1024))
        got.append(fn)
    return got


def auth_url():
    """Make a fresh PKCE verifier + state, store them, return the authorize URL (open it on Zeke's desktop:
    scripts/server/tower_open_url.sh "$(freesound.py auth-url)", or send it to him)."""
    import base64, hashlib, secrets
    e = env(); ver = secrets.token_urlsafe(48); st = secrets.token_urlsafe(16)
    chal = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).rstrip(b"=").decode()
    save_env({"FREESOUND_PKCE_VERIFIER": ver, "FREESOUND_STATE": st})
    return API + "/oauth2/authorize/?" + urllib.parse.urlencode({"client_id": e["FREESOUND_CLIENT_ID"], "response_type": "code",
            "code_challenge": chal, "code_challenge_method": "S256", "state": st})


def auth_code(code):
    """Exchange the code (with the stored PKCE verifier) for tokens; save them; return the logged-in username."""
    e = env()
    body = urllib.parse.urlencode({"client_id": e["FREESOUND_CLIENT_ID"], "client_secret": e["FREESOUND_CLIENT_SECRET"],
            "grant_type": "authorization_code", "code": code.strip(), "code_verifier": e.get("FREESOUND_PKCE_VERIFIER", "")}).encode()
    t = http(API + "/oauth2/access_token/", data=body)
    save_env({"FREESOUND_ACCESS_TOKEN": t["access_token"], "FREESOUND_REFRESH_TOKEN": t.get("refresh_token", ""),
              "FREESOUND_TOKEN_EXPIRES": str(int(time.time() + int(t.get("expires_in", 86400))))})
    me = http(API + "/me/", headers={"Authorization": "Bearer " + t["access_token"]})
    return "logged in as %s (refresh token saved)" % me.get("username")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["search", "get", "pick", "auth-url", "auth-code"]); ap.add_argument("args", nargs="*")
    ap.add_argument("--n", type=int, default=8); ap.add_argument("--max-dur", type=float, default=6.0)
    ap.add_argument("--cc0", action="store_true"); ap.add_argument("--out"); ap.add_argument("--tag")
    a = ap.parse_args()
    if a.cmd == "auth-url":       # (11-16) re-login: PKCE S256 is REQUIRED (a plain link → "access has been denied"); no redirect_uri
        print(auth_url()); return
    if a.cmd == "auth-code":      # the code Zeke reads off Freesound's page after Authorize (single use, minutes)
        assert a.args, "auth-code CODE"; print(auth_code(a.args[0])); return
    if a.cmd == "search":
        for r in search(" ".join(a.args), a.n, a.max_dur, a.cc0):
            print("%7d  %-45.45s %-6s %5.1fs  ★%.1f(%d) ↓%d  %s" % (r["id"], r["name"], "CC0" if "zero" in r["license"] else "CC-BY",
                  r["duration"], r.get("avg_rating") or 0, r.get("num_ratings") or 0, r.get("num_downloads") or 0, r["username"]))
    elif a.cmd == "get":
        assert a.out, "--out DIR"; get(a.args, a.out, a.tag)
    else:
        assert a.out and a.tag, "--out DIR --tag NAME"
        r = search(" ".join(a.args), 1, a.max_dur, a.cc0)
        if not r:
            print("✗ nothing licence-safe for %r" % " ".join(a.args)); sys.exit(1)
        get([r[0]["id"]], a.out, a.tag)


if __name__ == "__main__":
    main()
