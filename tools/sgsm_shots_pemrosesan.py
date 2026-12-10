import asyncio
from playwright.async_api import async_playwright
BASE = 'https://127.0.0.1:18443'
STEPS = ['kamera', 'gambar', 'deteksi', 'penilaian', 'waktu', 'alarm', 'uji', 'riwayat']
OUT = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "results" / "sgsm")
OVER = """() => [document.documentElement.scrollWidth, window.innerWidth,
  [...document.querySelectorAll('.card')].filter(c => c.scrollWidth > c.clientWidth + 2).map(c => c.className)]"""


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', headless=True)
        errors = []
        for vp, tag in (({'width': 1440, 'height': 900}, 'desk'), ({'width': 390, 'height': 844}, 'mobile')):
            page = await b.new_page(ignore_https_errors=True, viewport=vp)
            page.on('console', lambda m, t=tag: errors.append(f'{t}: {m.text}') if m.type == 'error' and '401' not in m.text else None)
            page.on('pageerror', lambda e, t=tag: errors.append(f'{t}: PAGEERROR {e}'))
            await page.goto(BASE + '/')
            await page.fill('input[name=user]', 'kiro')
            await page.fill('input[name=password]', 'kiro-dev-pass-1')
            await page.click('button[type=submit]')
            await page.wait_for_selector('#app:not([hidden])')
            await page.wait_for_timeout(3500)  # sampler + sync fill in sbx data
            for step in (STEPS if tag == 'desk' else ['kamera', 'penilaian', 'waktu', 'uji']):
                await page.goto(f'{BASE}/#pemrosesan/{step}')
                await page.wait_for_selector('.pp-body h2')
                await page.wait_for_timeout(1500 if step == 'uji' else 500)
                print(tag, step, 'overflow', await page.evaluate(OVER), '|', (await page.inner_text('.pp-body'))[:90].replace('\n', ' | '))
                await page.screenshot(path=f'{OUT}/pp-{tag}-{step}.png', full_page=True)
            if tag == 'desk':
                await page.goto(f'{BASE}/#pemrosesan/penilaian')
                await page.wait_for_selector('.pp-body h2')
                await page.fill('#pp-det-ppe_conf', '0.5')
                await page.wait_for_timeout(300)
                print('savebar:', (await page.inner_text('.savebar')).replace('\n', ' | '), '| nav dot:', await page.locator('.pp-nav a.on .dot').count())
                await page.click('.pp-nav a[href="#pemrosesan/waktu"]')
                await page.wait_for_timeout(300)
                print('waktu kepekaan active:', await page.inner_text('.seg.big button.on'))
                await page.click('.seg.big button:has-text("Tahan alarm palsu")')
                await page.wait_for_timeout(300)
                print('after preset:', await page.inner_text('.seg.big button.on'), '|', (await page.inner_text('.summary')).replace('\n', ' | '))
                await page.click('.savebar button.primary')
                await page.wait_for_timeout(1200)
                print('saved, bar hidden:', not await page.is_visible('.savebar'), '| status:', (await page.inner_text('.pp-status')).replace('\n', ' '))
                await page.select_option('.pp-scope select', 'cam-1')
                await page.wait_for_timeout(400)
                await page.click('.pp-nav a[href="#pemrosesan/kamera"]')
                await page.wait_for_timeout(400)
                await page.screenshot(path=f'{OUT}/pp-desk-kamera-cam1.png', full_page=True)
                print('cam-1 sensor note:', await page.inner_text('.pp-sec .note.warn'))
                print('cam-1 ae_level range:', await page.get_attribute('#pp-sensor-ae_level', 'min'), await page.get_attribute('#pp-sensor-ae_level', 'max'))
            await page.close()
        print('console errors:', errors)
        await b.close()
asyncio.run(main())
