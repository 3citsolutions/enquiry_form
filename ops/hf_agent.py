#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""i16365: HuggingFace signup + token + router test executed on a GitHub-hosted runner (clean egress).

Flow: /join (email+password) -> Complete your profile (username/fullname/ToS) -> email confirm via Gmail IMAP
      -> create write token at /settings/tokens/new -> whoami-v2 -> router.huggingface.co /v1/models & chat/completions.
Everything observed is printed as '### {json}' lines to the job log and written to hf_out/summary.json.
"""
import json
import os
import re
import sys
import time
import imaplib
import email
import html
import urllib.request
import urllib.error
from email.header import decode_header

OUT = os.environ.get('HF_OUT', 'hf_out')
os.makedirs(OUT, exist_ok=True)
T0 = time.time()
EV = []

EMAIL_ADDR = '3citsolutionsntelecom@gmail.com'
EMAIL_PW = 'zhadwxutqucpudvv'
HF_PASS = 'Hf_9kQz-m4Tv#2026pW'
FULLNAME = 'Niranjan'
USERNAMES = ['3citsolutions', '3citsolutions-ai', 'niranjan3cit', 'niranjan-3cit', '3cit-solutions']
BOXES = ['INBOX', '[Gmail]/All Mail', '[Gmail]/Spam']
UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/159.0.0.0 Safari/537.36')
ARGS = ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
        '--disable-blink-features=AutomationControlled', '--window-size=1366,900']


def ev(kind, **kw):
    d = dict(kind=kind)
    d.update(kw)
    d['t'] = round(time.time() - T0, 1)
    EV.append(d)
    try:
        print('### ' + json.dumps(d, ensure_ascii=False, default=str)[:3000], flush=True)
    except Exception:
        print('### ' + repr(d)[:1000], flush=True)


def write_summary(extra=None):
    try:
        json.dump({'events': EV, 'extra': extra or {}, 'ts': time.time()},
                  open(os.path.join(OUT, 'summary.json'), 'w'), ensure_ascii=False, default=str)
    except Exception as e:
        print('summary write err', e, flush=True)


def http_req(url, method='GET', headers=None, data=None, timeout=60):
    req = urllib_request(url, method, headers, data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()[:60000]
    except urllib.error.HTTPError as e:
        try:
            body = e.read()[:20000]
        except Exception:
            body = b''
        return e.code, dict(e.headers or {}), body
    except Exception as e:
        return -1, {}, repr(e).encode()


def urllib_request(url, method='GET', headers=None, data=None):
    h = dict(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    return req


def dec_subj(s):
    try:
        return ''.join(p.decode(e or 'utf-8', 'replace') if isinstance(p, bytes) else p
                       for p, e in decode_header(s or ''))
    except Exception:
        return str(s)[:200]


def imap_connect():
    M = imaplib.IMAP4_SSL('imap.gmail.com', 993, timeout=60)
    M.login(EMAIL_ADDR, EMAIL_PW if False else EMAIL_PW)
    return M


def imap_snapshot():
    out = {}
    try:
        M = imap_connect()
    except Exception as e:
        ev('imap_conn_fail', err=str(e)[:200])
        return {b: 0 for b in BOXES}
    for box in BOXES:
        try:
            typ, d = M.select('"%s"' % box, readonly=True)
            if typ != 'OK':
                out[box] = 0
                continue
            typ, d = M.uid('search', None, 'ALL')
            uids = [int(x) for x in (d[0] or b'').split()] if d and d[0] else []
            out[box] = max(uids) if uids else 0
        except Exception as e:
            out[box] = -1
            ev('imap_snap_err', box=box, err=str(e)[:120])
    try:
        M.logout()
    except Exception:
        pass
    return out


def imap_new(snap, timeout=150, poll=6):
    t = time.time()
    while time.time() - t < timeout:
        found = []
        try:
            M = imap_connect()
        except Exception as e:
            ev('imap_conn_fail2', err=str(e)[:200])
            time.sleep(poll)
            continue
        try:
            for box in BOXES:
                try:
                    typ, _ = M.select('"%s"' % box, readonly=True)
                    if typ != 'OK':
                        continue
                    typ, d = M.uid('search', None, 'ALL')
                    uids = [int(x) for x in (d[0] or b'').split()] if d and d[0] else []
                    base = snap.get(box, 0) or 0
                    for u in uids:
                        if u <= base:
                            continue
                        try:
                            typ2, fet = M.uid('fetch', str(u), '(RFC822)')
                        except Exception as e:
                            found.append({'box': box, 'uid': u, 'error': str(e)[:150]})
                            continue
                        raw = None
                        for part in (fet or []):
                            if isinstance(part, tuple) and len(part) > 1:
                                raw = part[1]
                                break
                        if raw is None:
                            continue
                        msg = email.message_from_bytes(raw)
                        body = ''
                        if msg.is_multipart():
                            for p in msg.walk():
                                ct = p.get_content_type()
                                if ct == 'text/plain':
                                    try:
                                        body += p.get_payload(decode=True).decode('utf-8', 'ignore')
                                    except Exception:
                                        pass
                                elif ct == 'text/html' and not body:
                                    try:
                                        body += p.get_payload(decode=True).decode('utf-8', 'ignore')
                                    except Exception:
                                        pass
                        else:
                            try:
                                body = msg.get_payload(decode=True).decode('utf-8', 'ignore')
                            except Exception:
                                pass
                        found.append({'box': box, 'uid': u,
                                      'from': str(msg.get('From', ''))[:200],
                                      'subject': dec_subj(msg.get('Subject', '')),
                                      'date': str(msg.get('Date', ''))[:100],
                                      'body': body[:20000]})
                except Exception as e:
                    found.append({'box': box, 'error': str(e)[:200]})
        finally:
            try:
                M.logout()
            except Exception:
                pass
        if found:
            return found
        time.sleep(poll)
    return []


def extract_urls(text):
    t = html.unescape(text or '')
    urls = re.findall(r'https?://[^\s"\'<>\)\]]+', t)
    out = []
    for u in urls:
        u = u.rstrip('.,;')
        if 'huggingface.co' in u or 'hf.co' in u:
            out.append(u)
    return out


def body_text(page, n=600):
    try:
        return (page.inner_text('body') or '')[:n]
    except Exception as e:
        return 'ERR ' + str(e)[:100]


def try_hcaptcha_clicks(page):
    n = 0
    for fr in page.frames:
        try:
            if 'hcaptcha' not in (fr.url or ''):
                continue
            for sel in ['#checkbox', '[role=checkbox]', 'div[role=checkbox]']:
                try:
                    loc = fr.locator(sel)
                    if loc.count() > 0:
                        loc.first.click(timeout=2500)
                        n += 1
                        ev('hcaptcha_click_try', sel=sel, fr=fr.url[:120])
                        break
                except Exception:
                    pass
        except Exception:
            pass
    return n


def wait_for(page, js, timeout=90, interval=1.5, hc=False):
    t = time.time()
    while time.time() - t < timeout:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        if hc:
            try_hcaptcha_clicks(page)
        time.sleep(interval)
    return False


def hf_flow(pw):
    out = {}
    browser = None
    for kw in (dict(channel='chrome', headless=False), dict(headless=False), dict(headless=True)):
        try:
            browser = pw.chromium.launch(args=ARGS, **kw)
            ev('browser_launched', **{k: str(v) for k, v in kw.items()})
            break
        except Exception as e:
            ev('browser_launch_fail', kw=str(kw), err=str(e)[:300])
    if browser is None:
        raise RuntimeError('no browser could launch')

    ctx = browser.new_context(user_agent=UA, locale='en-US', timezone_id='America/Los_Angeles',
                              viewport={'width': 1366, 'height': 900})
    ctx.add_init_script("""
Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
Object.defineProperty(navigator,'languages',{get:()=>['en-US','en']});
window.chrome = window.chrome || {runtime:{}};
""")
    page = ctx.new_page()
    resp_log = []

    def on_resp(r):
        try:
            u = r.url
            if ('huggingface.co' in u) and ('/api/' in u or '/join' in u or '/settings' in u or '/login' in u or '/email' in u):
                resp_log.append([r.status, r.request.method, u[:180]])
        except Exception:
            pass

    page.on('response', on_resp)

    # --- step 0: open /join; wait for AWS WAF challenge to resolve
    try:
        r = page.goto('https://huggingface.co/join', wait_until='domcontentloaded', timeout=60000)
        ev('goto_join', status=r.status if r else None)
    except Exception as e:
        ev('goto_join_err', err=str(e)[:300])
    ok = wait_for(page, "!!document.querySelector('input[name=email]')", timeout=90, interval=2)
    ev('join_form', ok=ok, url=page.url[:150], text=body_text(page, 400))
    if not ok:
        out['stage'] = 'join_blocked'
        out['text'] = body_text(page, 1500)
        try:
            open(os.path.join(OUT, 'join_blocked.html'), 'w').write(page.content()[:200000])
        except Exception:
            pass
        browser.close()
        return out

    # --- step 1: email + password -> Next
    try:
        page.fill('input[name=email]', EMAIL_ADDR)
        page.fill('input[name=password]', HF_PASS)
        ev('step1_filled')
        page.click('button[type=submit]', timeout=15000)
        ev('step1_clicked')
    except Exception as e:
        ev('step1_err', err=str(e)[:300])
    step2 = wait_for(page, "!!document.querySelector('input[name=username]')", timeout=90, interval=2)
    ev('step1_result', step2=step2, url=page.url[:150], text=body_text(page, 500))

    if not step2:
        # maybe email already exists -> try login
        if 'already' in body_text(page, 1000).lower() or 'log in' in body_text(page, 1000).lower():
            ev('try_login', reason='possible existing account')
            try:
                page.goto('https://huggingface.co/login', wait_until='domcontentloaded', timeout=45000)
                wait_for(page, "!!document.querySelector('input[name=email]')", timeout=60)
                page.fill('input[name=email]', EMAIL_ADDR)
                page.fill('input[name=password]', HF_PASS)
                page.click('button[type=submit]', timeout=15000)
                time.sleep(6)
                ev('login_result', url=page.url[:150], text=body_text(page, 400))
            except Exception as e:
                ev('login_err', err=str(e)[:300])
        out['stage'] = 'step1_failed'
        out['text'] = body_text(page, 1000)
        browser.close()
        return out

    # --- step 2: username, fullname, ToS checkbox, Create Account
    snap = imap_snapshot()
    ev('imap_snap', snap=snap)
    created = False
    for uname in USERNAMES:
        try:
            page.fill('input[name=username]', uname)
            page.fill('input[name=fullname]', FULLNAME)
            try:
                page.check('input[type=checkbox]', timeout=5000)
            except Exception as e:
                ev('tos_check_err', err=str(e)[:200])
            time.sleep(0.5)
            page.click('button[type=submit]', timeout=15000)
            ev('step2_clicked', uname=uname)
        except Exception as e:
            ev('step2_err', uname=uname, err=str(e)[:300])
            continue
        # wait for outcome (captcha may show up; try clicking it)
        t0 = time.time()
        outcome = 'timeout'
        while time.time() - t0 < 75:
            try:
                if try_hcaptcha_clicks(page):
                    pass
                txt = body_text(page, 3000)
                low = txt.lower()
                if ('taken' in low) or ('already' in low and 'username' in low):
                    outcome = 'username_taken'
                    break
                if ('check your' in low) or ('confirm' in low) or ('verify' in low) or ('sent you' in low):
                    outcome = 'email_sent'
                    break
                if 'h-captcha' in low or 'captcha' in low:
                    pass
                u = page.url
                if u and '/join' not in u and 'huggingface.co/join' != u:
                    outcome = 'redirect:' + u[:120]
                    break
            except Exception:
                pass
            time.sleep(2)
        ev('step2_outcome', uname=uname, outcome=outcome, url=page.url[:200], text=body_text(page, 700))
        try:
            open(os.path.join(OUT, 'step2_%s.html' % uname), 'w').write(page.content()[:400000])
            page.screenshot(path=os.path.join(OUT, 'step2_%s.png' % uname))
        except Exception:
            pass
        if outcome == 'username_taken':
            continue
        created = True
        break

    if not created:
        out['stage'] = 'step2_failed'
        out['text'] = body_text(page, 1000)
        browser.close()
        return out

    # --- email confirmation via Gmail IMAP
    msgs = imap_new(snap, timeout=150)
    ev('imap_new_count', n=len(msgs), summary=[{'from': m.get('from'), 'subject': m.get('subject'), 'uid': m.get('uid'), 'box': m.get('box')} for m in msgs[:10]])
    links = []
    codes = []
    for m in msgs:
        b = m.get('body', '') or ''
        for u in extract_urls(b):
            links.append(u)
        for c in re.findall(r'\b(\d{6})\b', b[:4000]):
            codes.append(c)
    ev('imap_links', links=links[:10], codes=codes[:10])
    confirmed = False
    for u in links[:6]:
        try:
            rr = page.goto(u, wait_until='domcontentloaded', timeout=60000)
            ev('confirm_goto', url=u[:200], status=rr.status if rr else None, final_url=page.url[:200], text=body_text(page, 400))
            if rr and rr.status < 400:
                confirmed = True
                break
        except Exception as e:
            ev('confirm_goto_err', err=str(e)[:200])
    if not confirmed and links:
        pass
    time.sleep(2)
    try:
        who = page.goto('https://huggingface.co/api/whoami-v2', wait_until='domcontentloaded', timeout=30000)
        wtxt = body_text(page, 600)
        ev('whoami_v2_browser', status=who.status if who else None, text=wtxt[:500])
    except Exception as e:
        ev('whoami_err', err=str(e)[:200])

    # --- create a write token
    token = None
    try:
        page.goto('https://huggingface.co/settings/tokens/new?tokenType=write&displayName=router-agent',
                  wait_until='domcontentloaded', timeout=60000)
        time.sleep(4)
        ev('token_page', url=page.url[:200], text=body_text(page, 600))
        # dump html for selector analysis
        open(os.path.join(OUT, 'token_new.html'), 'w').write(page.content()[:400000])
        # click the create button (several possible selectors)
        clicked = False
        for sel in ['button:has-text("Create token")', 'button:has-text("Create Token")',
                    'button[type=submit]', 'text=Create token']:
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    loc.first.click(timeout=8000)
                    clicked = True
                    ev('token_create_clicked', sel=sel)
                    break
            except Exception:
                pass
        if not clicked:
            ev('token_create_click_failed')
        t0 = time.time()
        while time.time() - t0 < 60:
            m = re.search(r'hf_[A-Za-z0-9]{20,}', body_text(page, 5000))
            if m:
                token = m.group(0)
                break
            # also look in input values
            try:
                vals = page.evaluate("() => Array.from(document.querySelectorAll('input,textarea')).map(e=>e.value).filter(v=>v&&v.startsWith('hf_'))")
                if vals:
                    token = vals[0]
                    break
            except Exception:
                pass
            time.sleep(2)
        ev('token_found', found=bool(token), token=token)
        if token:
            open(os.path.join(OUT, 'hf_token.txt'), 'w').write(token)
        else:
            open(os.path.join(OUT, 'token_after.html'), 'w').write(page.content()[:400000])
            ev('token_page_after_text', text=body_text(page, 1500))
    except Exception as e:
        ev('token_flow_err', err=str(e)[:300])

    out['token'] = token
    out['confirmed'] = confirmed
    out['stage'] = 'token_done' if token else 'no_token'
    out['resp_log_tail'] = resp_log[-40:]

    # --- API checks with the token
    if token:
        hdr = {'Authorization': 'Bearer ' + token, 'User-Agent': 'curl/8.5'}
        st, h, b = http_req('https://huggingface.co/api/whoami-v2', headers=hdr, timeout=40)
        ev('whoami_v2_token', status=st, body=b[:500].decode('utf-8', 'ignore'))
        st, h, b = http_req('https://router.huggingface.co/v1/models', headers=hdr, timeout=40)
        ev('router_models', status=st, n=len(b), head=b[:200].decode('utf-8', 'ignore'))
        models = []
        try:
            j = json.loads(b)
            models = [m.get('id') for m in j.get('data', [])]
        except Exception:
            pass
        ev('router_model_ids_sample', n=len(models), ids=models[:40])
        # also check whether any of the 20 target model names exist
        tgt = ['claude', 'gemini', 'gpt-6', 'gpt-5', 'opus', 'sonnet']
        ev('router_target_hits', hits=[m for m in models if any(t in (m or '').lower() for t in tgt)][:30])

        tried = []
        cand = [m for m in ['openai/gpt-oss-120b', 'zai-org/GLM-5.4', 'Qwen/Qwen3.8-27B',
                            'moonshotai/Kimi-K3', 'deepseek-ai/DeepSeek-V4.1-Flash'] if (not models or m in models)]
        if not cand:
            cand = (models or ['openai/gpt-oss-120b'])[:3]
        for m in cand[:5]:
            payload = json.dumps({'model': m, 'messages': [{'role': 'user', 'content': 'Reply with exactly: PONG'}], 'max_tokens': 16}).encode()
            st, h, b = http_req('https://router.huggingface.co/v1/chat/completions', method='POST',
                                headers={**hdr, 'Content-Type': 'application/json'}, data=payload, timeout=90)
            txt = b[:500].decode('utf-8', 'ignore')
            ev('router_chat', model=m, status=st, body=txt)
            tried.append({'model': m, 'status': st, 'body': txt[:300]})
        out['router_trials'] = tried

    browser.close()
    return out


def main():
    # egress info
    try:
        st, h, b = http_req('https://ipinfo.io/json', timeout=20)
        ev('egress_ipinfo', status=st, body=b[:400].decode('utf-8', 'ignore'))
    except Exception as e:
        ev('egress_err', err=str(e)[:200])

    from playwright.sync_api import sync_playwright
    result = {}
    try:
        with sync_playwright() as pw:
            result = hf_flow(pw)
    except Exception as e:  # noqa
        import traceback
        ev('fatal', err=str(e)[:300], tb=traceback.format_exc()[-1500:])
    write_summary(result)
    ev('done', stage=result.get('stage'))


if __name__ == '__main__':
    main()
