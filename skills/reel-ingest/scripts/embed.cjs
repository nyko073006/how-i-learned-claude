// Laedt Folien oeffentlicher Instagram-Posts ueber die Einbettungsseite.
// Aufruf: node embed.cjs <ZIELORDNER> <shortcode> [<shortcode> ...]
// Exit 0: alle Posts vollstaendig. 1: mindestens einer fehlt oder ist unvollstaendig. 2: falscher Aufruf.
const fs = require('fs'), os = require('os'), path = require('path');
const [, , out, ...codes] = process.argv;
if (!out || !codes.length || codes.some(c => !/^[A-Za-z0-9_-]{5,40}$/.test(c))) {
  console.error('Aufruf: node embed.cjs <ZIELORDNER> <shortcode> [<shortcode> ...]');
  process.exit(2);
}
function ladePlaywright() {
  const orte = [process.env.PLAYWRIGHT_PFAD, 'playwright', path.join(os.homedir(), '.claude/node_modules/playwright')];
  for (const o of orte.filter(Boolean)) { try { return require(o); } catch (e) { if (e.code !== 'MODULE_NOT_FOUND') throw e; } }
  console.error('Playwright nicht gefunden. Installieren oder PLAYWRIGHT_PFAD setzen.');
  process.exit(2);
}
const { chromium } = ladePlaywright();
const MAX_KLICKS = 22;
(async () => {
  let fehler = 0;
  const b = await chromium.launch({ headless: true });
  const ctx = await b.newContext({ locale: 'de-DE', viewport: { width: 700, height: 1100 } });
  for (const c of codes) {
    const p = await ctx.newPage();
    try {
      const antwort = await p.goto(`https://www.instagram.com/p/${c}/embed/captioned/`, { waitUntil: 'domcontentloaded', timeout: 30000 });
      if (!antwort || !antwort.ok()) throw new Error(`HTTP ${antwort ? antwort.status() : 'ohne Antwort'}`);
      await p.waitForTimeout(2500);
      const seen = new Map(); let videos = 0, klicks = 0; const probleme = [];
      const sammle = async () => {
        const r = await p.evaluate(() => ({ src: [...document.images].filter(i => i.naturalWidth >= 500).map(i => i.src), v: document.querySelectorAll('video').length }));
        for (const s of r.src) { const k = new URL(s).pathname; if (!seen.has(k)) seen.set(k, s); }
        videos = Math.max(videos, r.v);
      };
      await sammle();
      const weiter = () => p.locator('button[aria-label="Weiter"],[role=button][aria-label="Weiter"]').first();
      const nochWas = async () => (await weiter().count()) > 0 && await weiter().isVisible();
      while (await nochWas()) {
        if (klicks >= MAX_KLICKS) { probleme.push(`nach ${MAX_KLICKS} Klicks abgebrochen`); break; }
        try { await weiter().click({ timeout: 3000 }); } catch (e) { probleme.push('Klick auf Weiter gescheitert'); break; }
        klicks++; await p.waitForTimeout(600); await sammle();
      }
      // Jede Folie muss ein Bild geliefert haben. Langsame Bilder bekommen noch bis zu 4 s.
      for (let n = 0; n < 8 && seen.size < klicks + 1; n++) { await p.waitForTimeout(500); await sammle(); }
      if (seen.size && seen.size < klicks + 1) probleme.push(`nur ${seen.size} Bilder bei ${klicks + 1} Folien (Video-Folie oder nicht geladen)`);
      const text = await p.evaluate(() => document.body.innerText);
      let i = 0;
      const d = path.join(out, c); fs.mkdirSync(d, { recursive: true });
      fs.writeFileSync(path.join(d, 'text.txt'), text);
      const bilder = [];
      for (const s of seen.values()) {
        const r = await ctx.request.get(s);
        const daten = r.ok() ? await r.body() : Buffer.alloc(0);
        if (daten.length > 1000 && daten[0] === 0xFF && daten[1] === 0xD8 && daten[2] === 0xFF) bilder.push(daten);
        else probleme.push(`Bild unbrauchbar (HTTP ${r.status()}, ${daten.length} Byte, kein JPEG?)`);
      }
      if (!bilder.length) probleme.push('kein Bild: ' + text.slice(0, 120).replace(/\s+/g, ' '));
      // Fruehere Bilder nur ersetzen, wenn dieser Lauf vollstaendig war; sonst bleiben sie liegen.
      const alte = fs.readdirSync(d).filter(f => /^\d{2}\.jpg$/.test(f));
      if (alte.length && probleme.length) probleme.push(`${alte.length} fruehere Bilder behalten`);
      else {
        for (const f of alte) fs.unlinkSync(path.join(d, f));
        for (const daten of bilder) fs.writeFileSync(path.join(d, `${String(++i).padStart(2, '0')}.jpg`), daten);
      }
      if (probleme.length) fehler++;
      console.log(c, 'folien', i, 'klicks', klicks, 'video', videos, probleme.length ? 'UNVOLLSTAENDIG ' + probleme.join('; ') : 'ok');
    } catch (e) { fehler++; console.log(c, 'FEHLER', String(e).slice(0, 160)); }
    await p.close();
  }
  await b.close();
  process.exit(fehler ? 1 : 0);
})().catch(e => { console.error('FEHLER', String(e).slice(0, 200)); process.exit(1); });
