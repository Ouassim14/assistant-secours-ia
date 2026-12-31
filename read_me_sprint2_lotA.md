# Assistant Secours IA

## Sprint 2 · Lot A — Infrastructure et classement

Prototype pédagogique à utiliser uniquement avec des témoignages fictifs.
Le modèle renvoie une étiquette. Le parcours intégré du lot C affiche des
étapes fictives `[TEST]`. Les deux fiches présentes restent à relire.

[Résultats du sprint 2](tests/resultats.md) · [180 classifications](tests/resultats_s2.csv) · [Configuration Compose](docker-compose.yml)

### Démarrer sur ce PC

Depuis la racine du dépôt, avec Docker Desktop en mode conteneurs Linux.

```powershell
docker compose up -d --build --wait
docker compose ps
```

Ouvrir [la page en HTTPS](https://localhost:8443). L'autorité de développement
est locale. Le navigateur peut signaler qu'il ne la connaît pas. Voir la section
téléphone pour exporter son certificat public. Les essais automatisés vérifient
le certificat sans changer la confiance du système.

Au premier démarrage, FastAPI indexe les exemples et effectue un classement
fictif. Attendre la fin de la commande avant d'essayer la page. Pour arrêter les
services sans supprimer les données, utiliser `docker compose down`.

Le fichier local `.env` de ce PC, ignoré par Git, donne accès au GPU et aux
poids du volume `assistant-secours-ia-modeles` en lecture seule.

```dotenv
COMPOSE_FILE=docker-compose.yml;deploy/gpu.yml;deploy/cache.yml
OLLAMA_MODEL=qwen2.5:0.5b
OLLAMA_NUM_PARALLEL=4
```

### Installer sur une autre machine

Prévoir Docker Engine avec Compose 2.30+ ou Docker Desktop. Le dépôt sans
`.env` utilise le CPU et Qwen2.5-7B. La commande de démarrage construit
l'image Ollama avec Qwen et BGE-M3. Internet est nécessaire pendant la
préparation. L'API, Qdrant et Ollama utilisent ensuite des réseaux internes.
Les mesures du rapport ont été effectuées avec **Qwen2.5-0.5B** sur GPU.

Pour reproduire cette taille de modèle sans disposer du volume en cache,
créer le fichier `.env` suivant avant la construction sur Windows avec GPU
NVIDIA pris en charge par Docker.

```dotenv
COMPOSE_FILE=docker-compose.yml;deploy/gpu.yml
OLLAMA_MODEL=qwen2.5:0.5b
OLLAMA_NUM_PARALLEL=4
```

Sous Linux, séparer les chemins de `COMPOSE_FILE` par `:`. Sur CPU, omettre
la ligne `COMPOSE_FILE`. Ajouter `deploy/cache.yml` uniquement si un volume
existant contient les deux modèles avec leurs répertoires Ollama `blobs`,
`manifests` et `manifests-v2`.

### Accès depuis un téléphone sur un Wi-Fi de confiance

Nginx sert `web/` en lecture seule et relaie `/api/` vers FastAPI. Le port
8080 redirige vers le même hôte en HTTPS sur 8443. Les routes du parcours
autorisent 20 requêtes/s par IP avec une rafale de 40. Les trois autres services
ne publient aucun port. La clé de `/classer` reste dans le volume de Nginx.
Le JWT de session et la prise en charge du micro relèvent des tickets du lot C.

Le démarrage standard ne publie que sur `127.0.0.1`. Pour la démonstration
sur téléphone, utiliser un réseau privé de confiance sans isolation des
clients. Les commandes suivantes reprennent la configuration GPU et cache de
ce PC. Adapter les fichiers `-f` aux variantes réellement utilisées.

```powershell
Get-NetIPConfiguration | Select-Object InterfaceAlias, IPv4Address
$env:LAN_IP = "192.168.1.42"  # Remplacer par l'IPv4 Wi-Fi actuelle du PC
docker compose -f docker-compose.yml -f deploy/gpu.yml -f deploy/cache.yml -f deploy/wifi.yml up -d --wait
docker compose cp nginx:/etc/nginx/local/ca.pem ./.cache-secours-ca.crt
docker compose exec -T nginx openssl x509 -in /etc/nginx/local/ca.pem -noout -fingerprint -sha256
Write-Output "https://${env:LAN_IP}:8443"
```

1. Transférer uniquement le certificat public `.cache-secours-ca.crt` par un
   canal de confiance. Vérifier son empreinte. Sur l'appareil de test, autoriser
   temporairement cette autorité locale si nécessaire. Ne jamais exporter
   `ca.key`, `key.pem` ou la clé API.
2. Ouvrir l'URL affichée avec le téléphone sur le même Wi-Fi. Vérifier la
   confiance HTTPS, l'autorisation GPS et la réception du bilan avec une
   situation simulée. Ne pas utiliser les liens d'appel durant l'essai.
3. Retirer l'autorité de test du téléphone après la démonstration. Revenir
   à la publication locale avec les commandes suivantes. Le script ne modifie
   aucune règle du pare-feu Windows.

```powershell
Remove-Item Env:LAN_IP
docker compose up -d --wait
```

### Intégration du classement

Le lot C peut appeler `await classer(Message(texte=texte), delai=10)` depuis
`api.classification` et lire `.situation`. Les étiquettes sont
`inconscience`, `arret_cardiaque`, `etouffement`, `hemorragie`, `brulure`,
`avc`, `ambigu` et `hors_perimetre`. Le texte accepte 1 à 500 caractères.
La route technique renvoie 422 pour une entrée invalide, 502 pour une
sortie rejetée et 503 pour une indisponibilité. Le parcours fictif du lot C
garde son repli de sprint 1 sur `inconscience` en cas de panne du classificateur.
Ce repli devra être remplacé avant toute utilisation réelle.

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
'{"texte":"Aidez-moi vite !!!"}' | docker compose exec -T nginx classer
```

- [Presidio](api/confidentialite.py) masque les numéros et noms reconnus avant
  la transmission aux modèles. Les journaux d'accès du proxy et d'Uvicorn
  sont désactivés. La position n'entre pas dans la recherche.
- [BGE-M3 et Qdrant](api/recherche.py) indexent les [exemples](api/exemples.py)
  dans une collection dédiée. Le nom dépend du corpus pour éviter d'utiliser
  un ancien vocabulaire lexical. Les fiches du lot B restent séparées.
- [Qwen](api/classification.py) reçoit les candidats et des exemples proches.
  Les [indices linguistiques](api/indices.py) et Pydantic encadrent le résultat.
  Aucune réponse libre du modèle n'est affichée.

### Rejouer les tests

Sous PowerShell, depuis la racine du dépôt, avec les services prêts.

```powershell
.\tests\verifier.ps1
docker compose exec -T api python -m pytest -q -p no:cacheprovider
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
docker compose exec -T api python -m tests.evaluation | Set-Content -Encoding utf8 tests/dernier_essai.csv
```

Les essais suivants se lancent l'un après l'autre sur l'hôte. Ils nécessitent
Python 3.11+ pour les scripts Python et Node avec Playwright et Chrome pour
la simulation mobile. Si Playwright est absent, installer la dépendance avec
`npm install --no-save --package-lock=false playwright` avant les essais.
Le script de capture démarre des sondes temporaires
avec uniquement la capacité réseau `NET_RAW`. Préparer leur image avant de
mesurer. Aucun paquet brut n'est enregistré dans le dépôt.

```powershell
python tests/charge.py
node tests/mobile.cjs
docker build -t secours-capture:s2 -f deploy/capture.Dockerfile deploy
python tests/confidentialite.py
```

La variante `node tests/mobile.cjs chemin/temoin-fictif.wav` nécessite le micro
du lot C, un enregistrement MediaRecorder et la lecture par une balise audio.
Elle utilise un microphone simulé avec le fichier WAV. Le sélecteur du bouton
et la durée sont réglables par `SELECTEUR_MICRO` et `DUREE_AUDIO_MS`. Aucun
temps vocal n'est déduit des résultats écrits.

### Références techniques

La [recherche hybride de Qdrant](https://api.qdrant.tech/api-reference/search/query-points)
combine deux listes de résultats. Les [vecteurs Ollama](https://docs.ollama.com/api/embed)
sont calculés localement. Le mode Wi-Fi utilise HTTPS pour la
[géolocalisation du navigateur](https://developer.mozilla.org/en-US/docs/Web/API/Geolocation_API).
Le vocabulaire des exemples reprend les termes descriptifs de la
[Croix-Rouge française](https://www.croix-rouge.fr/les-gestes-de-premiers-secours/arret-cardiaque)
et de [l'Assurance Maladie](https://www.ameli.fr/assure/sante/urgence/pathologies/avc).
Ces références ne constituent pas une validation clinique du classificateur.

### Lot B · Socle technique en cours

Les contrats Pydantic sont dans `api/graph/schemas.py`. Une fiche exige une
source par étape, des identifiants uniques et une étape d'entrée `etape_1`.
Une fiche `valide` exige aussi un relecteur et une date de validation ; une
fiche `a_relire` ne peut pas fournir de consigne.

`api/graph/ingestion.py` charge les fiches dans la collection Qdrant
`protocoles`. `api/graph/retrieval.py` recherche par `protocol_id` et `step_id`
exacts ; le texte n'est ni réécrit ni choisi par similarité. La collection
contient un vecteur technique inutilisé, car Qdrant exige un vecteur, mais le
parcours ne fait aucune recherche vectorielle.

`api/graph/decision.py` contient l'arbre LangGraph déterministe. Il demande si
la personne répond, puis si elle respire, et ne récupère une étape qu'en cas de
branche définie et de fiche validée. Chaque étape déclare sa question et ses
transitions vers un identifiant exact ; la réponse suivante fait avancer
l'arbre sans appel au modèle. Le parcours inconscience demande si un traumatisme
est possible, puis surveille la respiration ; une réponse anormale mène à la
première étape du parcours arrêt cardiaque. Les conditions sur le DAE et les
insufflations restent dans le texte des fiches. Les tests rejouent cinq fois les
séquences couvertes et comparent l'ordre complet des étapes.

Les brouillons `data/protocoles/inconscience.json`
et `data/protocoles/arret_cardiaque.json` synthétisent en français le livret
grand public ERC 2025, pour adultes uniquement. Chaque étape cite la section et
la page source ; ils restent `a_relire`, ne sont pas chargés dans Qdrant et ne
doivent pas être utilisés avant validation par un secouriste au Maroc. La
référence et les limites d'adaptation sont consignées dans
`data/protocoles/sources.json`.

Les tests ciblés sont `python -m unittest tests.test_graph tests.test_protocol_store -v`.
