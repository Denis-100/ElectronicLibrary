"""Browser regression matrix for seven pages in an isolated local demo."""
from pathlib import Path
import os, subprocess, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ['ELIB_BROWSER_OUT']).resolve()
OUT.mkdir(parents=True,exist_ok=True)
ORIGIN='http://127.0.0.1:'+os.getenv('ELIB_TEST_WEB_PORT','18666')
if (os.getenv('ELIB_TEST_ISOLATED_PG') != '1' or os.environ.get('APP_MODE') != 'demo'
        or os.environ.get('DB_HOST') not in ('127.0.0.1', '::1', 'localhost')
        or not os.environ.get('DB_NAME', '').startswith('elib_')):
    raise SystemExit('Use a disposable local PostgreSQL cluster; no working database.')

ROUTES={'/':'#books','/profile':'#profileContent','/staff':'#staffPanel','/analytics':'#analyticsPanel','/logs':'#logsPanel','/users':'#usersPanel','/backups':'#backupsPanel'}
ROLES={'reader':('reader1@example.com',{'/','/profile'}), 'librarian':('librarian@example.com',{'/','/profile','/staff','/analytics','/logs'}),'admin':('admin@example.com',set(ROUTES))}
widths=tuple(int(x) for x in os.getenv('ELIB_WIDTHS','320,390,768,1440').split(','))

with (OUT/'app.log').open('wb') as log:
    env = os.environ | {'LIBRARY_BACKUP_DIR': str(OUT / 'isolated-backups'),
                        'DEV_PERSIST_SESSIONS': 'false'}
    server=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',ORIGIN.rsplit(':',1)[1]],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
    try:
        for attempt in range(60):
            if server.poll() is not None: raise RuntimeError('Local demo exited; see app.log')
            try:
                with urllib.request.urlopen(ORIGIN+'/api/health',timeout=.5) as reply:
                    assert reply.status==200
                break
            except (OSError,urllib.error.URLError): time.sleep(.15)
        else: raise RuntimeError('Local demo did not start')
        with sync_playwright() as driver:
            executable=os.getenv('ELIB_CHROMIUM_PATH')
            args={'executable_path': executable} if executable else {}
            browser=driver.chromium.launch(**args)
            for role,(email,allowed) in ROLES.items():
                ctx=browser.new_context()
                reply=ctx.request.post(ORIGIN+'/api/auth/login',data={'email':email,'password':'demo-password'})
                assert reply.status==200,(role,reply.status)
                page=ctx.new_page()
                errors=[]; broken_assets=[]
                page.on('pageerror',lambda error: errors.append(str(error)))
                page.on('response', lambda r: broken_assets.append((r.status,r.url)) if '/static/' in r.url and r.status>=400 else None)
                for width in widths:
                    page.set_viewport_size({'width':width,'height':920})
                    for route,panel in ROUTES.items():
                        response=page.goto(ORIGIN+route,wait_until='networkidle')
                        assert response.status==200,(role,width,route,response.status)
                        expect(page.locator('#accountRole')).to_be_visible()
                        expect(page.locator('#signOut')).to_be_visible()
                        assert page.locator('main h1').count()==1,(role,width,route,'heading count')
                        if route in allowed:
                            expect(page.locator(panel)).to_be_visible()
                        else: expect(page.locator(panel)).to_be_hidden()
                        if route == "/staff" and route in allowed:
                            switch = page.locator(".staff-mobile-switch")
                            if width < 1100:
                                expect(page.locator("#circulation")).to_be_visible()
                                expect(page.locator("#bookFund")).to_be_hidden()
                                expect(page.locator("#staffReturns")).to_be_hidden()
                                switch.get_by_role("button", name="Фонд").click()
                                expect(page.locator("#staffBooks tr").first).to_be_visible()
                                page.evaluate("window.scrollTo(0, 1000)")
                                assert page.evaluate("window.scrollY") > 500
                                assert switch.bounding_box()["y"] < 100
                                switch.get_by_role("button", name="Активные выдачи").click()
                                expect(page.locator("#staffReturns")).to_be_visible()
                                expect(page.locator("#bookFund")).to_be_hidden()
                            else:
                                expect(switch).to_be_hidden()
                                expect(page.locator("#bookFund")).to_be_visible()
                                expect(page.locator("#circulation")).to_be_visible()
                                expect(page.locator("#staffReturns")).to_be_visible()
                        dims=page.evaluate('''() => ({view:innerWidth, body:document.documentElement.scrollWidth})''')
                        assert dims['body']<=dims['view'],(role,width,route,dims)
                        assert not errors and not broken_assets,(role,width,route,errors,broken_assets)
                        if role=='admin' and width in (390,1440):
                            page.screenshot(path=str(OUT/f'{route.strip("/") or "catalog"}-{width}.png'),full_page=False)
                    print(f'PASS {role} {width}px: 7 routes, navigation, permissions, no overflow or JS/asset errors',flush=True)
                if role=='librarian':
                    page.goto(ORIGIN+'/staff',wait_until='networkidle')
                    switch=page.locator(".staff-mobile-switch")
                    if switch.is_visible():
                        switch.get_by_role("button",name="Фонд").click()
                    expect(page.locator('#staffBooks').get_by_text('Братство кольца')).to_be_visible()
                    page.locator('#staffSearch').fill('Лунный камень')
                    expect(page.locator('#staffBooks').get_by_text('Лунный камень')).to_be_visible()
                    expect(page.locator('#staffBooks').get_by_text('Братство кольца')).not_to_be_visible()
                    page.locator('#newBook').click()
                    expect(page.locator('#bookDialog')).to_be_visible()
                    page.keyboard.press('Escape')
                    expect(page.locator('#bookDialog')).to_be_hidden()
                ctx.close()
            browser.close()
    finally:
        server.terminate()
        try: server.wait(8)
        except subprocess.TimeoutExpired: server.kill(); server.wait()
