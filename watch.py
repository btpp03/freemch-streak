#!/usr/bin/env python3
"""FreeMcHosting free-node stock watcher.

Flow per run:
  1. Try the stored session cookie (secret FMCH_COOKIE) against /servers.
     If it redirects to /login -> browser login (Turnstile) and self-update the secret.
  2. GET /server/create?pool=free, look for "No nodes in stock".
  3. In stock and account has 0 servers -> run the 3-step wizard in a browser, create
     2 GB / 3 GB / 60% CPU server, notify Telegram with a screenshot.
"""

import json
import os
import re
import sys
import time
import base64
import urllib.request
import urllib.error
import urllib.parse

BASE = "https://dash.freemchosting.com"
EMAIL = os.environ.get("FMCH_EMAIL", "")
PASSWORD = os.environ.get("FMCH_PASSWORD", "")
PROXY = os.environ.get("PROXY_SERVER", "").strip()
COOKIE_JSON = os.environ.get("FMCH_COOKIE", "").strip()
GH_PAT = os.environ.get("GH_PAT", "").strip()
GH_REPO = os.environ.get("GH_REPO", "btpp03/freemch-streak")
TG_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TG_CHAT_ID", "").strip()
SPEC = (os.environ.get("FMCH_SPEC", "2,3,60")).split(",")  # ram_gb, disk_gb, cpu_percent
NAME = os.environ.get("FMCH_SERVER_NAME", "btpp-mc")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/153.0.0.0 Safari/537.36")


def tg(text, photo=None):
    if not TG_TOKEN or not TG_CHAT:
        return
    try:
        if photo and os.path.exists(photo):
            boundary = "----fmchw"
            body = b""
            for k, v in (("chat_id", TG_CHAT), ("caption", text[:900])):
                body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
            with open(photo, "rb") as f:
                body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
                         f"filename=\"s.png\"\r\nContent-Type: image/png\r\n\r\n").encode() + f.read() + b"\r\n"
            body += f"--{boundary}--\r\n".encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto", data=body,
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        else:
            data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text[:3900]}).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data)
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("tg failed:", e)


def cookies_from_env():
    if not COOKIE_JSON:
        return []
    try:
        raw = COOKIE_JSON
        if raw.startswith("["):
            return json.loads(raw)
        return json.loads(base64.b64decode(raw).decode())
    except Exception as e:
        print("cookie parse failed:", e)
        return []


def cookie_header(cookies):
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies if "freemchosting" in c.get("domain", ""))


def http_get(path, cookies):
    req = urllib.request.Request(BASE + path, headers={
        "User-Agent": UA, "Cookie": cookie_header(cookies), "Accept": "text/html"})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    op = urllib.request.build_opener(NoRedirect)
    try:
        r = op.open(req, timeout=25)
        return r.status, r.geturl(), r.read().decode("utf8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", ""), ""


def plain(text):
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)


def push_cookie_secret(cookies):
    """Self-update the FMCH_COOKIE secret so later runs skip the browser login."""
    if not GH_PAT:
        print("no GH_PAT, skip secret update")
        return
    try:
        def api(method, path, data=None):
            req = urllib.request.Request("https://api.github.com" + path, method=method,
                                         data=json.dumps(data).encode() if data else None,
                                         headers={"Authorization": "token " + GH_PAT,
                                                  "Accept": "application/vnd.github+json",
                                                  "Content-Type": "application/json",
                                                  "User-Agent": "fmch-watch"})
            return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"{}")
        pk = api("GET", f"/repos/{GH_REPO}/actions/secrets/public-key")
        from nacl import encoding, public
        key = public.PublicKey(pk["key"].encode(), encoding.Base64Encoder())
        payload = json.dumps(cookies).encode()
        sealed = public.SealedBox(key).encrypt(payload)
        api("PUT", f"/repos/{GH_REPO}/actions/secrets/FMCH_COOKIE", {
            "encrypted_value": base64.b64encode(sealed).decode(), "key_id": pk["key_id"]})
        print("FMCH_COOKIE secret updated")
    except Exception as e:
        print("secret update failed:", e)


def click_at(cdp, x, y):
    for t, ex in (("mouseMoved", {"x": x, "y": y}),
                  ("mousePressed", {"x": x, "y": y, "button": "left", "clickCount": 1}),
                  ("mouseReleased", {"x": x, "y": y, "button": "left", "clickCount": 1})):
        cdp.send("Input.dispatchMouseEvent", dict({"type": t}, **ex))
        time.sleep(0.18)


def browser_login():
    """Returns (cookies, page, browser) with a live session, or (None, None, None)."""
    from playwright.sync_api import sync_playwright
    p = sync_playwright().start()
    kw = dict(headless=False, args=["--no-sandbox", "--disable-dev-shm-usage",
                                    "--disable-blink-features=AutomationControlled", "--disable-quic"])
    chrome = os.environ.get("FMCH_CHROME", "").strip()
    if chrome and os.path.exists(chrome):
        kw["executable_path"] = chrome
    if PROXY:
        kw["proxy"] = {"server": PROXY}
    browser = p.chromium.launch(**kw)
    ctx = browser.new_context(viewport={"width": 1400, "height": 1100})
    page = ctx.new_page()
    page.goto(BASE + "/login", wait_until="domcontentloaded", timeout=60000)
    time.sleep(6)
    page.fill('input[name="username"]', EMAIL)
    page.fill('input[name="password"]', PASSWORD)
    time.sleep(6)
    cdp = ctx.new_cdp_session(page)
    tok = ""
    for _ in range(4):
        info = page.evaluate("""() => {const e=document.querySelector('.cf-turnstile,[data-sitekey]');
            if(!e) return null; e.scrollIntoView({block:'center'});
            const b=e.getBoundingClientRect(); return {x:b.x,y:b.y,w:b.width,h:b.height};}""")
        if info and info["w"] > 5:
            click_at(cdp, info["x"] + 28, info["y"] + info["h"] / 2)
        for _ in range(14):
            tok = page.evaluate("""() => {const e=document.querySelector('input[name="cf-turnstile-response"]');
                return e ? (e.value || '') : '';}""")
            if tok:
                break
            time.sleep(1.5)
        if tok:
            break
        page.evaluate("() => {try{turnstile.reset()}catch(e){}}")
        time.sleep(3)
    if not tok:
        print("login turnstile: no token")
        page.screenshot(path="/tmp/watch_login.png")
        tg("⚠️ FreeMcHosting 监控: 登录被 Turnstile 卡住", "/tmp/watch_login.png")
        return None, None, (p, browser)
    page.click('form button[type="submit"]')
    time.sleep(9)
    print("after login:", page.url)
    if "/login" in page.url:
        print("login failed")
        return None, None, (p, browser)
    cookies = ctx.cookies()
    push_cookie_secret(cookies)
    return cookies, page, (p, browser)


def created_count(cookies):
    st, _, body = http_get("/servers", cookies)
    if st != 200:
        return None
    t = plain(body)
    m = re.search(r"Total servers (\d+)", t)
    return int(m.group(1)) if m else None


def main():
    if not EMAIL or not PASSWORD:
        print("missing FMCH_EMAIL / FMCH_PASSWORD")
        return 1

    cookies = cookies_from_env()
    st, loc, _ = http_get("/servers", cookies) if cookies else (0, "", "")
    if st != 200:
        print(f"cookie stale (status {st} {loc}); logging in")
        cookies, _, handle = browser_login()
        if not cookies:
            return 1
        p, browser = handle
    else:
        browser = None

    st, _, body = http_get("/server/create?pool=free", cookies)
    if st != 200:
        print("cannot read create page:", st)
        return 1
    t = plain(body)
    in_stock = "No nodes in stock" not in t and "out of stock" not in t.lower()
    m = re.search(r"([A-Z0-9]{2,6}) — (\w+(?: \w+)?) stock", t)
    print(f"stock check: in_stock={in_stock} node_line={m.group(0) if m else '?'}")

    n = created_count(cookies)
    print("servers on account:", n)

    if not in_stock:
        if browser:
            browser.close()
        return 0

    tg(f"📦 FreeMcHosting 补货了（{m.group(0) if m else '节点有货'}），开始建服 {NAME} {SPEC}")
    if n and n > 0:
        print("already has servers, skip create")
        tg(f"ℹ️ 账号已有 {n} 台服务器，未重复创建")
        if browser:
            browser.close()
        return 0

    if not browser:
        cookies, _, handle = browser_login()
        if not cookies:
            return 1
        p, browser = handle
        ctx = browser.contexts[0]
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
    else:
        page = browser.contexts[0].pages[0]

    cdp = browser.contexts[0].new_cdp_session(page) if hasattr(browser.contexts[0], "new_cdp_session") else None
    try:
        page.goto(BASE + "/servers", wait_until="domcontentloaded", timeout=60000)
        time.sleep(4)
        page.locator("text=Create server").first.click()
        time.sleep(4)
        page.locator('input[name="name"]').first.fill(NAME)
        time.sleep(1)
        page.locator('button:has-text("Continue"):visible').first.click()
        time.sleep(5)
        page.fill('input[name="memory_gb"]', SPEC[0].strip())
        page.fill('input[name="disk_gb"]', SPEC[1].strip())
        page.fill('input[name="cpu"]', SPEC[2].strip())
        page.evaluate("() => {document.querySelectorAll('input').forEach(i=>i.dispatchEvent(new Event('input',{bubbles:true})))}")
        time.sleep(2)
        page.locator('button:has-text("Continue"):visible').first.click()
        time.sleep(6)
        ok = False
        for lab in ("Create server", "Create", "Confirm", "Deploy"):
            loc = page.locator(f'button:has-text("{lab}"):visible')
            if loc.count() and not loc.first.is_disabled():
                loc.first.click()
                ok = True
                print("clicked", lab)
                break
        time.sleep(12)
        page.screenshot(path="/tmp/watch_create.png", full_page=True)
        body = page.evaluate("() => document.body.innerText")
        print("after create:", page.url, body[:200].replace("\n", " | "))
        done = bool(re.search(r"install|software|setup", body, re.I)) and "No nodes in stock" not in body
        if done:
            tg(f"✅ FreeMcHosting 已建服 {NAME}（{SPEC[0]}GB RAM / {SPEC[1]}GB 盘 / {SPEC[2]}% CPU）", "/tmp/watch_create.png")
        else:
            tg("⚠️ 补货后建服未确认成功，看截图", "/tmp/watch_create.png")
    except Exception as e:
        print("create error:", e)
        try:
            page.screenshot(path="/tmp/watch_create.png", full_page=True)
            tg(f"⚠️ 建服异常: {type(e).__name__}", "/tmp/watch_create.png")
        except Exception:
            pass
    finally:
        try:
            browser.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
