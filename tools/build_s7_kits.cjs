/* Draws the 15 Season 7 jerseys that services/s7/kit.py puts under a player's head.

   node tools/build_s7_kits.cjs        (needs Playwright's Chromium; run it only after changing a design)

   For each team, in assets/cmu_s7/kits: KEY.webp (the jersey, neck left open), KEY-collar.webp (what lies over
   the neck) and KEY-shirt.webp (the back, for a player nobody has drawn). The number and the name are written by
   the bot. The drawings are on a grid 600 wide; the first two start at y = 26. */
"use strict";
const { chromium } = require("playwright"), fs = require("fs"), path = require("path");
const ART = path.join(__dirname, "..", "assets", "cmu_s7"), OUT = path.join(ART, "kits"), WIDE = 640;
const TEAMS = JSON.parse(fs.readFileSync(path.join(ART, "teams.json"), "utf8"));
const R = (n, f) => Array.from({ length: n }, (_, i) => f(i)).join("");

/* Each team's own pattern: p its colour, d the deep one, a the light accent. */
const PAT={
AKT:(c)=>R(6,i=>`<path d="M${20+i*105} 640 L${70+i*105} 520 L${42+i*105} 520 L${100+i*105} 372 L${88+i*105} 480 L${118+i*105} 480 Z" fill="${c.a}" opacity=".34"/>`),
BBA:(c)=>R(4,r=>R(14,i=>`<path d="M${i*46} ${470+r*46} l23 -30 l23 30Z" fill="${c.d}" opacity="${.35+r*.15}"/>`))+R(14,i=>`<path d="M${i*46+23} 418 l11 14 l-11 14 l-11 -14Z" fill="${c.d}" opacity=".35"/>`),
DHB:(c)=>R(3,r=>`<path d="M0 640 ${R(9,i=>`L${i*75} ${560-r*48+(i%2)*46} L${i*75+30} ${470-r*46+(i%3)*22}`)} L600 640Z" fill="${r==2?c.a:c.d}" opacity="${[.5,.3,.16][r]}"/>`),
GJS:(c)=>R(6,i=>`<path d="M${95+i*92} 395 C${140+i*92} 470 ${95+i*92} 540 ${50+i*92} 640 L${82+i*92} 640 C${142+i*92} 540 ${158+i*92} 470 ${95+i*92} 395Z" fill="${c.d}" opacity=".6"/>`),
GGL:(c)=>R(7,r=>R(12,i=>`<path d="M${i*54+(r%2)*27-27} ${400+r*36} l27 -15 l27 15 v26 l-27 15 l-27 -15Z" fill="none" stroke="${c.a}" stroke-width="3" opacity="${.12+r*.05}"/>`)),
HYD:(c)=>R(5,r=>`<path d="M60 ${440+r*42} L300 ${560+r*42} L540 ${440+r*42} v16 L300 ${576+r*42} L60 ${456+r*42}Z" fill="${c.a}" opacity="${.55-r*.08}"/>`),
HYL:(c)=>R(17,i=>`<path d="M300 640 L${-200+i*62} 330 L${-172+i*62} 330Z" fill="${c.d}" opacity=".34"/>`),
LRJ:(c)=>R(3,r=>R(9,i=>`<path d="M${i*72-10+(r%2)*36} ${520+r*62} v-34 C${i*72-10+(r%2)*36} ${466+r*62} ${i*72+12+(r%2)*36} ${462+r*62} ${i*72+22+(r%2)*36} ${442+r*62} C${i*72+32+(r%2)*36} ${462+r*62} ${i*72+54+(r%2)*36} ${466+r*62} ${i*72+54+(r%2)*36} ${486+r*62} v34Z" fill="${c.d}" opacity="${.3+r*.12}" stroke="${c.a}" stroke-opacity=".5" stroke-width="3"/>`)),
KTK:(c)=>R(6,i=>`<path d="M-20 ${430+i*38} q54 -40 108 0 t108 0 t108 0 t108 0 t108 0 t108 0 v15 q-54 40 -108 0 t-108 0 t-108 0 t-108 0 t-108 0 t-108 0Z" fill="${c.d}" opacity="${.22+i*.08}"/>`),
LKN:(c)=>R(7,i=>`<path d="M${40+i*90} 640 C${0+i*90} 560 ${40+i*90} 470 ${110+i*90} 410 C${100+i*90} 480 ${95+i*90} 560 ${58+i*90} 640Z" fill="${c.d}" opacity=".4"/><path d="M${46+i*90} 640 C${40+i*90} 560 ${66+i*90} 490 ${104+i*90} 424" stroke="${c.a}" stroke-width="3" fill="none" opacity=".6"/>`),
ROB:(c)=>[[0,430,170,380,120,560,.45],[170,380,300,470,120,560,.18],[300,470,440,390,420,590,.4],[440,390,620,450,420,590,.2],[120,560,300,470,260,660,.5],[300,470,420,590,260,660,.28],[620,450,420,590,600,660,.5]].map((q,i)=>`<path d="M${q[0]} ${q[1]}L${q[2]} ${q[3]}L${q[4]} ${q[5]}Z" fill="${i%2?'#fff':c.d}" opacity="${q[6]}"/>`).join(''),
PRA:(c)=>R(7,i=>`<circle cx="620" cy="640" r="${90+i*62}" fill="none" stroke="${i%2?c.a:c.d}" stroke-width="16" opacity="${.5-i*.03}"/>`),
TRT:(c)=>R(6,r=>`<path d="M${300-40-r*46} ${412+r*36} h${80+r*92} v36 h-${80+r*92}Z" fill="${c.d}" opacity="${.24+r*.07}"/><path d="M${300-40-r*46} ${412+r*36} h${80+r*92}" stroke="${c.a}" stroke-width="4" opacity=".55"/>`),
VIM:(c)=>R(6,i=>`<path d="M300 ${600+i*10} C${200-i*20} ${560-i*10} ${120-i*20} ${490-i*18} ${70+i*8} ${400-i*4} C${110} ${520-i*10} ${200} ${590-i*6} 300 ${628+i*10}Z" fill="${i%2?c.a:c.d}" opacity=".42"/><path d="M300 ${600+i*10} C${400+i*20} ${560-i*10} ${480+i*20} ${490-i*18} ${530-i*8} ${400-i*4} C490 ${520-i*10} 400 ${590-i*6} 300 ${628+i*10}Z" fill="${i%2?c.a:c.d}" opacity=".42"/>`),
TDR:(c)=>R(6,r=>R(12,i=>`<path d="M${i*56+(r%2)*28-28} ${440+r*34} q28 58 56 0Z" fill="${c.d}" opacity="${.2+r*.09}" stroke="${c.a}" stroke-opacity=".3" stroke-width="2"/>`))};
const ACC={AKT:'#f0c05a',BBA:'#ffffff',DHB:'#d9f3ff',GJS:'#ffd08a',GGL:'#e8d29a',HYD:'#e3b04b',HYL:'#fff0c9',LRJ:'#ffd9ea',KTK:'#f6e7c4',LKN:'#f6e2b8',ROB:'#e0b768',PRA:'#5fd3dc',TRT:'#ffd9a0',VIM:'#f3dcb4',TDR:'#ffc98a'};

const LSH='M180 379 C120 392 72 408 48 462 C30 508 22 560 16 640 L120 640 L150 520Z',RSH='M420 379 C480 392 528 408 552 462 C570 508 578 560 584 640 L480 640 L450 520Z';
const BODY='M224 352 C206 370 184 378 150 387 L138 404 C134 460 138 560 134 640 L466 640 C462 560 466 460 462 404 L450 387 C416 378 394 370 376 352 L300 452Z';

const NECK = 'M224 344 C214 350 206 362 204 376 C234 400 262 436 300 474 C338 436 366 400 396 376 C394 362 386 350 376 344 C362 384 330 414 300 446 C270 414 238 384 224 344Z';
const LIGHT = `<linearGradient id="l" x1="0" x2="1"><stop offset="0" stop-color="#000" stop-opacity=".38"/><stop offset=".22" stop-color="#fff" stop-opacity=".1"/><stop offset=".5" stop-color="#fff" stop-opacity="0"/><stop offset=".78" stop-color="#fff" stop-opacity=".18"/><stop offset="1" stop-color="#000" stop-opacity=".34"/></linearGradient><filter id="f" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="8"/></filter>`;
const logo = (key) => "data:image/webp;base64," + fs.readFileSync(path.join(ART, "teams", key.toLowerCase() + ".webp")).toString("base64");
const svg = (y, tall, body) => `<svg width="${WIDE}" height="${Math.round(tall * WIDE / 600)}" viewBox="0 ${y} 600 ${tall}" xmlns="http://www.w3.org/2000/svg">${body}</svg>`;

function jersey(key, t) {
  const a = ACC[key], c = { p: t.primary, d: t.deep, a };
  return svg(26, 574, `<defs>${LIGHT}<clipPath id="b"><path d="${BODY}"/></clipPath><clipPath id="s"><path d="${LSH}"/><path d="${RSH}"/></clipPath></defs>
    <path d="M222 350 C232 326 368 326 378 350 L372 384 H228Z" fill="${t.deep}"/>
    <g clip-path="url(#s)"><rect width="600" height="700" fill="${t.primary}"/><rect y="585" width="600" height="60" fill="${t.deep}"/><rect y="574" width="600" height="8" fill="${a}"/><rect width="600" height="700" fill="url(#l)"/>
      <g filter="url(#f)" fill="none" stroke="#000" stroke-opacity=".35" stroke-width="14"><path d="M150 500 C120 500 90 480 74 450"/><path d="M450 500 C480 500 510 480 526 450"/></g></g>
    <g clip-path="url(#b)"><rect width="600" height="700" fill="${t.primary}"/>${PAT[key](c)}
      <path d="M140 380 C128 460 134 560 130 640 H158 C160 560 156 460 172 384Z M460 380 C472 460 466 560 470 640 H442 C440 560 444 460 428 384Z" fill="${t.deep}"/><path d="M174 384 C160 460 163 560 161 640 M426 384 C440 460 437 560 439 640" stroke="${a}" stroke-width="4" fill="none"/>
      <rect width="600" height="700" fill="url(#l)"/><g filter="url(#f)" fill="none" stroke="#000" stroke-width="12" stroke-opacity=".26"><path d="M172 440 C210 470 222 520 212 580"/><path d="M428 440 C392 470 380 520 390 580"/><path d="M224 366 C240 420 280 450 300 478 C320 450 360 420 376 366" stroke-opacity=".4"/></g>
      <image href="${logo(key)}" x="334" y="466" width="88" height="76"/></g>`);
}
const collar = (key, t) => svg(26, 574, `<path d="${NECK}" fill="${t.deep}"/><path d="M209 371 C238 394 266 428 300 463 C334 428 362 394 391 371" stroke="${ACC[key]}" stroke-width="5" fill="none"/><path d="M224 344 C238 384 270 414 300 446 C330 414 362 384 376 344" stroke="#000" stroke-opacity=".35" stroke-width="3" fill="none"/>`);

/* From behind: the pattern stays low, so that a name and a number can be read above it. */
function shirt(key, t) {
  const a = ACC[key], c = { p: t.primary, d: t.deep, a };
  const body = "M214 44 C184 64 156 74 128 86 C140 220 132 400 138 588 Q300 606 462 588 C468 400 460 220 472 86 C444 74 416 64 386 44 Q300 76 214 44Z";
  const sleeves = "M130 86 C84 104 44 150 12 262 L104 300 C122 262 132 226 138 190Z M470 86 C516 104 556 150 588 262 L496 300 C478 262 468 226 462 190Z";
  return svg(0, 600, `<defs>${LIGHT}<linearGradient id="p" x1="0" y1="0" x2="0" y2="1"><stop offset=".6" stop-color="${t.primary}" stop-opacity=".94"/><stop offset="1" stop-color="${t.primary}" stop-opacity="0"/></linearGradient><clipPath id="b"><path d="${body}"/></clipPath><clipPath id="s"><path d="${sleeves}"/></clipPath></defs>
    <path d="${sleeves}" fill="${t.primary}"/><g clip-path="url(#s)"><path d="M0 236 L112 282 L104 320 L-10 274Z M600 236 L488 282 L496 320 L610 274Z" fill="${t.deep}"/><path d="M6 228 L116 273 M594 228 L484 273" stroke="${a}" stroke-width="7"/><rect width="600" height="600" fill="url(#l)"/></g>
    <g clip-path="url(#b)"><rect width="600" height="620" fill="${t.primary}"/><g transform="translate(-150 -350) scale(1.5)">${PAT[key](c)}</g>
      <rect width="600" height="500" fill="url(#p)"/><path d="M128 80 C140 220 130 400 136 600 H166 C160 400 168 220 158 74Z M472 80 C460 220 470 400 464 600 H434 C440 400 432 220 442 74Z" fill="${t.deep}"/>
      <rect width="600" height="620" fill="url(#l)"/><g filter="url(#f)" fill="none" stroke="#000" stroke-width="16" stroke-opacity=".24"><path d="M150 210 C196 260 204 330 190 420"/><path d="M450 210 C404 260 396 330 410 420"/></g></g>
    <path d="M214 44 Q300 76 386 44 L378 28 Q300 52 222 28Z" fill="${t.deep}"/><path d="M214 45 Q300 77 386 45" stroke="${a}" stroke-width="5" fill="none"/>`);
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: WIDE, height: WIDE } });
  for (const [key, team] of Object.entries(TEAMS)) {
    for (const [name, drawing] of [[key, jersey(key, team)], [`${key}-collar`, collar(key, team)], [`${key}-shirt`, shirt(key, team)]]) {
      await page.setContent("<!doctype html><style>*{margin:0}svg{display:block}</style>" + drawing);
      await page.waitForFunction(() => Array.from(document.querySelectorAll("image")).every((i) => i.getBBox().width));
      const data = await page.evaluate(async () => {
        const svg = document.querySelector("svg"), img = new Image(), box = document.createElement("canvas");
        box.width = svg.getAttribute("width"); box.height = svg.getAttribute("height");
        img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg.outerHTML);
        await img.decode(); await new Promise((r) => setTimeout(r, 60));
        box.getContext("2d").drawImage(img, 0, 0);
        return box.toDataURL("image/webp", 0.9).split(",")[1];
      });
      fs.writeFileSync(path.join(OUT, name.toLowerCase() + ".webp"), Buffer.from(data, "base64"));
    }
  }
  await browser.close();
})();
