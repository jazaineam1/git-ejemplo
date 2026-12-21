/* Browser-side smoke checks without network, npm or fragile selectors. */
"use strict";
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const match = html.match(/<script>([\s\S]+?)<\/script>/);
assert(match, "A browser script must exist");
new vm.Script(match[1], {filename: "index.html inline script"});

const tabs = ["stores", "offers", "deals", "add", "guide"];
for (const tab of tabs) {
  assert(html.includes('data-tab="' + tab + '"'), "Tab not found: " + tab);
  assert(html.includes('id="' + tab + 'Tab"'), "Panel not found: " + tab);
}
for (const file of ["catalog.json", "offers.json", "deals.json", "price-history.json", "sources-status.json"]) {
  assert(html.includes('./' + file), "Missing data endpoint: " + file);
  JSON.parse(fs.readFileSync(path.join(root, file), "utf8"));
}
const catalog = JSON.parse(fs.readFileSync(path.join(root, "catalog.json"), "utf8")).sources;
assert(catalog.length >= 200, "The candidate-source inventory should have 200+ domains");
assert.equal(new Set(catalog.map(x => x.domain)).size, catalog.length, "Duplicate source domains");
assert(catalog.every(x => x.catalog_status === "PENDIENTE_VALIDACION"), "Candidate is falsely audited");

const m = match[1].match(/function price\(o\)\{([\s\S]*?)\}\s*function score/);
assert(m, "Price calculator not found");
const price = new Function("o", m[1]);
const offer = {price: 5_000_000, discount: 10, shipping: 100_000, taxes: 0,
               coupon: 300_000, fx: 1, coupon_status: "unconfirmed"};
assert.equal(price(offer), 4_600_000, "Unconfirmed coupon MUST NOT reduce total");
assert.equal(price({...offer, coupon_status: "checkout_verified"}), 4_300_000);
assert.equal(price({...offer, discount: 0, coupon: 0, shipping: null, taxes: null}), 5_000_000);
console.log("UI syntax, tab wiring, source integrity and coupon totals: OK", catalog.length);

const targetElements = {radarTarget: {value: "card"}};
const radar = vm.createContext({
  $: id => targetElements[id],
  config: () => ({ram: 32, ssd: 1024, vram: 8, budget: targetElements.budget || 0}),
  validUrl: u => u.startsWith("https://"),
  price
});
for (const name of ["filterOffer", "normalize"]) {
  const fn = match[1].match(new RegExp("^function " + name + "\\([^\\n]+", "m"));
  assert(fn, name + " not found");
  vm.runInContext(fn[0], radar);
}
const card = {kind: "card", gpu_model: "5060ti", vram: 16, radar_target: "card",
              title: "Fixture", url: "https://example.com/test", price: 4_000_000, source: "api"};
const tower = {...card, kind: "tower", radar_target: "tower", ram: 32, ssd: 1024};
const shown = o => radar.filterOffer(radar.normalize(o));
assert(shown(card), "Cards do not inherit tower RAM/SSD requirements");
for (const o of [tower,{...card,vram:8},{...card,vram:null},{...card,gpu_model:"5060"},{...card,radar_target:null}])
  assert(!shown(o), "Card profile must reject other forms, variants, and unclassified items");
targetElements.radarTarget.value = "tower";
assert(shown(tower));
for (const o of [card,{...tower,ram:null},{...tower,ssd:512}]) assert(!shown(o));
targetElements.budget = 4_250_000;
assert(!shown({...tower,price:4_300_000}));
targetElements.radarTarget.value = "";
assert(shown(tower), "Generic comparison remains available");
console.log("Exact-target profiles and budget: OK");

const freshness = match[1].match(/^function feedStatus\([^\n]+/m);
assert(freshness);
vm.runInContext(freshness[0], radar);
assert.match(radar.feedStatus("2026-12-18T10:00:00Z", Date.parse("2026-12-20T10:00:00Z")), /DESACTUALIZADA/);
assert.match(radar.feedStatus(null), /desconocida/);
assert.match(radar.feedStatus("2026-12-20T09:00:00Z", Date.parse("2026-12-20T10:00:00Z")), /agregador/);
