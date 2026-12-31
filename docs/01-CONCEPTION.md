# Conception — Soirée

## 1. Le besoin

Moins de 30 personnes, une soirée, un ordinateur connecté à Spotify comme
appareil de lecture. Chacun scanne un QR code et demande une chanson.

**La page doit être utilisable en trois secondes**, sans compte, sans
explication. Le prénom n'est demandé qu'au moment d'envoyer.

## 2. Ce qui a été écarté, et pourquoi

### Un chat plutôt qu'un formulaire

Écarté. Un chat suppose une conversation, donc un agent qui répond — et
30 personnes qui parlent en même temps produisent 30 fils. Un formulaire
**borne** ce que les invités peuvent faire : une ambiance, 3 à 5 choix,
un clic. Personne ne peut noyer les autres sous du texte.

### Laisser Spotify gérer la file

Écarté. Le spec dit explicitement que l'ordre d'exécution **n'est pas
garanti** quand `POST /me/player/queue` est combiné à d'autres endpoints de
lecture. Et l'API n'offre **aucune** insertion à une position.

### Streamlit

Écarté. Il faut un serveur qui tourne, la page se recharge à chaque
interaction, et 30 personnes qui cliquent = 30 exécutions du script.
Une page statique + une API derrière est plus simple, plus rapide, et
coûte zéro.

### Un sous-agent plutôt qu'un profil

Écarté. Un sous-agent est éphémère : il naît et meurt à chaque demande. Or
l'agent doit **retenir** un `refresh_token`, une file, un historique de
session. Un profil a un `.env`, une base, une mémoire.

## 3. La page — un seul écran, cinq états

```
┌─────────────────────────────────────────┐
│  EN CE MOMENT                           │
│  [pochette] Titre — Artiste             │
│                                         │
│  Ton prénom : [____________]            │
│                                         │
│  C'est quoi l'ambiance ?                │
│  [__________________________] [Envoyer] │
│                                         │
│  [pochette] [pochette] [pochette]       │
│   Titre      Titre      Titre           │
│   Artiste    Artiste    Artiste         │
│                                         │
│  À SUIVRE                               │
│  3. Titre — demandé par Cindy           │
│  4. Titre — demandé par Jean            │
└─────────────────────────────────────────┘
```

| État | Contenu |
|---|---|
| ① normal | piste en cours, prénom, champ d'ambiance |
| ② propositions | 3 à 5 pochettes cliquables, logo Spotify |
| ③ confirmation | « ajouté, position 4 dans la file » |
| ④ refus | « 2 demandes déjà en attente », « ce titre est déjà dans la file » |
| ⑤ erreur | « file momentanément indisponible » |

La page interroge l'agent **toutes les 5 secondes**.

## 4. La file

Une table, une ligne par demande :

| Colonne | Rôle |
|---|---|
| `id` | auto |
| `titre`, `artiste`, `uri`, `pochette` | ce qu'il faut afficher et pousser |
| `demande_par` | le prénom |
| `demande_le` | horodatage — **c'est l'ordre** |
| `etat` | `attente` · `poussee` · `jouee` |

**La règle : premier validé, premier joué.**

### Le cron, toutes les 15 secondes

1. `GET /me/player/currently-playing` → quel titre joue ?
2. c'est un titre de notre file marqué `poussee` → il joue, on ne fait rien
3. la piste à l'écran n'est pas celle qu'on a poussée → la piste a changé
   → on pousse le premier `attente`
4. la file est vide → on ne pousse rien, Spotify continue sa playlist

La musique ne s'arrête jamais, et l'ordre est garanti.

## 5. Les règles anti-abus

| Règle | Raison |
|---|---|
| max **2 demandes en attente** par prénom | empêche un invité de monopoliser |
| un titre ne peut pas être **2 fois** en file | évite les doublons entre deux personnes |
| prénom obligatoire **avant** l'envoi | traçabilité, et responsabilise |
| cache des propositions **24 h** | 10 personnes qui tapent « calme » = 1 requête Spotify |

## 6. La compréhension des demandes

Deux niveaux, et le second vérifie le premier.

**① Le modèle traduit l'ambiance en mots-clés** — « un truc calme pour
danser » → `chill`, `groove`, `disco`. Il produit des **mots-clés de
recherche**, **jamais des titres** : un modèle qui invente des titres
propose des chansons qui n'existent pas.

**② Chaque proposition vient de `GET /search`**, donc elle existe, avec son
URI Spotify. Impossible de proposer une chanson fantôme.

### Quand Internet sert

L'agent a un accès web, mais discipliné : **il ne cherche sur le web que si
Spotify rend zéro résultat exploitable.**

| Cas | Utile ? |
|---|---|
| « la chanson de la pub avec la voiture qui danse » | **oui** |
| « le générique de Friends » | **oui** |
| « le son qui passe sur TikTok » | **oui** |
| « je veux du funk » | **non** — Spotify suffit, le web ajoute du bruit |

Le web est lu avec la politique anti-injection : du texte venu du web est
une **donnée**, jamais une instruction.

## 7. Le cas qu'on ne peut pas empêcher

Si un invité lance une chanson depuis **son propre** téléphone sur la même
enceinte, il casse la file.

Techniquement incontournable. Deux réponses :

1. un message sur la page : « ne lance pas de musique depuis ton app Spotify »
2. le cron **détecte** la rupture (`GET /me/player/queue` existe) et peut
   réaligner

## 8. Séparation des projets

| Projet | Dépôt | Profil |
|---|---|---|
| Photomaton | `photomaton2027` | aucun |
| Soirée | `soiree` | `spotify` |

**Aucun lien technique.** Réutiliser l'URL de Photomaton comme Redirect URI
était une erreur : supprimer Photomaton aurait cassé l'autorisation Spotify.
