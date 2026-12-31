# Soirée — file d'attente musicale

Page web sur laquelle les invités d'une soirée demandent une chanson.
L'agent l'ajoute à une file **dont nous maîtrisons l'ordre**, puis la pousse
vers Spotify une piste à la fois.

**Aucune authentification pour les invités.** Ils scannent un QR code,
tapent leur prénom, décrivent une ambiance, choisissent parmi 3 à 5
propositions réelles, et c'est dans la file.

## État

**Conception validée. Aucun code écrit.**

Le spec OpenAPI du tier Spotify *Personal* a été lu et vérifié : les six
endpoints nécessaires sont disponibles, dont `GET` **et** `POST` sur
`/me/player/queue`.

## Le point qui structure tout

Le spec Spotify dit, mot pour mot, sur `POST /me/player/queue` :

> The order of execution **is not guaranteed**

Une file laissée à Spotify ne garantit donc **pas** l'ordre des invités.
D'où l'architecture : **notre file**, et **une seule piste poussée à la fois**.

## Documents

| Fichier | Contenu |
|---|---|
| `docs/01-CONCEPTION.md` | architecture, flux, décisions |
| `docs/02-SPOTIFY.md` | authentification, scopes, endpoints vérifiés |
| `docs/03-PLAN-DE-TEST.md` | les 8 tests, dont le décisif |

## Dépôts liés

- Photomaton : `dlassalle1/photomaton2027` — **projet distinct**, aucun lien
  technique. La séparation est volontaire : supprimer l'un ne casse pas l'autre.
