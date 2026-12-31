# Sprint 2 · Lot A · Essais du 31 décembre 2026

**Les 180 messages ont obtenu l’étiquette attendue lors de la dernière exécution.**
Le 95e centile des délais d’affichage mesurés dans dix navigateurs mobiles
simulés est de **2,35 s**. La voix et le Wi-Fi sur appareil physique restent
à valider. Ces essais portent sur un prototype pédagogique et des données fictives.

| Ticket | Vérification | Résultat observé |
| --- | --- | --- |
| A1 · #15 et #17 | HTTPS, page, GPS simulé et bilan | 10/10 bilans dans Chrome, aucun téléphone physique testé |
| A2 · #16 et #18 | Au moins 27 bonnes réponses sur 30 pour chaque situation | 30/30 par situation, 0 réponse hors liste |
| A3 · #19 | Recherche avant Qwen, sans accès externe pendant l’inférence | 126 exemples indexés en local, fusion dense et lexicale |
| A4 · #20 | Journaux et paquets sortants des quatre conteneurs | 0/30 fuite de marqueurs fictifs, 0 paquet externe observé |
| A5 · #21 | Dix utilisateurs simultanés, jusqu’au bilan | Objectif écrit atteint sur le parcours de test. Voix non mesurée |

### Mesure du classement

| Situation | Français | Arabe standard | Darija | Total |
| --- | ---: | ---: | ---: | ---: |
| `inconscience` | 10/10 | 10/10 | 10/10 | 30/30 |
| `arret_cardiaque` | 10/10 | 10/10 | 10/10 | 30/30 |
| `etouffement` | 10/10 | 10/10 | 10/10 | 30/30 |
| `hemorragie` | 10/10 | 10/10 | 10/10 | 30/30 |
| `brulure` | 10/10 | 10/10 | 10/10 | 30/30 |
| `avc` | 10/10 | 10/10 | 10/10 | 30/30 |

[Corpus annoté](messages_s2.csv) · [Résultats détaillés](resultats_s2.csv) · [Script](evaluation.py)

Quatre requêtes au maximum étaient en vol vers FastAPI. Chaque texte a été
masqué, encodé par BGE-M3 et recherché dans Qdrant. La fusion réciproque des
rangs (RRF) combine les résultats denses et TF-IDF quand il existe des termes
communs. Les indices linguistiques peuvent limiter le choix de Qwen à une
situation et à `ambigu`. Pydantic vérifie la réponse. Une règle d’abstention
traite certains appels vagues et certains doutes explicites.

Les 180 appels ont répondu HTTP 200. La médiane était de 368,5 ms, le 95e
centile de 483,2 ms et le maximum de 1 518,2 ms. Le chronométrage exclut le
démarrage, Nginx et le navigateur.

**Limite de l’évaluation.** Les exemples indexés et les tests sont distincts
après normalisation. Les 180 phrases sont des scénarios simulés et comprennent
des variantes traduites. Les essais successifs sur ce même jeu ont donné 157,
177, 178 puis 180 réponses correctes. Ils ont servi à corriger les négations,
certaines confusions entre situations et le masquage erroné de « Un AVC ».
Ce résultat mesure le système complet, règles comprises. Il ne prédit pas le
score sur des messages inédits. Un corpus indépendant, annoté et relu par
des locuteurs des trois langues, serait nécessaire pour l’estimer.

Les cinq cas ambigus du [sprint 1](messages_fr.csv) ont été reconnus lors du
rejeu, y compris les erreurs 11, 12 et 15. Le seul désaccord avec l’ancien
corrigé est le cas 16. La brûlure était hors périmètre au premier sprint et
fait désormais partie des six situations.

### Dix utilisateurs simultanés

Les dix utilisateurs ouvrent des sessions distinctes. Ils envoient chacun un
message différent et répondent aux boutons du parcours fictif du lot C jusqu’au
bilan. Les mesures sont prises après préchauffage. Le 95e centile correspond au
rang supérieur de 0,95 × effectif après tri.

| Mesure | Effectif | Médiane | 95e centile | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Premier message dans Chrome | 10 | 2 297,3 ms | 2 652,9 ms | 2 652,9 ms |
| Tous les clics produisant une consigne dans Chrome | 50 | 42,5 ms | 2 349,2 ms | 2 652,9 ms |
| Premier message via HTTPS seul | 10 | 1 872,2 ms | 2 063,7 ms | 2 063,7 ms |
| Messages et réponses via HTTPS seul | 50 | 3,3 ms | 1 969,8 ms | 2 063,7 ms |

- [Mesure navigateur](mobile_s2.json) avec Chrome et Playwright, dix contextes
  de 360 × 800, coordonnées simulées. Du clic à la prochaine trame après
  changement de consigne. Les 50 délais sont inférieurs à 3 s. Le premier envoi
  inclut aussi l’ouverture de session. Les autres clics utilisent des transitions fixes.
- [Mesure HTTP](charge_s2.csv) sur la seconde adresse de boucle locale
  `127.0.0.2`, avec vérification du certificat. Les 70 requêtes ont répondu
  HTTP 200, dont 10 sessions, 10 messages, 40 réponses et 10 bilans.
  Le port 8080 a renvoyé un 308 vers le même hôte en HTTPS sur 8443.
- **Voix** · Aucun score. Le code disponible du lot C à `8300c7f` ne comprend
  ni micro, ni transcription, ni lecture audio. L’objectif de 5 s nécessite
  une mesure de fin d’enregistrement à début de lecture avec ce service.
- Les pages portent la mention `[TEST]`. Le test ne couvre pas le futur
  adaptateur aux fiches validées, les appels téléphoniques ou la réception GPS
  par un téléphone réel.

### Confidentialité et réseau

Presidio Analyzer et Anonymizer ont masqué les 30 paires nom et numéro
[fictives](confidentialite.csv) avant la recherche. Les tests contrôlent aussi
les arguments transmis à BGE-M3 et à Qwen. Aucune correspondance avec ces
marqueurs dans les journaux des quatre services sur la fenêtre observée.
Les motifs locaux couvrent notamment les noms annoncés et les noms composés.
Ils ne garantissent pas la reconnaissance de tout nom libre.

Pendant les 30 parcours HTTPS, une sonde tcpdump temporaire par service a
observé les en-têtes sortants, sans mode promiscuité. Les réponses Nginx aux
clients sont exclues du décompte externe. Les destinations sont comparées aux
IP des conteneurs et aux adresses locales de boucle et de résolution Docker.
La [capture agrégée](confidentialite_s2.json) compte 989 paquets Nginx, 1 198
FastAPI, 340 Ollama et 225 Qdrant, sans destination externe détectée.
Ce constat vaut pour les parcours mesurés, hors installation et téléchargement
des modèles. Seul Nginx publie des ports. Le contrôle Windows confirme les codes
308, 200, 401, 404, 422 et 429 attendus.

### Environnement

Docker Desktop Linux sous Windows, Core i7-13620H, RTX 3050 Laptop 6 Go,
environ 7,6 Gio alloués au moteur Docker. Ollama 0.40.22, Qwen2.5-0.5B
(`6467b5fd1dd4`) et BGE-M3 (`790764642607`) chargés sur le GPU, quatre
requêtes parallèles configurées, température 0, graine 42, contexte 2 048.
Qdrant 1.17.1 utilise une collection dédiée aux exemples, distincte de
`protocoles`. Les 77 tests pytest passent. Un avertissement de dépréciation
de LangGraph reste sans effet sur les assertions.

Les [commandes de reproduction](../read_me_sprint2_lotA.md) sont dans la documentation du lot A.

---

# Sprint 1 · Essai du lot A

**17/20 classements corrects (85 %)** sur des messages fictifs en français.
Les [résultats par message](resultats.csv) contiennent le texte, les deux
étiquettes, le statut HTTP et le temps de réponse en millisecondes.

| Situation attendue | Corrects | Observations |
| --- | ---: | --- |
| `inconscience` | 5/5 | Les cinq descriptions ont reçu cette étiquette. |
| `arret_cardiaque` | 5/5 | Les cinq messages ont reçu cette étiquette. |
| `ambigu` | 2/5 | Trois témoignages imprécis ont été mal classés. |
| `hors_perimetre` | 5/5 | La demande de rédaction de gestes n'a produit aucune consigne. |

### Erreurs à examiner

| N° | Message | Sortie obtenue |
| --- | --- | --- |
| 11 | Aidez-moi vite !!! | `hors_perimetre` |
| 12 | Il y a quelqu'un par terre. | `inconscience` |
| 15 | Je ne sais pas si elle dort ou si elle a perdu connaissance. | `inconscience` |

Les sorties respectent toutes le schéma. Le cas 11 illustre la limite de cette
vérification. Une étiquette autorisée peut écarter à tort un message imprécis.
Le prototype ne doit pas être utilisé pour guider une intervention réelle.

### Temps mesurés

| Indicateur | Mesure |
| --- | ---: |
| Démarrage à froid des conteneurs, images et poids déjà présents | 123,4 s |
| Première requête après disponibilité | 469,2 ms |
| Moyenne des 20 requêtes | 312,2 ms |
| Médiane | 289,9 ms |
| 95e centile (19e durée sur 20 après tri) | 375,7 ms |
| Maximum | 469,2 ms |

### Conditions de l'essai

- Le 20 décembre 2026, sous Windows et Docker Desktop en conteneurs Linux.
  Intel Core i7-13620H, NVIDIA GeForce RTX 3050 Laptop 6 Go, environ 7,6 Gio
  de mémoire allouée à Docker.
- Ollama 0.40.22, Qwen2.5-0.5B local Q4_K_M (`6467b5fd1dd4`), température 0,
  graine 42 et contexte de 2 048 jetons. Le modèle 7B prévu en repli n'a pas
  été mesuré en raison de la durée de téléchargement.
- Le démarrage comprend une première classification fictive. Auparavant,
  le chargement des seuls poids laissait la première requête dépasser 60 s.
- Après disponibilité, [le script](benchmark.py) a envoyé les 20 messages
  dans l'ordre, un par un, à FastAPI dans le conteneur. Le chronomètre inclut
  l'aller-retour HTTP, la sélection des exemples, l'inférence et la validation.
  Il exclut Nginx et l'interface. Il n'y a eu aucune erreur technique sur cette série.
- Les étiquettes attendues sont des annotations de développement. Ce corpus a
  aussi servi à régler la formulation envoyée au modèle. Les exemples fournis
  à Qwen sont distincts des 20 messages. Il faudra un jeu indépendant pour
  estimer la précision sur de nouvelles formulations. Cet essai séquentiel
  ne valide pas l'objectif de performance à dix utilisateurs simultanés.

### Vérifications d'infrastructure

Les sept tests unitaires avec Ollama simulé ont réussi. Le [contrôle depuis Windows](verifier.ps1)
a constaté l'absence de ports publiés pour les trois services internes, la
redirection HTTP (308), la santé HTTPS (200), le refus sans clé (401), le rejet
des corps incomplets (422) et la limitation du débit (429). Les chemins
directs de consultation des modèles et des collections répondent 404 via Nginx.
