// Builds the HTML, prints it to PDF with a headless browser, reads back the page of every heading,
// then builds and prints once more so the contents page carries page numbers.
// Run from the project root:  node docs/handbook/tools/render_pdf.mjs
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

import { launchBrowser, openPage, root, sleep, stopAll } from "./cdp.mjs";

const book = path.join(root, "docs", "handbook");
const python = path.join(root, ".venv/Scripts/python.exe");
const pdf = path.join(book, "SANJAYA_Project_Handbook.pdf");
const build = (script) => {
  const run = spawnSync(python, ["-B", path.join(book, "tools", script)], { encoding: "utf8" });
  process.stdout.write(run.stdout + run.stderr);
  if (run.status !== 0) throw new Error(`${script} failed`);
};

fs.rmSync(path.join(book, "build", "pages.json"), { force: true });
try {
  await launchBrowser();
  const page = await openPage();
  const print = async () => {
    build("build_handbook.py");
    await page.send("Page.navigate", { url: "about:blank" });
    await page.send("Page.navigate", { url: pathToFileURL(path.join(book, "build", "handbook.html")).href });
    for (let i = 0; i < 120; i += 1) {
      await sleep(500);
      const ready = await page.js(`return document.readyState === "complete" && [...document.images].every((i) => i.complete && i.naturalWidth > 0)`).catch(() => false);
      if (ready) break;
      if (i === 119) throw new Error("images did not load");
    }
    const result = await page.send("Page.printToPDF", {
      preferCSSPageSize: true,
      printBackground: true,
      displayHeaderFooter: true,
      headerTemplate: "<span></span>",
      footerTemplate: '<div style="width:100%;font:7.5pt Segoe UI,Arial;color:#667;padding:0 16mm;display:flex;justify-content:space-between"><span>SANJAYA Project Handbook · internal learning document</span><span class="pageNumber"></span></div>',
      generateDocumentOutline: true,
      generateTaggedPDF: true,
      transferMode: "ReturnAsStream",
    });
    const chunks = [];
    for (;;) {
      const part = await page.send("IO.read", { handle: result.stream, size: 1 << 20 });
      chunks.push(Buffer.from(part.data, part.base64Encoded ? "base64" : "utf8"));
      if (part.eof) break;
    }
    await page.send("IO.close", { handle: result.stream });
    fs.writeFileSync(pdf, Buffer.concat(chunks));
  };
  await print();
  build("pdf_pages.py");
  await print();
  build("pdf_pages.py");
  page.close();
} finally {
  stopAll();
}
console.log(`wrote ${pdf} (${(fs.statSync(pdf).size / 1e6).toFixed(1)} MB)`);
