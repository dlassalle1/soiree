# Pièges mesurés — la soirée musicale

> **Tous les faits de ce document ont été mesurés sur le système réel, le
> 31 décembre 2026. Aucun n'est supposé. Chacun a coûté du temps.**
> Si vous reprenez ce projet, lisez ce fichier **avant** de toucher au code.

---

## ① La file Spotify n'est pas plafonnée à 20 — mais le changement de playlist la vide

**Symptôme :** une chanson poussée disparaît de la file sans avoir joué.

**Ce que j'avais supposé :** la file Spotify serait plafonnée à 20 places, et la
première serait éjectée.

**Ce qui se passe vraiment :** quand l'utilisateur **change de playlist**,
Spotify **vide la file d'attente**. La chanson poussée disparaît — légitimement.
Ce n'est pas une éjection, c'est un changement de contexte de lecture.

**Conséquence sur le code :** un garde qui se fie à « ma chanson est-elle encore
dans la file ? » boucle. Mesuré : `Levitating` poussée **8 fois** en 5 minutes,
parce que Damien changeait de playlist pendant le test.

**Parade :** un **compteur de tentatives**. Deux essais maximum, puis abandon
(`etat = "abandonnee"`) et passage à la suivante. Une soirée ne doit jamais
rester bloquée sur une chanson qui ne veut pas entrer.

---

## ② `POST /me/player/queue` renvoie 204 sans corps — ce n'est PAS une erreur

**Symptôme :** `Expecting value: line 1 column 1 (char 0)` dans les logs, alors
que l'ajout avait réussi.

**Cause :** un `204 No Content` a un corps vide. `urllib` le lève comme
`HTTPError`, et `json.loads("")` échoue.

**Parade :** un corps vide n'est **jamais** une erreur si le code est `2xx`.
Traiter `204` et `202` comme des succès **avant** de tenter de parser.

```python
if not brut.strip():
    return {"ok": True, "statut": r.status, "donnees": {}}
```

---

## ③ `PUT /me/player/play` et `POST /me/player/next` coupent la musique de l'utilisateur

**Symptôme :** Damien : « tu es en train de jouer avec ma musique, tu l'as
arrêtée ».

**Cause :** `PUT /me/player/play` **remplace** le contexte de lecture.
`POST /me/player/next` **saute** la chanson en cours. Les deux interrompent
l'écoute.

**Décision :** ces deux fonctions sont **neutralisées** dans `spotify_api.py`.
Elles refusent de s'exécuter. Le système n'a besoin que d'**ajouter** :
`POST /me/player/queue`.

★★★★★ **Règle générale : un système qui ajoute à une file ne doit jamais
avoir le pouvoir de changer la lecture.** Le pouvoir d'interrompre n'est pas
nécessaire à la fonction, donc il ne doit pas exister dans le code.

---

## ④ `limit` supérieur à 10 fait rendre un 400 à `/search`

**Symptôme :** toutes les recherches rendaient zéro résultat.

**Cause :** `limite=20` sur `GET /search` → `400 Bad Request`. Le spec annonce
50 en théorie ; l'API refuse en pratique au-delà de 10 sur ce compte.

**Parade :** plafonner à **10**. Dix résultats triés valent mieux que vingt
refusés.

---

## ⑤ Un genre + une expression entre guillemets = zéro résultat

**Symptôme :** « de la musique qui donne envie de bouger mais pas trop fort »
rendait une liste vide.

**Cause :** la requête construite était `genre:funk "groovy dance feel good"`.
Spotify exige que **les deux** contraintes soient présentes. Elles s'additionnent
au lieu de s'assouplir.

**Parade :** **élargissement progressif**. On essaie, dans l'ordre :
1. la requête complète
2. sans les mots-clés (genre + époque)
3. sans l'époque (genre seul)
4. les mots-clés seuls

Mieux vaut des propositions approximatives qu'un « je n'ai rien trouvé ».

---

## ⑥ Une analyse par mots-clés ne comprend pas le langage naturel

**Mesure, 7 phrases testées :**

| Phrase | Analyse par règles | Résultat |
|---|---|---|
| « du funk » | `genre=funk` | ✔ |
| « du métal fin 90 néométal » | `genre=metal year=1996-2004` | ✔ |
| « un truc calme pour danser » | `chill` | ✔ |
| « une bande de trentenaires » | **rien** | ✘ |
| « bouger mais pas trop fort » | **rien** | ✘ |
| « la fin de soirée, tout le monde est fatigué » | **rien** | ✘ |
| « du son réunionnais pour ma grand-mère » | **rien** | ✘ |

**3 sur 7.** Un système de règles ne couvre pas le langage naturel.

**Parade :** le **profil agent-spotify** traduit la phrase via le modèle.
Résultat mesuré : **5 sur 5**, en 1,5 s.

| Phrase | Ce que le profil produit |
|---|---|
| « une bande de trentenaires » | `party anthems festive singalong hits` |
| « la fin de soirée, fatigué » | `chill late night mellow cool down` |
| « du son réunionnais » | `réunionnais maloya séga` → **Maloya, Danyèl Waro** |

★★★★★ **Le modèle ne produit JAMAIS un titre** — seulement des mots-clés,
genre, époque, tri. Le catalogue fournit les chansons, donc elles existent.

---

## ⑦ « néométal » n'était pas reconnu — trois graphies pour un mot

**Symptôme :** la demande de métal néo sortait du disco.

**Cause :** mes tables contenaient `néo metal` (avec espace) et `néometal`
(sans accent). La personne écrit **`néométal`**, collé et accentué.

**Parade :** **normaliser la phrase avant de chercher** — minuscules, sans
accents, tirets transformés en espaces — puis chercher la forme **collée**
(`tn_colle`) en plus de la forme espacée.

---

## ⑧ Traefik tournait sans provider `file` — le `traefik.yml` du dépôt ne servait à rien

**Symptôme :** un fichier de route déposé dans `dynamic/` n'était jamais chargé.

**Cause :** Traefik tourne **entièrement en ligne de commande**
(`--providers.docker=true`, et rien d'autre). Le `traefik.yml` du dépôt
`isodom-proxy` **n'est pas monté** dans le conteneur. Aucun provider `file`,
aucun dossier `dynamic/`.

**Parade :** les **labels Docker** sont la seule voie active. Et comme on ne peut
pas ajouter de labels à un conteneur en cours d'exécution, on a créé un petit
conteneur relais qui porte les labels et fait un tunnel TCP.

---

## ⑨ Traefik ne retire pas le `PathPrefix`

**Symptôme :** `404 {"ok": false, "erreur": "inconnu"}` en ligne, alors que tout
marchait en local.

**Cause :** Traefik transmet le chemin **complet** (`/soiree/sante`). Le service
attendait `/sante`. Le `404` était le **mien**, pas celui de Traefik — signe
qu'il fallait lire le corps de la réponse, pas seulement le code.

**Parade :** accepter les deux formes.

```python
def _chemin(self):
    p = urlparse(self.path).path.rstrip("/") or "/"
    if p.startswith("/soiree"):
        p = p[len("/soiree"):] or "/"
    return p or "/"
```

---

## ⑩ Le routeur existant interceptait le mien

**Symptôme :** mes requêtes partaient vers `172.21.0.15:4860` (le dashboard) au
lieu de `8770` (mon service).

**Cause :** le conteneur Hermes porte déjà un routeur Docker sur **tout le
domaine**, sans restriction de chemin. À égalité, Traefik choisit le provider
docker.

**Parade :** `traefik.http.routers.soiree.priority=1000`. Une priorité
explicite, pas de chance ni d'ordre de fichier.

---

## ⑪ 960 appels Spotify/heure pour lire le même état → 429

**Mesure :** `pousser_file.py` **et** `publier_etat.py` appelaient chacun
`en_cours` + `lire_file` toutes les 15 s, et la page interrogeait `/etat` toutes
les 5 s.

**Parade, trois corrections :**
1. **supprimer `publier_etat` du cycle** — un seul lecteur
2. **page à 12 s** au lieu de 5
3. **cache mémoire de 8 s** sur l'état de lecture

**Résultat mesuré :** 8 appels en rafale = **843 ms** au lieu de 4 s. Le premier
est lent (~500 ms), les sept suivants **0 ms**.

★★★★★ **Une chanson dure trois minutes.** Relire son état huit fois par minute
n'apporte rien.

---

## ⑫ GitHub Pages + cache navigateur = trois tests sur une mauvaise version

**Symptôme :** Damien testait des correctifs déjà poussés, et voyait l'ancien
comportement. Trois fois.

**Cause :** les navigateurs mobiles mettent les fichiers HTML en cache
agressivement. Un invité ne sait pas vider un cache.

**Parade, deux niveaux :**
1. dans le document : `<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">`
2. pour vérifier un déploiement : **comparer le md5**, pas la taille

```python
h_local = hashlib.md5(open("index.html","rb").read()).hexdigest()
# puis attendre que GitHub serve ce md5 exact, en ajoutant ?cb=<timestamp>
```

★★★★★ **GitHub Pages met ~1 minute à reconstruire**, et sert l'ancien fichier
pendant ce temps. Toujours vérifier par le **contenu**, jamais par le code HTTP.

---

## ⑬ Un `tar` a empaqueté l'ancien fichier

**Symptôme :** `local = 38 205 o`, `servi = 37 306 o`. Le mauvais fichier était
en ligne.

**Cause :** un `tar czf` puis `tar xzf` a propagé une version antérieure.

**Parade :** copier le fichier **directement** (`scp fichier dest:chemin`), et
**comparer le md5 des deux côtés** avant de pousser.

---

## ⑭ Un `write_file` a injecté du code en tête de fichier

**Symptôme :** du JavaScript s'affichait **en haut de la page**, avant le
`<!doctype>`.

**Cause :** un remplacement de bloc a laissé un fragment à la position `2` du
fichier.

**Parade :** après tout remplacement de code dans un HTML, vérifier **trois
choses** :
```python
assert html.startswith("<!doctype html>")
assert "'/api/" not in html          # aucune route morte
assert "async " not in html[html.find("<body>"):html.find("<script>")]
```

---

## ⑮ Le prénom ne doit jamais disparaître

**Défaut :** dès que le prénom était mémorisé, je **cachais** le champ. On ne
pouvait plus le corriger, mettre un surnom, ou prêter son téléphone.

**Parade :** **pré-remplir, jamais cacher.** Le champ reste visible et
modifiable en permanence.

---

## ⑯ Un téléphone Android suspendu accepte les commandes sans les exécuter

**Symptôme :** `POST /queue` → `200`, `PUT /play` → `204`, et **rien** ne se
passe.

**Cause :** Android suspend Spotify en arrière-plan. L'app répond aux appels de
l'API mais **ne les exécute pas**. Mesuré : `is_playing: false` après un `play`
accepté.

**Conséquence :** **pour une soirée, l'appareil de lecture ne peut pas être un
téléphone.** Il faut un ordinateur, Spotify ouvert, mise en veille désactivée.

★★★★★ **C'est une condition d'exploitation, pas un bug.** Aucun code ne la
contourne.

---

## Le tableau récapitulatif

| # | Piège | Parade |
|---|---|---|
| ① | changer de playlist vide la file | compteur de tentatives, abandon à 2 |
| ② | `204` sans corps = fausse erreur | un corps vide n'est pas une erreur en `2xx` |
| ③ | `PUT /play` et `POST /next` coupent la musique | **neutralisés** |
| ④ | `limit > 10` → `400` | plafonner à 10 |
| ⑤ | genre + expression = zéro | élargissement progressif |
| ⑥ | les règles ne comprennent pas le naturel | le **profil** traduit (5/5) |
| ⑦ | `néométal` non reconnu | normaliser la phrase |
| ⑧ | Traefik sans provider `file` | labels Docker + conteneur relais |
| ⑨ | le préfixe `/soiree` n'est pas retiré | accepter les deux formes |
| ⑩ | le routeur du domaine intercepte | `priority=1000` |
| ⑪ | 960 appels/h → `429` | un lecteur + cache 8 s + page 12 s |
| ⑫ | cache navigateur = faux tests | méta `no-store` + vérifier le **md5** |
| ⑬ | `tar` propage un vieux fichier | `scp` direct + comparer les md5 |
| ⑭ | code injecté en tête de HTML | trois assertions après remplacement |
| ⑮ | le prénom disparaît | pré-remplir, jamais cacher |
| ⑯ | téléphone Android suspendu | **ordinateur** comme appareil de lecture |
