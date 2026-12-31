# Architecture réelle — ce qui tourne aujourd'hui

> Ce document décrit **ce qui existe et fonctionne**, pas ce qui était prévu.
> Chaque élément a été vérifié en production le 31 décembre 2026.

---

## Vue d'ensemble

```
   TÉLÉPHONE D'UN INVITÉ
   ├─ scanne un QR code  ->  ?k=<SECRET_SOIREE>
   │
   ▼
   PAGE WEB  (GitHub Pages, statique, publique)
   https://dlassalle1.github.io/soiree/
   │
   │   fetch POST /soiree/propositions   « du métal néométal fin 90 »
   │   fetch POST /soiree/ajouter        la chanson choisie
   │   fetch GET  /soiree/etat           toutes les 12 s
   ▼
   TRAEFIK  (HTTPS, priority=1000, PathPrefix /soiree)
   │
   ▼
   CONTENEUR RELAIS  (socat, porte les labels Docker)
   │
   ▼
   SERVICE HTTP  soiree_api.py :8770
   │                    │
   │                    ├──> PROFIL agent-spotify :8642/p/agent-spotify/v1
   │                    │      le MODÈLE traduit la phrase en mots-clés
   │                    │      1,5 s · cache 24 h
   │                    │
   │                    ├──> SPOTIFY  /search  (catalogue réel)
   │                    └──> FILE     queue/file.json
   │
   ▼
   BOUCLE  cycle_soiree.sh  toutes les 15 s
   │   pousser_file.py  ->  POST /me/player/queue  (UNE piste à la fois)
   │
   ▼
   SPOTIFY  ->  l'appareil de lecture joue
```

---

## Les quatre pièces

### ① La page — statique, publique, sans compte

| Point | Valeur |
|---|---|
| dépôt | `dlassalle1/soiree` (public, Pages activé) |
| URL | `https://dlassalle1.github.io/soiree/` |
| secret | paramètre `k`, comparé côté service |
| stockage local | prénom + jeton aléatoire (`localStorage`) |
| rafraîchissement | 12 s |
| dépendances | aucune — pas de framework, pas de CDN |

**Pourquoi statique et pas Streamlit :** un serveur à maintenir, un rechargement
à chaque interaction, et 30 clics = 30 exécutions. Une page statique + une API
derrière est plus simple, plus rapide, et gratuite.

★★★★★ **La page ne contient AUCUNE logique musicale.** Elle envoie une phrase,
affiche une réponse. Toute l'intelligence est dans le profil — c'est ce qui
permet d'améliorer la recherche sans retoucher la page.

### ② Le service — `soiree_api.py`

Quatre routes, rien d'autre.

| Route | Rôle |
|---|---|
| `GET /sante` | vérification de vie |
| `GET /etat` | ce qui joue + notre file + la file Spotify |
| `POST /propositions` | phrase libre -> 3 à 5 chansons réelles |
| `POST /ajouter` | ajoute une chanson à notre file |

**Sécurité :**
- le secret `k` est comparé à temps constant
- **10 requêtes par 10 minutes** par jeton (anti-boucle)
- **2 demandes en attente** maximum par prénom
- **aucun fichier, aucun shell, aucune config** exposés

**Cache d'état : 8 secondes.** Mesuré : 8 appels en rafale = 843 ms au lieu de
4 s.

### ③ Le profil — `agent-spotify`

★★★★★ **C'est lui qui comprend le langage naturel.** Mesure : 5 phrases
abstraites sur 5 comprises, en 1,5 s.

| Élément | Valeur |
|---|---|
| modèle | `DeepSeek-V4.1-Flash-1017` via Azure |
| API | `http://127.0.0.1:8642/p/agent-spotify/v1` |
| outils | `file`, `code_execution`, `skills`, `web`, `memory`, `session_search`, `todo`, `vision`, `stt`, `tts`, `clarify` |
| **sans** | `terminal`, `delegation`, `cronjob`, `browser`, `image_gen` |
| **sans accès** | `partage`, `memoire`, `tbbt`, Judith, l'infrastructure |
| Telegram | `@Agent_spotify_dams_bot`, **un seul identifiant autorisé** |

★★★★★ **Le modèle ne produit jamais un titre.** Il produit `genre`, `annee_min`,
`annee_max`, `mots_cles`, `tri`. Le catalogue Spotify fournit les chansons,
donc elles existent, avec leur URI réelle.

★★★★★ **Conformité Spotify :** aucune métadonnée du catalogue n'est écrite
ailleurs que dans le cache de 24 h. Jamais en mémoire longue, jamais envoyée à
un modèle comme corpus.

### ④ La file — `queue/file.json`

Une ligne par demande, avec **verrou `fcntl`**.

★★★★★ **Le verrou n'est pas décoratif :** deux invités peuvent valider à la même
seconde. Sans lui, le dernier écrase l'autre et une demande disparaît
silencieusement. Mesuré : **20 ajouts concurrents, 20 entrées, aucune perte**.

| Champ | Rôle |
|---|---|
| `id`, `titre`, `artiste`, `uri`, `pochette` | ce qu'il faut afficher et pousser |
| `personne` | le prénom |
| `demande_le` | **c'est l'ordre** |
| `etat` | `attente` · `poussee` · `jouee` · `abandonnee` |
| `poussee_le`, `essais` | anti-boucle : 2 tentatives puis abandon |

---

## Le cycle — pourquoi une piste à la fois

★★★★★ **Le spec Spotify dit, mot pour mot :**

> `POST /me/player/queue` — « Add an item to be played **next** (…) The order
> of execution **is not guaranteed** when you use this API with other Player
> API endpoints. »

**Donc on ne délègue pas l'ordre à Spotify.** Chaque nouvelle poussée passe
**devant** la précédente. Trois invités d'affilée donneraient l'ordre inversé.

**La règle :** **une seule** de nos chansons en état `poussee` à la fois. La
suivante part seulement quand la nôtre a joué.

```
Cindy demande A  ->  file Spotify : [A, ...playlist]
Jean demande B   ->  on ATTEND (A n'a pas joué)
A joue           ->  on pousse B
B joue           ->  on pousse C
```

---

## Les deux authentifications Spotify

| Usage | Flux | Pourquoi |
|---|---|---|
| `/search`, `/me/player/*` | **refresh_token** (PKCE) | données du compte |
| — | **pas de Client Secret** | PKCE n'en a pas besoin |

★★★★★ **PKCE supprime le Client Secret — donc supprime un problème.** Rien à
récupérer dans le Dashboard, rien à stocker, rien à effacer.

**Le `refresh_token` dure 180 jours** (lu sur le Dashboard). Échec de
rafraîchissement → message clair, **jamais de boucle de réessai**.

**Scopes : trois, pas un de plus.**

```
user-modify-playback-state      ajouter à la file
user-read-playback-state        savoir ce qui joue, lire la file
user-read-currently-playing     détecter le changement de piste
```

---

## Ce qui n'a pas été retenu, et pourquoi

| Option | Raison du rejet |
|---|---|
| **Streamlit** | serveur à maintenir, rechargement à chaque clic, 30 exécutions |
| **Un chat** | 30 personnes = 30 fils ; un formulaire borne ce qu'on peut faire |
| **Faire confiance à la file Spotify** | l'ordre n'est pas garanti (spec) |
| **Un sous-agent** | éphémère ; il faut retenir un token et une file |
| **Le Client Secret dans la page** | public, quota exposé |
| **Mot de passe par invité** | fausse sécurité ; chaque friction perd un participant |
| **Publier un JSON par cron** | 15 s de latence et un commit toutes les 15 s pour rien |
| **Réutiliser l'URL de Photomaton** | supprimer Photomaton aurait cassé l'authentification |

---

## Les limites assumées

★★★★★ **Un utilisateur qui agit depuis SON application casse la file.** Techniquement
inévitable. Le système détecte (`GET /me/player/queue`) et retente **deux fois**.

★★★★★ **Un téléphone Android ne peut pas être l'appareil de lecture.** L'app
suspendue accepte les commandes sans les exécuter. **Il faut un ordinateur.**

★★★★★ **Un titre sauté par l'utilisateur est perdu une fois sur deux.** Le
système retente, puis abandonne pour ne pas bloquer la soirée.

★★★★★ **L'usage est personnel, non commercial.** C'est la clause du tier
*Personal*. Pour un produit, il faudrait
`developer.spotify.com/business/apply`.
