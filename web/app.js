// Assistant premiers secours – interface du lot C (sans framework).
// Les numéros d'urgence sont dans le HTML : ils fonctionnent même si ce script ou l'API échoue.
"use strict";

(function () {
  const API = "/api";
  const DELAI_MS = 25000;

  const $ = (id) => document.getElementById(id);
  const el = {
    hautParleur: $("haut-parleur"),
    erreur: $("erreur"),
    erreurTexte: $("erreur-texte"),
    reessayer: $("reessayer"),
    ecranMessage: $("ecran-message"),
    formMessage: $("form-message"),
    texte: $("texte"),
    envoyer: $("envoyer"),
    ecranConsigne: $("ecran-consigne"),
    consigne: $("consigne"),
    boutons: $("boutons"),
    source: $("source"),
    ecranBilan: $("ecran-bilan"),
    bilan: $("bilan"),
    attente: $("attente"),
    positionEtat: $("position-etat"),
    formRepere: $("form-repere"),
    repere: $("repere"),
  };

  const etat = {
    sessionId: null,
    etapeId: null,
    fin: false,
    positionEnAttente: null, // position pas encore transmise à l'API
    positionLocale: null,    // dernière position connue sur le téléphone
    reessai: null,           // action à rejouer après une erreur
  };

  // ------------------------------------------------------------------ API

  class ErreurApi extends Error {
    constructor(code, message) { super(message); this.code = code; }
  }

  async function appeler(methode, chemin, corps) {
    const controle = new AbortController();
    const minuterie = setTimeout(() => controle.abort(), DELAI_MS);
    let reponse;
    try {
      reponse = await fetch(API + chemin, {
        method: methode,
        headers: corps ? { "Content-Type": "application/json" } : {},
        body: corps ? JSON.stringify(corps) : undefined,
        signal: controle.signal,
        cache: "no-store",
      });
    } catch (e) {
      throw new ErreurApi("reseau", "Le service ne répond pas (connexion perdue ou trop lente).");
    } finally {
      clearTimeout(minuterie);
    }
    let donnees = null;
    try { donnees = await reponse.json(); } catch (e) { /* corps vide ou non JSON */ }
    if (!reponse.ok) {
      const err = donnees && donnees.erreur;
      throw new ErreurApi(err ? err.code : "serveur", err ? err.message : "Le service est momentanément indisponible.");
    }
    return donnees;
  }

  async function assurerSession() {
    if (etat.sessionId) return;
    const session = await appeler("POST", "/session", { langue: "fr" });
    etat.sessionId = session.session_id;
  }

  // Joint la position en attente à une requête ; elle est considérée transmise si la requête réussit.
  function avecPosition(corps) {
    const position = etat.positionEnAttente;
    if (position) corps.position = position;
    return {
      corps,
      confirmer() {
        if (position && etat.positionEnAttente === position) {
          etat.positionEnAttente = null;
          afficherPosition();
        }
      },
    };
  }

  // ------------------------------------------------------------------ Affichage

  function montrer(element, visible) { element.hidden = !visible; }

  function attendre(actif) { montrer(el.attente, actif); }

  function afficherErreur(err, reessai) {
    etat.reessai = reessai;
    el.erreurTexte.textContent = (err && err.message) || "Une erreur est survenue.";
    el.reessayer.disabled = false;
    montrer(el.erreur, true);
    el.erreur.scrollIntoView({ block: "start" });
  }

  function masquerErreur() { montrer(el.erreur, false); etat.reessai = null; }

  function afficherConsigne(c) {
    etat.etapeId = c.etape_id;
    etat.fin = Boolean(c.fin);
    montrer(el.ecranMessage, false);
    montrer(el.ecranConsigne, true);
    el.consigne.textContent = c.consigne;
    el.consigne.tabIndex = -1;
    el.source.textContent = c.source ? `Source : ${c.source.organisme} – ${c.source.reference}` : "";

    el.boutons.replaceChildren();
    for (const b of c.boutons || []) {
      const bouton = document.createElement("button");
      bouton.type = "button";
      bouton.className = "bouton principal";
      bouton.textContent = b.libelle;
      bouton.addEventListener("click", () => repondre(c.etape_id, b.id));
      el.boutons.appendChild(bouton);
    }
    window.scrollTo(0, 0);
    el.consigne.focus({ preventScroll: true });

    if (etat.fin) chargerBilan();
  }

  function activerBoutons(actifs) {
    for (const b of el.boutons.querySelectorAll("button")) b.disabled = !actifs;
  }

  const LIBELLES_BILAN = {
    situation: "Situation",
    conscience: "Réagit (conscience)",
    respiration: "Respire",
    mecanisme: "Circonstances",
    localisation: "Localisation",
  };
  const LIBELLES_SITUATION = {
    inconscience: "Personne inconsciente",
    arret_cardiaque: "Arrêt cardiaque suspecté",
    ambigu: "Situation à préciser",
    hors_perimetre: "Hors du parcours prévu",
  };

  function afficherBilan(b) {
    el.bilan.replaceChildren();
    for (const [cle, libelle] of Object.entries(LIBELLES_BILAN)) {
      let valeur = b[cle] || "non renseigné";
      if (cle === "situation") valeur = LIBELLES_SITUATION[valeur] || valeur;
      if (cle === "localisation" && valeur === "non renseigné" && etat.positionLocale) {
        valeur = decrirePosition(etat.positionLocale) + " (non transmise au serveur)";
      }
      const dt = document.createElement("dt");
      dt.textContent = libelle;
      const dd = document.createElement("dd");
      dd.textContent = valeur;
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
      const envoi = avecPosition({ session_id: etat.sessionId, texte });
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
      const envoi = avecPosition({ session_id: etat.sessionId, etape_id: etapeId, reponse });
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
      afficherBilan(await appeler("GET", "/bilan?session_id=" + encodeURIComponent(etat.sessionId)));
    } catch (err) {
      afficherErreur(err, chargerBilan);
    }
  }

  // Session perdue (redémarrage du serveur, expiration) : il faut repartir du début.
  function gererErreurSession(err) {
    if (err.code === "session_inconnue" || err.code === "session_expiree") {
      etat.sessionId = null;
      etat.etapeId = null;
      return true;
    }
    return false;
  }

  function recommencer() {
    masquerErreur();
    etat.sessionId = null;
    etat.etapeId = null;
    etat.fin = false;
    if (etat.positionLocale) etat.positionEnAttente = etat.positionLocale;
    montrer(el.ecranConsigne, false);
    montrer(el.ecranBilan, false);
    montrer(el.ecranMessage, true);
    el.envoyer.disabled = false;
    el.texte.focus();
  }

  // ------------------------------------------------------------------ Géolocalisation

  function decrirePosition(p) {
    if (p.type === "gps") {
      return `Latitude ${p.lat.toFixed(5)}, longitude ${p.lon.toFixed(5)} (précision ± ${Math.round(p.precision_m)} m)`;
    }
    return `Repère : ${p.texte}`;
  }

  function afficherPosition() {
    const p = etat.positionLocale;
    if (!p) return;
    let suite = "";
    if (etat.positionEnAttente) {
      suite = etat.fin ? " – non transmise (parcours terminé)."
        : etat.sessionId && etat.etapeId ? " – sera transmise avec votre prochaine réponse."
        : " – sera transmise avec votre message.";
    } else if (etat.sessionId) {
      suite = " – transmise.";
    }
    el.positionEtat.textContent = decrirePosition(p) + suite;
  }

  function nouvellePosition(p) {
    etat.positionLocale = p;
    etat.positionEnAttente = p;
    afficherPosition();
  }

  function positionIndisponible(raison) {
    el.positionEtat.textContent = raison;
    montrer(el.formRepere, true);
  }

  function localiser() {
    if (!("geolocation" in navigator)) {
      positionIndisponible("La localisation n'est pas disponible sur ce téléphone.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => nouvellePosition({
        type: "gps",
        lat: pos.coords.latitude,
        lon: pos.coords.longitude,
        precision_m: Math.round(pos.coords.accuracy),
      }),
      (err) => positionIndisponible(
        err.code === err.PERMISSION_DENIED
          ? "Localisation refusée."
          : "Position introuvable pour le moment."
      ),
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 }
    );
  }

  // ------------------------------------------------------------------ Démarrage

  el.formMessage.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const texte = el.texte.value.trim();
    // Consigne d'écoute affichée avant toute réponse de l'API.
    montrer(el.hautParleur, true);
    if (!texte) {
      afficherErreur(new ErreurApi("pas_de_message", "Décrivez la situation en quelques mots."), null);
      el.reessayer.disabled = true;
      return;
    }
    envoyerMessage(texte);
  });

  el.reessayer.addEventListener("click", () => {
    if (!etat.reessai) return;
    el.reessayer.disabled = true;
    etat.reessai();
  });

  el.formRepere.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const texte = el.repere.value.trim();
    if (texte) nouvellePosition({ type: "repere", texte: texte.slice(0, 200) });
  });

  localiser();
})();
