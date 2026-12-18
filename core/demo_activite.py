"""Historique de démonstration : environ deux mois d'activité simulée jour ouvré par jour ouvré.

Chaque jour : commandes clients (saisies ou reçues d'Ordo par fichier ou API), confirmation, expéditions,
facturation des BL du jour, règlements à échéance (un client ne paie pas, un autre paie en retard), avoirs
ponctuels, réassort hebdomadaire auprès des fournisseurs et réceptions. Toutes les règles métier passent par les
services de l'application (aucune écriture directe), puis les horodatages sont recalés sur le jour simulé.

creer_etat_du_jour() prépare ensuite la situation « de ce matin » utile à la démo : import Ordo à contrôler,
BL en préparation, BL expédié à facturer, commande en retard, commande fournisseur en retard.
"""
import datetime
import random
from decimal import Decimal

from django.db.models import DateTimeField, DurationField, ExpressionWrapper, F, Max, Value
from django.utils import timezone

from catalogue.models import Article
from core.audit import contexte_audit
from core.models import JournalAudit, Utilisateur
from tiers.models import Client

MAUVAIS_PAYEUR = "Garage Technic 38"  # ne règle jamais : factures en retard
PAYEUR_LENT = "Transports Vidal"  # règle 20 jours après l'échéance


def _modeles_dates():
    from achats.models import CommandeFournisseur, Reception
    from expeditions.models import BonLivraison
    from facturation.models import Facture, Reglement
    from imports.models import LotImport
    from stock.models import MouvementStock
    from ventes.models import Commande

    # (modèle, champs, heure de base)
    return [
        (Commande, ["cree_le", "modifie_le"], 9), (LotImport, ["date"], 8), (MouvementStock, ["date"], 11),
        (BonLivraison, ["cree_le"], 13), (Facture, ["cree_le"], 17), (Reglement, ["saisi_le"], 10),
        (CommandeFournisseur, ["cree_le"], 15), (Reception, ["cree_le"], 10), (JournalAudit, ["date"], 8),
    ]


def _reperes():
    return {m: m.objects.aggregate(x=Max("id"))["x"] or 0 for m, _, _ in _modeles_dates()}


def _dater(reperes, jour):
    """Recale sur « jour » les horodatages des lignes créées depuis les repères (ordre conservé)."""
    for modele, champs, heure in _modeles_dates():
        qs = modele.objects.filter(id__gt=reperes[modele])
        if not qs.exists():
            continue
        base = timezone.make_aware(datetime.datetime.combine(jour, datetime.time(heure, 0)))
        decalage = ExpressionWrapper((F("id") - reperes[modele]) * Value(datetime.timedelta(seconds=15)), output_field=DurationField())
        valeur = ExpressionWrapper(Value(base, output_field=DateTimeField()) + decalage, output_field=DateTimeField())
        qs.update(**{c: valeur for c in champs})
    from achats.models import CommandeFournisseur
    from facturation.models import Facture
    from ventes.models import Commande
    from expeditions.models import BonLivraison
    # champs « confirmée / validée / envoyée / expédié le » : seulement ceux renseignés ce jour (heure réelle de la simulation)
    maintenant = timezone.now() - datetime.timedelta(minutes=10)
    for modele, champ, heure in [(Commande, "confirmee_le", 10), (Facture, "validee_le", 17), (CommandeFournisseur, "envoyee_le", 15),
                                 (BonLivraison, "expedie_le", 15)]:
        modele.objects.filter(**{f"{champ}__gte": maintenant}).update(
            **{champ: timezone.make_aware(datetime.datetime.combine(jour, datetime.time(heure, 0)))})


def _lignes_commande(rng, client, articles):
    n = rng.choice([1, 2, 2, 3, 3, 4])
    lignes = []
    for a in rng.sample(articles, n):
        if a.pack_size > 1:
            q = a.pack_size * rng.randint(1, 3 if client.categorie != "revendeur" else 5)
        else:
            q = rng.randint(1, 4) * (2 if client.categorie == "revendeur" else 1)
        lignes.append((a, q))
    return lignes


def _commande_manuelle(rng, client, lignes, jour, utilisateur):
    from ventes import services as ventes
    from ventes.models import Commande, LigneCommande

    cmd = Commande.objects.create(
        client=client, client_nom_recu=client.raison_sociale, ref_client=f"BC-{jour:%y%m%d}-{rng.randint(100, 999)}",
        date_commande=jour, date_livraison=jour + datetime.timedelta(days=rng.choice([3, 5, 7, 10])) if rng.random() < 0.8 else None,
        adresse_livraison=client.adresse_livraison, adresse_facturation=client.adresse_facturation, origine="manuelle", cree_par=utilisateur)
    for n, (a, q) in enumerate(lignes, 1):
        l = LigneCommande(commande=cmd, numero=n, ref_recue=a.ref, quantite=q)
        ventes.appliquer_article(l, a, client)
        ventes.controler_ligne(l)
        l.save()
    ventes.confirmer(cmd)
    return cmd


def _commande_ordo(rng, client, lignes, jour, utilisateur, source):
    """Commande reçue d'Ordo, au format d'import exact, puis validée sur l'écran de contrôle."""
    from imports.lecture import COLONNES
    from imports.services import importer, valider_commande
    from ventes.services import tarif_client

    numero = f"{client.code[-2:]}{jour:%m%d}-{rng.randint(10, 99)}"
    nom = client.raison_sociale + (" (fictif)" if rng.random() < 0.5 else "")
    livraison = (jour + datetime.timedelta(days=rng.choice([4, 7, 10]))).isoformat() if rng.random() < 0.7 else ""
    texte = ";".join(COLONNES) + "\r\n"
    for i, (a, q) in enumerate(lignes, 1):
        prix = f"{tarif_client(client, a):.4f}".replace(".", ",")
        texte += ";".join([numero, nom, jour.isoformat(), livraison, str(i), a.ref, a.designation[:60].replace(";", ","), str(q), prix]) + "\r\n"
    lot = importer(("\ufeff" + texte).encode("utf-8"), f"ordo_{jour:%Y%m%d}_{numero}.csv", utilisateur, source)
    for cmd in lot.commandes.all():
        valider_commande(cmd)
    return lot


def creer_activite(jours=60, graine=2026):
    from achats import services as achats
    from achats.models import CommandeFournisseur
    from expeditions import services as exp
    from facturation import services as fact
    from facturation.models import Facture
    from stock import services as stock
    from ventes.models import Commande
    from ventes.services import ErreurMetier

    adv = Utilisateur.objects.get(email="adv@demo.test")
    api = Utilisateur.objects.get(email="ordo-api@demo.test")
    magasin = Utilisateur.objects.get(email="magasin@demo.test")
    compta = Utilisateur.objects.get(email="compta@demo.test")
    rng = random.Random(graine)
    aujourd_hui = timezone.localdate()
    articles = list(Article.objects.filter(actif=True))
    clients = list(Client.objects.filter(actif=True))
    poids = [3 if c.categorie == "revendeur" else 2 if c.categorie == "industriel" else 1 for c in clients]
    nb_factures = 0
    from stock.models import MouvementStock
    MouvementStock.objects.filter(motif="Stock initial (démo)").update(
        date=timezone.make_aware(datetime.datetime.combine(aujourd_hui - datetime.timedelta(days=jours + 1), datetime.time(8, 0))))

    for n in range(jours, 0, -1):
        jour = aujourd_hui - datetime.timedelta(days=n)
        if jour.weekday() >= 5:
            continue
        reperes = _reperes()

        # 1. Réceptions fournisseurs arrivées ce jour
        with contexte_audit(utilisateur=magasin, origine="script"):
            for cf in CommandeFournisseur.objects.filter(statut__in=CommandeFournisseur.OUVERTS, date_prevue__lte=jour):
                partiel = rng.random() < 0.15 and cf.statut == "envoyee"
                q = {l.id: (l.reste // 2 if partiel else l.reste) for l in cf.lignes.all()}
                if any(q.values()):
                    achats.recevoir(cf, q, magasin, jour, bl_fournisseur=f"BLF-{jour:%m%d}-{cf.id}")

        # 2. Commandes du jour (saisie ou Ordo)
        for _ in range(rng.choice([1, 2, 2, 3, 3])):
            client = rng.choices(clients, weights=poids)[0]
            lignes = _lignes_commande(rng, client, articles)
            if rng.random() < 0.45:
                source = "api" if rng.random() < 0.6 else "ecran"
                with contexte_audit(utilisateur=api if source == "api" else adv, origine="script"):
                    _commande_ordo(rng, client, lignes, jour, api if source == "api" else adv, source)
            else:
                with contexte_audit(utilisateur=adv, origine="script"):
                    _commande_manuelle(rng, client, lignes, jour, adv)

        # 3. Expéditions des commandes confirmées les jours précédents
        with contexte_audit(utilisateur=magasin, origine="script"):
            a_expedier = Commande.objects.filter(statut__in=("confirmee", "partiellement_expediee"), date_commande__lt=jour).order_by("date_livraison", "id")
            for cmd in a_expedier:
                if rng.random() < 0.15:
                    continue  # préparée un autre jour
                try:
                    bl = exp.creer_bl(cmd, magasin)
                except ErreurMetier:
                    continue
                bl.transporteur = rng.choice(["Messagerie express", "Transporteur régional", "Enlèvement client", "Colis postal"])
                bl.numero_suivi = f"DEMO{jour:%m%d}{bl.id:04d}"
                bl.nb_colis = rng.randint(1, 3)
                bl.save()
                try:
                    exp.expedier(bl, magasin, jour)
                except ErreurMetier:
                    exp.annuler_bl(bl)
            # correction de stock ponctuelle (comptage tournant)
            if n % 15 == 0:
                a = rng.choice(articles)
                a.refresh_from_db()
                nouveau = max(a.stock.physique + rng.choice([-2, -1, 1, 2]), 0)
                if nouveau != a.stock.physique:
                    stock.correction(a, nouveau, magasin, "Comptage tournant (démo)")

        # 4. Facturation des BL expédiés ce jour, règlements, avoirs
        with contexte_audit(utilisateur=compta, origine="script"):
            from expeditions.models import BonLivraison
            for bl in BonLivraison.objects.filter(statut="expedie", date_expedition=jour).select_related("commande__client"):
                if not fact.lignes_bl_a_facturer(bl.commande.client).filter(bl=bl).exists():
                    continue
                f = fact.valider(fact.creer_facture(bl.commande.client, [bl], compta), compta, jour)
                nb_factures += 1
                if nb_factures % 9 == 0:  # retour ponctuel d'une pièce
                    lf = f.lignes.order_by("id").first()
                    a = fact.creer_avoir(f, {lf.id: 1}, "Retour client : pièce non conforme", compta, remise_en_stock=True)
                    fact.valider(a, compta, jour)
            for f in Facture.objects.filter(type="facture", statut="emise", date_echeance__lte=jour).select_related("client"):
                nom = f.client.raison_sociale
                if nom == MAUVAIS_PAYEUR:
                    continue
                retard = 20 if nom == PAYEUR_LENT else (int(f.numero[-2:]) % 9) - 4
                if jour >= f.date_echeance + datetime.timedelta(days=retard) and f.reste_a_payer > 0:
                    fact.enregistrer_reglement(f, jour, f.reste_a_payer, rng.choice(["virement", "virement", "virement", "cheque", "lcr"]),
                                               f"{f.client_code} {f.numero}", compta)
            # les avoirs à rembourser sont remboursés sous une semaine
            for a in Facture.objects.filter(type="avoir", statut="emise", date_facture__lte=jour - datetime.timedelta(days=5)):
                fact.enregistrer_reglement(a, jour, a.reste_a_payer, "virement", f"Remboursement {a.numero}", compta)

        # 5. Réassort hebdomadaire (lundi) à partir des propositions
        if jour.weekday() == 0:
            with contexte_audit(utilisateur=magasin, origine="script"):
                for fournisseur, props in achats.propositions().items():
                    if fournisseur is None:
                        continue
                    cf = achats.creer_depuis_propositions(fournisseur, {p["article"].id: p["quantite"] for p in props}, magasin)
                    achats.envoyer(cf, jour)

        _dater(reperes, jour)


def creer_etat_du_jour():
    """La situation de ce matin, pour la démo."""
    from achats import services as achats
    from achats.models import CommandeFournisseur
    from expeditions import services as exp
    from imports.services import importer
    from tiers.models import Fournisseur
    from ventes import services as ventes
    from ventes.models import Commande, LigneCommande
    from ventes.services import ErreurMetier

    adv = Utilisateur.objects.get(email="adv@demo.test")
    magasin = Utilisateur.objects.get(email="magasin@demo.test")
    aujourd_hui = timezone.localdate()

    with contexte_audit(utilisateur=magasin, origine="script"):
        # un BL expédié ce matin, pas encore facturé ; puis un BL en préparation
        ouvertes = list(Commande.objects.filter(statut__in=("confirmee", "partiellement_expediee")).order_by("date_livraison", "id"))
        prepares = 0
        for cmd in ouvertes:
            try:
                bl = exp.creer_bl(cmd, magasin)
            except ErreurMetier:
                continue
            if prepares == 0:
                bl.transporteur, bl.numero_suivi = "Messagerie express", f"DEMO{aujourd_hui:%m%d}0001"
                bl.save()
                try:
                    exp.expedier(bl, magasin, aujourd_hui)
                except ErreurMetier:
                    exp.annuler_bl(bl)
                    continue
            prepares += 1
            if prepares == 2:
                break
        # une commande fournisseur envoyée il y a 3 semaines et toujours pas reçue
        fournisseur = Fournisseur.objects.order_by("code").first()
        a = Article.objects.filter(fournisseur=fournisseur, actif=True).order_by("ref").first()
        cf = achats.creer_cf(fournisseur, magasin, [(a, max(a.pack_size, 1) * 5, None)])
        achats.envoyer(cf, aujourd_hui - datetime.timedelta(days=21))
        CommandeFournisseur.objects.filter(pk=cf.pk).update(date_prevue=aujourd_hui - datetime.timedelta(days=21 - fournisseur.delai_jours))

    with contexte_audit(utilisateur=adv, origine="script"):
        # une commande en retard : livraison souhaitée dépassée, stock insuffisant
        client = Client.objects.get(raison_sociale="Aéro Usinage Lormont")
        article = Article.objects.get(ref="FK73520")
        d = aujourd_hui - datetime.timedelta(days=8)
        cmd = Commande.objects.create(client=client, client_nom_recu=client.raison_sociale, ref_client="AUL-RETARD-01", date_commande=d,
                                      date_livraison=d + datetime.timedelta(days=5), adresse_livraison=client.adresse_livraison,
                                      adresse_facturation=client.adresse_facturation, origine="manuelle", cree_par=adv)
        l = LigneCommande(commande=cmd, numero=1, ref_recue=article.ref, quantite=max(article.stock.disponible, 0) + 4)
        ventes.appliquer_article(l, article, client)
        ventes.controler_ligne(l)
        l.save()
        ventes.confirmer(cmd)
        # une commande saisie ce matin, confirmée, prête à expédier
        client = Client.objects.get(raison_sociale="Chaudronnerie du Val Fleuri")
        dispo = [a for a in Article.objects.filter(actif=True).select_related("stock") if a.stock.disponible >= 10 and a.pack_size == 1][:2]
        cmd = Commande.objects.create(client=client, client_nom_recu=client.raison_sociale, ref_client="CVF-0412", date_commande=aujourd_hui,
                                      date_livraison=aujourd_hui + datetime.timedelta(days=5), adresse_livraison=client.adresse_livraison,
                                      adresse_facturation=client.adresse_facturation, origine="manuelle", cree_par=adv)
        for n, a in enumerate(dispo, 1):
            l = LigneCommande(commande=cmd, numero=n, ref_recue=a.ref, quantite=2)
            ventes.appliquer_article(l, a, client)
            ventes.controler_ligne(l)
            l.save()
        ventes.confirmer(cmd)

        # l'import Ordo de ce matin, avec des lignes à contrôler
        demain = aujourd_hui + datetime.timedelta(days=7)
        contenu = (
            "\ufeffnumero_commande_client;client;date_commande;date_livraison;ligne;reference;designation;quantite;prix_unitaire_ht\r\n"
            f"BC-2026-0457;Mécanique Rousseau SAS (fictif);{aujourd_hui:%Y-%m-%d};;1;16900;Support MBBV avec réglage fin;6;\r\n"
            f"BC-2026-0457;Mécanique Rousseau SAS (fictif);{aujourd_hui:%Y-%m-%d};;2;MR-PAC-200;Pied à coulisse 200 x 45;12;28,0250\r\n"
            f"BC-2026-0457;Mécanique Rousseau SAS (fictif);{aujourd_hui:%Y-%m-%d};;3;R17102;réglet inox 200 mm;2;\r\n"
            f"LDM-9921;Lab. Dubois Métrologie;{aujourd_hui:%Y-%m-%d};{demain:%Y-%m-%d};1;LDM-0412;Pied à coulisse digital grand afficheur;2;62,5600\r\n"
            f"LDM-9921;Lab. Dubois Métrologie;{aujourd_hui:%Y-%m-%d};{demain:%Y-%m-%d};2;LDM-0420;Pied à coulisse digital PRO;4;80,9600\r\n"
            f"LDM-9921;Lab. Dubois Métrologie;{aujourd_hui:%Y-%m-%d};{demain:%Y-%m-%d};3;LDM-0599;Mesure roulante 3 m;1;142,0000\r\n"
        ).encode("utf-8")
        importer(contenu, "ordo_commandes_du_matin.csv", utilisateur=adv, source="ecran")
