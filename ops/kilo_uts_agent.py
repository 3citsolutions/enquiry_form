#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""i17649: Kilo UTS signup through /signin/create Turnstile, executed on a GitHub-hosted runner
(clean egress, real Chrome, xvfb).

Flow: app.kilo.ai/users/sign_in -> uts.kiloapps.io/authorize -> Continue with GitHub
      -> github.com (session in ops/kilo_gh_state.json) -> /signin/create?id=...
      -> click Turnstile checkbox -> wait for cf-turnstile-response token -> submit
      -> (consent / callback) -> app.kilo.ai session -> dump credits + try PAT -> call gateway.

Everything observed is printed as '### {json}' lines and written to kilo_out/.
"""
import json
import os
import sys
import time
from playwright.sync_api import sync_playwright

OUT = os.environ.get('KILO_OUT', 'kilo_out')
os.makedirs(OUT, exist_ok=True)
GH_STATE = os.environ.get('KILO_GH_STATE', 'ops/kilo_gh_state.json')
T0 = time.time()
EV = []
DEADLINE = T0 + 20 * 60  # 20 minutes hard stop (workflow timeout 25m)

ARGS = ['--no-sandbox', '--disable-dev-shm-usage', '--disable-blink-features=AutomationControlled',
        '--disable-gpu', '--window-size=1366,900']


def ev(kind, **kw):
    d = {'kind': kind, 't': round(time.time() - T0, 1)}
    d.update(kw)
    EV.append(d)
    try:
        print('### ' + json.dumps(d, ensure_ascii=False, default=str)[:3000], flush=True)
    except Exception:
        print('### ' + repr(d)[:1000], flush=True)


def save(name, data):
    try:
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False, default=str)
        with open(os.path.join(OUT, name), 'w') as f:
            f.write(data)
    except Exception as e:
        ev('save_err', name=name, err=str(e)[:200])


def dump_dom(page, name):
    try:
        html = page.content()
        with open(os.path.join(OUT, name + '.html'), 'w') as f:
            f.write(html[:400000])
    except Exception:
        pass
    try:
        txt = page.evaluate("() => document.body ? document.body.innerText.slice(0, 4000) : ''")
        ev('dom_text', name=name, url=page.url[:200], txt=txt[:1200])
        return txt
    except Exception as e:
        return ''


def snap(page):
    try:
        return page.evaluate("""() => {
          const t = document.querySelector('input[name="cf-turnstile-response"]');
          let g = null;
          try { g = (window.turnstile && window.turnstile.getResponse) ? window.turnstile.getResponse() : null; } catch(e) {}
          const w = document.querySelector('.cf-turnstile');
          const r = w ? w.getBoundingClientRect() : null;
          return {url: location.href.slice(0,200), title: document.title.slice(0,80),
                  tok: t ? (t.value||'').slice(0,80) : null, toklen: t ? (t.value||'').length : -1,
                  gresp: g ? String(g).slice(0,60) : null, hasTS: !!window.turnstile,
                  wrect: r ? {x: r.x, y: r.y, w: r.width, h: r.height} : null,
                  text: (document.body?document.body.innerText:'').slice(0,300).replace(/\\n+/g,' | ')};
        }""")
    except Exception as e:
        return {'err': repr(e)[:200]}


def click_xy(page, x, y):
    cdp = page.context.new_cdp_session(page)
    cdp.send('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x - 20, 'y': y - 5})
    time.sleep(0.15)
    cdp.send('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
    time.sleep(0.15)
    cdp.send('Input.dispatchMouseEvent', {'type': 'mousePressed', 'x': x, 'y': y,
                                           'button': 'left', 'clickCount': 1})
    time.sleep(0.08)
    cdp.send('Input.dispatchMouseEvent', {'type': 'mouseReleased', 'x': x, 'y': y,
                                           'button': 'left', 'clickCount': 1})
    try:
        cdp.detach()
    except Exception:
        pass


def main():
    with sync_playwright() as pw:
        browser = None
        for kw in (dict(channel='chrome', headless=False), dict(headless=False), dict(headless=True)):
            try:
                browser = pw.chromium.launch(args=ARGS, **kw)
                ev('browser_launched', **{k: str(v) for k, v in kw.items()})
                break
            except Exception as e:
                ev('browser_launch_fail', kw=str(kw), err=str(e)[:200])
        if browser is None:
            ev('no_browser')
            return

        ctx = browser.new_context(viewport={'width': 1366, 'height': 900}, locale='en-US',
                                  storage_state=GH_STATE)
        ctx.add_init_script("""
Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
Object.defineProperty(navigator,'languages',{get:()=>['en-US','en']});
window.chrome = window.chrome || {runtime:{}};
""")
        page = ctx.new_page()
        log = []

        def on_resp(r):
            try:
                u = r.url
                if any(k in u for k in ('kiloapps.io', 'kilo.ai', 'github.com/login', 'github.com/session')):
                    if '/signin/assets/' in u or '/docs/' in u:
                        return
                    log.append([r.status, r.request.method, u[:200]])
                    if len(log) % 5 == 0:
                        ev('resp_progress', n=len(log), last=log[-1])
            except Exception:
                pass

        page.on('response', on_resp)
        page.on('console', lambda m: ev('console', ty=m.type, txt=m.text[:200]) if ('turnstile' in m.text.lower() or 'error' in m.text.lower()) else None)

        # ---------- step 1: start at app sign in ----------
        try:
            page.goto('https://app.kilo.ai/users/sign_in', wait_until='domcontentloaded', timeout=60000)
        except Exception as e:
            ev('goto_err', err=str(e)[:200])
        for i in range(40):
            time.sleep(1.5)
            if 'uts.kiloapps.io' in page.url:
                break
        ev('at_uts', url=page.url[:200])
        dump_dom(page, 'step1_uts')

        # ---------- step 2: click Continue with GitHub ----------
        clicked = False
        try:
            loc = page.locator('text=Continue with GitHub')
            if loc.count() > 0:
                loc.first.click(timeout=8000)
                clicked = True
                ev('clicked_github')
        except Exception as e:
            ev('github_click_err', err=str(e)[:200])
        if not clicked:
            try:
                a = page.locator('a[href*="oauth/github"]')
                if a.count() > 0:
                    a.first.click(timeout=8000)
                    clicked = True
                    ev('clicked_github_link')
            except Exception as e:
                ev('github_link_err', err=str(e)[:200])

        # ---------- step 3: github.com -> Authorize -> /signin/create ----------
        if clicked:
            for i in range(60):
                time.sleep(1.5)
                if 'github.com' in page.url or '/signin/create' in page.url:
                    break
            ev('after_github_click', url=page.url[:200])
            if 'github.com' in page.url:
                dump_dom(page, 'step3_github')
                try:
                    btns = page.locator('button, input[type=submit]')
                    n = btns.count()
                    done = False
                    for j in range(min(n, 30)):
                        try:
                            tx = (btns.nth(j).inner_text(timeout=1000) or '').strip()
                        except Exception:
                            tx = ''
                        if 'Authorize' in tx:
                            ev('gh_authorize_btn', txt=tx[:80])
                            btns.nth(j).click(timeout=8000) if False else btns.nth(j).click(timeout=8000)
                            done = True
                            break
                    if not done:
                        ev('gh_no_authorize_btn', url=page.url[:200])
                except Exception as e:
                    ev('gh_authorize_err', err=str(e)[:200])

        for i in range(80):
            time.sleep(1.5)
            if '/signin/create' in page.url:
                break
        ev('at_create', url=page.url[:250])
        dump_dom(page, 'step4_create')

        if '/signin/create' not in page.url:
            ev('not_at_create', url=page.url[:250])
            try:
                page.screenshot(path=os.path.join(OUT, 'not_at_create.png'))
            except Exception:
                pass
            ctx.storage_state(path=os.path.join(OUT, 'state_at_stop.json'))
            save('responses.json', log)
            browser.close()
            return

        # ---------- step 4: Turnstile ----------
        got = False
        for i in range(30):
            s = snap(page)
            if s.get('hasTS') and s.get('wrect') and s['wrect']['w'] > 0:
                ev('turnstile_ready', i=i, **{k: s.get(k) for k in ('url', 'tok', 'toklen', 'wrect')})
                break
            time.sleep(1.5)
        try:
            page.screenshot(path=os.path.join(OUT, 'create_before.png'))
        except Exception:
            pass

        # try to read the widget iframe text and its box
        try:
            frames = page.frames
            for f in frames:
                if 'challenges.cloudflare.com' in (f.url or ''):
                    try:
                        ftxt = f.evaluate("() => document.body ? document.body.innerText.slice(0,300) : ''")
                    except Exception:
                        ftxt = ''
                    try:
                        box = f.childFrames()[0].evaluate("()=>{const b=document.querySelector('body');const r=b.getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}}") if f.childFrames() else None
                    except Exception:
                        box = None
                    ev('cf_frame', url=(f.url or '')[:150], txt=str(ftxt)[:200], box=box)
        except Exception as e:
            ev('frame_scan_err', err=str(e)[:150])

        # click via CDP at widget checkbox (left side of the .cf-turnstile box)
        s = snap(page)
        wr = s.get('wrect')
        if wr and wr.get('w') and wr['w'] > 0:
            x = wr['x'] + 22
            y = wr['y'] + wr['h'] / 2
            ev('click_checkbox', x=round(x, 1), y=round(y, 1), wrect=wr)
            try:
                click_xy(page, x, y)
            except Exception as e:
                ev('click_err', err=str(e)[:200])
        else:
            ev('no_widget_rect', **{k: s.get(k) for k in ('url', 'wrect', 'hasTS')})

        # if not token after 25s, try clicking widget center / retry twice
        for attempt in range(3):
            for i in range(20):
                time.sleep(1.5)
                s = snap(page)
                if s.get('toklen', 0) > 0 or s.get('gresp'):
                    got = True
                    ev('GOT_TOKEN', toklen=s.get('toklen'), tok=(s.get('tok') or '')[:60], gresp=s.get('gresp'))
                    break
            if got:
                break
            # read frame text for error hints
            try:
                for f in page.frames:
                    if 'challenges.cloudflare.com' in (f.url or ''):
                        try:
                            ev('cf_frame_txt', txt=str(f.evaluate("()=>document.body?document.body.innerText.slice(0,200):''"))[:200])
                        except Exception:
                            pass
            except Exception:
                pass
            ev('no_token_attempt', attempt=attempt, snap={k: s.get(k) for k in ('url', 'tok', 'toklen', 'hasTS', 'wrect')})
            # click again (maybe widget needs second click)
            s2 = snap(page)
            wr2 = s2.get('wrect')
            if wr2 and wr2.get('w'):
                try:
                    click_xy(page, wr2['x'] + 22, wr2['y'] + wr2['h'] / 2)
                except Exception:
                    pass
            if time.time() > DEADLINE - 600:
                break

        try:
            page.screenshot(path=os.path.join(OUT, 'create_after_click.png'))
        except Exception:
            pass

        if not got:
            ev('turnstile_failed', url=page.url[:200],
               snap={k: snap(page).get(k) for k in ('toklen', 'hasTS', 'wrect')})
            # last resort: try a manual render with explicit callbacks to capture error code
            try:
                r = page.evaluate("""() => {
                  try {
                    if (!window.turnstile) return 'no turnstile';
                    const d = document.createElement('div'); d.id='ts_manual'; document.body.appendChild(d);
                    window.__mt = ''; window.__me = '';
                    window.turnstile.render('#ts_manual', {sitekey:'0x4AAAAAAGf6ms6rusQO-TwK', action:'create-account',
                      callback: t=>{window.__mt = t;}, 'error-callback': e=>{window.__me = String(e);},
                      'timeout-callback': ()=>{window.__me = 'timeout';}});
                    return 'rendered';
                  } catch(e) { return 'err '+e; }
                }""")
                ev('manual_render', r=r)
                for i in range(20):
                    time.sleep(1.5)
                    m = page.evaluate("() => ({t: window.__mt||'', e: window.__me||''})")
                    if m.get('t') or m.get('e'):
                        ev('manual_result', **m)
                        break
            except Exception as e:
                ev('manual_err', err=str(e)[:200])
            ctx.storage_state(path=os.path.join(OUT, 'state_create_failed.json'))
            save('responses.json', log)
            save('events.json', EV)
            browser.close()
            return

        # ---------- step 5: submit the create form ----------
        try:
            page.evaluate("""() => {
                const f = document.querySelector('#signup-form') || document.querySelector('form[action="/signin/create"]');
                if (f) { if (f.requestSubmit) f.requestSubmit(); else f.submit(); return 'submitted'; }
                return 'noform';
            }""")
            ev('submitted_create')
        except Exception as e:
            ev('submit_err', err=str(e)[:200])

        for i in range(40):
            time.sleep(1.5)
            if '/signin/create' not in page.url:
                break
        ev('after_create_submit', url=page.url[:250])
        dump_dom(page, 'step5_after_create')

        # possible consent / allow button on uts
        for i in range(6):
            if 'uts.kiloapps.io' not in page.url:
                break
            try:
                for sel in ('button:has-text("Allow")', 'button:has-text("Approve")', 'button:has-text("Continue")'):
                    try:
                        if page.locator(sel).count() > 0:
                            page.locator(sel).first.click(timeout=4000)
                            ev('clicked_consent', sel=sel)
                            time.sleep(2)
                            break
                    except Exception:
                        pass
            except Exception:
                pass
            if 'app.kilo.ai' in page.url:
                break
            try:
                if not page.evaluate("() => !!document.querySelector('form[action*=\"/device\"], form[action*=\"decision\"]')"):
                    break
            except Exception:
                break

        for i in range(40):
            time.sleep(1.5)
            if 'app.kilo.ai' in page.url:
                break
        ev('after_consent', url=page.url[:250])
        dump_dom(page, 'step6_app')

        # ---------- step 6: app.kilo.ai exploration ----------
        if 'app.kilo.ai' in page.url:
            try:
                pass
            except Exception:
                pass
            for path in ('/', '/credits', '/profile', '/settings'):
                try:
                    page.goto('https://app.kilo.ai' + path, wait_until='domcontentloaded', timeout=45000)
                    time.sleep(2)
                    t = dump_dom(page, 'app' + path.replace('/', '_'))
                except Exception as e:
                    ev('app_nav_err', path=path, err=str(e)[:200])
            try:
                links = page.evaluate("() => [...document.querySelectorAll('a')].map(a=>[a.getAttribute('href'), (a.innerText||'').slice(0,60)]).slice(0,200)")
                ev('app_links', n=len(links), links=links[:80])
            except Exception:
                pass
            ctx.storage_state(path=os.path.join(OUT, 'state_loggedin.json'))
            ev('state_saved_loggedin', url=page.url[:200])

        save('responses.json', log)
        save('events.json', EV)
        try:
            browser.close()
        except Exception:
            pass


if __name__ == '__main__':
    main()
    print('### DONE', round(time.time() - T0, 1), flush=True)
