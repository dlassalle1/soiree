# Spotify — ce qui a été vérifié

## Tier

**Personal**, confirmé sur le Dashboard (capture du propriétaire).

Conséquences, dites par la doc officielle :

- le propriétaire et **5 utilisateurs maximum** peuvent utiliser l'app
- **le propriétaire doit être Premium**, sinon **tous** les appels rendent `403`
- usage **personnel, non commercial**

Les invités de la soirée **ne s'authentifient pas sur Spotify**. Ils parlent à
notre agent, qui parle à Spotify avec **notre** autorisation. Le plafond de 5
utilisateurs ne s'applique donc pas à eux.

## Endpoints — lus dans le spec, pas supposés

Spec : `https://developer.spotify.com/reference/web-api/open-api-schema-personal.yaml`
(**46 paths**, OpenAPI 3.0.3)

| Endpoint | Méthodes | Usage |
|---|---|---|
| `/search` | `GET` | proposer des chansons |
| `/me/player` | `GET`, `PUT` | lire / transférer la lecture |
| `/me/player/queue` | **`GET`**, `POST` | lire la file **et** y ajouter |
| `/me/player/currently-playing` | `GET` | savoir ce qui joue |
| `/me/player/next` | `POST` | passer au suivant |
| `/me/player/play` | `PUT` | lancer une piste |

**`GET /me/player/queue` existe** : on peut donc *voir* la file Spotify,
détecter qu'un invité l'a cassée, et réaligner.

## La phrase qui décide de l'architecture

> `POST /me/player/queue` — « Add an item to be played **next** in the user's
> current playback queue. The order of execution **is not guaranteed** when
> you use this API with other Player API endpoints. »

L'API ajoute **à la fin** et ne garantit **pas** l'ordre. Elle n'offre aucune
insertion à une position. → **file gérée par nous**, une piste poussée à la fois.

## Les scopes — trois, pas un de plus

La doc : « Request only the scopes the app needs. »

| Scope | Pourquoi |
|---|---|
| `user-modify-playback-state` | ajouter à la file, passer au suivant, lancer |
| `user-read-playback-state` | savoir ce qui joue, lire la file |
| `user-read-currently-playing` | détecter le changement de piste |

**`/search` ne demande aucun scope** : donnée publique, `client_credentials`
suffit.

## Les deux authentifications

| Usage | Méthode | Pourquoi |
|---|---|---|
| `/search` | `client_credentials` | donnée publique, jamais expiré |
| `/me/player/*` | **PKCE** → `refresh_token` | donnée du compte, autorisation requise |

**Conséquence utile :** la recherche marche toujours, même si le
`refresh_token` est mort. Seule l'ajout casse — la page reste donc utilisable,
et l'agent signale qu'il faut réautoriser.

## PKCE — donc pas de Client Secret

La doc : « Use **Authorization Code with PKCE**, or Authorization Code if
there's a secure backend. »

PKCE n'utilise **pas** le Client Secret. Rien à stocker, rien à protéger,
rien à effacer. C'est plus simple que le plan initial.

## Le flux, une seule fois

```
1. ouvrir l'URL d'autorisation (une fois)
2. se connecter au compte Spotify de la soirée
3. Spotify renvoie sur /soiree/callback?code=XYZ
4. l'agent échange le code contre un refresh_token
5. stockage dans le .env du profil
6. valable 180 jours
```

**`Refresh token lifetime : 180 days`** (lu sur le Dashboard).

## Les quatre causes de 403, à afficher telles quelles

La doc demande de dire la cause probable :

1. l'utilisateur n'est pas sur la liste des autorisés
2. le propriétaire de l'app n'est pas Premium
3. un scope manque
4. (pour la lecture) l'utilisateur n'est pas Premium

## Les 429

- `reason = QUOTA_EXCEEDED` → **arrêter** les appels concernés, **ne pas**
  réessayer automatiquement
- sinon → attendre `Retry-After`, réessayer **quelques fois au maximum**

## Conformité

| Règle de la doc | Application |
|---|---|
| cache seulement si strictement nécessaire | cache **24 h** sur les recherches |
| **jamais** pour entraîner ou alimenter un modèle IA | **aucune** métadonnée Spotify en mémoire longue, **jamais** envoyée à un modèle comme corpus |
| logo Spotify obligatoire | sur **chaque** proposition |
| usage personnel non commercial | OK pour une soirée ; **produit ⇒ `business/apply`** |

## Configuration du Dashboard

| Champ | Valeur |
|---|---|
| App name | `Hermes Soiree` |
| Website | `https://dlassalle1.github.io/soiree/` |
| Redirect URI | `https://dlassalle1.github.io/soiree/callback` |
| Client ID | `fb5a6ea93d9a4f1c938dbdfe853570a7` (public, non secret) |
| Tier | `Personal` |
| Refresh token lifetime | `180 days` |
