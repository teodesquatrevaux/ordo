# Comptoir

**Comptoir** est l'ERP (gestion commerciale) d'un petit distributeur français d'instruments de mesure et de
contrôle. Il joue le rôle de l'ERP d'un client d'Ordo : **Ordo**, notre produit, lit les commandes reçues par
email et produit un fichier au format d'import Ordo, que Comptoir reçoit par fichier CSV ou par API REST.

> **État : lot 1 livré** (articles, clients, commandes, import Ordo écran + API, accusé de réception PDF,
> rôles et droits, journal d'audit). Le stock (mouvements, corrections), les bons de livraison,
> la facturation et les achats arrivent dans les lots 2 à 4 : voir « Feuille de route ».

## Installation

Prérequis : Docker et Docker Compose.

```bash
docker compose up --build
```

Puis ouvrir <http://localhost:8000>. Au premier démarrage, le conteneur applique les migrations et crée
les rôles, un compte par rôle et les données de démonstration (script `python manage.py init_demo`).

Repartir d'une base vierge : `docker compose down -v && docker compose up --build`.

## Comptes de démo

Mot de passe commun : `demo2026`

| Rôle | Email | Accès |
|---|---|---|
| Administrateur | `admin@demo.test` | tout, dont utilisateurs, droits, société, jetons API |
| ADV | `adv@demo.test` | articles, clients, commandes, import Ordo, forcer un doublon |
| Magasin | `magasin@demo.test` | consultation articles, clients, commandes ; stock et expéditions (lot 2) |
| Comptabilité | `compta@demo.test` | consultation ; factures et règlements (lot 3) |

Compte technique Ordo pour l'API : `ordo-api@demo.test`. Son jeton de démo,
`0rd0dem0000000000000000000000000000api01`, est créé **uniquement** par le script de données de démo
(`init_demo`, pas avec `--sans-donnees`). L'administrateur le régénère ou le révoque dans Administration › Jetons API.

Les droits de chaque rôle se modifient dans Administration › Droits par rôle.

## Données de démo

- Société émettrice fictive « Mesurex Distribution (fictif) » (SIRET, TVA, IBAN fictifs, modifiables).
- 50 articles : les 49 références du catalogue de démo d'Ordo (`demo_data/catalogue.csv`) + 1 article inactif.
  Prix, fournisseurs et stocks inventés.
- 15 clients : les 10 clients des commandes de démo d'Ordo + 5 autres (industriels, ateliers, revendeurs),
  avec adresses, contacts, remises, références propres et noms alternatifs.
- 3 fournisseurs, 10 commandes manuelles des trois dernières semaines, 1 import Ordo à contrôler.

Aucun nom réel. Les SIRET commencent par 999 (aucune entreprise réelle) et les emails sont en `.demo.test`.

## Import Ordo

### Format

CSV, séparateur `;`, UTF-8 avec BOM (sans BOM accepté), virgule décimale (point accepté) :

```
numero_commande_client;client;date_commande;date_livraison;ligne;reference;designation;quantite;prix_unitaire_ht
260311;Atelier Martin Précision (fictif);2026-12-14;2026-12-21;1;18003;Pied à coulisse 150 mm;5;21,8000
```

- Une ligne par article, regroupées par `numero_commande_client`. Sans numéro : regroupement par client et date
  **à l'intérieur du même fichier**, et aucun contrôle de doublon n'est possible pour ces commandes (avertissement affiché).
- Dates `AAAA-MM-JJ` (format Ordo) ou `JJ/MM/AAAA`. Lignes entièrement vides ignorées.
- **Le fichier n'est rejeté que s'il est illisible** : encodage, séparateur, colonne manquante, ou ligne dont le
  nombre de colonnes ne correspond pas à l'en-tête (mauvais séparateur, « ; » non protégé). Toute autre anomalie
  crée la ligne en statut « à vérifier », surlignée et corrigeable.

### Règles appliquées

| Cas | Traitement |
|---|---|
| Client | Rapproché par nom normalisé (accents, casse, forme juridique, mentions entre parenthèses), puis par nom alternatif. Inconnu : signalé, avec des suggestions, « Rattacher » ou « Créer ce client ». Case « retenir ce nom » cochée par défaut. |
| Référence | Référence exacte, puis référence propre au client (alias). Sinon « à vérifier », avec des suggestions sans choix automatique. En corrigeant, la case « retenir pour ce client » crée l'alias. |
| Quantité vide ou illisible | Ligne « à vérifier ». |
| Conditionnement | Quantité en unités. Si ce n'est pas un multiple : « à vérifier », bouton « Arrondir : 2 → 10 pièces, 1 lot de 10 » ou case « accepter hors conditionnement ». |
| Prix vide | Tarif client appliqué (prix de vente − remise famille, sinon remise globale, sans cumul), ligne « à vérifier » jusqu'à revue. |
| Écart de prix | Au-delà de 0,01 € par unité : alerte non bloquante, les deux prix affichés sur la ligne. |
| Stock insuffisant | Alerte non bloquante. La réservation est partielle à la confirmation. |
| Doublon | Même client + même n° de commande client déjà importé : non recréé. « Forcer la création » est réservé à l'ADV et à l'admin, et tracé dans le journal d'audit. |

L'import crée les commandes en **brouillon**. L'écran de contrôle (Import Ordo › lot) permet de tout corriger.
« Valider » confirme la commande et réserve le stock ; c'est impossible tant que le client est inconnu ou qu'une
ligne est à vérifier. Le fichier original est conservé et l'historique liste tous les lots.

### Fichiers d'exemple

`tests/fixtures/` contient des fichiers au format Ordo exact, utilisés par les tests et importables en un clic
depuis l'écran Import Ordo :

| Fichier | Cas |
|---|---|
| `01_commande_propre.csv` | tout est reconnu |
| `02_client_inconnu.csv` | nom de client mal orthographié |
| `03_reference_inconnue.csv` | `15405SS`, `99999`, `46920O` (lettre O) |
| `04_conditionnement.csv` | 2 réglets vendus par 10 |
| `05_prix_vide.csv` | prix vides, sans n° de commande |
| `06_ecart_prix.csv` | prix inférieur au tarif + écart d'arrondi ignoré |
| `07_doublon.csv` | renvoi de la commande 01 (importer 01 d'abord) |
| `08_deux_commandes.csv` | deux commandes + une ligne vide |
| `09_quantite_vide.csv` | quantité vide |

Régénérer : `python tests/generer_fixtures.py`.

## API REST

Documentation dans l'application : <http://localhost:8000/api/> (« Comptoir — documentation de l'API REST »).

Authentification par jeton : en-tête `Authorization: Token <jeton>`. Le compte doit avoir le droit « Import Ordo ».

**Importer un fichier (multipart)**

```bash
curl -X POST http://localhost:8000/api/v1/imports/ \
  -H "Authorization: Token 0rd0dem0000000000000000000000000000api01" \
  -F "fichier=@tests/fixtures/03_reference_inconnue.csv"
```

**Importer le fichier envoyé directement dans le corps**

```bash
curl -X POST "http://localhost:8000/api/v1/imports/?nom_fichier=commandes.csv" \
  -H "Authorization: Token 0rd0dem0000000000000000000000000000api01" \
  -H "Content-Type: text/csv" --data-binary @tests/fixtures/08_deux_commandes.csv
```

Réponse `201` (en quelques dizaines de millisecondes, même avec des anomalies) :

```json
{
  "lot": "IMP-2026-00004", "id": 4, "statut": "a_controler", "duree_ms": 41,
  "nb_commandes": 1, "nb_lignes": 4, "nb_lignes_a_verifier": 3, "nb_clients_inconnus": 0,
  "commandes": [{
    "numero": "CC-2026-00015", "numero_commande_client": "PI-2026-311", "client": "Petit Industrie",
    "client_reconnu": true, "statut": "brouillon", "nb_lignes": 4, "nb_lignes_a_verifier": 3, "total_ht": "...",
    "anomalies": [{"ligne": 1, "reference": "15405SS", "motifs": ["ref_inconnue"]}, "..."]
  }],
  "doublons": [], "erreurs": [], "avertissements": [],
  "url": "http://localhost:8000/imports/lots/4/"
}
```

- `422` : fichier illisible (`statut: "rejete"`, détail dans `erreurs`) ; le lot est quand même historisé.
- `401` / `403` : jeton absent ou invalide, ou compte sans le droit d'import.
- `GET /api/v1/imports/` liste les 50 derniers lots ; `GET /api/v1/imports/<id>/` donne le détail d'un lot.

Codes de motifs : `ref_inconnue`, `article_inactif`, `qte_vide`, `qte_invalide`, `conditionnement`, `prix_vide`,
`prix_absent`, `prix_invalide` (bloquants) ; `ecart_prix` (alerte).

## Import du catalogue articles

Articles › Importer le catalogue CSV, colonnes `ref,designation,family,page,pack_info,pack_size,verification`.
Un aperçu (création, modification, inchangé, lignes ignorées) s'affiche avant application. L'import ne modifie
jamais les prix, la TVA, le fournisseur ni le statut.

## Tests

```bash
docker compose run --rm -e SKIP_INIT=1 web pytest
```

48 tests :
- import Ordo, un test par fichier d'exemple, plus : formats rejetés, point décimal, dates françaises, alias et
  noms alternatifs appris, doublon forcé et audité, 300 lignes en moins de 2 s ;
- tarifs et remises, totaux et TVA, numérotation continue ;
- réservation de stock : partielle, libérée à l'annulation ;
- journal d'audit ;
- import du catalogue ;
- parcours de tous les écrans pour les 4 rôles (200 / 403) ;
- PDF d'AR, API (multipart, corps brut, erreurs, authentification).

## Choix métier par défaut

Validés le 18/12/2026 :
- quantités en unités ;
- tarif client = remise la plus spécifique ;
- import → brouillon, validation = confirmation ;
- réservation à la confirmation, sortie de stock à la validation du BL ;
- facture d'un ou plusieurs BL, avoir pour toute correction ;
- numérotation continue annuelle (CC-, FA-, AV-) ;
- paiement à 30 jours date de facture par défaut ;
- pénalités BCE + 10 points et indemnité de 40 € ;
- export comptable CSV (pas de FEC) ;
- dépôt unique, sans lots ni n° de série, en euros.

Choix pris pendant le lot 1, validés le 18/12/2026 :
- **désignation** : sur la commande et l'AR, c'est la désignation du catalogue qui fait foi. Celle reçue d'Ordo est
  conservée et affichée dans le formulaire de correction ;
- **commande sans n° client** : regroupée par client + date de commande à l'intérieur du fichier, sans contrôle de doublon possible ;
- **réimport du même fichier** : signalé (empreinte SHA-256) en plus du contrôle des doublons ;
- **AR d'un brouillon** : possible, marqué « PROJET » ;
- **« Repasser en brouillon »** : possible tant que la commande n'est pas en préparation (libère les réservations).

## Architecture

| Dossier | Rôle |
|---|---|
| `core/` | utilisateurs, rôles et droits, société, conditions de paiement, numérotation, journal d'audit, tableau de bord, données de démo |
| `catalogue/` | familles, articles, import du catalogue |
| `tiers/` | clients (adresses, contacts, remises, alias, noms alternatifs), fournisseurs |
| `ventes/` | commandes et lignes, tarifs, contrôles, confirmation, AR PDF |
| `stock/` | stock par article, réservations, mouvements |
| `imports/` | import Ordo : lecture CSV, rapprochement, lots, écran de contrôle, API |
| `templates/` | interface (Django + Bootstrap + htmx, sans CDN) et gabarits PDF (WeasyPrint) |

Prix unitaires : 2 décimales, ou jusqu'à 4 seulement si elles sont utiles (28,0250 s'affiche 28,025 : c'est la valeur
exacte utilisée dans le calcul du montant).

Le journal d'audit suit automatiquement, champ par champ, les commandes et leurs lignes, les articles (prix), les
remises et alias clients et le stock. Pour chaque modification, il enregistre qui, quand et d'où (écran,
import Ordo, API Ordo, script).

Exploitation : les erreurs 500 sont journalisées avec leur trace dans `docker compose logs web`. Le moteur PDF est
chauffé au démarrage de gunicorn (`--preload`), avant la création des workers.

## Feuille de route

- **Lot 2 – Stock et expéditions** : état du stock, mouvements, entrées et sorties, correction manuelle (pas
  d'inventaire), alertes de seuil, bons de livraison PDF (sans bon de préparation distinct), livraisons
  partielles et reliquats, statuts expédiée et partiellement expédiée.
- **Lot 3 – Facturation** : factures et avoirs PDF avec mentions légales, numérotation continue, règlements
  (un règlement = une facture), impayés et retards, export comptable CSV, statuts facturée et soldée.
- **Lot 4 – Achats et pilotage** : commandes fournisseurs, réceptions qui font entrer le stock, tableau de bord
  complet (CA du mois, factures en retard), 2 mois d'historique de démo.
