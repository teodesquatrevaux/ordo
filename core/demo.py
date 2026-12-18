"""Données de démonstration : fictives mais réalistes (aucun vrai nom d'entreprise ni de personne).

Le catalogue reprend les 49 références de démo d'Ordo (demo_data/catalogue.csv) et les clients reprennent
les noms des commandes de démo d'Ordo : un fichier produit par Ordo s'importe donc tel quel."""
import datetime
import random
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

from catalogue.models import Article, Famille
from catalogue.services import appliquer_import, preparer_import
from core.audit import contexte_audit
from core.models import ConditionPaiement, Societe, Utilisateur
from core.roles import creer_roles
from stock.models import MouvementStock, StockArticle
from tiers.models import (AdresseClient, AliasArticleClient, Client, ContactClient, Fournisseur,
                          NomAlternatifClient, RemiseClient)

MOT_DE_PASSE_DEMO = "demo2026"
JETON_API_DEMO = "0rd0dem0000000000000000000000000000api01"  # 40 caractères, démo uniquement

COMPTES = [
    ("admin@demo.test", "Alex Administrateur", "Administrateur"),
    ("adv@demo.test", "Camille ADV", "ADV"),
    ("magasin@demo.test", "Sacha Magasin", "Magasin"),
    ("compta@demo.test", "Dominique Comptabilité", "Comptabilité"),
]

PRIX = {
    "18003": "21.80", "15405S": "29.50", "15405": "34.20", "25332": "49.00", "530200": "54.30", "FK21200": "62.00",
    "FK30200": "58.00", "1744": "39.90", "15002": "14.20", "469150": "32.00", "469200": "36.50", "469151": "34.50",
    "469201": "39.00", "FK73520": "129.00", "460200": "68.00", "462200": "79.50", "FK70200": "88.00", "467200": "112.00",
    "SR44W": "0.95", "CR2032": "1.10", "15600": "45.00", "15625": "52.00", "15800": "96.00", "14900": "290.00",
    "M10A": "38.00", "M2/30": "72.00", "16116": "145.00", "16900": "34.00", "16980": "39.00", "16990": "89.00",
    "16901": "64.00", "R17101": "3.10", "R17102": "3.90", "R17104": "5.40", "R17002": "4.60", "R17006": "22.00",
    "54100": "14.50", "T13004": "26.80", "T13005": "31.20", "FK13027": "58.00", "K80055": "1.55", "K80052": "1.55",
    "K70013": "0.85", "A18903": "7.90", "A18905": "9.80", "C17705": "6.90", "C17715": "12.40", "C17710": "18.90",
    "C17725": "16.50",
}
STOCK_SPECIFIQUE = {"FK73520": 0, "16116": 0, "467200": 2, "14900": 1, "15800": 3, "R17104": 0}

FOURNISSEURS = [
    ("FOU001", "Précimétal Industrie (fictif)", "Pied à coulisse|Micromètre", "Jordan Lemaire", 10),
    ("FOU002", "Outils Mesure Import (fictif)", "Mesure roulante|Réglet|Feutre|Piles", "Morgane Petitjean", 21),
    ("FOU003", "Métrologie de l'Est (fictif)", "Support|Comparateur|Equerre", "Kévin Marchal", 14),
]

# code, raison sociale, catégorie, condition, ville, CP, remise globale, remises famille, noms alternatifs
CLIENTS = [
    ("Atelier Martin Précision", "atelier", "30 jours date de facture", "Grenoble", "38000", None, {}, []),
    ("Mécanique Rousseau SAS", "industriel", "45 jours fin de mois", "Saint-Étienne", "42000", "5", {}, []),
    ("Atelier Lefèvre", "atelier", "30 jours date de facture", "Annecy", "74000", None, {}, []),
    ("Garage Technic 38", "atelier", "Comptant à réception", "Voiron", "38500", None, {}, []),
    ("Laboratoire Dubois Métrologie", "industriel", "60 jours date de facture", "Lyon", "69007", None,
     {"Pied à coulisse digital becs croisés": "8"}, ["Lab. Dubois Métrologie"]),
    ("Usine Delmas", "industriel", "45 jours fin de mois", "Roanne", "42300", "3", {}, []),
    ("Établissements Garnier Outillage", "revendeur", "30 jours fin de mois", "Valence", "26000", "15",
     {"Réglet": "20"}, ["Ets Garnier Outillage", "Garnier Outillage"]),
    ("Petit Industrie", "industriel", "30 jours date de facture", "Chambéry", "73000", None, {}, []),
    ("Menuiserie Bonnet", "atelier", "30 jours date de facture", "Bourgoin-Jallieu", "38300", None, {}, []),
    ("Transports Vidal", "industriel", "30 jours fin de mois", "Vienne", "38200", None, {}, []),
    ("Chaudronnerie du Val Fleuri", "atelier", "30 jours date de facture", "Oyonnax", "01100", None, {}, []),
    ("Quincaillerie Centrale Ouest", "revendeur", "45 jours fin de mois", "Nantes", "44000", "12",
     {"Mesure roulante courte": "18"}, []),
    ("Décolletage Arvenne", "industriel", "60 jours date de facture", "Cluses", "74300", None,
     {"Micromètre mécanique": "10"}, []),
    ("Aéro Usinage Lormont", "industriel", "60 jours date de facture", "Lormont", "33310", "4", {}, []),
    ("Outillage Pro Distribution Sud", "revendeur", "30 jours fin de mois", "Nîmes", "30000", "15", {}, []),
]
RUES = ["rue des Ateliers", "avenue de l'Industrie", "chemin des Forges", "rue du Moulin", "zone artisanale des Prés",
        "rue Gustave Eiffel", "allée des Tilleuls", "boulevard des Usines", "rue de la Mécanique", "impasse des Artisans"]
PRENOMS = ["Claire", "Julien", "Sophie", "Thomas", "Nadia", "Hugo", "Léa", "Mathieu", "Inès", "Bruno", "Elsa", "Karim",
           "Pauline", "Romain", "Agathe"]
NOMS = ["Morel", "Girard", "Lambert", "Fabre", "Chevalier", "Roux", "Perrin", "Faure", "Blanc", "Guerin", "Muller",
        "Henry", "Mercier", "Boyer", "Leroux"]
FONCTIONS = ["Acheteur", "Responsable achats", "Chef d'atelier", "Gérant", "Assistante ADV", "Responsable qualité"]


def siret_fictif(rng):
    """SIRET de 14 chiffres commençant par 999 (aucune entreprise réelle) avec clé de Luhn valide."""
    base = "999" + "".join(str(rng.randint(0, 9)) for _ in range(10))
    for d in range(10):
        n = base + str(d)
        total = 0
        for i, c in enumerate(reversed(n)):
            x = int(c) * (2 if i % 2 else 1)
            total += x - 9 if x > 9 else x
        if total % 10 == 0:
            return n
    return base + "0"


def tva_intra(siret):
    siren = int(siret[:9])
    cle = (12 + 3 * (siren % 97)) % 97
    return f"FR{cle:02d}{siret[:9]}"


def creer_parametres():
    for libelle, jours, fdm, defaut in [
        ("Comptant à réception", 0, False, False),
        ("30 jours date de facture", 30, False, True),
        ("30 jours fin de mois", 30, True, False),
        ("45 jours fin de mois", 45, True, False),
        ("60 jours date de facture", 60, False, False),
    ]:
        ConditionPaiement.objects.update_or_create(libelle=libelle, defaults={"jours": jours, "fin_de_mois": fdm, "par_defaut": defaut})
    s = Societe.get()
    rng = random.Random(7)
    siret = siret_fictif(rng)
    s.raison_sociale = "Mesurex Distribution (fictif)"
    s.forme_juridique = "SAS"
    s.capital = "50 000 €"
    s.siret = siret
    s.tva_intra = tva_intra(siret)
    s.rcs = f"RCS Grenoble {siret[:3]} {siret[3:6]} {siret[6:9]}"
    s.code_ape = "4669B"
    s.adresse = "14 rue des Instruments"
    s.code_postal = "38100"
    s.ville = "Grenoble"
    s.telephone = "04 00 00 00 00"
    s.email = "contact@mesurex.demo.test"
    s.iban = "FR76 0000 0000 0000 0000 0000 000"
    s.bic = "DEMOFRPPXXX"
    s.banque = "Banque de démonstration"
    s.pied_de_page = "Données de démonstration — société fictive"
    s.save()


def creer_comptes():
    creer_roles()
    for email, nom, role in COMPTES:
        u, cree = Utilisateur.objects.get_or_create(email=email, defaults={"nom": nom})
        if cree:
            u.set_password(MOT_DE_PASSE_DEMO)
            u.save()
        u.groups.set([Group.objects.get(name=role)])
    api, cree = Utilisateur.objects.get_or_create(email="ordo-api@demo.test", defaults={"nom": "Compte technique Ordo (API)"})
    if cree:
        api.set_unusable_password()
        api.save()
    api.groups.set([Group.objects.get(name="ADV")])


def creer_jeton_demo():
    """Jeton fixe du compte technique Ordo, créé seulement avec les données de démo
    (régénérable ensuite dans Administration › Jetons API)."""
    api = Utilisateur.objects.get(email="ordo-api@demo.test")
    Token.objects.filter(user=api).delete()
    Token.objects.create(user=api, key=JETON_API_DEMO)


def creer_fournisseurs():
    rng = random.Random(11)
    out = {}
    for code, nom, familles, contact, delai in FOURNISSEURS:
        f, _ = Fournisseur.objects.update_or_create(code=code, defaults={
            "raison_sociale": nom, "siret": siret_fictif(rng), "contact": contact, "delai_jours": delai,
            "email": f"commandes@{code.lower()}.demo.test", "telephone": "01 00 00 00 0" + code[-1],
            "adresse": f"{rng.randint(1, 80)} {rng.choice(RUES)}, 69000 Lyon", "conditions": "Franco 500 € HT, 45 jours fin de mois",
        })
        out[code] = (f, familles.split("|"))
    return out


def creer_catalogue(admin):
    chemin = Path(settings.BASE_DIR) / "demo_data" / "catalogue.csv"
    imp = preparer_import(chemin.read_bytes(), "catalogue.csv", admin)
    appliquer_import(imp)
    fournisseurs = creer_fournisseurs()
    rng = random.Random(3)
    for a in Article.objects.select_related("famille"):
        pv = Decimal(PRIX.get(a.ref, "25.00"))
        a.prix_vente_ht = pv
        a.prix_achat_ht = (pv * Decimal("0.58")).quantize(Decimal("0.01"))
        fam = a.famille.libelle if a.famille else ""
        for f, prefixes in fournisseurs.values():
            if any(fam.startswith(p) for p in prefixes):
                a.fournisseur = f
                a.ref_fournisseur = f"{f.code[-1]}-{a.ref}"
        a.seuil_alerte = 20 if a.pack_size > 1 else 3
        a.save()
    # un article inactif (remplacé), pour la démo du statut
    fam = Famille.objects.get(libelle="Pied à coulisse becs croisés")
    Article.objects.update_or_create(ref="15400", defaults={
        "designation": "Pied à coulisse becs croisés, vernier vissé, capacité 200 x 45 mm (ancien modèle, remplacé par 15405)",
        "famille": fam, "page": 19, "prix_vente_ht": Decimal("31.00"), "prix_achat_ht": Decimal("17.98"), "actif": False,
        "fournisseur": fournisseurs["FOU001"][0],
    })
    for a in Article.objects.all():
        if a.ref in STOCK_SPECIFIQUE:
            q = STOCK_SPECIFIQUE[a.ref]
        else:
            q = rng.randint(4, 40) * (a.pack_size if a.pack_size > 1 else 1)
            q = min(q, 400)
        StockArticle.objects.update_or_create(article=a, defaults={"physique": q, "reserve": 0})
        if q:
            MouvementStock.objects.create(article=a, type="correction", quantite=q, stock_apres=q, motif="Stock initial (démo)", utilisateur=admin)


def creer_clients():
    rng = random.Random(5)
    conditions = {c.libelle: c for c in ConditionPaiement.objects.all()}
    familles = {f.libelle: f for f in Famille.objects.all()}
    for i, (nom, cat, cond, ville, cp, remise, remises_fam, alternatifs) in enumerate(CLIENTS):
        siret = siret_fictif(rng)
        c = Client.objects.create(
            raison_sociale=nom, categorie=cat, condition_paiement=conditions[cond], siret=siret, tva_intra=tva_intra(siret),
            telephone=f"0{rng.randint(1, 5)} 00 00 {rng.randint(10, 99)} {rng.randint(10, 99)}",
            email=f"contact@client{i + 1:02d}.demo.test",
        )
        rue = f"{rng.randint(1, 120)} {rng.choice(RUES)}"
        AdresseClient.objects.create(client=c, type="facturation", libelle="Siège", ligne1=rue, code_postal=cp, ville=ville)
        if i % 3 == 0:
            AdresseClient.objects.create(client=c, type="livraison", libelle="Atelier de production",
                                         ligne1=f"{rng.randint(1, 120)} {rng.choice(RUES)}", ligne2="Quai de réception",
                                         code_postal=cp, ville=ville)
        for k in range(1 + (i % 2)):
            prenom, nomp = PRENOMS[(i + k * 7) % len(PRENOMS)], NOMS[(i * 3 + k) % len(NOMS)]
            ContactClient.objects.create(
                client=c, nom=f"{prenom} {nomp}", fonction=FONCTIONS[(i + k) % len(FONCTIONS)],
                email=f"{prenom.lower()}.{nomp.lower()}@client{i + 1:02d}.demo.test".replace("é", "e").replace("è", "e").replace("ï", "i"),
                telephone=f"06 00 00 {rng.randint(10, 99)} {rng.randint(10, 99)}", recoit_ar=(k == 0), recoit_factures=(k == len(range(1 + (i % 2))) - 1),
            )
        if remise:
            RemiseClient.objects.create(client=c, famille=None, taux=Decimal(remise))
        for fam, taux in remises_fam.items():
            RemiseClient.objects.create(client=c, famille=familles[fam], taux=Decimal(taux))
        for alt in alternatifs:
            NomAlternatifClient.objects.create(client=c, libelle=alt)
    # références propres au laboratoire Dubois (colonne « réf. client » de ses commandes)
    dubois = Client.objects.get(raison_sociale="Laboratoire Dubois Métrologie")
    for ref_c, ref in [("LDM-0412", "460200"), ("LDM-0413", "462200"), ("LDM-0420", "FK70200"), ("LDM-0507", "A18903")]:
        AliasArticleClient.objects.create(client=dubois, ref_client=ref_c, article=Article.objects.get(ref=ref))
    rousseau = Client.objects.get(raison_sociale="Mécanique Rousseau SAS")
    AliasArticleClient.objects.create(client=rousseau, ref_client="MR-PAC-200", designation_client="Pied à coulisse 200 x 45",
                                      article=Article.objects.get(ref="15405S"))


def creer_commandes(adv):
    """Quelques commandes des trois dernières semaines + un import Ordo à contrôler."""
    from imports.services import importer
    from ventes import services as ventes
    from ventes.models import Commande, LigneCommande

    rng = random.Random(9)
    aujourd_hui = timezone.localdate()
    confirmees = []
    articles = list(Article.objects.filter(actif=True).select_related("stock"))
    clients = list(Client.objects.all())
    # une commande plus ancienne, payable comptant : sa facture sera en retard de paiement
    garage = Client.objects.get(raison_sociale="Garage Technic 38")
    d = aujourd_hui - datetime.timedelta(days=45)
    ancienne = Commande.objects.create(client=garage, client_nom_recu=garage.raison_sociale, ref_client=f"GT-{d:%m%d}", date_commande=d,
                                       date_livraison=d + datetime.timedelta(days=3), adresse_livraison=garage.adresse_livraison,
                                       adresse_facturation=garage.adresse_facturation, origine="manuelle", cree_par=adv)
    for n, ref in enumerate(["15625", "469200"], 1):
        ligne = LigneCommande(commande=ancienne, numero=n, ref_recue=ref, quantite=2)
        ventes.appliquer_article(ligne, Article.objects.get(ref=ref), garage)
        ventes.controler_ligne(ligne)
        ligne.save()
    ventes.confirmer(ancienne)
    Commande.objects.filter(pk=ancienne.pk).update(confirmee_le=timezone.make_aware(datetime.datetime.combine(d, datetime.time(9, 0))))
    confirmees.append((ancienne, d))
    for k in range(10):
        client = clients[(k * 4) % len(clients)]
        d = aujourd_hui - datetime.timedelta(days=21 - k * 2)
        cmd = Commande.objects.create(
            client=client, client_nom_recu=client.raison_sociale, ref_client=f"BC-{d:%y%m}-{100 + k}",
            date_commande=d, date_livraison=d + datetime.timedelta(days=7), adresse_livraison=client.adresse_livraison,
            adresse_facturation=client.adresse_facturation, origine="manuelle", cree_par=adv,
        )
        for n, a in enumerate(rng.sample(articles, rng.randint(2, 5)), 1):
            q = a.pack_size * rng.randint(1, 3) if a.pack_size > 1 else rng.randint(1, 6)
            ligne = LigneCommande(commande=cmd, numero=n, ref_recue=a.ref, quantite=q)
            ventes.appliquer_article(ligne, a, client)
            ventes.controler_ligne(ligne)
            ligne.save()
        if k < 7:
            ventes.confirmer(cmd)
            Commande.objects.filter(pk=cmd.pk).update(confirmee_le=timezone.make_aware(datetime.datetime.combine(d, datetime.time(10, 0))))
            confirmees.append((cmd, d))
    creer_expeditions(confirmees)
    # un import Ordo du matin, avec des lignes à contrôler
    contenu = (
        "\ufeffnumero_commande_client;client;date_commande;date_livraison;ligne;reference;designation;quantite;prix_unitaire_ht\r\n"
        f"BC-2026-0457;Mécanique Rousseau SAS (fictif);{aujourd_hui:%Y-%m-%d};;1;16900;Support MBBV avec réglage fin;6;\r\n"
        f"BC-2026-0457;Mécanique Rousseau SAS (fictif);{aujourd_hui:%Y-%m-%d};;2;MR-PAC-200;Pied à coulisse 200 x 45;12;28,0250\r\n"
        f"BC-2026-0457;Mécanique Rousseau SAS (fictif);{aujourd_hui:%Y-%m-%d};;3;R17102;réglet inox 200 mm;2;\r\n"
        f"LDM-9921;Lab. Dubois Métrologie;{aujourd_hui:%Y-%m-%d};{aujourd_hui + datetime.timedelta(days=7):%Y-%m-%d};1;LDM-0412;Pied à coulisse digital grand afficheur;2;62,5600\r\n"
        f"LDM-9921;Lab. Dubois Métrologie;{aujourd_hui:%Y-%m-%d};{aujourd_hui + datetime.timedelta(days=7):%Y-%m-%d};2;LDM-0420;Pied à coulisse digital PRO;4;80,9600\r\n"
        f"LDM-9921;Lab. Dubois Métrologie;{aujourd_hui:%Y-%m-%d};{aujourd_hui + datetime.timedelta(days=7):%Y-%m-%d};3;LDM-0599;Mesure roulante 3 m;1;142,0000\r\n"
    ).encode("utf-8")
    importer(contenu, "ordo_commandes_du_matin.csv", utilisateur=adv, source="ecran")


def creer_expeditions(confirmees):
    """Historique logistique : 3 commandes expédiées, 1 partiellement (reliquat), 1 BL en préparation,
    plus un réassort et une correction de stock."""
    from expeditions import services as exp
    from stock import services as stock
    from stock.models import MouvementStock

    magasin = Utilisateur.objects.get(email="magasin@demo.test")
    with contexte_audit(utilisateur=magasin, origine="script"):
        from ventes.services import ErreurMetier
        for i, (cmd, d) in enumerate(confirmees[:6]):
            try:
                bl = exp.creer_bl(cmd, magasin)
            except ErreurMetier:
                continue  # rien de réservé
            if i == 4:  # livraison partielle : la moitié de chaque ligne (au moins une pièce sur la première)
                q = {l.id: l.quantite // 2 for l in bl.lignes.all()}
                if not any(q.values()):
                    premiere = bl.lignes.order_by("id").first()
                    q[premiere.id] = 1
                exp.modifier_quantites(bl, q)
            if i == 5:
                continue  # reste en préparation
            bl.transporteur = ["Messagerie express", "Enlèvement client", "Transporteur régional"][i % 3]
            bl.numero_suivi = f"DEMO{d:%m%d}{i:03d}"
            bl.nb_colis = 1 + i % 2
            bl.save()
            exp.expedier(bl, magasin, d + datetime.timedelta(days=2))
            MouvementStock.objects.filter(document=bl.numero).update(
                date=timezone.make_aware(datetime.datetime.combine(d + datetime.timedelta(days=2), datetime.time(15, 30))))
        stock.entree(Article.objects.get(ref="C17705"), 24, magasin, "Réassort fournisseur (démo)")
        stock.correction(Article.objects.get(ref="K80052"), 60, magasin, "Comptage : boîte abîmée retirée (démo)")


def creer_facturation():
    """Factures des BL expédiés (sauf le dernier, laissé « à facturer »), quelques règlements,
    une facture comptant en retard et un avoir de geste commercial."""
    from expeditions.models import BonLivraison
    from facturation import services as fact

    compta = Utilisateur.objects.get(email="compta@demo.test")
    aujourd_hui = timezone.localdate()
    with contexte_audit(utilisateur=compta, origine="script"):
        bls = list(BonLivraison.objects.filter(statut="expedie").select_related("commande", "commande__client").order_by("date_expedition", "id"))
        factures = []
        for bl in bls[:-1]:  # le dernier BL expédié reste « à facturer »
            f = fact.creer_facture(bl.commande.client, [bl], compta)
            factures.append(fact.valider(f, compta, min(bl.date_expedition, aujourd_hui)))
        for f in factures[1:3]:  # deux factures réglées par virement
            fact.enregistrer_reglement(f, min(f.date_facture + datetime.timedelta(days=8), aujourd_hui), f.total_ttc, "virement",
                                       f"VIR {f.client_code} {f.numero}", compta)
        if len(factures) > 3:
            a = fact.creer_avoir(factures[3], {}, "Geste commercial : retard de livraison", compta,
                                 geste=("Remise exceptionnelle pour retard de livraison", Decimal("15.00"), Decimal("20.00")))
            fact.valider(a, compta, aujourd_hui)


@transaction.atomic
def initialiser(avec_donnees=True):
    creer_parametres()
    creer_comptes()
    if not avec_donnees:
        return
    creer_jeton_demo()
    admin = Utilisateur.objects.get(email="admin@demo.test")
    adv = Utilisateur.objects.get(email="adv@demo.test")
    with contexte_audit(utilisateur=admin, origine="script"):
        creer_catalogue(admin)
        creer_clients()
    with contexte_audit(utilisateur=adv, origine="script"):
        creer_commandes(adv)
    creer_facturation()
