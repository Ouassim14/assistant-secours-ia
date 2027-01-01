// Assistant premiers secours – interface du lot C (sans framework).
// Les numéros d'urgence sont dans le HTML : ils fonctionnent même si ce script ou l'API échoue.
// La session est un jeton dans un cookie HttpOnly : ce script ne le voit jamais.
"use strict";

(function () {
  const API = "/api";
  const DELAI_MS = 25000;
  const DUREE_MAX_AUDIO_MS = 15000;
  const LANGUES = ["fr", "ar", "ary"];
  const I18N = window.I18N || {};
  const CODES_SESSION = ["non_autorise", "session_inconnue", "session_expiree"];

  const $ = (id) => document.getElementById(id);
  const el = {
    hautParleur: $("haut-parleur"), erreur: $("erreur"), erreurTexte: $("erreur-texte"),
    reessayer: $("reessayer"), ecranMessage: $("ecran-message"), formMessage: $("form-message"),
    texte: $("texte"), envoyer: $("envoyer"), micro: $("micro"), microEtat: $("micro-etat"),
    ecranConsigne: $("ecran-consigne"), consigne: $("consigne"), mention: $("mention"),
    question: $("question"), boutons: $("boutons"), source: $("source"),
    ecranBilan: $("ecran-bilan"), bilan: $("bilan"), recommencer: $("recommencer"),
    attente: $("attente"), positionEtat: $("position-etat"), formRepere: $("form-repere"),
    repere: $("repere"), son: $("son"),
  };

  const etat = {
    langue: lirePreference("langue", LANGUES, "fr"),
    session: false,          // une session (cookie) existe côté serveur
    consigne: null,          // dernière consigne affichée
    bilan: null,
    positionEnAttente: null, // position pas encore transmise à l'API
    positionLocale: null,    // dernière position connue sur le téléphone
    positionMessage: "position_recherche",
    reessai: null,           // action à rejouer après une erreur
    erreurCle: null,
    son: lirePreference("son", ["1", "0"], "1") === "1",
    enregistreur: null,
  };

  // ------------------------------------------------------------------ Traductions

  function lirePreference(cle, permis, defaut) {
    try {
      const v = localStorage.getItem("secours_" + cle);
      return permis.includes(v) ? v : defaut;
    } catch (e) { return defaut; }
  }

  function ecrirePreference(cle, valeur) {
    try { localStorage.setItem("secours_" + cle, valeur); } catch (e) { /* navigation privée */ }
  }

  function t(cle, variables) {
    const table = I18N[etat.langue] || {};
    let texte = table[cle] !== undefined ? table[cle] : (I18N.fr || {})[cle];
    if (texte === undefined) return null;
    // Isoler chaque valeur (FSI…PDI) : en arabe, « -5.834 » ne doit pas devenir « 5.834- ».
    for (const [nom, valeur] of Object.entries(variables || {})) texte = texte.replace(`{${nom}}`, "\u2068" + valeur + "\u2069");
    return texte;
  }

  function appliquerLangue() {
    const table = I18N[etat.langue] || {};
    document.documentElement.lang = table._lang || etat.langue;
    document.documentElement.dir = table._dir || "ltr";
    for (const n of document.querySelectorAll("[data-i18n]")) {
      const v = t(n.dataset.i18n);
      if (v !== null) n.textContent = v;
    }
    for (const n of document.querySelectorAll("[data-i18n-placeholder]")) {
      const v = t(n.dataset.i18nPlaceholder);
      if (v !== null) n.placeholder = v;
    }
    for (const n of document.querySelectorAll("[data-i18n-aria]")) {
      const v = t(n.dataset.i18nAria);
      if (v !== null) n.setAttribute("aria-label", v);
    }
    for (const b of document.querySelectorAll("[data-langue]")) {
      b.setAttribute("aria-pressed", String(b.dataset.langue === etat.langue));
    }
    if (etat.erreurCle) el.erreurTexte.textContent = t(etat.erreurCle);
    majBoutonMicro();
    majBoutonSon();
    afficherPosition();
    if (etat.consigne) afficherConsigne(etat.consigne, { relire: false });
    if (etat.bilan) afficherBilan(etat.bilan);
  }

  async function changerLangue(langue) {
    if (!LANGUES.includes(langue) || langue === etat.langue) return;
    etat.langue = langue;
    ecrirePreference("langue", langue);
    appliquerLangue();
    if (!etat.session) return;
    try {
      const reponse = await appeler("POST", "/langue", { langue }); // l'étape en cours ne change pas
      if (reponse.etape) afficherConsigne(reponse.etape);
    } catch (err) {
      gererErreurSession(err); // la page reste dans la langue choisie
    }
  }

  // ------------------------------------------------------------------ API

  class ErreurApi extends Error {
    constructor(code) { super(code); this.code = code; }
  }

  async function appeler(methode, chemin, corps, options) {
    const controle = new AbortController();
    const minuterie = setTimeout(() => controle.abort(), DELAI_MS);
    const brut = options && options.brut;
    let reponse;
    try {
      reponse = await fetch(API + chemin, {
        method: methode,
        credentials: "same-origin",
        headers: corps ? { "Content-Type": brut ? corps.type || "audio/webm" : "application/json" } : {},
        body: corps ? (brut ? corps : JSON.stringify(corps)) : undefined,
        signal: controle.signal,
        cache: "no-store",
      });
    } catch (e) {
      throw new ErreurApi("reseau");
    } finally {
      clearTimeout(minuterie);
    }
    let donnees = null;
    try { donnees = await reponse.json(); } catch (e) { /* corps vide ou non JSON */ }
    if (!reponse.ok) throw new ErreurApi(donnees && donnees.erreur ? donnees.erreur.code : "serveur");
    return donnees;
  }

  async function assurerSession() {
    if (etat.session) return;
    await appeler("POST", "/session", { langue: etat.langue });
    etat.session = true;
  }

  // Joint la position en attente ; elle n'est considérée transmise que si la requête réussit.
  function avecPosition(corps) {
    const position = etat.positionEnAttente;
    if (position) corps.position = position;
    return {
      corps,
      confirmer() {
        if (position && etat.positionEnAttente === position) etat.positionEnAttente = null;
        afficherPosition();
      },
    };
  }

  // ------------------------------------------------------------------ Affichage

  function montrer(element, visible) { element.hidden = !visible; }

  function attendre(actif) { montrer(el.attente, actif); }

  function cleErreur(err) {
    const code = err && err.code;
    if (CODES_SESSION.includes(code)) return "erreur_session";
    return {
      reseau: "erreur_reseau", pas_de_message: "erreur_texte_vide",
      reponse_invalide: "erreur_reponse", voix_indisponible: "voix_indisponible",
    }[code] || "erreur_serveur";
  }

  function afficherErreur(err, reessai) {
    etat.reessai = reessai;
    etat.erreurCle = cleErreur(err);
    el.erreurTexte.textContent = t(etat.erreurCle);
    el.reessayer.textContent = t(CODES_SESSION.includes(err && err.code) ? "recommencer" : "bouton_reessayer");
    el.reessayer.disabled = !reessai;
    montrer(el.erreur, true);
    el.erreur.scrollIntoView({ block: "start" });
  }

  function masquerErreur() {
    montrer(el.erreur, false);
    etat.reessai = null;
    etat.erreurCle = null;
  }

  const TEXTES_LOCAUX = {
    "fin.repli": "texte_repli",
    "repli.service": "texte_indisponible",
    "fin.suspendu": "texte_suspendu",
  };

  // Texte principal : fiche (jamais traduite ici), ou question / repli du lot C (traduits).
  function textes(c) {
    const cleLocale = TEXTES_LOCAUX[c.etape_id];
    if (cleLocale) return { principal: t(cleLocale) || c.consigne, langue: etat.langue, question: null };
    if (!c.question && c.question_id) {
      return { principal: t("q_" + c.question_id) || c.consigne, langue: etat.langue, question: null };
    }
    const question = c.question_id ? t("q_" + c.question_id) || c.question : c.question;
    return { principal: c.consigne, langue: c.langue_consigne || "fr", question };
  }

  function afficherConsigne(c, options) {
    const changement = !etat.consigne || etat.consigne.etape_id !== c.etape_id;
    etat.consigne = c;
    montrer(el.ecranMessage, false);
    montrer(el.ecranConsigne, true);
    montrer(el.hautParleur, true);

    const x = textes(c);
    el.consigne.textContent = x.principal;
    el.consigne.lang = x.langue === "ary" ? "ar" : x.langue;
    el.consigne.dir = x.langue === "fr" ? "ltr" : "rtl";
    el.consigne.classList.toggle("repli", Boolean(c.repli));
    montrer(el.mention, x.langue !== etat.langue);
    el.question.textContent = x.question || "";
    montrer(el.question, Boolean(x.question));
    el.source.replaceChildren();
    if (c.source) {
      const reference = document.createElement("bdi"); // texte français isolé dans une page en arabe
      reference.textContent = `${c.source.organisme} – ${c.source.reference}`;
      el.source.append(`${t("source")} : `, reference);
    }

    el.boutons.replaceChildren();
    for (const b of c.boutons || []) {
      const bouton = document.createElement("button");
      bouton.type = "button";
      bouton.className = "bouton principal";
      bouton.textContent = t("bouton_" + b.id) || b.libelle;
      bouton.addEventListener("click", () => repondre(c.etape_id, b.id));
      el.boutons.appendChild(bouton);
    }
    if (changement) {
      window.scrollTo(0, 0);
      el.consigne.tabIndex = -1;
      el.consigne.focus({ preventScroll: true });
    }
    if (!options || options.relire !== false) lire(x);
    if (c.fin) chargerBilan(); else { etat.bilan = null; montrer(el.ecranBilan, false); }
  }

  function activerBoutons(actifs) {
    for (const b of el.boutons.querySelectorAll("button")) b.disabled = !actifs;
  }

  const CHAMPS_BILAN = ["situation", "conscience", "respiration", "mecanisme", "localisation"];
  const VALEURS_BILAN = {
    "répond": "v_repond", "ne répond pas": "v_ne_repond_pas", "ne sait pas": "v_ne_sait_pas",
    "respire": "v_respire", "ne respire pas": "v_ne_respire_pas",
    "respiration anormale": "v_respiration_anormale", "traumatisme possible": "v_traumatisme_possible",
    "pas de traumatisme signalé": "v_pas_de_traumatisme", "traumatisme incertain": "v_traumatisme_incertain",
    "non renseigné": "v_non_renseigne",
  };

  function valeurBilan(cle, valeur) {
    if (cle === "situation" && valeur !== "non renseigné") return t("situation_" + valeur) || valeur;
    if (cle === "localisation") {
      if (valeur === "non renseigné" && etat.positionLocale) {
        return `${decrirePosition(etat.positionLocale)} ${t("non_transmise_bilan")}`;
      }
      if (valeur.startsWith("Repère : ")) return t("position_repere", { texte: valeur.slice(9) });
      const gps = /^GPS (-?[\d.]+), (-?[\d.]+) \(précision ± (\d+) m\)$/.exec(valeur);
      if (gps) return t("position_gps", { lat: gps[1], lon: gps[2], precision: gps[3] });
      return VALEURS_BILAN[valeur] ? t(VALEURS_BILAN[valeur]) : valeur; // coordonnées : chiffres
    }
    return VALEURS_BILAN[valeur] ? t(VALEURS_BILAN[valeur]) : valeur;
  }

  function afficherBilan(b) {
    etat.bilan = b;
    el.bilan.replaceChildren();
    for (const cle of CHAMPS_BILAN) {
      const dt = document.createElement("dt");
      dt.textContent = t("bilan_" + cle);
      const dd = document.createElement("dd");
      dd.textContent = valeurBilan(cle, b[cle] || "non renseigné");
      dd.dir = "auto";
      el.bilan.append(dt, dd);
    }
    montrer(el.ecranBilan, true);
  }

  // ------------------------------------------------------------------ Actions

  async function envoyerMessage(texte) {
    masquerErreur();
    el.envoyer.disabled = true;
    attendre(true);
    try {
      await assurerSession();
      const envoi = avecPosition({ texte });
      const consigne = await appeler("POST", "/message", envoi.corps);
      envoi.confirmer();
      afficherConsigne(consigne);
    } catch (err) {
      gererErreurSession(err);
      el.envoyer.disabled = false;
      afficherErreur(err, () => envoyerMessage(texte));
    } finally {
      attendre(false);
    }
  }

  async function repondre(etapeId, reponse) {
    activerBoutons(false); // anti double clic
    masquerErreur();
    attendre(true);
    try {
      const envoi = avecPosition({ etape_id: etapeId, reponse });
      const consigne = await appeler("POST", "/reponse", envoi.corps);
      envoi.confirmer();
      afficherConsigne(consigne);
    } catch (err) {
      if (gererErreurSession(err)) {
        afficherErreur(err, recommencer);
      } else {
        activerBoutons(true);
        afficherErreur(err, () => repondre(etapeId, reponse));
      }
    } finally {
      attendre(false);
    }
  }

  async function chargerBilan() {
    try {
      afficherBilan(await appeler("GET", "/bilan"));
    } catch (err) {
      if (gererErreurSession(err)) afficherErreur(err, recommencer);
      else afficherErreur(err, chargerBilan);
    }
  }

  function gererErreurSession(err) {
    if (err && CODES_SESSION.includes(err.code)) {
      etat.session = false;
      return true;
    }
    return false;
  }

  function recommencer() {
    masquerErreur();
    arreterLecture();
    etat.session = false; // une nouvelle session sera créée au prochain envoi
    etat.consigne = null;
    etat.bilan = null;
    if (etat.positionLocale) etat.positionEnAttente = etat.positionLocale;
    montrer(el.ecranConsigne, false);
    montrer(el.ecranBilan, false);
    montrer(el.ecranMessage, true);
    el.envoyer.disabled = false;
    el.texte.value = "";
    afficherPosition();
    el.texte.focus();
  }

  // Reprise après un appel téléphonique ou un rechargement : le cookie suffit.
  async function reprendre() {
    try {
      const reponse = await appeler("GET", "/etape");
      etat.session = true;
      if (reponse.langue !== etat.langue) {
        appeler("POST", "/langue", { langue: etat.langue }).catch(() => {});
      }
      // Une position trouvée depuis le rechargement partira avec la prochaine réponse.
      if (reponse.etape) afficherConsigne(reponse.etape, { relire: false });
    } catch (err) {
      etat.session = false; // pas de session valide : elle sera créée au premier message
    }
  }

  // ------------------------------------------------------------------ Lecture à voix haute

  const synthese = "speechSynthesis" in window ? window.speechSynthesis : null;

  function voixLocale(langue) {
    if (!synthese) return null;
    const prefixe = langue === "fr" ? "fr" : "ar";
    return synthese.getVoices().find((v) => v.localService && v.lang.toLowerCase().startsWith(prefixe)) || null;
  }

  function majBoutonSon() {
    if (!synthese) return;
    const possible = Boolean(voixLocale("fr") || voixLocale("ar"));
    montrer(el.son, true);
    el.son.disabled = !possible;
    el.son.setAttribute("aria-pressed", String(possible && etat.son));
    el.son.textContent = !possible ? t("son_indisponible") : t(etat.son ? "son_actif" : "son_coupe");
  }

  function arreterLecture() { if (synthese) synthese.cancel(); }

  function lire(x) {
    if (!synthese || !etat.son) return;
    arreterLecture();
    const morceaux = [[x.principal, x.langue], [x.question, etat.langue]];
    for (const [texte, langue] of morceaux) {
      const voix = texte && voixLocale(langue);
      if (!voix) continue; // jamais de synthèse en ligne
      const enonce = new SpeechSynthesisUtterance(texte.replace(/^\[TEST\]\s*/, ""));
      enonce.voice = voix;
      enonce.lang = voix.lang;
      synthese.speak(enonce);
    }
  }

  // ------------------------------------------------------------------ Micro (transcription locale)

  const microPossible = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);

  function majBoutonMicro() {
    montrer(el.micro, microPossible);
    const actif = Boolean(etat.enregistreur);
    el.micro.textContent = t(actif ? "micro_arreter" : "micro");
    el.micro.setAttribute("aria-pressed", String(actif));
  }

  function etatMicro(cle) {
    el.microEtat.textContent = cle ? t(cle) : "";
    montrer(el.microEtat, Boolean(cle));
  }

  async function basculerMicro() {
    if (etat.enregistreur) { etat.enregistreur.stop(); return; }
    let flux;
    try {
      flux = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      etatMicro("micro_indisponible"); // micro refusé : le clavier et les boutons restent utilisables
      return;
    }
    const morceaux = [];
    const enregistreur = new MediaRecorder(flux);
    const minuterie = setTimeout(() => enregistreur.state === "recording" && enregistreur.stop(), DUREE_MAX_AUDIO_MS);
    enregistreur.ondataavailable = (e) => { if (e.data && e.data.size) morceaux.push(e.data); };
    enregistreur.onstop = () => {
      clearTimeout(minuterie);
      flux.getTracks().forEach((piste) => piste.stop());
      etat.enregistreur = null;
      majBoutonMicro();
      transcrire(new Blob(morceaux, { type: enregistreur.mimeType || "audio/webm" }));
    };
    etat.enregistreur = enregistreur;
    arreterLecture();
    enregistreur.start();
    majBoutonMicro();
    etatMicro("micro_ecoute");
  }

  async function transcrire(audio) {
    if (!audio.size) { etatMicro(null); return; }
    etatMicro("micro_transcription");
    el.micro.disabled = true;
    try {
      await assurerSession();
      const r = await appeler("POST", "/voix?langue=" + etat.langue, audio, { brut: true });
      if (r.texte) {
        el.texte.value = (el.texte.value + " " + r.texte).trim().slice(0, 500);
        el.texte.focus();
      }
      etatMicro(r.texte ? "micro_texte_ajoute" : "micro_indisponible");
    } catch (err) {
      gererErreurSession(err);
      etatMicro({ voix_indisponible: "voix_indisponible", audio_invalide: "micro_incompris" }[err.code] || "micro_indisponible");
    } finally {
      el.micro.disabled = false;
    }
  }

  // ------------------------------------------------------------------ Géolocalisation

  function decrirePosition(p) {
    if (p.type === "gps") {
      return t("position_gps", {
        lat: p.lat.toFixed(5), lon: p.lon.toFixed(5), precision: Math.round(p.precision_m),
      });
    }
    return t("position_repere", { texte: p.texte });
  }

  function afficherPosition() {
    const p = etat.positionLocale;
    if (!p) {
      el.positionEtat.textContent = t(etat.positionMessage);
      return;
    }
    let suite = null;
    if (etat.positionEnAttente) {
      suite = etat.consigne && etat.consigne.fin ? "position_non_transmise"
        : etat.consigne ? "position_attente_reponse" : "position_attente_message";
    } else if (etat.session) {
      suite = "position_envoyee";
    }
    el.positionEtat.textContent = decrirePosition(p) + (suite ? " – " + t(suite) : "");
  }

  function nouvellePosition(p) {
    etat.positionLocale = p;
    etat.positionEnAttente = p;
    afficherPosition();
  }

  function positionIndisponible(cle) {
    etat.positionMessage = cle;
    afficherPosition();
    montrer(el.formRepere, true);
  }

  function localiser() {
    if (!("geolocation" in navigator)) {
      positionIndisponible("position_non_supportee");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => nouvellePosition({
        type: "gps",
        lat: pos.coords.latitude,
        lon: pos.coords.longitude,
        precision_m: Math.round(pos.coords.accuracy),
      }),
      (err) => positionIndisponible(err.code === err.PERMISSION_DENIED ? "position_refusee" : "position_introuvable"),
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 }
    );
  }

  // ------------------------------------------------------------------ Démarrage

  el.formMessage.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const texte = el.texte.value.trim();
    montrer(el.hautParleur, true); // affiché avant toute réponse de l'API
    if (!texte) {
      afficherErreur(new ErreurApi("pas_de_message"), null);
      return;
    }
    envoyerMessage(texte);
  });

  el.reessayer.addEventListener("click", () => {
    if (!etat.reessai) return;
    el.reessayer.disabled = true;
    etat.reessai();
  });

  el.recommencer.addEventListener("click", recommencer);
  el.micro.addEventListener("click", basculerMicro);

  el.son.addEventListener("click", () => {
    etat.son = !etat.son;
    ecrirePreference("son", etat.son ? "1" : "0");
    if (!etat.son) arreterLecture();
    majBoutonSon();
  });
  if (synthese) synthese.addEventListener("voiceschanged", majBoutonSon);

  for (const b of document.querySelectorAll("[data-langue]")) {
    b.addEventListener("click", () => changerLangue(b.dataset.langue));
  }

  el.formRepere.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const texte = el.repere.value.trim();
    if (texte) nouvellePosition({ type: "repere", texte: texte.slice(0, 200) });
  });

  appliquerLangue();
  localiser();
  reprendre();
})();
