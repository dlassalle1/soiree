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

## ⑰ Une boucle de fond meurt avec la session

**Symptôme :** Damien voyait ses demandes dans la file, et **rien ne jouait**.
`ps aux | grep cycle_soiree` rendait **0**.

**Cause :** la boucle avait été lancée en tâche de fond depuis une session
Hermes. Ces processus sont tués à la fin de la session, ou après un délai.

★★★★★ **Un processus de fond lancé pour un test n'est PAS un mécanisme de
production.**

**Parade :** un **cron Hermes** (`* * * * *`, mode `no-agent`). Le cron ne
descend pas sous la minute, donc le script fait **quatre cycles de 15 s** puis
rend la main — latence maximale 15 s.

★★★★★ **Vérifier avec `Dispatch: on time` et `Execution: completed`**, jamais en
supposant que « lancé » veut dire « tourne ».

---

## ⑱ Une demande sautée ne doit pas être perdue (et un zap ne supprime pas)

**Symptôme :** Damien zappait une chanson → la demande de l'invité disparaissait
→ la playlist reprenait (`Léa` à la place).

**Cause :** un zap consomme la position 1 de la file Spotify. La demande était
poussée, donc perdue. Et l'ancien garde attendait 90 s avant de réagir.

**Décision, après l'exigence explicite « il faut que ça réceptionne la totalité
de ce que les gens envoient, autrement ils vont être déçus » :**

★★★★★ **On ne regarde QUE ce qui joue, jamais la file Spotify.**

```
si ce qui joue est une de nos demandes      -> on attend
sinon, et s'il y a des demandes en attente  -> on pousse la première
```

Pas de délai, pas d'essais, pas d'abandon. **Une demande sautée revient
simplement.** Conséquence assumée : **zapper ne supprime pas une demande** ; pour
la retirer, il faut la modération (Telegram).

---

## ⑲ Un titre invalide bloquait toute la soirée

**Symptôme :** `400 Invalid track uri` à chaque cycle, sur la même entrée. La
file ne passait **jamais** à la suivante.

**Cause :** un titre retiré du catalogue, ou une URI mal formée. Le code
retentait indéfiniment.

**Parade :** un `400` ou un `404` sur un titre est **définitif**. La demande est
marquée `invalide`, et on passe à la suivante. Mesuré : `INVALIDE` écartée,
`VALIDE` poussée au cycle suivant.

★★★★★ **Une donnée morte ne doit jamais bloquer les vivantes.**

---

## ⑳ Le cache des analyses vivait dans le mauvais processus

**Symptôme :** le préchauffage annonçait `62/62 phrases analysées`, et le
service répondait encore en 1,2 s au lieu de 20 ms.

**Cause :** le cache était un dictionnaire **en mémoire**. Le préchauffage
remplissait **sa** mémoire, le service lisait **la sienne**. Deux processus,
deux caches. **Le préchauffage ne servait à rien.**

**Parade :** cache **sur disque**, un fichier par phrase (nommé par le hachage),
écriture **atomique** (`.tmp` puis `replace`). Tous les processus partagent le
même dossier, et il survit à un redémarrage.

**Mesuré après correction :** `22 ms` sur une phrase préchauffée, `1,2 s` sur
une phrase nouvelle.

---

## ㉑ Un `except: pass` a masqué 50 échecs sur 62

**Symptôme :** `62/62` annoncés, **12 fichiers écrits**.

**Cause :** l'écriture du cache était entourée d'un `except Exception: pass`.
Un cache qu'on ne peut pas écrire ne doit pas casser la requête — mais il ne
doit pas non plus **se taire**.

★★★★★ **Un cache qui échoue en silence est pire qu'un cache absent : on croit
qu'il marche.**

**Parade :** l'erreur est **journalisée sur `stderr`**, et l'écriture est
atomique. La requête continue de fonctionner.

---

## ㉒ La charge simultanée : ce qui a été mesuré

L'exigence était : « dix personnes en même temps, et il faut que ça réceptionne
la totalité ». Mesures :

| Test | Résultat |
|---|---|
| **10 ajouts simultanés (fichier)** | **10/10, aucune perte** |
| **30 ajouts simultanés (rafale)** | **30/30, aucune perte** |
| **10 ajouts via HTTP** | **10/10, 0,18 s de moyenne** |
| **10 recherches simultanées** | **10/10 avec résultats, mais la dernière à 14 s** |
| **10 personnes, la même phrase** | **1,9 s au total — un seul appel au modèle** |
| **phrase déjà en cache** | **22 à 64 ms** |

**La parade au 14 s :** un **verrou par phrase** — cinq personnes qui tapent
« du funk » en même temps ne déclenchent **qu'un** appel au modèle, les autres
attendent son résultat.

★★★★★ **Le verrou `fcntl` sur le fichier de file est ce qui garantit « aucune
perte ».** Sans lui, le dernier écrivain écrase les autres et une demande
disparaît **silencieusement** — le pire défaut possible sur une file d'attente.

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
| ⑰ | une boucle de fond meurt avec la session | **cron**, et vérifier `Dispatch: on time` |
| ⑱ | un zap supprime une demande | on ne regarde que **ce qui joue** ; elle revient |
| ⑲ | un titre invalide bloque la file | `400`/`404` = définitif → `invalide`, on passe |
| ⑳ | le cache vivait dans le mauvais processus | cache **sur disque**, partagé |
| ㉑ | `except: pass` masque 50 échecs sur 62 | journaliser sur `stderr`, écriture atomique |
| ㉒ | 10 recherches simultanées → 14 s | **verrou par phrase** : un seul appel modèle |

---

## Ce que la charge simultanée a réellement donné

L'exigence, mot pour mot : *« il faut que ça réceptionne la totalité de ce que
les gens envoient, autrement ils vont être déçus et ne plus le faire »*.

| Mesure | Résultat |
|---|---|
| 10 ajouts simultanés | **10/10** |
| 30 ajouts en rafale | **30/30** |
| 10 ajouts via HTTP | **10/10, 0,18 s de moyenne** |
| 10 personnes, même phrase | **1,9 s au total** |
| phrase préchauffée | **22 ms** |
| phrase nouvelle | **1,2 à 1,7 s** |

★★★★★ **Le verrou `fcntl` du fichier de file est la pièce maîtresse.** Sans lui,
le dernier écrivain écrase les autres et une demande disparaît
**silencieusement** — le pire défaut possible sur une file d'attente : personne
ne s'en aperçoit avant que l'invité demande « et ma chanson ? ».


---

## ㉓ Un nom d'artiste n'est PAS une ambiance

**Constaté le 31/12** — Damien tape « Balavoine » dans la page. Réponse :

```
requete : year:1975-1986 "french chanson pop rock"
résultats : Axel Bauer, Étienne Daho, Serge Gainsbourg, Johnny Hallyday
```

Tout sauf du Balavoine. « Aya Nakamura » donnait `genre:r-n-b` et aucun titre
d'elle.

**Cause** — le modèle traduisait un NOM PROPRE comme une époque et un style.
C'est son comportement naturel : « Balavoine » ne lui dit pas « cherche
l'artiste Balavoine », il lui dit « évoque les années 80 françaises ». Aucun
prompt ne corrige ça de façon fiable.

**Parade** — AVANT d'appeler le modèle, on demande à Spotify :

```
GET /search?q=<saisie>&type=artist&limit=5&market=FR
```

et on mesure la **ressemblance** entre la saisie et le nom rendu. Au-dessus de
**0,70**, c'est un nom d'artiste : on construit `artist:"<nom exact>"` et le
modèle n'est jamais appelé.

**★ Pourquoi la ressemblance et pas la présence d'un résultat**

Spotify rend TOUJOURS quelque chose. Mesuré :

```
« BlaBlaBlaInexistant » -> Nerod, Inoxtag      (aucun rapport)
« du funk pour danser » -> Justefunk Funk      (homonymie trompeuse)
« un truc calme »       -> Saez                (aucun rapport)
```

Donc « Spotify a trouvé un artiste » ne prouve rien. Seul un score de
similarité sépare les cas.

**Seuil mesuré sur 11 cas réels**

| Saisie | Artiste rendu | Sim. | Verdict |
|---|---|---|---|
| Balavoine | Daniel Balavoine | 0,72 | artiste |
| Daniel Balavoine | Daniel Balavoine | 1,00 | artiste |
| Aya Nakamura | Aya Nakamura | 1,00 | artiste |
| Daft Punk | Daft Punk | 1,00 | artiste |
| Pink Floyd | Pink Floyd | 1,00 | artiste |
| ACDC | AC/DC | 0,89 | artiste |
| Rammstien | Rammstein | 0,89 | artiste (faute corrigée) |
| — seuil 0,70 — | | | |
| BlaBlaBlaInexistant | Inoxtag | 0,38 | ambiance |
| du funk pour danser | Justefunk Funk | 0,36 | ambiance |
| un truc calme | Saez | 0,24 | ambiance |

Aucun faux positif, aucun faux négatif. Plateau net : artistes > 0,72,
ambiances < 0,40.

**★ Effet de bord gratuit** — « Rammstien » est corrigé en « Rammstein »,
« ACDC » en « AC/DC ». C'est la tolérance orthographique demandée dès le
début, obtenue sans code supplémentaire.

**★ Deuxième piège dans le piège** — le repli « phrase brute » (quand rien
n'est compris, on envoie la saisie telle quelle en mot-clé) se déclenchait
AUSSI quand un artiste était trouvé, puisque genre/mots-clés/année étaient
tous vides. Résultat : `artist:"Daniel Balavoine" Balavoine`. Il faut
l'exclure explicitement (`not p.get("_artiste")`).

**Gain mesuré** — 4,0 s → 0,55 s sur un nom d'artiste : le modèle n'est plus
appelé du tout.

**Fichier** — `scripts/detecter_artiste.py` (module autonome, testable seul :
`python3 detecter_artiste.py "Balavoine" "du funk"`).


---

## ㉔ Le préchauffage peut brûler le quota de la soirée

**Constaté le 31/12** — `429` avec `reason: "QUOTA_EXCEEDED"` et
`Retry-After: 69421 s` (19 h 17) sur `/search`, en pleine soirée.

**Mesure** — 159 appels `/search` en 3 h, presque tous du préchauffage
(125 à H-3, 34 à H-2, 20 à H-4). Le tier **Personal** partage un quota bas
entre le compte et l'application. Le préchauffage a consommé le quota des
invités **avant** que les invités arrivent.

**★ Ce qui reste disponible pendant le blocage** — mesuré sur les mêmes
jetons, au même moment :

| Endpoint | Statut |
|---|---|
| `/search` | **429 QUOTA_EXCEEDED** |
| `/tracks/{id}` | **200** |
| `/artists/{id}` | **200** |
| `/me/player` | 200 |
| `/me/player/queue` | 200 |
| `/me/playlists` | 200 |

**Conséquence** — un **lien Spotify collé** par un invité
(`open.spotify.com/track/…`, `spotify:track:…`, ou l'ID seul) ne consomme
**aucun** quota de recherche : on lit l'ID et on appelle `/tracks/{id}`.
C'est le seul chemin de recherche qui survit au blocage.

**Parades appliquées**

1. `prechauffer_cache.py` **saute ce qui est déjà en cache** — on demande à
   `spotify_api.cache_lire(requete)` avant tout appel. Mesure après
   correction : **60 phrases sur 62 sautées, 2 appels au lieu de 62**.
2. `lien_spotify.py` résout les liens par `/tracks/{id}` — zéro quota.
3. La page affiche un message **actionnable** au lieu de « limite de débit ».

**★ La leçon** — un préchauffage est un investissement de quota. Sur un tier
bas, il faut le faire **une fois**, pas à chaque répétition, et **jamais**
juste avant l'événement qu'il doit servir.


---

## ㉕ Le web remplace `/search` quand le quota est mort

**L'idée de Damien**, verbatim : « si c'est une histoire de quota on peut pas
faire autrement en allant chercher sur le web et trouver la musique que l'on
veut et la mettre directement sans faire de recherche sur Spotify ».

**Elle est juste, et mesurée.**

### La chaîne

```
① le PROFIL agent-spotify fait un web_search  site:open.spotify.com <mots>
② on extrait les IDs des URLs rendues          (/track/<id>, /artist/<id>)
③ /tracks/{id}  ->  200 pendant le blocage     (vérifié)
④ on ne garde que les titres du bon ARTISTE
```

À aucun moment `/search` n'est appelé. **Coût quota : zéro.**

### ★ Qui fait quoi, et pourquoi ce détour par le profil

Le service HTTP tourne en processus autonome : **il n'a aucun outil Hermes**,
donc pas de `web_search`. Tous les moteurs interrogés en direct depuis ce
serveur échouent — mesuré :

| Source | Résultat |
|---|---|
| `html.duckduckgo.com` | **202** (anti-bot), 0 résultat |
| `lite.duckduckgo.com` | **202**, 0 résultat |
| `bing.com/search` | 200, mais 0 lien Spotify (rend « TikTok », « ti.com ») |
| `bing.com/search?format=rss` | 200, **ignore `site:`**, rend TikTok et ti.com |
| `startpage.com` | 200, 0 résultat |
| `open.spotify.com/search/<q>` | 200, page construite en JavaScript, **0 ID** |

Le PROFIL a `web_search` (API). Mesuré : **8,6 s, 5 URLs Spotify** pour
« Dominique Barret Ti Fleur Fanée ». C'est la seule voie qui fonctionne.

### ★ Le piège : le web rend des REPRISES

Recherche « site:open.spotify.com Ti Fleur Fanée » → 4 URLs, **aucune** de
Dominique Barret :

```
/track/65iOxwVAAEvfzmjfFeWyM8 -> David Niksen, Zam-Zam
/track/7kaJ9XPphAsnLld04ukAYE -> James Saint-Pierre
/artist/0uS6A23uXSvKMenFUEk5ve -> Dominique Barret   (le bon !)
```

Google indexe les covers. **D'où l'étape ④ : filtrer par artiste.** Un titre
dont l'artiste ne contient pas le nom cherché est écarté ; si le filtre ne
laisse rien, on garde tout (mieux vaut 5 versions que rien).

### Résultats mesurés, demandes réelles du 31/12

| Demande | Avant | Après (web) | Durée |
|---|---|---|---|
| ma vache a grossi | 429 | **Ma Vache A Grossi — Les VRP** | 10,2 s |
| dominique barret | 429 | **Tourner la page — Dominique Barret** | 9,3 s |
| guts | 429 | **And the living is easy! — Guts** | 12,2 s |
| chanson à boire | 429 | **Chanson à boire — Tri Yann** | 14,5 s |
| ti fleur fanée | 429 | 3 reprises (filtre sans artiste) | 17,6 s |
| années 70 qui claque | 429 | 3 titres | 15,1 s |

**6/6 là où tout échouait.** Latence 9-18 s au lieu de 0,3 s — mais une réponse
en 15 s vaut mieux qu'un « quota dépassé ».

### L'ordre des chemins, définitif

1. **lien Spotify** collé → `/tracks/{id}`, 0,4 s, zéro quota
2. **nom d'artiste** → `artist:"..."`, 0,5 s, 1 appel
3. **ambiance en cache** → 0,3 s, zéro appel
4. **ambiance jamais vue + quota mort** → le profil va sur le web, 10-18 s

Le web n'intervient **qu'en dernier recours** : dès que le quota revient, le
chemin ③ reprend et tout redevient instantané.

**Fichier** — `scripts/recherche_web_spotify.py`.


---

## ㉖ Trois pièges qui rendaient le web inutile

Le 31/12 au soir, **8 demandes réelles, 0 bonne réponse**. Trois causes
distinctes, cumulées.

### ㉖-a On envoyait au web la TRADUCTION du modèle, pas la phrase de l'invité

```
« les vrp » -> le modèle dit `genre:hip-hop year:1990-1999 "french rap"`
            -> le web cherche « french rap 1990 » -> Factor, Bo, Shad
```

**« Les VRP » est un groupe de café-théâtre. Le modèle a lu « VRP » et pensé
« rap français ».** Chercher la traduction au lieu de la demande ne pouvait
pas marcher.

★ **Correction** : le web reçoit **la phrase brute**, puis des variantes
(sans mots vides, avec artiste). `variantes()` dans `recherche_web_spotify.py`.

### ㉖-b Le cache d'analyses mémorisait les traductions fausses

Les analyses étaient clées **sur la phrase** — donc une traduction fausse
(`les vrp` → `hip-hop 1990`) était **stockée à vie** et resservie en 0,3 s.
**Pire qu'une erreur : indiscernable d'une bonne réponse.**

★ **Corrections** :
- 7 analyses fautives **purgées** (sauvegardées dans `analyses_purgees_20261231/`)
- on ne met plus en cache une analyse dont aucun mot n'apparaît dans la demande
- `_search_est_mort()` mémorise la fin du blocage (`queue/search_bloque_jusqua`)
  → inutile d'appeler `/search` ni le modèle pendant ce temps

### ㉖-c On prenait le premier lot « plausible » au lieu de classer

`VRP` de Simba La Rue contient « vrp » → déclaré plausible. Faux.

★ **Correction** : `_pertinence()` note chaque titre —
**+60** l'artiste contient la demande · **+40** un mot dans l'artiste ·
**+30** un mot dans le titre · **+10** le titre contient la demande ·
**−5** live/remix/instrumental. Puis on trie.

**`Leo` par Les VRP gagne contre `VRP` par Simba La Rue.**

### ㉖-d Et le cache disque, qui rend le tout utilisable

Le web coûte 11-22 s. Une soirée ne peut pas payer ça à chaque demande.

`queue/cache_web/`, **clé sur la PHRASE** (pas la requête construite — c'est la
leçon de ㉖-b), écriture atomique, 7 jours de validité.
**On ne cache jamais un lot qui a échoué au contrôle de vraisemblance.**

### Résultats mesurés après les quatre corrections

| Demande | Avant | Après | 2ᵉ passage |
|---|---|---|---|
| les vrp | Factor, Bo, Shad | **Leo — Les VRP** | 0,5 s |
| ti fleur fané | Bourbon Cuivre, Ramanisum | **Ti fleur fanée (3 versions)** | 0,6 s |
| guts man funk | Kurd Maverick | **Man Funk — Guts** | 0,5 s |
| ma vache a grossi | Sadek, Le Top des Tout P'tits | **Ma Vache A Grossi — Les VRP** | 0,5 s |
| dominique barret | *indisponible* | **3 titres — Dominique Barret** | 0,5 s |
| chanson à boire | Bizet, Saint-Saëns | **Chanson à boire — Tri Yann** | 0,7 s |
| guts | Twiztid | **G.U.T.S. — Guts** | 0,5 s |

**7/7 justes.** Premier passage 11-22 s, **deuxième 0,5 s**.

★ **La leçon générale** : quand un LLM traduit une demande en paramètres, il
peut **perdre le sens**. Une recherche par **nom propre** doit transmettre le
nom. Et un cache clé sur la traduction propage l'erreur indéfiniment.


---

## ㉗ Le web rend un ARTISTE ou un ALBUM, pas toujours un titre

**Constaté le 31/12** — « noir desir » → **« recherche indisponible »** alors que
le profil avait bien trouvé. Vérification de ce qu'il avait rendu :

```
https://open.spotify.com/artist/4ksCwAPgMi8rkQwwR3nMos
https://open.spotify.com/album/6OBTSDQHRj7OMAwQ07pPMX
https://open.spotify.com/album/5qoM7cn62pdthCtkfe5jmg
https://open.spotify.com/playlist/1nJIIgU0APVyYqvd6jSoON
… 8 albums, AUCUN /track/
```

**Mon code ne lisait que `/track/`. Un artiste ou un album = zéro résultat.**

### La parade

| Le web rend | On appelle | Statut pendant le blocage |
|---|---|---|
| `/track/<id>` | `/tracks/{id}` | **200** |
| `/artist/<id>` | `/artists/{id}/albums` puis `/albums/{id}/tracks` | **200** |
| `/album/<id>` | `/albums/{id}/tracks` | **200** |

`/artists/{id}/top-tracks` est **403** (scope manquant) — inutile d'essayer.

### ★ Deuxième piège : les albums « Live / 2002 »

Premier essai sur Noir Désir : **cinq titres « Live / 2002 »**. Trier les albums
par date décroissante donne les rééditions live et les compilations.

★ **Correction** : trier avec une clé qui **pousse les live/compilations en
dernier**, puis du plus ancien au plus récent (les classiques), et **écarter les
titres dont le nom contient live/concert/remix/instrumental**.

**Résultat mesuré** : `Fin de siècle` · `En route pour la joie` · `Ici Paris` ·
`L'homme pressé` · `Comme elle vient` — **9,3 s, que du studio.**

### ㉗-b Le `BrokenPipeError` n'était pas une panne

Le service a logué une trace complète à 22:00:22. **Le processus n'avait pas
planté** (il répondait toujours aux `/etat`). Deux `POST /propositions`
simultanés, le navigateur a **abandonné** avant la réponse (il attendait depuis
plus de 30 s), et l'écriture a échoué.

★ **Correction** : `_repondre()` avale `BrokenPipeError` et
`ConnectionResetError`. **Un invité qui change de page ne doit ni polluer les
logs ni faire croire à une panne.**

★ **Et la vraie cause du décrochage** : la recherche web pouvait prendre **49 s**
(4 variantes × ~9 s + 8 vérifications). Budget corrigé :
- `BUDGET_S = 18`, vérifié **dans** la boucle de vérification, pas seulement
  entre les variantes (mesure avant : 49,6 s malgré un plafond à 22 s)
- une seule variante si la première a déjà coûté plus de 12 s
- `DELAI_PROFIL_S = 25` au lieu de 90

### Bilan de la soirée du 31/12

| Demande | Avant | Après | Temps |
|---|---|---|---|
| les vrp | Factor, Bo, Shad | **Le Camp D'Entraînement — Les VRP** | 8,6 s |
| ti fleur fané | Bourbon Cuivre | **Fleur fanée — LOU KAENA** | 12,7 s |
| guts man funk | Kurd Maverick | **Man Funk — Guts** | 14,2 s |
| ma vache a grossi | Sadek | **Ma Vache A Grossi — Les VRP** | 8,1 s |
| dominique barret | *indisponible* | **Tourner la page — Dominique Barret** | 10,9 s |
| chanson à boire | Bizet, Saint-Saëns | **Chanson à boire — Tri Yann** | 9,0 s |
| guts | Twiztid | **And the living is easy! — Guts** | 11,2 s |
| noir desir | *indisponible* | **Fin de siècle — Noir Désir** | 9,3 s |

**8/8. Les artistes sont tous les bons.** Deuxième passage : 0,5-1,0 s (cache).
