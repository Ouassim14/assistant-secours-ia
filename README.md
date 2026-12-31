# assistant-secours-ia

## Sprint 1 · Lot A — Infrastructure et classement

Prototype pédagogique à utiliser avec des messages fictifs. Le modèle retourne
uniquement une situation. Une étiquette valide peut être incorrecte. Cette
démonstration ne permet ni un diagnostic ni une intervention réelle.

### Lancer les quatre services

Depuis la racine du dépôt, avec Docker Desktop en mode conteneurs Linux ou
Docker Engine et Compose 2.30+.

```console
docker compose up -d --build --wait
```

La première construction nécessite Internet pour les images, les dépendances
et les poids du modèle. La configuration du dépôt utilise Qwen2.5-7B, le repli
prévu au sprint 0. Le [modèle 7B](https://ollama.com/library/qwen2.5:7b)
représente environ 4,7 Go à télécharger. La couche de l'image Ollama est
réutilisée aux démarrages suivants. FastAPI attend le classement d'un message
fictif de démarrage avant d'accepter du trafic. Le premier démarrage GPU peut
prendre plusieurs minutes.

Sur le PC des essais, le fichier local `.env` sélectionne le GPU et une copie
isolée de Qwen2.5-0.5B déjà en cache. La même commande fonctionne sans
retélécharger le modèle. Ce fichier est ignoré par Git.

```console
docker compose ps
docker compose exec -T nginx curl -fsS --cacert /etc/nginx/local/cert.pem https://127.0.0.1/health
docker compose exec -T ollama ollama list
```

La santé renvoie `{"status":"ok"}` si FastAPI joint Qdrant et trouve le modèle
configuré dans Ollama. Pour arrêter l'ensemble en conservant les volumes, lancer
`docker compose down`.

### S1-01 · Accès et isolation

| Service | Accès | Usage |
| --- | --- | --- |
| Nginx | `https://localhost:8443` | Entrée locale, certificat autosigné, clé, limitation du débit |
| FastAPI | `api:8000` | Santé et classement |
| Ollama | `ollama:11434` | Inférence locale uniquement |
| Qdrant | `qdrant:6333` | Stockage persistant prêt à recevoir les fiches du lot B |

- Seul Nginx publie des ports sur la boucle locale. Le port 8080 redirige
  vers HTTPS. Le certificat de développement n'est pas installé dans le
  magasin de confiance du poste. Aucun accès depuis le réseau local par défaut.
- Les [réseaux internes Compose](https://docs.docker.com/reference/compose-file/networks/#internal)
  séparent Nginx et FastAPI (`proxy`) de FastAPI, Ollama et Qdrant (`prive`).
  Le modèle est téléchargé au build ou monté en lecture seule. Les fonctions
  [cloud d’Ollama](https://docs.ollama.com/faq) et la télémétrie Qdrant sont désactivées.
- Le volume `nginx_local` conserve le certificat et la clé aléatoire de test.
  Nginx vérifie l'en-tête `X-API-Key` de `/classer`, le retire avant transmission
  et limite cette route à 2 requêtes/s par IP avec une rafale de 4. Un accès
  non autorisé reçoit 401 et un excès de débit 429. Les journaux d'accès de
  Nginx et Uvicorn sont désactivés.

### S1-02 · Essayer un message

En PowerShell, la commande de démonstration lit le JSON, vérifie le certificat
et appelle Nginx sans afficher la clé.

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
'{"texte":"Il est tombé et ne répond pas."}' | docker compose exec -T nginx classer
```

La route technique `POST /classer` reçoit uniquement `texte` (1 à 500 caractères).
Exemple de résultat attendu pour ce message, `{"situation":"inconscience"}`.
Les quatre valeurs du contrat Sprint 1 sont `inconscience`, `arret_cardiaque`,
`ambigu` et `hors_perimetre`.

Deux exemples fictifs au maximum sont sélectionnés par mots et paires de mots
communs, en donnant plus de poids aux termes rares. Qwen choisit l’étiquette.
Le schéma Pydantic contraint la [sortie structurée d’Ollama](https://docs.ollama.com/capabilities/structured-outputs)
et valide ensuite le résultat. Toute réponse tronquée, étiquette inconnue,
explication ou clé supplémentaire dans l'objet de classement est rejetée.

Pour le lot C, l'appel Python s'effectue dans le conteneur FastAPI.

```python
from api.classification import Message, classer

async def identifier(texte: str) -> str:
    resultat = await classer(Message(texte=texte))
    return resultat.situation
```

Une entrée invalide lève `ValidationError` (422 sur la route technique).
`SortieInvalide` (502) et `ModeleIndisponible` (503) signalent des échecs
techniques distincts de `ambigu`. Cette route ne produit aucune consigne ; le
parcours avec fiches et arbre est implémenté dans le lot B. Les routes
`/session`, `/message`, `/reponse`,
`/bilan` et l'interface restent au lot C.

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

### Rejouer les essais

```powershell
.\tests\verifier.ps1
docker compose exec -T api python -m unittest discover -s tests -v
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
docker compose exec -T api python -m tests.benchmark | Set-Content -Encoding utf8 tests/dernier_essai.csv
```

Les tests unitaires simulent Ollama. Le second appel utilise le vrai modèle
pour les [20 messages français](tests/messages_fr.csv). Les durées mesurent
un aller-retour HTTP local vers FastAPI, Pydantic et Ollama inclus, hors
Nginx et interface. La première requête est conservée. Voir les
[mesures et limites de l'essai](tests/resultats.md).

### Choisir un modèle ou un GPU

Sur un autre poste, créer si besoin un fichier `.env` à la racine puis relancer
la commande de construction. Sans ce fichier le démarrage standard utilise le CPU.
Exemple pour Qwen2.5-14B et un GPU NVIDIA compatible avec Docker sous Windows.

```dotenv
OLLAMA_MODEL=qwen2.5:14b
COMPOSE_FILE=docker-compose.yml;deploy/gpu.yml
```

Pour reproduire la variante locale sans téléchargement des poids, le volume
Docker indiqué doit déjà contenir les répertoires `blobs`, `manifests` et
`manifests-v2` du modèle. Sous Linux, remplacer les points-virgules de
`COMPOSE_FILE` par des deux-points.

```dotenv
OLLAMA_MODEL=qwen2.5:0.5b
OLLAMA_VOLUME=assistant-secours-ia-modeles
COMPOSE_FILE=docker-compose.yml;deploy/gpu.yml;deploy/cache.yml
```
