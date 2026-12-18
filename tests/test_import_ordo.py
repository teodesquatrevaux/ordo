"""Import Ordo : fichiers d'exemple de tests/fixtures (format Ordo exact)."""
import time
from decimal import Decimal

import pytest

from catalogue.models import Article
from core.models import JournalAudit
from imports.lecture import COLONNES
from imports.rapprochement import suggestions_articles, suggestions_clients
from imports.services import choisir_client, forcer_doublon, importer, retenir_alias, valider_commande
from tiers.models import AliasArticleClient, Client, NomAlternatifClient
from ventes import services as ventes
from ventes.models import Commande

ENTETE = ";".join(COLONNES)


def csv_ordo(*lignes, bom=True):
    texte = ENTETE + "\r\n" + "\r\n".join(lignes) + "\r\n"
    return (("\ufeff" if bom else "") + texte).encode("utf-8")


def unique_commande(lot):
    cmds = list(lot.commandes.all())
    assert len(cmds) == 1
    return cmds[0]


def par_ref(commande):
    return {l.ref_recue: l for l in commande.lignes.all()}


# --- fichier valide -------------------------------------------------------------------------------------------

def test_commande_propre(fichier, adv):
    lot = importer(fichier("01_commande_propre.csv"), "01.csv", adv)
    assert lot.statut == "a_controler"
    assert lot.erreurs == []
    cmd = unique_commande(lot)
    assert cmd.client.raison_sociale == "Atelier Martin Précision"
    assert cmd.ref_client == "260311"
    assert str(cmd.date_commande) == "2026-12-14" and str(cmd.date_livraison) == "2026-12-21"
    assert cmd.statut == "brouillon" and cmd.origine == "ordo_ecran"
    lignes = list(cmd.lignes_triees())
    assert [l.article.ref for l in lignes] == ["18003", "530200", "T13005", "C17705"]
    assert all(l.motifs == [] for l in lignes)
    # la désignation du catalogue fait foi, celle reçue d'Ordo est conservée
    assert lignes[0].designation == Article.objects.get(ref="18003").designation
    assert lignes[0].donnees_import["designation"] == "Pied à coulisse becs croisés 150 mm"
    assert cmd.totaux()["ht"] == Decimal("5") * Decimal("21.80") + 2 * Decimal("54.30") + 3 * Decimal("31.20") + 10 * Decimal("6.90")
    assert lot.duree_ms < 2000


def test_validation_confirme_et_reserve_le_stock(fichier, adv):
    lot = importer(fichier("01_commande_propre.csv"), "01.csv", adv)
    cmd = unique_commande(lot)
    stock_avant = Article.objects.get(ref="18003").stock.reserve
    valider_commande(cmd)
    cmd.refresh_from_db()
    lot.refresh_from_db()
    assert cmd.statut == "confirmee"
    assert Article.objects.get(ref="18003").stock.reserve == stock_avant + 5
    assert lot.statut == "valide"


# --- client inconnu -------------------------------------------------------------------------------------------

def test_client_inconnu_ne_bloque_pas(fichier, adv):
    lot = importer(fichier("02_client_inconnu.csv"), "02.csv", adv)
    cmd = unique_commande(lot)
    assert cmd.client is None
    assert cmd.client_nom_recu == "Ateliers Martin Precision"
    assert lot.nb_clients_inconnus == 1
    assert cmd.lignes.count() == 2
    assert cmd.a_verifier
    with pytest.raises(ventes.ErreurMetier, match="Client inconnu"):
        ventes.confirmer(cmd)
    # le client le plus proche est proposé
    assert suggestions_clients(cmd.client_nom_recu)[0].raison_sociale == "Atelier Martin Précision"


def test_choisir_client_et_retenir_le_nom(fichier, adv):
    lot = importer(fichier("02_client_inconnu.csv"), "02.csv", adv)
    cmd = unique_commande(lot)
    martin = Client.objects.get(raison_sociale="Atelier Martin Précision")
    choisir_client(cmd, martin, retenir_nom=True)
    cmd.refresh_from_db()
    assert cmd.client == martin and cmd.adresse_facturation is not None
    assert NomAlternatifClient.objects.filter(client=martin, libelle="Ateliers Martin Precision").exists()
    valider_commande(cmd)
    # le prochain import de ce nom passe tout seul
    contenu = csv_ordo("CF-88121;Ateliers Martin Precision;2026-12-18;;1;18003;Pied à coulisse;5;21,80")
    cmd2 = unique_commande(importer(contenu, "suivant.csv", adv))
    assert cmd2.client == martin


def test_creer_le_client_puis_le_choisir(fichier, adv):
    contenu = csv_ordo("X-1;Forges du Plateau Neuf;2026-12-18;;1;18003;Pied à coulisse;5;21,80")
    cmd = unique_commande(importer(contenu, "x.csv", adv))
    assert cmd.client is None and suggestions_clients(cmd.client_nom_recu) == []
    nouveau = Client.objects.create(raison_sociale="Forges du Plateau Neuf")
    choisir_client(cmd, nouveau, retenir_nom=True)
    cmd.refresh_from_db()
    assert cmd.client == nouveau
    # nom identique au nom du client : pas de nom alternatif inutile
    assert not NomAlternatifClient.objects.filter(client=nouveau).exists()


# --- référence inconnue ---------------------------------------------------------------------------------------

def test_reference_inconnue_ligne_a_verifier(fichier, adv):
    lot = importer(fichier("03_reference_inconnue.csv"), "03.csv", adv)
    cmd = unique_commande(lot)
    lignes = par_ref(cmd)
    assert len(lignes) == 4  # rien n'est perdu
    assert lignes["99999"].article is None and "ref_inconnue" in lignes["99999"].motifs
    assert lignes["99999"].a_verifier
    assert lignes["FK21200"].motifs == []
    assert lot.nb_a_verifier == 3
    # suggestions sans choix automatique
    assert suggestions_articles("15405SS")[0].ref == "15405S"
    assert suggestions_articles("46920O")[0].ref == "469200"
    assert suggestions_articles("99999") == []
    with pytest.raises(ventes.ErreurMetier, match="à vérifier"):
        ventes.confirmer(cmd)


def test_correction_avec_retenir_pour_ce_client(fichier, adv):
    lot = importer(fichier("03_reference_inconnue.csv"), "03.csv", adv)
    cmd = unique_commande(lot)
    ligne = par_ref(cmd)["15405SS"]
    ventes.appliquer_article(ligne, Article.objects.get(ref="15405S"), cmd.client)
    ventes.controler_ligne(ligne)
    ligne.save()
    assert not ligne.a_verifier
    retenir_alias(cmd, ligne)
    assert AliasArticleClient.objects.filter(client=cmd.client, ref_client="15405SS", article__ref="15405S").exists()
    contenu = csv_ordo("PI-2026-400;Petit Industrie (fictif);2026-12-18;;1;15405SS;Pied à coulisse;2;29,50")
    l2 = unique_commande(importer(contenu, "suivant.csv", adv)).lignes.get()
    assert l2.article.ref == "15405S" and l2.motifs == []


def test_alias_client_existant_et_nom_alternatif(adv):
    contenu = csv_ordo("LDM-1;Lab. Dubois Métrologie;2026-12-18;;1;LDM-0412;Pied à coulisse digital;2;62,56")
    cmd = unique_commande(importer(contenu, "dubois.csv", adv))
    assert cmd.client.raison_sociale == "Laboratoire Dubois Métrologie"
    assert cmd.lignes.get().article.ref == "460200"


# --- conditionnement ------------------------------------------------------------------------------------------

def test_conditionnement_incorrect(fichier, adv):
    cmd = unique_commande(importer(fichier("04_conditionnement.csv"), "04.csv", adv))
    lignes = par_ref(cmd)
    r = lignes["R17101"]
    assert r.quantite == 2 and "conditionnement" in r.motifs and r.a_verifier
    assert r.arrondi_conditionnement == {"quantite": 10, "lots": 1, "pack": 10}
    assert lignes["A18905"].motifs == []  # 12 = 1 boîte de 12
    assert lignes["R17006"].motifs == []  # vendu par 1
    # l'ADV peut aussi accepter la quantité telle quelle
    r.conditionnement_accepte = True
    ventes.controler_ligne(r)
    assert not r.a_verifier


# --- prix -----------------------------------------------------------------------------------------------------

def test_prix_vide_applique_le_tarif_client(fichier, adv):
    cmd = unique_commande(importer(fichier("05_prix_vide.csv"), "05.csv", adv))
    lignes = par_ref(cmd)
    l = lignes["469200"]
    assert l.prix_unitaire_ht == Decimal("36.50") and l.origine_prix == "tarif"
    assert "prix_vide" in l.motifs and l.a_verifier
    assert lignes["M2/30"].motifs == []
    # sans n° de commande client : la commande est créée quand même
    assert cmd.ref_client == "" and "aucun contrôle de doublon possible" in cmd.commentaire
    # une fois revue par l'ADV, la ligne est valide
    ventes.controler_ligne(l)
    assert l.motifs == []


def test_prix_vide_avec_remise_famille(adv):
    contenu = csv_ordo("G-1;Établissements Garnier Outillage (fictif);2026-12-18;;1;R17102;Réglet 200;10;",
                       "G-1;Établissements Garnier Outillage (fictif);2026-12-18;;2;C17705;Mesure 5 m;1;")
    cmd = unique_commande(importer(contenu, "g.csv", adv))
    lignes = par_ref(cmd)
    assert lignes["R17102"].prix_unitaire_ht == Decimal("3.12")  # 3,90 − 20 % (remise famille Réglet)
    assert lignes["C17705"].prix_unitaire_ht == Decimal("5.87")  # 6,90 − 15 % (remise globale, pas de cumul)


def test_ecart_de_prix(fichier, adv):
    cmd = unique_commande(importer(fichier("06_ecart_prix.csv"), "06.csv", adv))
    lignes = par_ref(cmd)
    l = lignes["15405"]
    assert l.prix_unitaire_ht == Decimal("32.50") and l.prix_tarif_ht == Decimal("34.20")
    assert "ecart_prix" in l.motifs
    assert not l.a_verifier  # alerte non bloquante
    assert lignes["15800"].motifs == []
    assert lignes["FK13027"].motifs == []  # 57,995 contre 58,00 : arrondi ignoré (≤ 0,01 €)


# --- quantité vide --------------------------------------------------------------------------------------------

def test_quantite_vide(fichier, adv):
    cmd = unique_commande(importer(fichier("09_quantite_vide.csv"), "09.csv", adv))
    lignes = par_ref(cmd)
    assert lignes["467200"].quantite is None and "qte_vide" in lignes["467200"].motifs
    assert lignes["15625"].motifs == []


# --- doublon --------------------------------------------------------------------------------------------------

def test_doublon_signale_et_non_recree(fichier, adv):
    lot1 = importer(fichier("01_commande_propre.csv"), "01.csv", adv)
    lot2 = importer(fichier("07_doublon.csv"), "07.csv", adv)
    assert lot2.nb_commandes == 0 and lot2.nb_doublons == 1
    assert lot2.doublons[0]["commande_existante"] == unique_commande(lot1).numero
    assert any("Fichier identique" in a for a in lot2.avertissements)  # 07 est un renvoi à l'identique de 01
    assert Commande.objects.filter(ref_client="260311").count() == 1


def test_forcer_la_creation_est_trace(fichier, adv):
    importer(fichier("01_commande_propre.csv"), "01.csv", adv)
    lot2 = importer(fichier("07_doublon.csv"), "07.csv", adv)
    cmd = forcer_doublon(lot2, 0, adv)
    assert Commande.objects.filter(ref_client="260311").count() == 2
    lot2.refresh_from_db()
    assert lot2.doublons[0]["force"] is True and lot2.nb_commandes == 1
    entree = JournalAudit.objects.filter(objet_type="Commande", objet_id=str(cmd.pk), action="action").get()
    assert "forcée" in entree.message and entree.utilisateur == adv
    with pytest.raises(ventes.ErreurMetier):
        forcer_doublon(lot2, 0, adv)


def test_meme_fichier_reimporte(fichier, adv):
    importer(fichier("08_deux_commandes.csv"), "08.csv", adv)
    lot = importer(fichier("08_deux_commandes.csv"), "08.csv", adv)
    assert lot.nb_doublons == 2 and lot.nb_commandes == 0
    assert any("Fichier identique" in a for a in lot.avertissements)


# --- plusieurs commandes, format ------------------------------------------------------------------------------

def test_deux_commandes_et_ligne_vide(fichier, adv):
    lot = importer(fichier("08_deux_commandes.csv"), "08.csv", adv)
    assert lot.nb_commandes == 2 and lot.nb_lignes == 6
    clients = sorted(c.client.raison_sociale for c in lot.commandes.all())
    assert clients == ["Menuiserie Bonnet", "Usine Delmas"]
    for c in lot.commandes.all():
        assert c.nb_a_verifier == 0, [l.motifs for l in c.lignes.all()]


def test_point_decimal_sans_bom_et_date_francaise(adv):
    contenu = csv_ordo("P-1;Petit Industrie;18/12/2026;24/12/2026;1;18003;Pied;5;21.80", bom=False)
    lot = importer(contenu, "p.csv", adv)
    cmd = unique_commande(lot)
    assert str(cmd.date_commande) == "2026-12-18"
    assert cmd.lignes.get().prix_unitaire_ht == Decimal("21.80")


def test_quantite_illisible(adv):
    contenu = csv_ordo("P-2;Petit Industrie;2026-12-18;;1;18003;Pied;deux;21,80", "P-2;Petit Industrie;2026-12-18;;2;530200;Pied;1,5;")
    lignes = list(unique_commande(importer(contenu, "p.csv", adv)).lignes_triees())
    assert "qte_invalide" in lignes[0].motifs and "qte_invalide" in lignes[1].motifs


@pytest.mark.parametrize("contenu,message", [
    (b"", "vide"),
    ("ref,client,quantite\r\nA,B,1\r\n".encode(), "Séparateur"),
    ("numero_commande_client;client;reference;quantite\r\n1;A;B;1\r\n".encode(), "manquante"),
    (("\ufeff" + ENTETE + "\r\n1;Café Été;2026-12-18;;1;18003;x;1;1\r\n").encode("latin-1", "replace"), "Encodage"),
    (("\ufeff" + ENTETE + "\r\n;;;;;;;;\r\n").encode("utf-8"), "Aucune ligne"),
    (("\ufeff" + ENTETE + "\r\n260311,Atelier Martin,2026-12-14,,1,18003,Pied,5,21.80\r\n").encode("utf-8"), "colonnes de l'en-tête"),
    (("\ufeff" + ENTETE + "\r\n260311;Atelier Martin;2026-12-14;;1;18003;Pied; 150 mm;5;21,80\r\n").encode("utf-8"), "colonnes de l'en-tête"),
])
def test_fichier_illisible_rejete(adv, contenu, message):
    lot = importer(contenu, "mauvais.csv", adv)
    assert lot.statut == "rejete"
    assert message in " ".join(lot.erreurs)
    assert lot.commandes.count() == 0


def test_import_rapide_meme_gros(adv):
    lignes = []
    refs = list(Article.objects.values_list("ref", flat=True))
    for c in range(30):
        for i in range(10):
            ref = refs[(c + i) % len(refs)] if i != 3 else "INCONNUE"
            lignes.append(f"N-{c};Usine Delmas;2026-12-18;;{i + 1};{ref};x;{i + 1};")
    debut = time.monotonic()
    lot = importer(csv_ordo(*lignes), "gros.csv", adv)
    assert time.monotonic() - debut < 2
    assert lot.nb_commandes == 30 and lot.nb_lignes == 300
