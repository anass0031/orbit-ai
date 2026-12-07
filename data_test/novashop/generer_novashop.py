"""Base de test « NovaShop » (semaine 6) : les 8 tables d'une boutique en ligne marocaine, exportées en CSV.

    categories.csv        6 catégories regroupées en 3 rayons
    fournisseurs.csv      12 fournisseurs
    produits.csv          40 produits            → categories, fournisseurs
    magasins.csv          5 magasins physiques
    clients.csv           612 lignes (600 clients + 12 doublons)
    commandes.csv         4 030 lignes (4 000 commandes + 30 doublons) → clients, magasins
    lignes_commande.csv   ≈ 8 000 lignes         → commandes, produits
    paiements.csv         ≈ 3 900 paiements      → commandes

Les données contiennent volontairement des défauts réalistes (valeurs nulles, doublons, casse et espaces, dates à
deux formats, statuts mal écrits, clés orphelines, quantités invalides) pour montrer le nettoyage Bronze → Silver.
Le script écrit aussi resultats_attendus.json : les chiffres calculés ici, à comparer avec ceux de la plateforme.

Graine fixe → résultat reproductible.  Usage : python generer_novashop.py
"""
from __future__ import annotations

import csv
import json
import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

OUT = Path(__file__).parent
rng = random.Random(2026)
D0, D1 = datetime(2025, 1, 1), datetime(2026, 6, 30, 23, 59)

VILLES = {"Casablanca": 30, "Rabat": 14, "Marrakech": 12, "Tanger": 10, "Fès": 9, "Agadir": 8, "Meknès": 6, "Oujda": 5, "Kénitra": 4, "Tétouan": 2}
PRENOMS = ["Youssef", "Salma", "Omar", "Imane", "Hamza", "Khadija", "Mehdi", "Sara", "Ayoub", "Nada", "Anas", "Meryem",
           "Ilyas", "Hiba", "Amine", "Zineb", "Reda", "Fatima", "Karim", "Lina", "Adam", "Yasmine", "Othmane", "Rim"]
FEMININS = {"Salma", "Imane", "Khadija", "Sara", "Nada", "Meryem", "Hiba", "Zineb", "Fatima", "Lina", "Yasmine", "Rim"}
NOMS = ["Alaoui", "Benani", "Tazi", "El Idrissi", "Berrada", "Chraibi", "Fassi", "Lahlou", "Bennis", "Ziani", "Amrani",
        "Kettani", "Squalli", "Naciri", "Ouazzani", "Benjelloun", "Cherkaoui", "Rami", "Hajji", "Mansouri"]
CATEGORIES = [(1, "Électronique", "High-Tech"), (2, "Informatique", "High-Tech"), (3, "Mode", "Mode & Beauté"),
              (4, "Beauté", "Mode & Beauté"), (5, "Maison", "Maison & Épicerie"), (6, "Épicerie fine", "Maison & Épicerie")]
CATALOGUE = {
    1: [("Smartphone Nova X", 3490), ("Écouteurs sans fil", 549), ("Montre connectée", 1290), ("Enceinte Bluetooth", 690), ("Powerbank 20000 mAh", 249), ("Chargeur rapide", 149), ("Tablette 10 pouces", 2890)],
    2: [("PC portable 14 pouces", 6990), ("Souris sans fil", 129), ("Clavier mécanique", 590), ("Écran 27 pouces", 2290), ("Disque SSD 1 To", 790), ("Webcam HD", 349)],
    3: [("T-shirt coton", 129), ("Jean slim", 399), ("Djellaba moderne", 890), ("Sneakers", 749), ("Sac à main cuir", 590), ("Babouches cuir", 249), ("Veste légère", 690)],
    4: [("Huile d'argan 100 ml", 149), ("Savon noir", 49), ("Crème hydratante", 199), ("Parfum 50 ml", 690), ("Ghassoul", 59), ("Eau de rose", 79)],
    5: [("Tajine céramique", 189), ("Service à thé", 459), ("Coussin berbère", 159), ("Tapis 120x180", 1490), ("Bouilloire électrique", 299), ("Lampe en cuivre", 390), ("Plaid laine", 349)],
    6: [("Miel de thym 500 g", 149), ("Amlou 250 g", 89), ("Dattes Mejhoul 1 kg", 129), ("Safran 2 g", 99), ("Huile d'olive 1 L", 119), ("Thé vert 500 g", 69), ("Épices ras el hanout", 59)],
}
FOURNISSEURS = [("Atlas Distribution", "Casablanca", "Maroc"), ("Sahara Tech", "Rabat", "Maroc"), ("Shenzhen Mobile Co", "Shenzhen", "Chine"),
                ("Euro Digital", "Lyon", "France"), ("Coopérative Tifaouine", "Agadir", "Maroc"), ("Fès Artisanat", "Fès", "Maroc"),
                ("Textiles du Nord", "Tanger", "Maroc"), ("Andalus Home", "Séville", "Espagne"), ("Argan Bio", "Essaouira", "Maroc"),
                ("Souss Délices", "Taroudant", "Maroc"), ("Istanbul Moda", "Istanbul", "Turquie"), ("Marrakech Design", "Marrakech", "Maroc")]
FOURN_PAR_CAT = {1: [3, 2, 4], 2: [2, 3, 4], 3: [7, 11, 1], 4: [9, 5, 1], 5: [6, 8, 12], 6: [10, 5, 1]}
MAGASINS = [(1, "NovaShop Casablanca Maarif", "Casablanca", "boutique", "2023-03-15"), (2, "NovaShop Rabat Agdal", "Rabat", "boutique", "2023-09-01"),
            (3, "NovaShop Marrakech Gueliz", "Marrakech", "boutique", "2024-02-10"), (4, "Pop-up Tanger City Center", "Tanger", "pop-up", "2025-06-01"),
            (5, "Entrepôt Casablanca Sud", "Casablanca", "entrepot", "2022-11-20")]
STATUTS = {"livree": 78, "en_cours": 6, "annulee": 8, "retournee": 8}
STATUT_FAUTES = {"livree": ["Livrée", "LIVREE", " livree "], "annulee": ["Annulée", "ANNULEE"], "retournee": ["Retournée", "RETOURNEE"], "en_cours": ["En cours", "EN_COURS"]}
CANAUX = {"web": 50, "mobile": 35, "magasin": 15}
MOYENS = {"carte": 55, "cash_livraison": 25, "wallet": 12, "virement": 8}


def pick(w: dict):
    return rng.choices(list(w), weights=list(w.values()))[0]


def write(name: str, cols: list[str], rows: list[dict]) -> None:
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r[k]) for k in cols})


# ── catégories, fournisseurs, magasins ──
categories = [{"categorie_id": i, "nom_categorie": n, "rayon": r} for i, n, r in CATEGORIES]
fournisseurs = []
for i, (n, v, p) in enumerate(FOURNISSEURS, 1):
    fournisseurs.append({"fournisseur_id": i, "nom_fournisseur": n, "ville": v, "pays": p,
                         "email_contact": None if i in (5, 10) else f"contact@{n.lower().replace(' ', '').replace('é', 'e')}.com",
                         "delai_livraison_jours": rng.choice([2, 3, 5, 7, 15, 21]) if p != "Maroc" else rng.choice([1, 2, 3])})
magasins = [{"magasin_id": i, "nom_magasin": n, "ville": v, "type_magasin": t, "date_ouverture": d} for i, n, v, t, d in MAGASINS]

# ── produits (2 prix manquants, 1 catégorie inconnue) ──
produits, pid = [], 0
for cat, items in CATALOGUE.items():
    for nom, prix in items:
        pid += 1
        produits.append({"produit_id": pid, "sku": f"NS-{cat}{pid:03d}", "nom_produit": nom, "categorie_id": cat,
                         "fournisseur_id": rng.choice(FOURN_PAR_CAT[cat]), "prix_unitaire": float(prix),
                         "cout_achat": round(prix * rng.uniform(0.45, 0.7), 2),
                         "date_lancement": (date(2023, 1, 1) + timedelta(days=rng.randint(0, 800))).isoformat(), "actif": "true"})
produits[7]["prix_unitaire"] = None
produits[23]["prix_unitaire"] = None
produits[33]["categorie_id"] = 99  # catégorie qui n'existe pas
produits[38]["actif"] = "false"
prix = {p["produit_id"]: p["prix_unitaire"] or 0 for p in produits}

# ── clients : 600 + 12 doublons ; e-mails nuls / invalides, téléphones nuls, villes mal saisies, 2 formats de date ──
clients = []
for i in range(1, 601):
    p, n = rng.choice(PRENOMS), rng.choice(NOMS)
    ville = pick(VILLES)
    insc = date(2023, 1, 1) + timedelta(days=rng.randint(0, 900))
    clients.append({"client_id": i, "prenom": p, "nom": n, "email": f"{p.lower()}.{n.lower().replace(' ', '')}{i}@mail.ma",
                    "telephone": f"+2126{rng.randint(10000000, 99999999)}" if rng.random() > 0.2 else None,
                    "genre": "F" if p in FEMININS else "M",
                    "date_naissance": (date(1960, 1, 1) + timedelta(days=rng.randint(0, 16000))).isoformat() if rng.random() > 0.08 else None,
                    "ville": ville, "segment": rng.choices(["standard", "premium", "pro"], [72, 22, 6])[0],
                    "date_inscription": insc.isoformat()})
for c in rng.sample(clients, 15):
    c["email"] = None
for c in rng.sample([c for c in clients if c["email"]], 8):
    c["email"] = c["email"].replace("@", " at ")  # e-mail invalide
for c in rng.sample(clients, 20):
    c["ville"] = rng.choice([c["ville"].upper(), f"  {c['ville'].lower()}  ", c["ville"].lower()])
for c in rng.sample(clients, 10):
    c["ville"] = None
for c in rng.sample(clients, 25):
    d = date.fromisoformat(c["date_inscription"])
    c["date_inscription"] = d.strftime("%d/%m/%Y")  # second format de date
doublons_clients = [dict(c) for c in rng.sample(clients, 12)]
clients_bronze = clients + doublons_clients
rng.shuffle(clients_bronze)

# ── commandes : 4 000 + 30 doublons ; clients nuls / inconnus, statuts mal écrits, frais nuls ──
commandes = []
span = int((D1 - D0).total_seconds() // 60)
for i in range(1, 4001):
    # activité croissante dans le temps et pic en novembre (Black Friday) et décembre
    while True:
        d = D0 + timedelta(minutes=rng.randint(0, span))
        w = 0.6 + 0.4 * (d - D0).days / 545 + (0.7 if d.month == 11 else 0.35 if d.month == 12 else 0)
        if rng.random() < w / 1.7:
            break
    canal = pick(CANAUX)
    c = rng.choice(clients)
    statut = pick(STATUTS)
    commandes.append({"commande_id": 100000 + i, "client_id": c["client_id"], "magasin_id": rng.choice([1, 2, 3, 4]) if canal == "magasin" else None,
                      "date_commande": d.strftime("%Y-%m-%d %H:%M:%S"), "canal": canal, "statut": statut,
                      "code_promo": ("BLACKFRIDAY20" if d.month == 11 else "RAMADAN15" if d.month in (3, 4) else "BIENVENUE10") if rng.random() < 0.12 else None,
                      "ville_livraison": (c["ville"] or "Casablanca").strip().title() if canal != "magasin" else None,
                      "frais_livraison": 0.0 if canal == "magasin" else rng.choice([0.0, 25.0, 35.0, 49.0])})
for c in rng.sample(commandes, 15):
    c["client_id"] = None
for c in rng.sample([c for c in commandes if c["client_id"]], 10):
    c["client_id"] = 9000 + rng.randint(1, 99)  # client inconnu
for c in rng.sample(commandes, 40):
    c["statut_vrai"] = c["statut"]
    c["statut"] = rng.choice(STATUT_FAUTES[c["statut"]])
for c in rng.sample([c for c in commandes if c["canal"] != "magasin"], 20):
    c["frais_livraison"] = None

# ── lignes de commande : 1 à 4 produits ; quantités invalides, produits manquants, remises nulles ──
lignes, lid = [], 0
for c in commandes:
    for p in rng.sample(produits, rng.choices([1, 2, 3, 4], [55, 28, 12, 5])[0]):
        lid += 1
        promo = {"BIENVENUE10": 10, "RAMADAN15": 15, "BLACKFRIDAY20": 20}.get(c["code_promo"] or "", None)
        lignes.append({"ligne_id": lid, "commande_id": c["commande_id"], "produit_id": p["produit_id"],
                       "quantite": rng.choices([1, 2, 3, 5], [70, 20, 8, 2])[0], "prix_unitaire": p["prix_unitaire"],
                       "remise_pct": promo if promo else (rng.choice([5, 10]) if rng.random() < 0.06 else None)})
for ln in rng.sample(lignes, 20):
    ln["quantite"] = rng.choice([0, -1, -2])
for ln in rng.sample(lignes, 10):
    ln["produit_id"] = None

# ── paiements : un paiement accepté par commande non annulée, parfois un refus avant ; remboursement des retours ──
def montant_commande(cid: int) -> float:
    return sum(max(ln["quantite"], 0) * prix.get(ln["produit_id"], 0) * (1 - (ln["remise_pct"] or 0) / 100)
               for ln in lignes_par_commande[cid] if ln["produit_id"])


lignes_par_commande = defaultdict(list)
for ln in lignes:
    lignes_par_commande[ln["commande_id"]].append(ln)
paiements, pay = [], 0
for c in commandes:
    statut = c.get("statut_vrai", c["statut"])
    if statut == "annulee":
        continue
    total = round(montant_commande(c["commande_id"]) + (c["frais_livraison"] or 0), 2)
    when = datetime.strptime(c["date_commande"], "%Y-%m-%d %H:%M:%S")
    moyen = "cash_livraison" if c["canal"] != "magasin" and rng.random() < 0.25 else pick(MOYENS)
    if moyen == "carte" and rng.random() < 0.05:
        pay += 1
        paiements.append({"paiement_id": pay, "commande_id": c["commande_id"], "date_paiement": when.strftime("%Y-%m-%d %H:%M:%S"),
                          "moyen": "carte", "montant": total, "statut_paiement": "refuse"})
    pay += 1
    paid = when + timedelta(days=rng.randint(2, 6)) if moyen == "cash_livraison" else when + timedelta(minutes=rng.randint(1, 30))
    paiements.append({"paiement_id": pay, "commande_id": c["commande_id"], "date_paiement": paid.strftime("%Y-%m-%d %H:%M:%S"),
                      "moyen": moyen, "montant": total, "statut_paiement": "en_attente" if statut == "en_cours" and moyen == "cash_livraison" else "accepte"})
    if statut == "retournee":
        pay += 1
        paiements.append({"paiement_id": pay, "commande_id": c["commande_id"], "date_paiement": (paid + timedelta(days=rng.randint(5, 20))).strftime("%Y-%m-%d %H:%M:%S"),
                          "moyen": moyen, "montant": -total, "statut_paiement": "rembourse"})
for p in rng.sample(paiements, 6):
    p["montant"] = None

commandes_bronze = [{k: v for k, v in c.items() if k != "statut_vrai"} for c in commandes]
doublons_cmd = [dict(c) for c in rng.sample(commandes_bronze, 30)]
commandes_bronze += doublons_cmd
rng.shuffle(commandes_bronze)

write("categories.csv", ["categorie_id", "nom_categorie", "rayon"], categories)
write("fournisseurs.csv", ["fournisseur_id", "nom_fournisseur", "ville", "pays", "email_contact", "delai_livraison_jours"], fournisseurs)
write("produits.csv", ["produit_id", "sku", "nom_produit", "categorie_id", "fournisseur_id", "prix_unitaire", "cout_achat", "date_lancement", "actif"], produits)
write("magasins.csv", ["magasin_id", "nom_magasin", "ville", "type_magasin", "date_ouverture"], magasins)
write("clients.csv", ["client_id", "prenom", "nom", "email", "telephone", "genre", "date_naissance", "ville", "segment", "date_inscription"], clients_bronze)
write("commandes.csv", ["commande_id", "client_id", "magasin_id", "date_commande", "canal", "statut", "code_promo", "ville_livraison", "frais_livraison"], commandes_bronze)
write("lignes_commande.csv", ["ligne_id", "commande_id", "produit_id", "quantite", "prix_unitaire", "remise_pct"], lignes)
write("paiements.csv", ["paiement_id", "commande_id", "date_paiement", "moyen", "montant", "statut_paiement"], paiements)

# ── résultats attendus (mêmes règles que les pipelines Silver / Gold de l'étude de cas) ──
statut_vrai = {c["commande_id"]: c.get("statut_vrai", c["statut"]) for c in commandes}
valides = [ln for ln in lignes if ln["quantite"] > 0 and ln["produit_id"] is not None]
net = lambda ln: ln["quantite"] * (ln["prix_unitaire"] or 0) * (1 - (ln["remise_pct"] or 0) / 100)  # noqa: E731
cmd = {c["commande_id"]: c for c in commandes}
livrees = [ln for ln in valides if statut_vrai[ln["commande_id"]] == "livree"]
ca_mois = Counter()
ca_ville = Counter()
ca_cat = Counter()
cat_of = {p["produit_id"]: p["categorie_id"] for p in produits}
cat_nom = {c["categorie_id"]: c["nom_categorie"] for c in categories}
ville_client = {c["client_id"]: (c["ville"] or "").strip().title() or None for c in clients}
for ln in livrees:
    c = cmd[ln["commande_id"]]
    ca_mois[c["date_commande"][:7]] += net(ln)
    ca_ville[ville_client.get(c["client_id"]) or "Unknown"] += net(ln)
    ca_cat[cat_nom.get(cat_of[ln["produit_id"]], "Unknown")] += net(ln)
attendu = {
    "bronze": {"categories": len(categories), "fournisseurs": len(fournisseurs), "produits": len(produits), "magasins": len(magasins),
               "clients": len(clients_bronze), "commandes": len(commandes_bronze), "lignes_commande": len(lignes), "paiements": len(paiements)},
    "silver": {"clients": len(clients), "commandes": len(commandes), "lignes_commande": len(valides),
               "lignes_ecartees": {"quantite_invalide": sum(1 for ln in lignes if ln["quantite"] <= 0), "produit_manquant": sum(1 for ln in lignes if ln["produit_id"] is None and ln["quantite"] > 0)},
               "statuts": dict(Counter(statut_vrai.values())), "emails_nuls": 15, "emails_invalides": 8, "villes_nulles": 10,
               "commandes_client_nul": 15, "commandes_client_inconnu": 10, "produits_sans_prix": 2},
    "gold": {"ca_net_livre": round(sum(net(ln) for ln in livrees), 2), "commandes_livrees": len({ln["commande_id"] for ln in livrees}),
             "ca_par_mois": {k: round(v, 2) for k, v in sorted(ca_mois.items())},
             "top_villes": {k: round(v, 2) for k, v in ca_ville.most_common(5)},
             "ca_par_categorie": {k: round(v, 2) for k, v in ca_cat.most_common()}},
}
(OUT / "resultats_attendus.json").write_text(json.dumps(attendu, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(attendu["bronze"], ensure_ascii=False), "\n", json.dumps(attendu["silver"], ensure_ascii=False), "\n CA net livré :", attendu["gold"]["ca_net_livre"])
