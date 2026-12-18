# Comptoir

**Comptoir** est l'ERP (gestion commerciale) d'un petit distributeur français d'instruments de mesure et de
contrôle. Il joue le rôle de l'ERP d'un client d'Ordo : **Ordo**, notre produit, lit les commandes reçues par
email et produit un fichier au format d'import Ordo, que Comptoir reçoit par fichier CSV ou par API REST.

> **État : lots 1 à 4 livrés.** Articles, clients, commandes, import Ordo (écran + API), accusé de réception PDF,
> rôles et droits, journal d'audit ; stock et expéditions ; facturation (factures, avoirs, règlements, impayés, export
> comptable) ; achats (commandes fournisseurs, réceptions, propositions de réassort) ; tableau de bord complet ;
> deux mois d'historique de démonstration.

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
| Magasin | `magasin@demo.test` | stock, bons de livraison, achats et réceptions ; consultation articles, clients, commandes |
| Comptabilité | `compta@demo.test` | factures, avoirs, règlements, impayés, export comptable ; consultation commandes |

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
- 3 fournisseurs.
- **Deux mois d'activité simulée** (jours ouvrés), générée par les règles de l'application elles-mêmes : une centaine
  de commandes (dont plus de 40 % reçues d'Ordo par fichier ou par API, validées sur l'écran de contrôle), expéditions
  complètes et partielles, une facture par BL, règlements à échéance (un client ne paie pas, un autre paie avec
  20 jours de retard), avoirs de retour avec remise en stock, réassort hebdomadaire auprès des fournisseurs à partir des
  propositions, réceptions (parfois partielles), comptages tournants. Les dates des documents, mouvements et entrées
  du journal d'audit sont celles du jour simulé.
- **La situation de ce matin** : un import Ordo à contrôler (client reconnu par nom alternatif, référence client,
  référence inconnue, conditionnement, prix vide), un BL en préparation, un BL expédié à facturer, une commande saisie
  prête à expédier, une commande en retard de livraison, une commande fournisseur en retard, des factures en retard
  de paiement.

L'initialisation prend environ 30 secondes au premier démarrage.

Une base créée avant les lots 2 et 3 garde ses données (les migrations s'appliquent au démarrage) mais n'a pas cet
historique logistique ; pour repartir des données de démo complètes : `docker compose down -v && docker compose up --build`
(efface la base de démo).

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

## Stock

Dépôt unique. **Disponible = physique − réservé.**

- **Réservation** à la confirmation de la commande, ligne par ligne, dans la limite du disponible (partielle sinon).
- **Réallocation automatique** : toute entrée de stock (entrée manuelle, correction à la hausse, annulation
  d'une commande, reliquat soldé) est réservée pour les commandes en attente, par date de livraison souhaitée la plus
  proche, puis ordre de confirmation.
- **Entrée manuelle** (retour client, réassort hors achats), **sortie manuelle** (casse, échantillon), limitée au
  disponible : on ne sort pas à la main du stock réservé.
- **Correction après comptage** (pas de module d'inventaire) : motif obligatoire. Si le physique ne couvre plus les
  réservations, les commandes les moins prioritaires perdent la leur.
- Chaque mouvement est historisé (type, quantité signée, stock après, document, motif, utilisateur). Le physique ne
  peut jamais devenir négatif.
- Écrans : état du stock (filtres sous le seuil, ruptures, réservé > physique ; valeur au prix d'achat), fiche stock
  d'un article (mouvements, commandes en attente), journal des mouvements.

## Expéditions

- **À expédier** : commandes confirmées ou partiellement expédiées, triées par date de livraison souhaitée, avec leur
  couverture par le stock (complète, partielle, en attente) et les retards.
- **Bon de livraison** (pas de bon de préparation distinct) : « Préparer le BL » crée le BL **en préparation**, qui sert
  de document de préparation imprimable. La quantité proposée est le reste à livrer couvert par la réservation ; le
  magasin l'ajuste (0 à reste à livrer), saisit transporteur, suivi, colis, poids, puis **valide l'expédition** : sortie
  de stock (mouvement « expédition » rattaché au BL), réservation consommée, quantités livrées mises à jour.
- **Livraisons partielles et reliquats** : ce qui n'est pas expédié reste à livrer et sera réservé dès l'arrivée du
  stock. Un seul BL en préparation à la fois par commande. Écran « Reliquats » : lignes partiellement livrées ou non
  couvertes, avec le manque.
- **Solder les reliquats** (ADV ou magasin, motif obligatoire, journalisé) quand le client renonce au reste.
- **Statuts** : confirmée → en préparation (BL en cours) → partiellement expédiée → expédiée.
  Une commande en préparation ou déjà livrée ne peut plus être annulée ni repasser en brouillon.
- **BL PDF** sans prix : commandé, déjà livré, livré ce jour, reste à livrer, cadre de réception et de réserves
  (art. L133-3 du Code de commerce).

## Facturation

- **À facturer** : BL expédiés non facturés, par client. Une facture regroupe un ou plusieurs BL d'un même client ;
  chaque ligne de BL n'est facturée qu'une fois. Lignes libres possibles (frais de port, emballage).
- **Brouillon → validation** : le brouillon n'a pas de numéro (aperçu PDF « BROUILLON »), il se modifie ou se supprime.
  À la validation : numéro **continu et chronologique** par série et par année (`FA-2026-00001`, `AV-2026-00001`), date
  jamais antérieure au dernier document de la série ni dans le futur, informations client **figées**, échéance calculée.
  Ensuite plus aucune modification : toute correction passe par un **avoir**.
- **Calcul** : montant HT par ligne arrondi au centime, TVA calculée par taux sur la base HT de ce taux, arrondie au
  centime (récapitulatif par taux sur la facture). Prix repris de la commande (remises client comprises).
- **Échéance** : « 30 jours date de facture » = date + 30 j ; « 45 jours fin de mois » = date + 45 j puis fin de ce mois ;
  comptant = date de facture. La règle est affichée sous l'échéance (écran et PDF), par exemple
  « 45 jours fin de mois : 18/12 + 45 j = 01/02, fin de mois = 28/02 ».
- **Mentions légales** sur le PDF : identité complète de l'émetteur (forme, capital, adresse, SIRET, RCS, TVA
  intracommunautaire), numéro et date, client (adresse, SIREN, TVA), adresse de livraison, nature de l'opération
  (livraison de biens), références de commande et de BL avec dates, détail des lignes (PU HT, quantité, taux), récapitulatif
  TVA, totaux, échéance et conditions de paiement, pénalités de retard (BCE + 10 points), indemnité forfaitaire de 40 €,
  absence d'escompte, IBAN.
- **Avoirs** sur une facture validée : quantités par ligne (plafonnées à ce qui reste à créditer) et/ou geste commercial,
  motif obligatoire, option « marchandise retournée » qui remet les quantités en stock à la validation (mouvement
  « retour client », réalloué aux commandes en attente). Le total des avoirs ne peut pas dépasser la facture.
- **Avoir et reste dû** : un avoir validé sur une facture **pas encore réglée** y est **imputé** : il diminue son reste
  à payer, et une facture entièrement couverte passe « soldée par avoir » sans règlement. Un avoir émis **après** le
  règlement reste un **crédit client** (« avoir à rembourser »), visible dans le solde client et la balance âgée, puis
  soldé par un remboursement. L'avoir mentionne le numéro et la date de la facture rectifiée (PDF et libellé de
  l'export comptable).
- **Règlements** : un règlement = une facture, pour son **reste dû** exact (TTC − avoirs imputés). Annulation possible
  avec motif (chèque impayé…), tant que le règlement n'a pas été exporté ; les avoirs émis entre-temps sont alors imputés.
- **Statuts de commande** : une fois expédiée → partiellement facturée → facturée → **soldée** quand ses factures sont
  réglées.
- **Impayés** : reste dû par document, balance âgée (non échu, 1-30 j, 31-60 j, plus de 60 j, avoirs à rembourser),
  solde par client (dû, échu, crédit) ; le solde figure aussi sur la fiche client.
- **Export comptable CSV** (`;`, virgule décimale, UTF-8 BOM) : `date;journal;compte;compte_auxiliaire;piece;libelle;debit;credit;echeance`.
  Journal des ventes : 411 (auxiliaire = code client) au débit TTC, 707 au crédit HT, TVA collectée par taux ; sens
  inverse pour les avoirs. Journal de banque : 512 au débit, 411 au crédit. Comptes et codes journaux dans
  Administration › Société. Chaque export est contrôlé équilibré, les pièces sont marquées exportées (réédition possible).
- **Tableau de bord** : chiffre d'affaires facturé du mois (HT, avoirs déduits), factures en retard, BL à facturer.

## Achats

- **Commandes fournisseurs** : brouillon (lignes au dernier prix d'achat, modifiable), puis **envoi** (date de réception
  prévue = date + délai du fournisseur, modifiable). Bon de commande PDF. Les quantités envoyées et non reçues forment
  le stock **à recevoir** (les brouillons ne comptent pas).
- **Réceptions** : quantités reçues par ligne (partielles possibles, **sur-réception refusée**), n° de BL fournisseur.
  Chaque réception fait entrer le stock (mouvement « réception fournisseur » rattaché au n° de réception) et la
  quantité est **réservée automatiquement** pour les commandes clients en attente (même priorité que pour les autres
  entrées, tracée dans les journaux). Le **dernier prix d'achat** de l'article est mis à jour (journalisé).
- **Solder** une commande partiellement reçue (reliquat abandonné, motif journalisé) ou **annuler** une commande non
  reçue.
- **Propositions de réassort** : prévisionnel = disponible − manques clients + à recevoir ; proposé si sous le seuil
  d'alerte ou si des manques clients ne sont pas couverts ; quantité = de quoi remonter à 2 × le seuil (et couvrir les
  manques), arrondie au conditionnement. Une case par article, un bouton « Créer la commande » par fournisseur.
- Le stock affiche manques clients, à recevoir et prévisionnel ; la fiche stock liste les commandes fournisseurs en cours.

## Tableau de bord

Selon les droits du rôle : commandes du jour, à vérifier, confirmées du mois, ruptures et seuils ; chiffre d'affaires
facturé du mois (et du mois précédent) et par semaine sur 8 semaines ; factures en retard de paiement, BL à facturer ;
commandes prêtes à expédier, BL en préparation, expédiés du jour, commandes en retard de livraison ; commandes
fournisseurs en retard, réceptions attendues sous 7 jours, articles à réapprovisionner ; derniers imports Ordo.

## Import du catalogue articles

Articles › Importer le catalogue CSV, colonnes `ref,designation,family,page,pack_info,pack_size,verification`.
Un aperçu (création, modification, inchangé, lignes ignorées) s'affiche avant application. L'import ne modifie
jamais les prix, la TVA, le fournisseur ni le statut.

## Tests

```bash
docker compose run --rm -e SKIP_INIT=1 web pytest
```

117 tests :
- import Ordo, un test par fichier d'exemple, plus : formats rejetés (dont lignes au mauvais nombre de colonnes),
  point décimal, dates françaises, alias et noms alternatifs appris, doublon forcé et audité, 300 lignes en moins de 2 s ;
- tarifs et remises, totaux et TVA, numérotation continue ;
- stock : entrées, sorties limitées au disponible, corrections (reprise des réservations), réallocation par priorité,
  physique jamais négatif ;
- expéditions : livraison complète, partielle puis reliquat, quantités ajustées, expédition au-delà du réservé,
  annulation de BL, solde des reliquats, audit du BL ;
- facturation : totaux multi-taux et arrondis, numérotation continue et chronologique, documents figés, échéances,
  regroupement de BL, statuts facturée et soldée, avoirs (plafonds, retour en stock, imputation, avoir total, crédit client après règlement), règlements du reste dû, retards, export
  comptable équilibré (ventes et banque), mentions légales du PDF ;
- réallocation tracée, avertissement de priorité sur le BL, retards au tableau de bord ADV ;
- achats : brouillon et envoi, stock à recevoir, réception partielle puis complète avec réallocation et dernier prix
  d'achat, sur-réception et dates refusées, solde et annulation, retard, propositions (seuil, manques, conditionnement) ;
- parcours achat à l'écran, tableau de bord complet ;
- journal d'audit, import du catalogue ;
- parcours de tous les écrans pour les 4 rôles (200 / 403), rattachement d'un client depuis l'écran du lot
  comme le fait le navigateur, URL de retour refusées ;
- PDF (AR, BL, facture), API (multipart, corps brut, 422, authentification).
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

Choix du lot 2, validés le 18/12/2026, avec deux précisions : la réallocation ne sert que les quantités en attente
(jamais une réservation existante) et chaque réallocation apparaît dans le journal des mouvements et le journal d'audit
avec la commande servie ; un BL qui prendrait du stock libre attendu par une commande plus prioritaire affiche un
avertissement avant validation (« Valider quand même » est tracé). Les commandes en retard figurent aussi sur le
tableau de bord ADV.

Choix du lot 2 (rappel) :
- **réallocation automatique** des entrées de stock aux commandes en attente (priorité : date de livraison souhaitée,
  puis ordre de confirmation) ;
- **sortie manuelle limitée au disponible** ; une correction à la baisse reprend les réservations les moins prioritaires ;
- **BL en préparation = document de préparation** ; un seul BL en préparation par commande ; un BL expédié n'est plus
  modifiable ni annulable (un retour passera par une entrée de stock, puis par un avoir au lot 3) ;
- **expédier plus que réservé** est permis s'il y a du disponible libre, jamais au-delà du reste à livrer ;
- **BL sans prix**, lignes à 0 conservées pour montrer le reste à livrer ;
- **solder les reliquats** possible seulement après une première livraison (sinon : annuler la commande) ;
- **commande en retard** = date de livraison souhaitée dépassée avec un reste à livrer.

Choix du lot 3, validés le 18/12/2026, avec les ajustements ci-dessus (imputation des avoirs, règlement du reste
dû, crédit client, mention de la facture rectifiée, règle d'échéance affichée). Rappel :
- **numéro attribué à la validation** (brouillon sans numéro, supprimable sans trou) ; date de facture = date de
  validation par défaut, modifiable vers le passé seulement dans l'ordre chronologique ;
- **séries distinctes** FA et AV, remises à 1 chaque année ;
- **TVA par taux** sur le total HT du taux (et non ligne par ligne) ;
- **« 45 jours fin de mois »** = date + 45 jours puis fin de ce mois (et non fin de mois + 45 jours) ;
- **avoir** : échéance = date de l'avoir ; il ne modifie pas le statut de la commande ; la remise en stock est une
  option cochée par l'utilisateur ;
- **règlement** : montant TTC exact uniquement (choix « un règlement = une facture ») ; pas de saisie d'escompte ;
- **soldée** : commande entièrement facturée dont toutes les factures sont réglées ; tant qu'une commande n'est pas
  entièrement expédiée, son statut logistique prime ;
- **pénalités de retard** : mentionnées et affichées, pas facturées automatiquement ;
- **facturation électronique** (Factur-X, plateforme agréée) : hors périmètre ; le PDF porte déjà les nouvelles
  mentions (SIREN client, adresse de livraison, nature de l'opération).

Choix pris pendant le lot 4, à valider :
- **à recevoir** = commandes fournisseurs **envoyées** non reçues (les brouillons ne comptent pas) ;
- **sur-réception refusée** : un surplus se traite par une nouvelle commande fournisseur ;
- **dernier prix d'achat** : chaque réception met à jour le prix d'achat de l'article (pas de prix moyen pondéré) ;
- **propositions** : cible = 2 × seuil d'alerte + manques clients, arrondie au conditionnement de vente ; fournisseur
  = fournisseur principal de l'article ;
- **pas de facture fournisseur** ni de rapprochement facture / réception (hors périmètre de l'énoncé) ;
- **historique de démo** recalculé par la simulation à chaque base neuve (déterministe : même résultat d'une fois sur l'autre
  pour une même date de lancement).

## Architecture

| Dossier | Rôle |
|---|---|
| `core/` | utilisateurs, rôles et droits, société, conditions de paiement, numérotation, journal d'audit, tableau de bord, données de démo |
| `catalogue/` | familles, articles, import du catalogue |
| `tiers/` | clients (adresses, contacts, remises, alias, noms alternatifs), fournisseurs |
| `ventes/` | commandes et lignes, tarifs, contrôles, confirmation, AR PDF |
| `stock/` | stock par article, mouvements, réservations, réallocation |
| `expeditions/` | bons de livraison, livraisons partielles, reliquats, BL PDF |
| `facturation/` | factures et avoirs, numérotation, règlements, impayés, export comptable, PDF |
| `achats/` | commandes fournisseurs, réceptions, stock à recevoir, propositions de réassort, bon de commande PDF |
| `core/demo_activite.py` | simulation des deux mois d'historique et situation du jour |
| `imports/` | import Ordo : lecture CSV, rapprochement, lots, écran de contrôle, API |
| `templates/` | interface (Django + Bootstrap + htmx, sans CDN) et gabarits PDF (WeasyPrint) |

Prix unitaires : 2 décimales, ou jusqu'à 4 seulement si elles sont utiles (28,0250 s'affiche 28,025 : c'est la valeur
exacte utilisée dans le calcul du montant).

Le journal d'audit suit automatiquement, champ par champ, les commandes et leurs lignes, les articles (prix), les
remises et alias clients et le stock. Pour chaque modification, il enregistre qui, quand et d'où (écran,
import Ordo, API Ordo, script).

Exploitation : les erreurs 500 sont journalisées avec leur trace dans `docker compose logs web`. Le moteur PDF est
chauffé au démarrage de gunicorn (`--preload`), avant la création des workers.

## Suites possibles

Hors périmètre de l'énoncé, à décider : factures fournisseurs et rapprochement, facturation électronique (Factur-X,
plateforme agréée), relances clients automatiques, envoi des documents par email, inventaire complet, multi-dépôt,
valorisation du stock au coût moyen pondéré.
