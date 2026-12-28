import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const read = (name) => fs.readFileSync(new URL(`../frontend/${name}`, import.meta.url), "utf8");

test("the bare address opens the landing page and any query opens the dashboard", () => {
  const script = read("index.html").match(/<script>(if \(!location[^<]*)<\/script>/)[1];
  const open = (search, hash = "") => {
    let target = null;
    new Function("location", script)({ search, hash, replace: (url) => { target = url; } });
    return target;
  };
  assert.equal(open(""), "landing.html");
  assert.equal(open("?intro=0"), null);
  assert.equal(open("?view=retasking&norad_a=30802"), null);
});

test("landing page has one button, and it opens the dashboard", () => {
  const links = [...read("landing.html").matchAll(/<a [^>]*href="([^"]*)"/g)].map((m) => m[1]);
  assert.deepEqual(links, ["./?intro=0"]);
});
