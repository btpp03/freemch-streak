#!/usr/bin/env python3
"""FreeMcHosting daily streak claimer.

Env:
  FMCH_EMAIL, FMCH_PASSWORD   (required)
  PROXY_SERVER                optional, e.g. socks5://127.0.0.1:1080
  TG_BOT_TOKEN, TG_CHAT_ID    optional Telegram notify
Exit: 0 ok / 1 login failed / 2 claim failed / 3 pass expired (needs human check)
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "https://dash.freemchosting.com"
EMAIL = os.environ.get("FMCH_EMAIL", "")
PASSWORD = os.environ.get("FMCH_PASSWORD", "")
PROXY = os.environ.get("PROXY_SERVER", "").strip()
TG_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TG_CHAT_ID", "").strip()
SHOT = "/tmp/fmch_shot.png"


def tg(text, photo=None):
    if not TG_TOKEN or not TG_CHAT:
        return
    try:
        if photo and os.path.exists(photo):
            boundary = "----fmch"
            body = b""
            for k, v in (("chat_id", TG_CHAT), ("caption", text[:900])):
                body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
            with open(photo, "rb") as f:
                body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"s.png\"\r\n"
                         f"Content-Type: image/png\r\n\r\n").encode() + f.read() + b"\r\n"
            body += f"--{boundary}--\r\n".encode()
            url = f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto"
            req = urllib.request.Request(url, data=body, headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}"})
        else:
            data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text[:3900]}).encode()
            url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
            req = urllib.request.Request(url, data=data)
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("tg notify failed:", e)


def click_at(cdp, x, y):
    for t, ex in (("mouseMoved", {"x": x, "y": y}),
                  ("mousePressed", {"x": x, "y": y, "button": "left", "clickCount": 1}),
                  ("mouseReleased", {"x": x, "y": y, "button": "left", "clickCount": 1})):
        cdp.send("Input.dispatchMouseEvent", dict({"type": t}, **ex))
        time.sleep(0.18)


def solve_turnstile(page, cdp, sel=".cf-turnstile,[data-sitekey]"):
    for rnd in range(1, 5):
        info = page.evaluate(
            """(sel) => {const e=document.querySelector(sel);
                if(!e) return null; e.scrollIntoView({block:'center',behavior:'instant'});
                const b=e.getBoundingClientRect(); return {x:b.x,y:b.y,w:b.width,h:b.height};}""", sel)
        if not info or info["w"] < 5:
            time.sleep(2)
            continue
        click_at(cdp, info["x"] + 28, info["y"] + info["h"] / 2)
        for _ in range(20):
            tok = page.evaluate(
                """() => {const e=document.querySelector('input[name="cf-turnstile-response"]');
                    return e ? (e.value||'') : '';}""")
            if tok:
                return tok
            time.sleep(1.5)
        page.evaluate("() => {try{window.turnstile.reset()}catch(e){}}")
        time.sleep(3)
    return ""


def main():
    if not EMAIL or not PASSWORD:
        print("missing FMCH_EMAIL / FMCH_PASSWORD")
        return 1
    with sync_playwright() as p:
        kw = dict(headless=False,
                  args=["--no-sandbox", "--disable-dev-shm-usage",
                        "--disable-blink-features=AutomationControlled", "--disable-quic"])
        chrome = os.environ.get("FMCH_CHROME", "").strip()
        if chrome and os.path.exists(chrome):
            kw["executable_path"] = chrome
        if PROXY:
            kw["proxy"] = {"server": PROXY}
        browser = p.chromium.launch(**kw)
        ctx = browser.new_context(viewport={"width": 1400, "height": 1000})
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = ctx.new_page()
        page.goto(BASE + "/login", wait_until="domcontentloaded", timeout=60000)
        time.sleep(6)
        page.fill('input[name="username"]', EMAIL)
        page.fill('input[name="password"]', PASSWORD)
        time.sleep(6)
        cdp = ctx.new_cdp_session(page)
        tok = solve_turnstile(page, cdp)
        if not tok:
            page.screenshot(path=SHOT)
            print("login turnstile: no token")
            tg("❌ FreeMcHosting: 登录被 Turnstile 卡住", SHOT)
            browser.close()
            return 1
        page.click('form button[type="submit"]')
        time.sleep(8)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=20000)
        except Exception:
            pass
        print("after login:", page.url)
        if "/login" in page.url:
            page.screenshot(path=SHOT)
            print("login failed")
            tg("❌ FreeMcHosting: 登录失败（账号/密码或盾）", SHOT)
            browser.close()
            return 1
        if "verify-email" in page.url:
            print("email not verified"); tg("⚠️ FreeMcHosting: 邮箱未验证"); browser.close(); return 1

        # streak page
        page.goto(BASE + "/rewards/streaks", wait_until="domcontentloaded", timeout=60000)
        time.sleep(5)
        text = page.evaluate("() => document.body.innerText")
        if "Human verification required" in text or "challenge" in page.url:
            print("30-day human pass expired")
            tg("⚠️ FreeMcHosting: 30 天人机校验到期，需要重解（Rewards 被锁）")
            browser.close()
            return 3

        # claim via in-page POST (same session + csrf)
        res = page.evaluate("""async () => {
            const csrf = document.querySelector('input[name="_csrf"]');
            if (!csrf) return {error: 'no csrf'};
            const btn = document.querySelector('form.rw-tier-claim-form');
            const fd = new FormData(); fd.append('_csrf', csrf.value);
            const body = new URLSearchParams({'_csrf': csrf.value}).toString();
            const r = await fetch('/rewards/streaks/claim', {method:'POST', credentials:'same-origin',
                headers:{'Content-Type':'application/x-www-form-urlencoded'}, body});
            return {status: r.status, url: r.url};
        }""")
        print("claim result:", res)
        time.sleep(5)

        # read balance + streak state
        page.goto(BASE + "/dashboard", wait_until="domcontentloaded", timeout=60000)
        time.sleep(4)
        txt = page.evaluate("() => document.body.innerText")
        m = re.search(r"Free credits\s*\n*\s*([\d.]+)", txt)
        bal = m.group(1) if m else "?"
        page.goto(BASE + "/rewards/streaks", wait_until="domcontentloaded", timeout=60000)
        time.sleep(4)
        st = page.evaluate("() => document.body.innerText")
        mm = re.search(r"Current streak:?\s*Day\s*(\d+)", st) or re.search(r"Day\s*(\d+)", st)
        day = mm.group(1) if mm else "?"
        claimed = "Claimed" in st
        msg = f"✅ FreeMcHosting 签到: 余额 {bal} credits · streak Day {day} · 今日{'已领' if claimed else '未领'}"
        print(msg)
        page.screenshot(path=SHOT)
        tg(msg, SHOT)
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
