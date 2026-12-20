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
