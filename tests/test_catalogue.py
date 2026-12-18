from catalogue.models import Article
from catalogue.services import appliquer_import, preparer_import


def test_import_catalogue_cree_et_met_a_jour(base, adv):
    contenu = ("ref,designation,family,page,pack_info,pack_size,verification\r\n"
               "18003,Pied à coulisse 150 mm (nouvelle désignation),Pied à coulisse becs croisés,19,,,visuel\r\n"
               "NEW01,Nouveau réglet 500 mm,Réglet,92,par 10,10,texte\r\n"
               ",sans ref,Réglet,1,,,\r\n").encode("utf-8-sig")
    prix_avant = Article.objects.get(ref="18003").prix_vente_ht
    imp = preparer_import(contenu, "cat.csv", adv)
    assert (imp.nb_crees, imp.nb_modifies) == (1, 1)
    assert len(imp.erreurs) == 1
    assert not Article.objects.filter(ref="NEW01").exists()  # aperçu : rien n'est écrit
    appliquer_import(imp)
    new = Article.objects.get(ref="NEW01")
    assert new.pack_size == 10 and new.famille.libelle == "Réglet"
    a = Article.objects.get(ref="18003")
    assert a.designation.endswith("(nouvelle désignation)")
    assert a.prix_vente_ht == prix_avant  # l'import catalogue ne touche jamais aux prix


def test_catalogue_demo(base):
    assert Article.objects.count() == 50
    assert Article.objects.filter(actif=False).count() == 1
