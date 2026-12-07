# Base de test NovaShop (semaine 6)

Boutique en ligne marocaine fictive, janvier 2025 à juin 2026. 8 tables exportées en CSV (UTF-8, séparateur `,`).
`python generer_novashop.py` recrée les fichiers à l'identique (graine fixe) et écrit `resultats_attendus.json`,
qui contient les chiffres à retrouver dans ORBIT.

| Fichier | Lignes | Clé | Relations |
|---|---|---|---|
| `categories.csv` | 6 | `categorie_id` | |
| `fournisseurs.csv` | 12 | `fournisseur_id` | |
| `produits.csv` | 40 | `produit_id` | `categorie_id` → categories, `fournisseur_id` → fournisseurs |
| `magasins.csv` | 5 | `magasin_id` | |
| `clients.csv` | 612 | `client_id` | |
| `commandes.csv` | 4 030 | `commande_id` | `client_id` → clients, `magasin_id` → magasins (vide pour le web et le mobile) |
| `lignes_commande.csv` | 6 685 | `ligne_id` | `commande_id` → commandes, `produit_id` → produits |
| `paiements.csv` | 4 075 | `paiement_id` | `commande_id` → commandes |

Défauts introduits volontairement, à corriger en Silver :

- doublons : 12 clients, 30 commandes ;
- valeurs vides : e-mails, téléphones, villes, dates de naissance, client d'une commande, frais de livraison, produit d'une ligne, prix de 2 produits, 6 montants de paiement ;
- valeurs mal saisies : villes (casse, espaces), 8 e-mails invalides, 40 statuts mal écrits (`Livrée`, `ANNULEE`, ` livree `), dates d'inscription en deux formats (`2024-06-07` et `30/10/2023`) ;
- incohérences : 10 commandes de clients inconnus, 1 produit d'une catégorie inconnue (99), 20 quantités nulles ou négatives.

Chiffre de référence : CA net des commandes livrées (quantité × prix × (1 − remise)) = **4 063 214,00 MAD**, sur 3 125 commandes.
Le schéma relationnel (LaTeX / TikZ) est dans `schema_novashop.tex` (à inclure avec `\input`, paquets `tikz` et `shapes.multipart`).

## Étude de cas de bout en bout (`etude_de_cas/`)

Depuis la racine du dépôt `orbit-ai`, la stack Docker lancée :

```powershell
python data_test/novashop/generer_novashop.py                     # données + resultats_attendus.json
python data_test/novashop/etude_de_cas/executer_etude_de_cas.py --password <ORBIT_DEMO_PASSWORD> `
       --etapes import silver qualite gold analyse ml ia           # parcours complet dans l'API
python data_test/novashop/etude_de_cas/captures_ecrans.py --password <ORBIT_DEMO_PASSWORD> --out <dossier>
```

`executer_etude_de_cas.py` écrit les chiffres obtenus dans `etude_de_cas/resultats_plateforme.json`, à comparer avec
`resultats_attendus.json`. Les captures (16:9, thème clair) demandent Playwright (`pip install playwright httpx`, puis
`playwright install chromium`).
