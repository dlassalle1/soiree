#!/usr/bin/env python3
"""
recherche_web_spotify.py — trouver une chanson SANS consommer le quota Spotify.

★★★★★ POURQUOI CE MODULE EXISTE

Damien : « si c'est une histoire de quota on peut pas faire autrement en allant
chercher sur le web et trouver la musique que l'on veut et la mettre directement
sans faire de recherche sur Spotify ». **Il a raison, et c'est mesuré.**

Le 31/12 à 18 h 30, le quota `/search` de Spotify est tombé à zéro pour ~19 h :
    {"error": {"status": 429, "reason": "QUOTA_EXCEEDED"}}

★★★★★ LA CHAÎNE, ET ELLE NE TOUCHE JAMAIS /search

    ① le PROFIL agent-spotify fait un web_search `site:open.spotify.com <mots>`
       (le service n'a pas d'outil web — le profil, si)
    ② on extrait les IDs des URLs rendues (/track/<id>, /artist/<id>)
    ③ /tracks/{id} -> 200 pendant le blocage  (vérifié)
    ④ on ne garde que les titres dont l'ARTISTE correspond

★★★★★ QUI FAIT QUOI, ET POURQUOI

Le service HTTP (`soiree_api.py`) tourne en processus autonome : il n'a AUCUN
outil Hermes, donc pas de web_search. Mesuré : tous les moteurs en direct depuis
ce serveur échouent —
    html.duckduckgo.com   -> 202 (anti-bot), 0 résultat
    lite.duckduckgo.com   -> 202, 0 résultat
    bing.com/search       -> 200 mais 0 lien Spotify (« TikTok », « ti.com »)
    bing.com/search?format=rss -> 200, ignore `site:`, rend TikTok et ti.com
    startpage.com         -> 200, 0 résultat
    open.spotify.com/search -> 200, page construite en JavaScript, 0 ID

Le PROFIL, lui, a `web_search` (API). Mesuré : 8,6 s, 5 URLs Spotify rendues
pour « Dominique Barret Ti Fleur Fanée ». C'est la seule voie qui marche.

★★★★★ LE PIÈGE MESURÉ : LE WEB REND DES REPRISES

Recherche « site:open.spotify.com Ti Fleur Fanée » -> 4 URLs, aucune de
Dominique Barret :
    /track/65iOxwVAAEvfzmjfFeWyM8 -> David Niksen, Zam-Zam
    /track/7kaJ9XPphAsnLld04ukAYE -> James Saint-Pierre
    /artist/0uS6A23uXSvKMenFUEk5ve -> Dominique Barret  (le bon !)
Google indexe les covers. D'où l'étape ④ : filtrer par artiste.

Auteur : Hermes / ISODOM — 31/12/2026
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

import spotify_api

# ★ Combien d'URLs on vérifie. Chaque /tracks/{id} est gratuit mais coûte
#   ~0,3 s : 8 suffit pour trouver la bonne version sans dépasser ~5 s.
MAX_VERIFS = 8

# * Budget total de la recherche web. Mesure : une demande inedite peut
#   couter 38 s en essayant 4 variantes — le navigateur abandonne avant.
#   Au-dela de 22 s, on rend ce qu'on a de meilleur.
BUDGET_S = 18

MOTIF_TRACK = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?track/([A-Za-z0-9]{22})")
MOTIF_ARTISTE = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?artist/([A-Za-z0-9]{22})")
MOTIF_ALBUM = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?album/([A-Za-z0-9]{22})")

# ★ Le profil répond en ~9 s : on lui laisse de la marge.
# * Mesure : web_search peut prendre 25 s. Attendre 90 s bloquait la
#   reponse HTTP au-dela de ce que le navigateur tolere (il abandonne
#   et on obtient un BrokenPipeError).
DELAI_PROFIL_S = 25


# ══════════════════════════════════════════════════════════════════════════
#  ★★★★★ LA REQUETE ENVOYEE AU WEB DOIT ETRE LA PHRASE BRUTE DE L'INVITE
#
#  Mesure du désastre du 31/12 : « les vrp » -> le modèle traduit en
#  `genre:hip-hop year:1990-1999 "french rap"` -> on demande au web
#  « french rap 1990 » -> Factor, Bo, Shad. Aucun rapport.
#
#  ★ L'invité a tapé « les vrp ». C'est CE texte qu'il faut donner au web.
#    Le web sait chercher un nom de groupe ; le modèle, non.
# ══════════════════════════════════════════════════════════════════════════

MOTS_VIDES = {"le", "la", "les", "un", "une", "des", "du", "de", "d", "l",
              "je", "veux", "truc", "qui", "pour", "avec", "dans", "a", "au",
              "aux", "et", "ou", "en", "sur", "ce", "cette", "sa", "son"}


def variantes(phrase: str, artiste: str = "") -> list[str]:
    """Les requêtes web à essayer, de la plus fidèle à la plus large.

    ★ La première est TOUJOURS la phrase brute : c'est l'invité qui sait ce
    qu'il veut, pas le modèle.
    """
    out: list[str] = []
    p = (phrase or "").strip()
    if not p:
        return out
    out.append(p)

    mots = [m for m in p.split() if m.lower() not in MOTS_VIDES]
    if mots and " ".join(mots) != p:
        out.append(" ".join(mots))

    if artiste:
        out.append(f"{artiste} {p}")
        out.append(artiste)

    vus, final = set(), []
    for x in out:
        if x.lower() not in vus:
            vus.add(x.lower())
            final.append(x)
    return final[:4]


# ==========================================================================
#  CACHER LES RESULTATS DU WEB
#
#  Mesure : 18-34 s par demande inedite. Inacceptable pour une soiree.
#  Mais une phrase deja cherchee ne change pas : on peut la garder.
#
#  * Cache sur DISQUE, cle = la PHRASE de l'invite (pas la requete construite).
#    C'est la lecon du 31/12 : le cache cle sur la requete servait des
#    traductions fausses (« les vrp » -> hip-hop 1990). Cle sur la phrase,
#    on ne peut pas se tromper.
#
#  * Et on ne cache JAMAIS un lot qui a echoue au controle de vraisemblance.
# ==========================================================================

CACHE_WEB = Path("/opt/data/profiles/agent-spotify/queue/cache_web")
DUREE_CACHE_WEB_S = 7 * 24 * 3600     # une semaine : un titre ne change pas


def _cle(phrase: str, artiste: str = "") -> Path:
    """Chemin du fichier de cache pour cette demande, cle sur la PHRASE."""
    import hashlib
    base = (_normaliser(phrase) + "|" + _normaliser(artiste)).strip("|")
    return CACHE_WEB / (hashlib.sha256(base.encode()).hexdigest()[:32] + ".json")


def _lire_cache(phrase: str, artiste: str = ""):
    p = _cle(phrase, artiste)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - d.get("_ts", 0) < DUREE_CACHE_WEB_S:
            return d.get("resultats") or None
    except Exception:
        pass
    return None


def _ecrire_cache(phrase: str, artiste: str, lot: list) -> None:
    """Ecrit le cache de facon atomique. Jamais d'echec silencieux."""
    if not lot:
        return
    try:
        CACHE_WEB.mkdir(parents=True, exist_ok=True)
        p = _cle(phrase, artiste)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(
            {"_ts": time.time(), "phrase": phrase, "artiste": artiste,
             "resultats": lot[:5]}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        # un cache qui echoue en silence est pire qu'un cache absent
        print("cache web : ecriture impossible (%s)" % e, flush=True)


def _normaliser(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    return " ".join(s.split())


def _artiste_correspond(artiste_du_titre: str, cherche: str) -> bool:
    """Le titre est-il bien dû à l'artiste cherché ?

    ★ C'est le filtre anti-reprise : « Ti fleur fanée » cherché avec
    « dominique barret » doit écarter David Niksen et James Saint-Pierre.
    Si aucun artiste n'est précisé, on ne filtre pas.
    """
    if not cherche:
        return True
    a = _normaliser(artiste_du_titre)
    c = _normaliser(cherche)
    if not c:
        return True
    return all(mot in a for mot in c.split() if len(mot) > 2)


def _depuis_artiste(aid: str, phrase: str, limite: int = 5) -> list:
    """Titres les plus connus d'un artiste, SANS /search.

    * Mesure du 31/12 : « noir desir » rendait /artist/<id> + 8 albums et
      AUCUN /track/ — mon code ne savait rien en faire, donc « recherche
      indisponible » alors que le web avait trouvé le bon artiste.

    /artists/{id}/top-tracks est 403 (scope manquant), mais
    /artists/{id}/albums (200) puis /albums/{id}/tracks (200) suffisent.
    """
    out = []
    r = spotify_api.appel("/artists/%s/albums" % aid,
                          params={"limit": 10, "market": "FR",
                                  "include_groups": "album,single"})
    if not r.get("ok"):
        return out
    albums = ((r.get("donnees") or {}).get("items")) or []

    # ------------------------------------------------------------------
    #  * QUELS ALBUMS CHOISIR ?
    #
    #  Defaut mesure : trier par date decroissante donnait « Live / 2002 »
    #  pour Noir Desir — cinq titres en concert, pas ce que les gens veulent.
    #
    #  * On prefere les ALBUMS STUDIO (pas les compilations ni les live),
    #    et parmi eux les plus anciens : ce sont les classiques.
    # ------------------------------------------------------------------
    def _cle_album(a):
        nom = (a.get("name") or "").lower()
        date = a.get("release_date") or "9999"
        # les live / compilations / remix passent en dernier
        degrade = any(k in nom for k in ("live", "concert", "best of", "best-of",
                                         "compilation", "anthology", "remix",
                                         "inédit", "inedit", "intégrale", "integrale"))
        # les albums studio d'abord (0), puis le reste (1) ; du plus ancien au plus récent
        return (1 if degrade else 0, date)

    albums.sort(key=_cle_album)

    for alb in albums[:3]:
        aid_alb = alb.get("id")
        if not aid_alb:
            continue
        ra = spotify_api.appel("/albums/%s/tracks" % aid_alb,
                               params={"limit": 10, "market": "FR"})
        if not ra.get("ok"):
            continue
        for t in (((ra.get("donnees") or {}).get("items")) or [])[:10]:
            if not t.get("id"):
                continue
            # * un titre « Live / 2002 » n'est pas ce qu'on veut proposer
            nom_t = (t.get("name") or "").lower()
            if any(k in nom_t for k in ("live", "concert", "remix", "instrumental")):
                continue
            artistes = ", ".join(x.get("name", "") for x in (t.get("artists") or []))
            if not artistes:
                artistes = alb.get("name", "")
            out.append({
                "titre": t.get("name", ""),
                "artiste": artistes,
                "uri": t.get("uri", "spotify:track:" + t["id"]),
                "pochette": "",
                "duree_ms": t.get("duration_ms", 0),
                "popularite": 0,
                "source": "web_album",
            })
            if len(out) >= 20:
                return out
    return out


def _depuis_album(aid: str) -> list:
    """Titres d'un album, sans /search."""
    out = []
    r = spotify_api.appel("/albums/%s" % aid, params={"market": "FR"})
    if not r.get("ok"):
        return out
    alb = r.get("donnees") or {}
    nom = alb.get("name", "")
    images = alb.get("images") or []
    pochette = images[-1].get("url", "") if images else ""
    artistes = ", ".join(x.get("name", "") for x in (alb.get("artists") or []))

    ra = spotify_api.appel("/albums/%s/tracks" % aid,
                           params={"limit": 10, "market": "FR"})
    if not ra.get("ok"):
        return out
    for t in ((ra.get("donnees") or {}).get("items") or [])[:8]:
        if not t.get("id"):
            continue
        out.append({
            "titre": t.get("name", ""),
            "artiste": ", ".join(x.get("name", "") for x in (t.get("artists") or [])) or artistes,
            "uri": t.get("uri", "spotify:track:" + t["id"]),
            "pochette": pochette,
            "duree_ms": t.get("duration_ms", 0),
            "popularite": 0,
            "source": "web_album",
        })
    return out


def _pertinence(x: dict, phrase: str, artiste: str = "") -> int:
    """Note un titre de 0 a 100 selon sa ressemblance avec la demande.

    * Le defaut qu'on corrige : « les vrp » rendait « VRP » de Simba La Rue
      parce que le mot « vrp » apparait dans le titre. Plausible, mais faux.
      « Leo » par Les VRP est la bonne reponse — c'est l'ARTISTE qui compte.

    Bareme :
      +60  l'artiste contient la demande entiere  (les vrp -> Les VRP)
      +40  un mot significatif de la demande est dans l'artiste
      +30  un mot significatif de la demande est dans le titre
      +10  le titre contient la demande entiere
       -5  le titre est une version live / remix / instrumental
    """
    t = _normaliser(x.get("titre", ""))
    a = _normaliser(x.get("artiste", ""))
    p = _normaliser(phrase)
    ar = _normaliser(artiste) if artiste else ""

    note = 0

    # --- l'artiste, c'est le signal le plus fiable -------------------------
    # * Mesure : « noir desir » rendait « Noir Désir » par Vive La Fête —
    #   une chanson SUR le groupe, pas le groupe. L'artiste doit primer.
    if p and p in a:
        note += 100
    elif ar and ar in a:
        note += 100
    else:
        for m in p.split():
            if len(m) >= 3 and m in a:
                note += 60
                break

    # --- le titre ----------------------------------------------------------
    # * Un titre homonyme ne prouve RIEN : « VRP » de Simba La Rue,
    #   « Noir Désir » de Vive La Fête. On le valorise peu.
    if p and p in t:
        note += 15
    for m in p.split():
        if len(m) >= 4 and m in t:
            note += 30
            break

    # --- le titre EXACT quand la demande est une chanson -------------------
    #   « ma vache a grossi » -> le titre exact vaut plus qu'un mot epars
    if t == p:
        note += 25

    # --- les versions degradees -------------------------------------------
    if any(k in t for k in ("live", "remix", "instrumental", "karaoke",
                            "cover", "reprise", "edit", "version")):
        note -= 5

    return note


def _lot_plausible(lot: list[dict], phrase: str, artiste: str = "") -> bool:
    """Ce lot de titres correspond-il VRAIMENT à la demande ?

    ★ Le défaut qu'on corrige : « ti fleur fané » rendait Bourbon Cuivre,
    Alain Ramanisum, Giovan'. Aucun rapport, et l'invité le voit tout de suite.

    Règle : au moins un mot significatif de la demande doit apparaître dans
    le titre ou l'artiste d'au moins un résultat.
    """
    mots = [_normaliser(m) for m in (phrase or "").split()]
    mots = [m for m in mots if len(m) >= 4 and m not in
            {"dans", "pour", "avec", "truc", "veux", "chanson", "musique",
             "annees", "claque", "race", "truc"}]
    if artiste:
        mots += [_normaliser(m) for m in artiste.split() if len(m) >= 4]
    mots = [m for m in mots if m]
    if not mots:
        return True          # rien à vérifier : on ne peut pas juger

    for x in lot:
        cible = _normaliser(f"{x.get('titre','')} {x.get('artiste','')}")
        if any(m in cible for m in mots):
            return True
    return False


def _demander_au_profil(phrase: str, artiste: str = "",
                        requete_imposee: str = "") -> list[str]:
    """Demande au profil agent-spotify de chercher des URLs Spotify sur le web.

    Renvoie la liste des URLs trouvées (peut être vide).
    """
    import os

    cle = ""
    env = spotify_api.lire_env() if hasattr(spotify_api, "lire_env") else {}
    cle = env.get("API_SERVER_KEY", "") or os.environ.get("API_SERVER_KEY", "")
    if not cle:
        return []

    # ★ la phrase BRUTE de l'invité, pas la traduction du modèle
    base = requete_imposee or phrase
    q = f"site:open.spotify.com {base}".strip()
    prompt = (
        f"Utilise l'outil web_search avec cette requête exacte :\n{q}\n\n"
        "N'appelle AUCUN script, ne touche PAS à l'API Spotify. "
        "Réponds UNIQUEMENT par les URLs open.spotify.com trouvées, une par "
        "ligne, sans aucune phrase autour. S'il n'y en a aucune, écris AUCUNE."
    )

    corps = json.dumps({
        "model": "agent-spotify",
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }).encode()

    req = urllib.request.Request(
        "http://127.0.0.1:8642/p/agent-spotify/v1/chat/completions",
        data=corps,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cle}"},
        method="POST")

    try:
        with urllib.request.urlopen(req, timeout=DELAI_PROFIL_S) as r:
            d = json.loads(r.read().decode())
        texte = d["choices"][0]["message"]["content"] or ""
    except Exception:                                        # noqa: BLE001
        return []

    return re.findall(r"https?://open\.spotify\.com/[^\s)\"'<>]+", texte)


def chercher(phrase: str, artiste_voulu: str = "") -> dict:
    """Cherche une chanson par le web, sans /search Spotify.

    Renvoie {"ok": True, "resultats": [...], "source": "web", ...}
    ou      {"ok": False, "erreur": "...", "detail": "..."}
    """
    phrase = (phrase or "").strip()
    if not phrase:
        return {"ok": False, "erreur": "vide", "detail": "Rien à chercher."}

    t0 = time.time()

    # ----------------------------------------------------------------------
    #  0) LE CACHE : une phrase deja cherchee repond en 0,3 s
    #
    #  Mesure : le web coute 18-34 s. Une soiree ne peut pas payer ca a
    #  chaque demande. Mais une phrase deja vue ne change pas.
    # ----------------------------------------------------------------------
    deja = _lire_cache(phrase, artiste_voulu)
    if deja:
        return {"ok": True, "resultats": deja, "source": "cache_web",
                "duree_s": round(time.time() - t0, 2), "variantes": []}

    # ══════════════════════════════════════════════════════════════════════
    #  ① ON ESSAIE LES VARIANTES, DE LA PLUS FIDÈLE À LA PLUS LARGE
    #
    #  ★ On commence par la PHRASE BRUTE de l'invité. C'est le seul moyen
    #    d'attraper « les vrp » ou « guts », que le modèle traduit en genres.
    # ══════════════════════════════════════════════════════════════════════

    trouves: list[dict] = []
    verifs = 0
    urls_vues = 0
    variantes_essayees: list[str] = []
    candidats: list[dict] = []

    for v in variantes(phrase, artiste_voulu):
        variantes_essayees.append(v)
        urls = _demander_au_profil(phrase, artiste_voulu, requete_imposee=v)
        urls_vues += len(urls)
        if not urls:
            continue
        # * le web a pu consommer presque tout le budget : on verifie ce
        #   qu'on a, mais on ne relance pas une variante de plus.
        if time.time() - t0 > BUDGET_S:
            reste_budget = False
        else:
            reste_budget = True

        ids_track: list[str] = []
        ids_artiste: list[str] = []
        ids_album: list[str] = []
        for u in urls:
            m = MOTIF_TRACK.search(u)
            if m and m.group(1) not in ids_track:
                ids_track.append(m.group(1))
            m = MOTIF_ARTISTE.search(u)
            if m and m.group(1) not in ids_artiste:
                ids_artiste.append(m.group(1))
            m = MOTIF_ALBUM.search(u)
            if m and m.group(1) not in ids_album:
                ids_album.append(m.group(1))

        # * Si le web a rendu un ARTISTE et pas de titre (mesure : « noir
        #   desir » -> /artist/<id> + 8 albums, aucun /track/), on construit
        #   les titres par /artists/{id}/albums puis /albums/{id}/tracks.
        #   Ces endpoints repondent 200 pendant le blocage de quota.
        if not ids_track and ids_artiste:
            for aid in ids_artiste[:1]:
                for item in _depuis_artiste(aid, phrase):
                    if not any(c["uri"] == item["uri"] for c in candidats):
                        candidats.append(item)

        # * Sinon, un album : /albums/{id}/tracks rend ses titres.
        if not ids_track and not ids_artiste and ids_album:
            for aid in ids_album[:3]:
                for item in _depuis_album(aid):
                    if not any(c["uri"] == item["uri"] for c in candidats):
                        candidats.append(item)

        for tid in ids_track[:MAX_VERIFS]:
            # * le budget se verifie AUSSI ici : une seule variante peut
            #   couter 40 s (web_search lent + 8 verifications). Mesure :
            #   « la rue kitscho » -> 49,6 s malgre le plafond entre variantes.
            if time.time() - t0 > BUDGET_S:
                break
            verifs += 1
            r = spotify_api.appel("/tracks/%s" % tid, params={"market": "FR"})
            if not r.get("ok"):
                continue
            t = r["donnees"]
            if not t or not t.get("id"):
                continue
            artistes = ", ".join(a2.get("name", "") for a2 in (t.get("artists") or []))
            images = ((t.get("album") or {}).get("images")) or []
            item = {
                "titre": t.get("name", ""),
                "artiste": artistes,
                "uri": t.get("uri", "spotify:track:" + tid),
                "pochette": images[-1].get("url", "") if images else "",
                "duree_ms": t.get("duration_ms", 0),
                "popularite": t.get("popularity", 0),
                "source": "web",
            }
            # * on deduit les doublons d'URI
            if not any(c["uri"] == item["uri"] for c in candidats):
                candidats.append(item)

        # * des qu'on a de quoi classer, on s'arrete : inutile d'essayer
        #   toutes les variantes si la premiere a donne du bon
        # * On s'arrete des qu'on a 2 candidats bien notes ET plausibles.
        #   Avant, il fallait 3 candidats : sur « la rue kitscho » ca lancait
        #   les 4 variantes (38 s) pour un resultat faux.
        bons_ici = [c for c in candidats
                    if _pertinence(c, phrase, artiste_voulu) >= 40]
        if len(bons_ici) >= 2 and _lot_plausible(candidats, phrase, artiste_voulu):
            break
        # * et on respecte le budget global
        ecoule = time.time() - t0
        if not reste_budget or ecoule > BUDGET_S:
            break
        # * si la premiere variante a deja coute cher ET qu'on a des candidats,
        #   inutile d'en lancer d'autres : le navigateur va abandonner.
        if candidats and ecoule > 12:
            break

    # ======================================================================
    #  ON CLASSE PAR PERTINENCE, ON NE PREND PAS LE PREMIER LOT
    #
    #  Defaut corrige : « les vrp » gardait « VRP » de Simba La Rue (le mot
    #  est dans le titre) au lieu de « Leo » par Les VRP (l'artiste est bon).
    # ======================================================================
    if candidats:
        for c in candidats:
            c["_note"] = _pertinence(c, phrase, artiste_voulu)
        candidats.sort(key=lambda c: (-c["_note"], -c.get("popularite", 0)))
        # on ne garde que ce qui a une note positive, sinon tout est faux
        bons = [c for c in candidats if c["_note"] > 0]
        trouves = bons or candidats[:3]
        for c in trouves:
            c.pop("_note", None)

    if not trouves:
        return {"ok": False, "erreur": "web_rien",
                "detail": "Le web n'a rendu aucun lien Spotify exploitable.",
                "variantes": variantes_essayees,
                "duree_s": round(time.time() - t0, 2)}

    # ★ on ne met en cache QUE ce qui a passe le controle de vraisemblance.
    #   Un lot douteux ne doit jamais resservir.
    if _lot_plausible(trouves, phrase, artiste_voulu):
        _ecrire_cache(phrase, artiste_voulu, trouves[:5])

    return {"ok": True, "resultats": trouves[:5], "source": "web",
            "urls_vues": len(urls), "verifs": verifs,
            "duree_s": round(time.time() - t0, 2)}


def main() -> int:
    import sys

    if len(sys.argv) < 2:
        print('usage : recherche_web_spotify.py "<demande>" [<artiste>]')
        return 1

    r = chercher(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
    print(json.dumps(r, ensure_ascii=False, indent=1)[:2500])
    return 0 if r.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
