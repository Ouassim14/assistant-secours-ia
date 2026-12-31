// Essai de bout en bout dans dix contextes mobiles isolés. Node + Playwright.
const { chromium } = require("playwright");
const { execFileSync } = require("node:child_process");
const { X509Certificate, createHash } = require("node:crypto");
const { readFileSync, writeFileSync, realpathSync } = require("node:fs");
const { join } = require("node:path");
const assert = require("node:assert/strict");

const origine = "https://127.0.0.1:8443";
const audio = process.argv[2];
const clients = 10;
const textes = readFileSync(join(__dirname, "messages_s2.csv"), "utf8").split(/\r?\n/)
  .filter(l => l.includes(",fr,") && l.endsWith(",inconscience"))
  .map(l => l.split('"')[1]);
assert.equal(textes.length, clients);

async function tester() {
  // Épingler uniquement le certificat du proxy de test dans ce navigateur jetable.
  const pem = execFileSync("docker", ["compose", "exec", "-T", "nginx", "cat", "/etc/nginx/local/cert.pem"]);
  const cle = new X509Certificate(pem).publicKey.export({ type: "spki", format: "der" });
  const empreinte = createHash("sha256").update(cle).digest("base64");
  const args = ["--ignore-certificate-errors-spki-list=" + empreinte, "--disable-background-networking"];
  if (audio) args.push("--use-fake-device-for-media-stream",
    "--use-file-for-fake-audio-capture=" + realpathSync(audio) + "%noloop");
  const navigateur = await chromium.launch({channel: "chrome", headless: true, args});
  try {
    const pages = await Promise.all(textes.map(async (texte, i) => {
      const contexte = await navigateur.newContext({
        viewport: {width: 360, height: 800}, isMobile: true, hasTouch: true,
        geolocation: {latitude: 35.7595, longitude: -5.834, accuracy: 20},
        permissions: audio ? ["geolocation", "microphone"] : ["geolocation"]
      });
      const page = await contexte.newPage();
      await page.addInitScript(() => {
        // Chronométrer dans la page, sans inclure les délais du pilote.
        window.mesures = [];
        document.addEventListener("click", e => {
          if (e.target.closest("#envoyer, #boutons button")) window.depart = performance.now();
        }, true);
        window.addEventListener("DOMContentLoaded", () => {
          const cible = document.querySelector("#consigne");
          new MutationObserver(() => {
            const debut = window.depart;
            if (debut === undefined) return;
            window.depart = undefined;
            requestAnimationFrame(() => window.mesures.push(performance.now() - debut));
          }).observe(cible, { childList: true, subtree: true });
        });
        // Option audio : fin de capture MediaRecorder -> début de lecture HTML audio.
        if (window.MediaRecorder) {
          const stop = MediaRecorder.prototype.stop;
          MediaRecorder.prototype.stop = function () {
            window.finCapture = performance.now();
            return stop.call(this);
          };
        }
        document.addEventListener("playing", e => {
          if (e.target instanceof HTMLAudioElement && window.finCapture && window.voix === undefined)
            window.voix = performance.now() - window.finCapture;
        }, true);
      });
      await page.goto(origine);
      assert(await page.evaluate(() => window.isSecureContext));
      await page.locator("#position-etat").filter({hasText: "35.75950"}).waitFor();
      if (!audio) await page.fill("#texte", texte);
      else assert(await page.locator(process.env.SELECTEUR_MICRO || "#micro").count(),
        "Voix indisponible : aucun bouton micro du lot C");
      return page;
    }));
    const resultats = await Promise.all(pages.map(async (page, i) => {
      if (audio) {
        const micro = page.locator(process.env.SELECTEUR_MICRO || "#micro");
        await micro.click();
        await page.waitForTimeout(Number(process.env.DUREE_AUDIO_MS || 4000));
        await micro.click();
        await page.waitForFunction(() => window.voix !== undefined);
      } else {
        await page.click("#envoyer");
        await page.waitForFunction(() => window.mesures.length === 1);
      }
      for (let j = 0; j < 30; ++j) {
        await page.locator("#bilan dd, #boutons button:enabled").first().waitFor();
        if (await page.locator("#bilan dd").count()) break;
        const boutons = page.locator("#boutons button");
        const nombre = await page.evaluate(() => window.mesures.length);
        const choix = (await boutons.count()) === 1 ? 0 : (j === 1 ? 1 : i % 2);
        await boutons.nth(choix).click();
        await page.waitForFunction(n => window.mesures.length > n, nombre);
      }
      assert.equal(await page.locator("#bilan dd").count(), 5);
      assert.match(await page.locator("#bilan").innerText(), /35\.75950/);
      return page.evaluate(() => ({ ecrit: window.mesures, voix: window.voix }));
    }));
    const temps = resultats.flatMap(r => audio ? [r.voix] : r.ecrit).sort((a,b) => a-b);
    const p95 = temps[Math.ceil(temps.length * .95) - 1];
    const cible = audio ? 5000 : 3000;
    console.log(clients, "bilans, GPS simulé, p95", p95.toFixed(1), "ms");
    writeFileSync(join(__dirname, audio ? "voix_s2.json" : "mobile_s2.json"),
      JSON.stringify({clients, cible_ms: cible, p95_ms: p95, resultats},
        (_, valeur) => typeof valeur === "number" ? +valeur.toFixed(1) : valeur, 2) + "\n");
    if (p95 > cible) process.exitCode = 1;
  } finally {
    await navigateur.close();
  }
}

tester().catch(err => { console.error(err.message); process.exitCode = 1; });
