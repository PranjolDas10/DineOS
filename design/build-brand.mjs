// Renders the favicon set from the one source mark, design/brand/mark.svg:
//   web/src/app/icon.svg        the mark as is (modern browsers)
//   web/src/app/favicon.ico     16, 32 and 48 px PNGs packed into one ICO (old browsers, bookmarks)
//   web/src/app/apple-icon.png  180 px, full bleed: iOS applies its own rounded corners
// Needs the web dependencies (Playwright's Chromium does the rasterizing).
// Usage: node design/build-brand.mjs
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

const root = new URL("../", import.meta.url);
const { chromium } = createRequire(new URL("web/package.json", root))("playwright");
const mark = readFileSync(new URL("design/brand/mark.svg", root), "utf8");
const bleed = mark.replace(' rx="6"', "");

const browser = await chromium.launch();
const page = await browser.newPage();
const png = async (svg, size) => {
  await page.setViewportSize({ width: size, height: size });
  await page.setContent(
    `<style>html,body{margin:0;background:transparent}svg{display:block;width:${size}px;height:${size}px}</style>${svg}`,
  );
  return page.screenshot({ omitBackground: true, clip: { x: 0, y: 0, width: size, height: size } });
};

const sizes = [16, 32, 48];
const images = [];
for (const s of sizes) images.push(await png(mark, s));
const apple = await png(bleed, 180);
await browser.close();

// ICO: 6-byte header, one 16-byte entry per image, then the PNG payloads.
const header = Buffer.alloc(6 + 16 * sizes.length);
header.writeUInt16LE(1, 2);
header.writeUInt16LE(sizes.length, 4);
let offset = header.length;
sizes.forEach((s, i) => {
  const e = 6 + 16 * i;
  header.writeUInt8(s, e);
  header.writeUInt8(s, e + 1);
  header.writeUInt16LE(1, e + 4); // planes
  header.writeUInt16LE(32, e + 6); // bits per pixel
  header.writeUInt32LE(images[i].length, e + 8);
  header.writeUInt32LE(offset, e + 12);
  offset += images[i].length;
});

const out = (p) => new URL(`web/src/app/${p}`, root);
writeFileSync(out("favicon.ico"), Buffer.concat([header, ...images]));
writeFileSync(out("apple-icon.png"), apple);
writeFileSync(out("icon.svg"), mark);
console.log("wrote favicon.ico, apple-icon.png, icon.svg");
