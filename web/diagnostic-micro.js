// Diagnostic du micro pendant un appel téléphonique (S1-09). Tout reste local : aucune requête réseau.
"use strict";

(function () {
  const DUREE_MS = 3000;
  const SEUIL_DBFS = -50; // crête au-dessus : son capté ; en dessous : silence (micro pris par l'appel ?)
  const $ = (id) => document.getElementById(id);

  function lignes(dl, paires) {
    dl.replaceChildren();
    for (const [cle, valeur] of paires) {
      const dt = document.createElement("dt");
      dt.textContent = cle;
      const dd = document.createElement("dd");
      dd.textContent = valeur;
      dl.append(dt, dd);
    }
  }

  function navigateur() {
    const ua = navigator.userAgent;
    const systeme = /iPhone|iPad|iPod/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android" : "autre";
    const nom = /CriOS|Chrome\//.test(ua) ? "Chrome" : /FxiOS|Firefox\//.test(ua) ? "Firefox"
      : /SamsungBrowser/.test(ua) ? "Samsung Internet" : /Safari\//.test(ua) ? "Safari" : "autre";
    return `${systeme} – ${nom}`;
  }

  const possible = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const enregistreurPossible = "MediaRecorder" in window;

  async function capacites() {
    let permission = "inconnue (API Permissions absente)";
    try {
      permission = (await navigator.permissions.query({ name: "microphone" })).state;
    } catch (e) { /* Safari ancien */ }
    lignes($("capacites"), [
      ["Appareil", navigateur()],
      ["Contexte sécurisé (HTTPS)", window.isSecureContext ? "oui" : "NON – le micro sera refusé"],
      ["Accès au micro (getUserMedia)", possible ? "disponible" : "absent"],
      ["Enregistrement (MediaRecorder)", enregistreurPossible ? "disponible" : "absent"],
      ["Permission micro", permission],
    ]);
  }

  function dbfs(valeur) {
    return valeur > 0 ? 20 * Math.log10(valeur) : -Infinity;
  }

  async function tester() {
    const bouton = $("tester");
    bouton.disabled = true;
    const evenements = [];
    const debut = performance.now();
    const note = (texte) => evenements.push(`${((performance.now() - debut) / 1000).toFixed(1)} s : ${texte}`);
    let flux;
    try {
      flux = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (err) {
      $("etat").textContent = "Accès refusé ou impossible : " + err.name;
      lignes($("resultat"), [["Résultat", "ÉCHEC – accès au micro : " + err.name], ["Appareil", navigateur()]]);
      bouton.disabled = false;
      return;
    }
    const piste = flux.getAudioTracks()[0];
    const reglages = piste.getSettings ? piste.getSettings() : {};
    piste.addEventListener("mute", () => note("piste coupée (mute)"));
    piste.addEventListener("unmute", () => note("piste rétablie"));
    piste.addEventListener("ended", () => note("piste terminée (ended)"));
    if (piste.muted) note("piste déjà coupée au départ");

    const Contexte = window.AudioContext || window.webkitAudioContext;
    const audio = new Contexte();
    await audio.resume();
    const analyse = audio.createAnalyser();
    analyse.fftSize = 2048;
    audio.createMediaStreamSource(flux).connect(analyse);
    const echantillons = new Float32Array(analyse.fftSize);
    let crete = 0, somme = 0, mesures = 0;

    let morceaux = [], enregistreur = null;
    if (enregistreurPossible) {
      enregistreur = new MediaRecorder(flux);
      enregistreur.ondataavailable = (e) => { if (e.data && e.data.size) morceaux.push(e.data); };
      enregistreur.onerror = (e) => note("erreur d'enregistrement : " + (e.error && e.error.name));
      enregistreur.start();
    }
    $("etat").textContent = "Enregistrement… parlez maintenant.";

    await new Promise((fin) => {
      function mesurer() {
        analyse.getFloatTimeDomainData(echantillons);
        let carre = 0;
        for (const x of echantillons) carre += x * x;
        const rms = Math.sqrt(carre / echantillons.length);
        crete = Math.max(crete, rms);
        somme += rms;
        mesures += 1;
        $("niveau").style.width = `${Math.min(100, Math.max(0, (dbfs(rms) + 70) * 100 / 70))}%`;
        if (performance.now() - debut < DUREE_MS) requestAnimationFrame(mesurer); else fin();
      }
      requestAnimationFrame(mesurer);
    });

    const arrete = enregistreur ? new Promise((r) => { enregistreur.onstop = r; }) : Promise.resolve();
    if (enregistreur && enregistreur.state !== "inactive") enregistreur.stop();
    await arrete;
    flux.getTracks().forEach((p) => p.stop());
    await audio.close();
    $("niveau").style.width = "0";

    const creteDb = dbfs(crete), moyenneDb = dbfs(somme / Math.max(1, mesures));
    const capte = creteDb > SEUIL_DBFS && mesures > 0;
    const taille = morceaux.reduce((n, m) => n + m.size, 0);
    if (taille) {
      const ecoute = $("ecoute");
      ecoute.src = URL.createObjectURL(new Blob(morceaux, { type: enregistreur.mimeType || "audio/webm" }));
      ecoute.hidden = false;
    }
    $("etat").textContent = capte ? "Son capté." : "Silence : aucun son capté.";
    lignes($("resultat"), [
      ["Résultat", capte ? "SON CAPTÉ" : "SILENCE (micro indisponible ou coupé)"],
      ["Crête / moyenne", `${creteDb.toFixed(0)} / ${moyenneDb.toFixed(0)} dBFS`],
      ["Enregistrement", taille ? `${(taille / 1024).toFixed(1)} Ko, ${enregistreur.mimeType || "format inconnu"}` : "aucun"],
      ["Piste", `${piste.readyState}${piste.muted ? ", coupée" : ""}, ${reglages.sampleRate || "?"} Hz`],
      ["Événements", evenements.length ? evenements.join(" ; ") : "aucun"],
      ["Appareil", navigateur()],
    ]);
    bouton.disabled = false;
    capacites();
  }

  $("tester").addEventListener("click", tester);
  if (!possible || !window.isSecureContext) $("tester").disabled = true;
  capacites();
})();
