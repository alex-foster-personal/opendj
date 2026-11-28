// Layout probe: screenshot a route at the capture size in a skin and list visible testids with boxes.
// Usage: node probe.mjs <base> <outdir> <WxH> <gothic|main> <route> [waitMs]
import { openBrowser, newTake, SKINS, sleep, gotoInSkin } from './rig.mjs';
import { writeFileSync, mkdirSync } from 'node:fs';
const [BASE, OUT, VP, SKIN, ROUTE, WAIT] = process.argv.slice(2);
const [W, H] = VP.split('x').map(Number);
mkdirSync(OUT, { recursive: true });
const b = await openBrowser();
const t = await newTake(b, `${OUT}/tmp`, { width: W, height: H, skin: SKINS[SKIN] });
await sleep(1); try { await gotoInSkin(t.page, `${BASE}${ROUTE}?launch=0&muted=1`, SKINS[SKIN], process.env.READY); } catch (e) { console.log('SKIN', e.message); }
await sleep(Number(WAIT ?? 15000));
const name = `${SKIN}${ROUTE.replace(/\W+/g, '_')}`;
await t.page.screenshot({ path: `${OUT}/${name}.png` });
const ids = await t.page.evaluate(() => [...document.querySelectorAll('[data-testid]')].map((e) => { const r = e.getBoundingClientRect(); return r.width > 0 ? `${e.getAttribute('data-testid')}\t${Math.round(r.x)},${Math.round(r.y)},${Math.round(r.width)},${Math.round(r.height)}` : null; }).filter(Boolean));
const skin = await t.page.evaluate(() => ({ html: { ...document.documentElement.dataset }, body: { ...document.body.dataset }, prefs: localStorage.getItem('mdt.rb.ui-prefs.v1')?.slice(0, 300) }));
writeFileSync(`${OUT}/${name}.testids.txt`, ids.join('\n'));
console.log(name, ids.length, JSON.stringify(skin));
await t.ctx.close(); await b.close();
