# Plan de test

**On ne teste pas le jour de la soirée.** Huit étapes, chacune avec sa preuve.

| # | Test | Preuve attendue | Bloquant ? |
|---|---|---|---|
| ① | autorisation PKCE | un `refresh_token` obtenu, stocké, relu | oui |
| ② | `GET /search` avec `client_credentials` | 5 résultats réels avec pochettes | oui |
| ③ | `GET /me/player` | l'ordinateur de soirée apparaît comme appareil actif | oui |
| ④ | `POST /me/player/queue` d'une piste de test | elle apparaît dans `GET /me/player/queue` | oui |
| ⑤ | **le cron détecte le changement et pousse la suivante** | **la 2ᵉ joue sans intervention** | **décisif** |
| ⑥ | deux demandes simultanées | l'ordre de validation est respecté | oui |
| ⑦ | page sur téléphone via QR | scan → proposition → ajout en < 15 s | oui |
| ⑧ | `refresh_token` révoqué | message clair, **pas** de boucle infinie | oui |

## Le test ⑤ est le seul qui compte vraiment

C'est lui qui prouve que l'ordre des invités tient. **S'il échoue, tout le
reste est décoratif** — la page aurait l'air de marcher et la soirée serait
chaotique.

## Ce qu'on teste avant, et comment

**Sans soirée, sans invités.** Un carnet de test :

1. lancer une playlist quelconque sur l'ordinateur
2. pousser « A » depuis un terminal, puis « B »
3. vérifier que **A joue puis B joue**, dans cet ordre
4. couper le `refresh_token` et vérifier que l'agent **s'arrête proprement**
   au lieu de boucler

## Ce qui n'est pas testable avant

- 25 téléphones qui scannent en même temps → à surveiller en direct
- un invité qui lance une chanson depuis son propre Spotify → la file casse,
  c'est connu et documenté
