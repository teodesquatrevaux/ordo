"""Génère les fichiers d'exemple au format Ordo exact (séparateur ;, UTF-8 avec BOM, virgule décimale,
fin de ligne CRLF comme le module csv d'Ordo). Usage : python tests/generer_fixtures.py"""
import csv
from pathlib import Path

COLONNES = ["numero_commande_client", "client", "date_commande", "date_livraison", "ligne",
            "reference", "designation", "quantite", "prix_unitaire_ht"]

FICHIERS = {
    "01_commande_propre.csv": [
        ("260311", "Atelier Martin Précision (fictif)", "2026-12-14", "2026-12-21", [
            ("18003", "Pied à coulisse becs croisés 150 mm", "5", "21,8000"),
            ("530200", "Pied à coulisse expert 200 mm", "2", "54,3000"),
            ("T13005", "Equerre de précision classe II", "3", "31,2000"),
            ("C17705", "Mesure roulante HiLock 5 m", "10", "6,9000"),
        ]),
    ],
    "02_client_inconnu.csv": [
        ("CF-88120", "Ateliers Martin Precision", "2026-12-15", "", [
            ("469200", "Pied à coulisse digital 200 mm", "2", "36,5000"),
            ("15600", "Micromètre 0-25 mm", "1", "45,0000"),
        ]),
    ],
    "03_reference_inconnue.csv": [
        ("PI-2026-311", "Petit Industrie (fictif)", "2026-12-15", "", [
            ("15405SS", "Pied à coulisse 200 x 45", "2", "29,5000"),
            ("99999", "Article inconnu", "1", "10,0000"),
            ("FK21200", "Pied à coulisse PRO 200 mm", "4", "62,0000"),
            ("46920O", "Pied à coulisse digital 200", "1", "36,5000"),
        ]),
    ],
    "04_conditionnement.csv": [
        ("GO-77102", "Établissements Garnier Outillage (fictif)", "2026-12-15", "2026-12-19", [
            ("R17101", "Réglet inox 150 mm", "2", "2,4800"),
            ("A18905", "Mesure roulante LockFlex 5 m", "12", "8,3300"),
            ("R17006", "Réglet inox 1000 mm", "1", "17,6000"),
        ]),
    ],
    "05_prix_vide.csv": [
        ("", "Atelier Lefèvre (fictif)", "2026-12-16", "2026-12-23", [
            ("469200", "Pied à coulisse digital 200 mm", "4", ""),
            ("CR2032", "Piles CR2032", "20", ""),
            ("M2/30", "Comparateur grande course", "1", "72,0000"),
        ]),
    ],
    "06_ecart_prix.csv": [
        ("TV-5530", "Transports Vidal (fictif)", "2026-12-16", "2026-12-22", [
            ("15405", "Pied à coulisse réglage fin 200 mm", "8", "32,5000"),
            ("15800", "Micromètre 100-125 mm", "1", "96,0000"),
            ("FK13027", "Equerre classe I PRO", "2", "57,9950"),
        ]),
    ],
    "07_doublon.csv": [
        ("260311", "Atelier Martin Précision (fictif)", "2026-12-14", "2026-12-21", [
            ("18003", "Pied à coulisse becs croisés 150 mm", "5", "21,8000"),
            ("530200", "Pied à coulisse expert 200 mm", "2", "54,3000"),
            ("T13005", "Equerre de précision classe II", "3", "31,2000"),
            ("C17705", "Mesure roulante HiLock 5 m", "10", "6,9000"),
        ]),
    ],
    "08_deux_commandes.csv": [
        ("DEL-4471", "Usine Delmas (fictif)", "2026-12-17", "2026-12-24", [
            ("469151", "Pied à coulisse digital avec molette 150 mm", "2", "33,4700"),
            ("SR44W", "Piles SR44", "10", "0,9200"),
            ("T13004", "Equerre de précision 150 x 100", "3", "26,0000"),
        ]),
        ("F-2210", "Menuiserie Bonnet (fictif)", "2026-12-17", "", [
            ("K70013", "Crayon de charpentier", "12", "0,8500"),
            ("C17715", "Mesure G LOCK 5 m", "2", "12,4000"),
            ("1744", "Pied à coulisse à blocage instantané", "1", "39,9000"),
        ]),
    ],
    "09_quantite_vide.csv": [
        ("", "Garage Technic 38 (fictif)", "2026-12-17", "", [
            ("467200", "Pied à coulisse digital étanche", "", "112,0000"),
            ("15625", "Micromètre 25-50 mm", "2", "52,0000"),
        ]),
    ],
}


def main():
    dossier = Path(__file__).parent / "fixtures"
    dossier.mkdir(exist_ok=True)
    for nom, commandes in FICHIERS.items():
        with open(dossier / nom, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(COLONNES)
            for numero, client, date_c, date_l, lignes in commandes:
                for i, (ref, des, qte, prix) in enumerate(lignes, 1):
                    w.writerow([numero, client, date_c, date_l, i, ref, des, qte, prix])
            if nom == "08_deux_commandes.csv":
                w.writerow([""] * len(COLONNES))  # ligne entièrement vide : doit être ignorée
    print(f"{len(FICHIERS)} fichiers écrits dans {dossier}")


if __name__ == "__main__":
    main()
