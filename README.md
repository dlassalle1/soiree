# Soirée — file d'attente musicale

Page web sur laquelle les invités d'une soirée demandent une chanson.
L'agent l'ajoute à une file **dont nous maîtrisons l'ordre**, puis la pousse
vers Spotify une piste à la fois.

**Aucune authentification pour les invités.** Ils scannent un QR code,
tapent leur prénom, décrivent une ambiance en langage naturel, choisissent
parmi 3 à 5 propositions réelles, et c'est dans la file.

**Validé en production le 31 décembre 2026** — une demande a été poussée et
a joué juste après la chanson en cours, avant la playlist.

---

## Le point qui structure tout

Le spec Spotify dit, mot pour mot, sur `POST /me/player/queue` :

> The order of execution **is not guaranteed**

Une file laissée à Spotify ne garantit donc **pas** l'ordre des invités.
Chaque nouvelle poussée passe **devant** la précédente.

D'où l'architecture : **notre file**, et **une seule piste poussée à la fois**.

---

## Ce qui fonctionne aujourd'hui

| Élément | État |
|---|---|
| page web sur téléphone, sans compte, par QR code | ✅ |
| compréhension du **langage naturel** (via le profil) | ✅ 5/5 phrases |
| titre mal orthographié retrouvé | ✅ |
| propositions réelles avec pochettes | ✅ 3 à 5 |
| ajout à la file avec le prénom | ✅ |
| **position juste après la chanson en cours** | ✅ mesuré |
| ordre des invités respecté | ✅ une piste à la fois |
| poussée automatique vers Spotify | ✅ toutes les 15 s |
| la musique de l'hôte n'est jamais coupée | ✅ `PUT /play` neutralisé |
| quota Spotify respecté | ✅ cache 8 s, ~300 appels/h |
| agent Telegram pour modérer | ✅ un seul identifiant autorisé |

---

## Les documents

| Fichier | Contenu |
|---|---|
| **`docs/01-CONCEPTION.md`** | le besoin, les options écartées, la page en 5 états |
| **`docs/02-SPOTIFY.md`** | tier, endpoints vérifiés, scopes, conformité |
| **`docs/03-PLAN-DE-TEST.md`** | les 8 tests, dont le décisif |
| **`docs/04-PIEGES-MESURES.md`** | ★ **16 pièges mesurés. À lire avant de toucher au code.** |
| **`docs/05-EXPLOITATION.md`** | le jour J : vérifications, pannes, modération |
| **`docs/06-ARCHITECTURE-REELLE.md`** | ce qui tourne vraiment, et pourquoi |

★★★★★ **Si vous ne lisez qu'un fichier, lisez `04-PIEGES-MESURES.md`.** Les
seize pièges qu'il décrit ont coûté une journée entière. Aucun n'est une
supposition : chacun a été mesuré sur le système réel.

---

## Les trois contraintes d'exploitation

★★★★★ **① L'appareil de lecture doit être un ORDINATEUR.** Un téléphone Android
suspend Spotify, et l'app **accepte les commandes sans les exécuter**. Mesuré :
`play` rend `204`, puis `is_playing: false`. Aucun code ne contourne ça.

★★★★★ **② La mise en veille de l'ordinateur doit être désactivée.** Un PC
endormi rend `404 aucun appareil actif`, et ça ressemble à un bug d'API.

★★★★★ **③ Ne pas changer de playlist ni sauter des chansons pendant la
soirée.** Chaque changement vide la file Spotify. Le système détecte et retente
deux fois, puis abandonne.

---

## Démarrage rapide

```bash
# le service HTTP
python3 /opt/data/profiles/agent-spotify/scripts/soiree_api.py --port 8770

# la boucle, toutes les 15 s
/opt/data/scripts/cycle_soiree.sh          # une fois
while true; do ./cycle_soiree.sh; sleep 15; done   # en continu

# vérifier
curl -s https://<domaine>/soiree/sante
```

Le lien à distribuer :

```
https://dlassalle1.github.io/soiree/?k=<SECRET_SOIREE>
```

Le secret est dans `/opt/data/profiles/agent-spotify/.env`.

---

## Ce que ce dépôt ne contient pas

**Aucun secret.** Pas de Client Secret (PKCE n'en a pas), pas de
`refresh_token`, pas de token de bot. Ils vivent dans le `.env` du profil, en
`0600`, jamais versionné.

**Aucune métadonnée Spotify en mémoire longue.** La doc du fournisseur interdit
de stocker son contenu au-delà du nécessaire, et d'alimenter un modèle avec.
Cache 24 h, puis oubli.

---

## Dépôts liés

- Photomaton : `dlassalle1/photomaton2027` — **projet distinct**, aucun lien
  technique. La séparation est volontaire : supprimer l'un ne casse pas l'autre.
  (Le Redirect URI a d'abord été emprunté à ce dépôt : erreur corrigée.)
