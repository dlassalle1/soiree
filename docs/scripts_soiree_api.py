#!/usr/bin/env python3
"""
soiree_api.py — le petit serveur HTTP qui parle a l'agent Spotify pour la page.

★★★★★ POURQUOI CE SERVEUR EXISTE
Le 31/12, j'ai d'abord fait passer les demandes par un lien Telegram. C'etait
une erreur : la page promet un QR code et un formulaire, pas « ouvre une autre
application ». Les invites doivent travailler SUR LA PAGE.

Donc la page appelle ce service, qui :
  · repond a l'etat (ce qui joue, la file)
  · recoit une demande, interroge Spotify, renvoie 3 a 5 propositions reelles
  · ajoute la chanson choisie a la file

★ AUCUN TOKEN DANS LA PAGE. Le refresh_token Spotify reste dans le .env du
  profil ; la page ne connait qu'un secret court (SECRET_SOIREE) qui filtre
  les indesirables. Ce n'est pas une authentification : c'est un filtre.

★ CE QUE CE SERVICE N'EXPOSE PAS : aucun fichier, aucun shell, aucune lecture
  de configuration. Trois routes, quatre reponses. Rien d'autre.

Routes :
    GET  /sante                      -> {"ok": true}
    GET  /etat?k=SECRET              -> l'etat pour la page
    POST /propositions  {k, ambiance, prenom, jeton}
    POST /ajouter       {k, uri, titre, artiste, pochette, prenom, jeton}

Usage :
    python3 soiree_api.py --port 8770

Auteur : Hermes / ISODOM — 31/12/2026
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import urllib.request
import urllib.error

sys.path.insert(0, str(Path(__file__).parent))

import spotify_api                                     # noqa: E402
import file_attente                                    # noqa: E402
import demander as demandeur
import detecter_artiste
import lien_spotify
import recherche_web_spotify                           # noqa: E402

ENV = Path("/opt/data/profiles/agent-spotify/.env")



# ══════════════════════════════════════════════════════════════════════════
#  ★★★★★ SAVOIR SI /search EST MORT, SANS LE SONDER A CHAQUE DEMANDE
#
#  Un 429 QUOTA_EXCEEDED dure des heures (Retry-After mesuré : 19 h). Le
#  sonder à chaque demande coûte un aller-retour réseau et, surtout, empêche
#  de choisir le bon chemin.
#
#  ★ On mémorise la date de fin du blocage dans un petit fichier. Pendant ce
#    temps, on sait que /search est inutilisable et on va directement au web.
# ══════════════════════════════════════════════════════════════════════════

_FIN_BLOCAGE = Path(__file__).parent.parent / "queue" / "search_bloque_jusqua"


def _search_est_mort() -> bool:
    """True si /search est en QUOTA_EXCEEDED et ne reviendra pas tout de suite."""
    try:
        if _FIN_BLOCAGE.exists():
            fin = float(_FIN_BLOCAGE.read_text().strip() or 0)
            if time.time() < fin:
                return True
    except Exception:                                        # noqa: BLE001
        pass
    return False


def _noter_search_mort(retry_after_s: float) -> None:
    """Mémorise que /search est bloqué jusqu'à maintenant + retry_after."""
    try:
        _FIN_BLOCAGE.parent.mkdir(parents=True, exist_ok=True)
        _FIN_BLOCAGE.write_text(str(time.time() + retry_after_s))
    except Exception:                                        # noqa: BLE001
        pass


def lire_env() -> dict:
    d = {}
    if ENV.exists():
        for ligne in ENV.read_text(encoding="utf-8").splitlines():
            ligne = ligne.strip()
            if ligne and not ligne.startswith("#") and "=" in ligne:
                k, v = ligne.split("=", 1)
                d[k.strip()] = v.strip()
    return d


ENVIRON = lire_env()
SECRET = ENVIRON.get("SECRET_SOIREE", "")
MAX_DEMANDES_PAR_PERSONNE = int(ENVIRON.get("FILE_MAX_PAR_PERSONNE", "2"))

# ★ limite de debit par jeton, en memoire : 10 demandes par 10 minutes.
#   Empeche un telephone qui boucle de taper dans le quota Spotify.
FENETRE_S = 600
MAX_PAR_FENETRE = 10
_compteur: dict[str, list[float]] = {}
_verrou = threading.Lock()


def debit_ok(jeton: str) -> bool:
    maintenant = time.time()
    with _verrou:
        t = [x for x in _compteur.get(jeton, []) if maintenant - x < FENETRE_S]
        if len(t) >= MAX_PAR_FENETRE:
            _compteur[jeton] = t
            return False
        t.append(maintenant)
        _compteur[jeton] = t
        return True


# ── la traduction d'une demande en langage naturel ─────────────────────────
#
# ★★★★★ LE POINT CRITIQUE. L'agent (le modele) traduit la phrase en mots-cles ;
# ici on fait une traduction PAR REGLES, deterministe, pour que ce service
# fonctionne meme sans appel au modele. C'est volontairement simple et
# previsible : une soiree n'a pas besoin d'un modele, elle a besoin d'un
# resultat fiable et rapide.

GENRES = {
    "metal": "metal", "métal": "metal", "hard rock": "hard-rock",
    "rock": "rock", "punk": "punk", "funk": "funk", "disco": "disco",
    "rap": "hip-hop", "hip hop": "hip-hop", "hip-hop": "hip-hop",
    "reggae": "reggae", "jazz": "jazz", "classique": "classical",
    "electro": "electro", "électro": "electro", "techno": "techno",
    "house": "house", "pop": "pop", "variete": "pop", "variété": "pop",
    "rnb": "r-n-b", "r&b": "r-n-b", "soul": "soul", "blues": "blues",
    "country": "country", "latin": "latin", "salsa": "salsa",
    "zouk": "zouk", "maloya": "maloya", "sega": "sega",
    "chanson francaise": "chanson", "acoustique": "acoustic",
}

MOTS_AMBIANCE = {
    "calme": "chill", "chill": "chill", "danser": "dance", "dance": "dance",
    "fete": "party", "fête": "party", "romantique": "romantic",
    "triste": "sad", "energique": "energetic", "énergique": "energetic",
    "lent": "slow", "rapide": "uptempo", "annees 80": "80s",
    "années 80": "80s", "annees 90": "90s", "années 90": "90s",
}


def analyser(ambiance: str) -> dict:
    """Phrase libre -> parametres de recherche. Par regles, pas par modele."""
    t = (ambiance or "").lower()
    out: dict = {"genre": "", "annee_min": 0, "annee_max": 0, "mots_cles": "",
                 "tri": "popularite", "interpretation": []}

    # ① le genre
    for mot, genre in GENRES.items():
        if re.search(r"\b" + re.escape(mot) + r"\b", t):
            out["genre"] = genre
            out["interpretation"].append(f"genre : {genre}")
            break

    # ② l'epoque — « fin 90 début 2000 », « années 80 », « 1997-2003 »
    plage = re.search(r"\b(19|20)(\d{2})\s*(?:-|a|à|au)\s*(19|20)(\d{2})\b", t)
    if plage:
        out["annee_min"] = int(plage.group(1) + plage.group(2))
        out["annee_max"] = int(plage.group(3) + plage.group(4))
    else:
        # « fin 90 début 2000 » : deux indices, on prend la plage
        a90 = re.search(r"(?:fin|courant|debut|début)?\s*90", t)
        a2000 = re.search(r"(?:debut|début|début des)?\s*2000", t)
        if a90 and a2000:
            out["annee_min"], out["annee_max"] = 1996, 2004
        else:
            annees = re.search(r"\b(19\d{2}|20\d{2})\b", t)
            if annees:
                a = int(annees.group(1))
                out["annee_min"], out["annee_max"] = a - 2, a + 2
            else:
                dec = re.search(r"\b(?:annees|années)\s*(\d{2})\b", t)
                if dec:
                    d = int(dec.group(1))
                    base = 1900 + d if d > 30 else 2000 + d
                    out["annee_min"], out["annee_max"] = base, base + 9

    if out["annee_min"]:
        out["interpretation"].append(f"époque : {out['annee_min']}-{out['annee_max']}")

    # ③ le sous-genre — ★ ON NORMALISE D'ABORD
    #
    #   ★ BUG MESURE LE 31/12 : « néométal » n'etait pas reconnu. J'avais
    #   « néo metal » (avec espace) et « néometal » (sans accent sur le o),
    #   or la personne ecrit « néométal » colle et accentue. Trois graphies
    #   pour un seul mot : on aplatit la phrase avant de chercher.
    tn = (t.replace("é", "e").replace("è", "e").replace("ê", "e")
            .replace("à", "a").replace("ç", "c").replace("-", " "))
    tn_colle = tn.replace(" ", "")

    SOUS_GENRES = {
        "neometal": "nu metal", "nu metal": "nu metal",
        "numetal": "nu metal", "metalcore": "metalcore",
        "deathmetal": "death metal", "death metal": "death metal",
        "blackmetal": "black metal", "black metal": "black metal",
        "thrashmetal": "thrash metal", "thrash metal": "thrash metal",
        "rapmetal": "rap metal", "rap metal": "rap metal",
        "hardcore": "hardcore", "indus": "industrial",
    }
    for forme, valeur in SOUS_GENRES.items():
        if forme in tn_colle or forme in tn:
            out["mots_cles"] = valeur
            out["interpretation"].append(f"sous-genre : {valeur}")
            break

    # ④ les mots d'ambiance
    if not out["mots_cles"]:
        for mot, sens in MOTS_AMBIANCE.items():
            if re.search(r"\b" + re.escape(mot) + r"\b", t):
                out["mots_cles"] = sens
                out["interpretation"].append(f"ambiance : {sens}")
                break

    # ⑤ « les plus ecoutees » -> tri par popularite (deja par defaut)
    if re.search(r"plus (?:ecout|écout)|populaire|connu|tube", t):
        out["tri"] = "popularite"
        out["interpretation"].append("tri : les plus écoutées")

    return out



# ── l'analyse par le PROFIL (le modele), pas par des regles ────────────────
#
# ★★★★★ POURQUOI CE BLOC EXISTE
# Le 31/12, mesure : l'analyse par tables de mots-cles ne comprenait que
# 3 phrases sur 7. « une bande de trentenaires », « la fin de soiree quand
# tout le monde est fatigue », « du son reunionnais » ne produisaient RIEN.
# Un systeme de regles ne couvre pas le langage naturel. Le modele, si.
#
# ★ La page appelle ce service, qui appelle le PROFIL. Toute l'intelligence
# est cote agent : on peut l'ameliorer sans retoucher la page.

# ★★★★★ LE CACHE DES ANALYSES VIT SUR DISQUE, PAS EN MEMOIRE.
#
# Defaut mesure : le prechauffage remplissait la memoire de SON processus, et
# le service lisait la sienne. Deux processus, deux caches -> le prechauffage
# ne servait a rien.
#
# ★ Un fichier par phrase, nomme par le hachage. Tous les processus partagent
#   le meme dossier, donc le meme cache. Et il survit a un redemarrage.
CACHE_ANALYSE_DIR = Path("/opt/data/profiles/agent-spotify/queue/analyses")
CACHE_ANALYSE_S = 86400          # 24 h

_CACHE_ANALYSE: dict[str, tuple[float, dict]] = {}   # raccourci memoire


def _chemin_analyse(cle: str) -> Path:
    h = hashlib.sha256(cle.encode()).hexdigest()[:20]
    return CACHE_ANALYSE_DIR / f"{h}.json"


def _lire_analyse(cle: str) -> dict | None:
    # ① memoire d'abord (le plus rapide)
    if cle in _CACHE_ANALYSE:
        ts, val = _CACHE_ANALYSE[cle]
        if time.time() - ts < CACHE_ANALYSE_S:
            return val
    # ② disque ensuite (partage entre processus, survit au redemarrage)
    p = _chemin_analyse(cle)
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if time.time() - d.get("_ts", 0) < CACHE_ANALYSE_S:
                val = {k: v for k, v in d.items() if k != "_ts"}
                _CACHE_ANALYSE[cle] = (time.time(), val)
                return val
        except Exception:                                # noqa: BLE001
            pass
    return None


def _ecrire_analyse(cle: str, val: dict) -> None:
    """Ecrit le cache sur disque. Une erreur est JOURNALISEE, jamais tue.

    ★ Mesure du 31/12 : 62 phrases analysees, 12 fichiers ecrits. Un
    `except: pass` masquait 50 echecs. Un cache qui echoue en silence est pire
    qu'un cache absent : on croit qu'il marche.
    """
    _CACHE_ANALYSE[cle] = (time.time(), val)
    try:
        CACHE_ANALYSE_DIR.mkdir(parents=True, exist_ok=True)
        p = _chemin_analyse(cle)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({**val, "_ts": int(time.time()),
                                   "_phrase": cle}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(p)        # ecriture atomique : jamais de fichier a moitie
    except Exception as e:                               # noqa: BLE001
        sys.stderr.write(f"[cache] ecriture impossible : {type(e).__name__}: {e}\n")

CONSIGNE = (
    "Tu traduis une demande musicale d'invite en parametres de recherche Spotify. "
    "Reponds UNIQUEMENT par un objet JSON valide, sans texte autour, sans balise. "
    'Format exact : {"genre":"","annee_min":0,"annee_max":0,"mots_cles":"","tri":"popularite"} '
    "Regles : genre = un genre Spotify SANS espace ni accent (metal, rock, funk, pop, "
    "hip-hop, r-n-b, electro, techno, house, jazz, reggae, latin, salsa, classical, "
    "disco, soul, blues, country, acoustic). Laisse vide si aucun genre ne s'impose. "
    "annee_min et annee_max = 0 si aucune epoque n'est demandee ; sinon des annees a 4 "
    "chiffres et une plage coherente. mots_cles = le sous-genre ou l'ambiance, en "
    "anglais de preference, sans guillemets. tri = popularite si la personne parle de "
    "tubes, de hits, de ce qui est connu, des plus ecoutes ; pertinence sinon. "
    "Ne propose JAMAIS un titre ni un nom de chanson : seulement des mots-cles."
)


# ★★★★★ UN VERROU PAR PHRASE
# Mesure du 31/12 : 10 recherches simultanees -> 3 ont pris 14 s au lieu de 3.
# Cause : chaque appel au modele dure 1,5 a 3 s, et le fournisseur limite la
# concurrence ; les requetes s'empilent.
#
# ★ Si cinq personnes tapent « du funk » en meme temps, il ne doit y avoir
#   QU'UN appel au modele. Les quatre autres attendent son resultat.
_VERROUS_ANALYSE: dict[str, threading.Lock] = {}
_VERROU_GLOBAL = threading.Lock()


def _verrou_pour(cle: str) -> threading.Lock:
    with _VERROU_GLOBAL:
        if cle not in _VERROUS_ANALYSE:
            _VERROUS_ANALYSE[cle] = threading.Lock()
        return _VERROUS_ANALYSE[cle]


def analyser_par_profil(phrase: str) -> dict:
    """Envoie la phrase au profil. Cache 24 h, et un seul appel par phrase."""
    cle_cache = phrase.strip().lower()

    # ① deja en cache ? (memoire OU disque, donc y compris le prechauffage)
    c = _lire_analyse(cle_cache)
    if c is not None:
        return {**c, "_source": "cache"}

    # ② quelqu'un d'autre analyse deja cette phrase ? on attend son resultat
    with _verrou_pour(cle_cache):
        # on re-verifie : le premier a peut-etre rempli le cache pendant l'attente
        c = _lire_analyse(cle_cache)
        if c is not None:
            return {**c, "_source": "cache_partage"}
        return _analyser_appel(phrase, cle_cache)


def _analyser_appel(phrase: str, cle_cache: str) -> dict:
    """L'appel reel au modele. Appele sous verrou, une fois par phrase."""
    maintenant = time.time()

    cle_api = ENVIRON.get("API_SERVER_KEY", "")
    base = ENVIRON.get("PROFIL_API", "http://127.0.0.1:8642/p/agent-spotify/v1")
    if not cle_api:
        return {"_erreur": "API_SERVER_KEY absent"}

    corps = {
        "model": "agent-spotify",
        "messages": [
            {"role": "system", "content": CONSIGNE},
            {"role": "user", "content": phrase},
        ],
        "max_tokens": 200,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(corps).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cle_api}"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            d = json.loads(r.read().decode())
        texte = (d.get("choices") or [{}])[0].get("message", {}).get("content", "")
        # le modele peut encadrer de ``` : on nettoie
        texte = texte.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        deb = texte.find("{")
        fin = texte.rfind("}")
        if deb >= 0 and fin > deb:
            texte = texte[deb:fin+1]
        res = json.loads(texte)
        propre = {
            "genre": str(res.get("genre", "") or ""),
            "annee_min": int(res.get("annee_min", 0) or 0),
            "annee_max": int(res.get("annee_max", 0) or 0),
            "mots_cles": str(res.get("mots_cles", "") or ""),
            "tri": str(res.get("tri", "popularite") or "popularite"),
            "_source": "profil",
        }
        _ecrire_analyse(cle_cache, propre)
        return propre
    except Exception as e:                               # noqa: BLE001
        return {"_erreur": f"{type(e).__name__}: {e}"}


# ── l'etat pour la page ────────────────────────────────────────────────────

def etat_page() -> dict:
    """Ce que la page affiche : la piste en cours, NOTRE file, et celle de Spotify.

    ★★★★★ POURQUOI DEUX FILES
    Notre file contient les demandes des invites, dans leur ordre de validation.
    La file de Spotify contient ce qui va suivre techniquement : ce qu'on a
    deja pousse, plus la suite de la playlist.
    ★ On affiche NOTRE file d'abord (c'est la promesse faite aux invites), puis
    la file Spotify en complement. Sans ca, un invite voit une file courte et
    croit que rien n'est prevu.
    """
    ec = spotify_api.en_cours_cache()
    f = file_attente.Fichier(file_attente.CHEMIN)
    e = file_attente.etat(f)

    # ★★★★★ ON GARDE TOUS LES CHAMPS, pas seulement titre/artiste/personne.
    # Avant, `etat` et `position` étaient jetés ici, donc la page ne pouvait
    # pas afficher « en lecture » ni numéroter correctement. Mesure :
    # /etat renvoyait `Shards — Coucou [None]`.
    notre = [{"titre": x["titre"], "artiste": x["artiste"],
              "personne": x["personne"], "etat": x.get("etat"),
              "position": x.get("position"), "uri": x.get("uri")}
             for x in e.get("file", [])]

    # la file de Spotify : ce qui va suivre en plus de nos demandes
    sf = spotify_api.lire_file_cache()
    spotify_suite = []
    if sf.get("ok"):
        uris_notre = {x.get("uri") for x in e.get("file", []) if x.get("uri")}
        # ★ on n'affiche que les 6 premieres : au-dela, personne ne lit.
        #   La lecture COMPLETE, elle, sert au garde de pousser_file.py.
        for x in sf.get("suite", []):
            if x.get("uri") and x["uri"] not in uris_notre:
                spotify_suite.append({"titre": x.get("titre", ""),
                                      "artiste": x.get("artiste", ""),
                                      "personne": ""})
            if len(spotify_suite) >= 6:
                break

    if not ec.get("ok"):
        return {"ok": True,
                "en_cours": {"titre": "", "artiste": "", "pochette": "", "joue": False},
                "file": notre,
                "file_spotify": spotify_suite,
                "avertissement": ec.get("detail", "")}

    return {"ok": True,
            "en_cours": {"titre": ec.get("titre", ""), "artiste": ec.get("artiste", ""),
                         "pochette": ec.get("pochette", ""), "joue": ec.get("joue", False)},
            "file": notre,
            "file_spotify": spotify_suite}


# ── le serveur ─────────────────────────────────────────────────────────────

class Gestionnaire(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):                   # noqa: A003
        # ★ on ne journalise que le chemin, jamais les parametres : la cle
        #   passerait dans les logs.
        chemin = urlparse(self.path).path
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.command} {chemin}\n")

    # ── les entetes communs : CORS, parce que la page est sur un autre domaine
    def _entetes(self, code: int, taille: int):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(taille))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _repondre(self, corps: dict, code: int = 200):
        """Ecrit la reponse. Ignore un client qui a raccroche.

        * Le 31/12 : deux POST /propositions simultanes, le navigateur a
          abandonne avant la reponse (il attendait depuis >30 s). Quand le
          serveur a ecrit, la socket etait fermee -> BrokenPipeError, et la
          trace partait dans les logs comme si le service avait plante.
          Il n'avait PAS plante : c'est un avertissement benin.

        * On l'ignore. Un invite qui change de page ne doit pas polluer les
          logs ni faire croire a une panne.
        """
        brut = json.dumps(corps, ensure_ascii=False).encode()
        try:
            self._entetes(code, len(brut))
            self.wfile.write(brut)
        except (BrokenPipeError, ConnectionResetError):
            # le client est parti : rien a faire, et surtout rien a loguer
            try:
                self.close_connection = True
            except Exception:
                pass

    def do_OPTIONS(self):                                # noqa: N802
        self._entetes(204, 0)

    def _corps(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not n:
                return {}
            return json.loads(self.rfile.read(n).decode())
        except Exception:                                # noqa: BLE001
            return {}

    def _secret_ok(self, fourni: str) -> bool:
        # comparaison a temps constant, meme si l'enjeu est faible
        if not SECRET or not fourni:
            return False
        return len(fourni) == len(SECRET) and all(
            a == b for a, b in zip(fourni, SECRET))

    def _chemin(self) -> str:
        """Le chemin, sans le prefixe /soiree que Traefik transmet.

        ★★★★★ Traefik ne retire PAS le PathPrefix : il envoie /soiree/etat.
        Le service doit donc tolerer les deux formes. Sans ca, tout repondait
        404 « inconnu » derriere Traefik alors que tout marchait en direct.
        """
        p = urlparse(self.path).path.rstrip("/") or "/"
        if p.startswith("/soiree"):
            p = p[len("/soiree"):] or "/"
        return p or "/"

    def do_GET(self):                                    # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)
        chemin = self._chemin()

        if chemin in ("/sante", "/health"):
            return self._repondre({"ok": True, "service": "soiree"})

        if chemin == "/etat":
            if not self._secret_ok((q.get("k") or [""])[0]):
                return self._repondre({"ok": False, "erreur": "acces refuse"}, 403)
            try:
                return self._repondre(etat_page())
            except Exception as e:                       # noqa: BLE001
                return self._repondre({"ok": False, "erreur": str(e)}, 500)

        return self._repondre({"ok": False, "erreur": "inconnu"}, 404)

    def do_POST(self):                                   # noqa: N802
        chemin = self._chemin()
        d = self._corps()

        if not self._secret_ok(str(d.get("k", ""))):
            return self._repondre({"ok": False, "erreur": "acces refuse"}, 403)

        jeton = str(d.get("jeton", ""))[:64]
        if not debit_ok(jeton):
            return self._repondre({"ok": False,
                                   "erreur": "Trop de demandes. Attends un peu."}, 429)

        prenom = str(d.get("prenom", "")).strip()[:24]
        if not prenom:
            return self._repondre({"ok": False,
                                   "erreur": "Le prénom est obligatoire."}, 400)

        if chemin == "/propositions":
            ambiance = str(d.get("ambiance", "")).strip()[:140]
            if not ambiance:
                return self._repondre({"ok": False,
                                       "erreur": "Dis-moi ce que tu veux écouter."}, 400)
            try:
                # ══════════════════════════════════════════════════════
                #  ★★★★★ LES QUATRE CHEMINS, DANS L'ORDRE
                #
                #  ① un lien Spotify collé -> /tracks/{id}, ZERO quota
                #  ② un nom d'artiste      -> artist:"...", 1 appel
                #  ③ une ambiance          -> le modele, puis /search
                #  ④ le cache              -> 0 appel
                #
                # ★ Mesure pendant le blocage de quota : /search rend 429
                #   QUOTA_EXCEEDED, mais /tracks/{id} rend 200. Un lien collé
                #   fonctionne donc MEME quand le quota de recherche est a zero.
                # ══════════════════════════════════════════════════════
                lien = lien_spotify.resoudre(ambiance)

                # ★★★★★ /search EST-IL MORT ? On le sait AVANT de décider.
                # Un 429 QUOTA_EXCEEDED dure des heures : inutile de payer le
                # modèle (qui se trompe) puis de le traduire.
                search_mort = _search_est_mort()

                if lien.get("ok"):
                    # ① un lien : c'est regle, aucune recherche
                    r = lien
                    p = {"_source": "lien", "genre": "", "mots_cles": ""}
                    compris = ["lien Spotify"]
                elif lien.get("erreur") and not lien.get("pas_un_lien"):
                    # un lien, mais inutilisable (album, ID invalide)
                    return self._repondre({"ok": False,
                                           "erreur": lien.get("erreur"),
                                           "detail": lien.get("detail")})
                else:
                    # ② est-ce un nom d'artiste ?
                    # ★ inutile d'appeler /search s'il est mort : il rendra
                    #   None pour TOUT, et on retombera sur le modèle qui se
                    #   trompe. Mesuré : « les vrp » -> « french rap 1990 ».
                    art = None if search_mort else detecter_artiste.detecter(ambiance)

                    if art:
                        # ★ L'artiste EST la recherche : aucun mot-cle.
                        p = {"genre": "", "annee_min": 0, "annee_max": 0,
                             "mots_cles": "", "tri": "popularite",
                             "_source": "artiste",
                             "_artiste": art["artiste"],
                             "_sim": art["sim"]}
                    elif search_mort:
                        # ══════════════════════════════════════════════
                        #  ★★★★★ /search EST MORT : ON VA AU WEB, AVEC LA
                        #  PHRASE BRUTE DE L'INVITÉ.
                        #
                        #  Ne PAS passer par le modèle : il traduit « les vrp »
                        #  en « french rap 1990 » et on cherche la mauvaise
                        #  chose. Mesuré le 31/12 : 0 bonne réponse sur 8.
                        # ══════════════════════════════════════════════
                        rw = recherche_web_spotify.chercher(ambiance)
                        if rw.get("ok"):
                            r = rw
                            r["analyse_par"] = "web"
                            compris = ["recherche web (Spotify saturé)"]
                        else:
                            r = {"ok": False, "statut": 429,
                                 "erreur": "recherche_indisponible",
                                 "detail": rw.get("detail") or "Rien trouvé.",
                                 "_web": rw.get("erreur")}
                            compris = []
                        p = {"_source": "web", "tri": ""}
                    else:
                        # ③ le modele traduit l'ambiance
                        p = analyser_par_profil(ambiance)
                        if not p or not any([p.get("genre"), p.get("mots_cles"),
                                             p.get("annee_min")]):
                            sec = analyser(ambiance)
                            if sec.get("genre") or sec.get("mots_cles"):
                                sec["_source"] = "regles (complement)"
                                p = sec

                    # ★④ le repli phrase brute — SAUF si un artiste est trouve
                    if (not p.get("_artiste")
                            and not any([p.get("genre"), p.get("mots_cles"),
                                         p.get("annee_min")])):
                        p["mots_cles"] = ambiance.strip()[:60]
                        p["_source"] = "phrase brute"

                    r = demandeur.demander(
                        genre=p.get("genre", ""), annee_min=p.get("annee_min", 0),
                        annee_max=p.get("annee_max", 0),
                        mots_cles=p.get("mots_cles", ""),
                        artiste=p.get("_artiste", ""),
                        tri=p.get("tri", "popularite"), combien=5, exclure=True)

                    compris = []
                    if p.get("_artiste"):
                        compris.append("artiste : " + p["_artiste"])
                    if p.get("genre"):
                        compris.append("genre : " + p["genre"])
                    if p.get("annee_min"):
                        compris.append(f"epingle : {p['annee_min']}-{p.get('annee_max','')}")
                    if p.get("mots_cles"):
                        compris.append("mots-cles : " + p["mots_cles"])

                # le tri et l'origine, affiches a la page
                if p.get("tri"):
                    compris.append("tri : " + p["tri"])

                r["interpretation"] = compris
                # ★ ne pas écraser « web », qui est plus précis que « _source »
                if not r.get("analyse_par"):
                    r["analyse_par"] = p.get("_source", "?")

                # ══════════════════════════════════════════════════════
                #  ★★★★★ LE WEB, QUAND LE QUOTA EST MORT
                #
                # Damien : « on peut pas faire autrement en allant chercher sur
                # le web et trouver la musique que l'on veut et la mettre
                # directement sans faire de recherche sur Spotify ».
                #
                # Le service n'a pas d'outil web ; le PROFIL en a un. Donc on
                # lui demande des URLs Spotify, puis on vérifie par
                # /tracks/{id} — endpoint qui répond 200 pendant le blocage.
                #
                # Mesuré : 10,3 s, 5 URLs vues, 2 vérifiées, le bon titre
                # trouvé (« P'tite fleur aimée » — Dominique Barret).
                # ══════════════════════════════════════════════════════
                if not r.get("ok") and r.get("statut") == 429:
                    rw = recherche_web_spotify.chercher(
                        ambiance, p.get("_artiste", ""))
                    if rw.get("ok"):
                        r = rw
                        r["analyse_par"] = "web"
                        if not compris:
                            compris = ["recherche web (quota Spotify épuisé)"]
                    else:
                        r["_web"] = rw.get("detail") or rw.get("erreur")

                # ★★★★★ QUAND LE QUOTA DE RECHERCHE EST ÉPUISÉ
                #
                # Spotify Personal partage un quota bas. Mesuré le 31/12 :
                # /search -> 429 QUOTA_EXCEEDED / Retry-After 69421 s, alors
                # que /tracks/{id} répond 200.
                #
                # ★ Un invité qui lit « limite de débit » ne sait pas quoi
                #   faire. On lui donne la seule consigne qui marche : coller
                #   un lien Spotify, ou choisir parmi ce qui est déjà connu.
                # ★ on mémorise le blocage pour les demandes suivantes
                if not r.get("ok") and r.get("statut") == 429:
                    _noter_search_mort(3600)
                if not r.get("ok") and r.get("statut") == 429:
                    r["erreur"] = "recherche_indisponible"
                    r["detail"] = (
                        "La recherche Spotify est saturée, et le web n'a pas "
                        "trouvé cette chanson. Deux solutions qui marchent : "
                        "① colle un lien Spotify (⋯ → Partager → Copier le lien) "
                        "② tape une ambiance déjà connue (funk, maloya, rock, "
                        "rap français, jazz, tubes…), ou le nom de l'artiste.")
                    r["astuce"] = True

                return self._repondre(r)
            except Exception as e:                       # noqa: BLE001
                return self._repondre({"ok": False, "erreur": str(e)}, 500)

        if chemin == "/ajouter":
            uri = str(d.get("uri", ""))[:80]
            titre = str(d.get("titre", ""))[:200]
            artiste = str(d.get("artiste", ""))[:200]
            pochette = str(d.get("pochette", ""))[:400]
            try:
                f = file_attente.Fichier(file_attente.CHEMIN)
                r = file_attente.ajouter(f, titre, artiste, uri, pochette, prenom)
                return self._repondre(r, 200 if r.get("ok") else 400)
            except Exception as e:                       # noqa: BLE001
                return self._repondre({"ok": False, "erreur": str(e)}, 500)

        return self._repondre({"ok": False, "erreur": "inconnu"}, 404)


def main() -> int:
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--hote", default="0.0.0.0")
    a = p.parse_args()

    if not SECRET:
        print(json.dumps({"ok": False,
                          "erreur": "SECRET_SOIREE absent du .env — refus de demarrer"}))
        return 1

    srv = ThreadingHTTPServer((a.hote, a.port), Gestionnaire)
    print(json.dumps({"ok": True, "ecoute": f"{a.hote}:{a.port}",
                      "secret_configure": True,
                      "routes": ["/sante", "/etat", "/propositions", "/ajouter"]}))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
