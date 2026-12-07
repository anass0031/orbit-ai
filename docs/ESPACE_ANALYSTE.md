# Espace analyste — nouvelles fonctionnalités et améliorations

Ce dossier (`orbit_ai_semaine6_new_analist_features`) = `orbit_ai_semaine6_new_features` + des outils pour le rôle **Analyste**
(et les améliorations des outils existants qu'il utilise). Les data engineers et les administrateurs y ont aussi accès.

| Rôle | Nouveaux droits |
|---|---|
| Tous | voir les tableaux de bord partagés (`dashboards.read`), lire le glossaire (`glossary.read`), essayer un modèle du registre |
| Analyste, Data engineer, Admin | créer des tableaux de bord (`dashboards.write`), rapports et alertes (`reports.write`), documenter les datasets et le glossaire (`catalog.document`) |
| Analyste, Admin | noter un dataset avec un modèle (`ml.write`), AutoML |

## 1. Tableaux de bord (nouveau — menu *Dashboards*)

- Widgets : **KPI**, barres, lignes, aires, **camembert**, **nuage de points**, tableau ; largeur (2 à 12 colonnes) et hauteur.
- Source d'un widget : une requête enregistrée de SQL Studio ou du SQL (lecture seule, mêmes contrôles que SQL Studio).
- **Filtres** du tableau de bord (ex. `region`) utilisés dans les requêtes sous la forme `{{region}}` : valeurs typées, jamais
  du SQL brut.
- Chaque widget est calculé **avec les droits de la personne qui regarde** : un dataset qu'elle ne peut pas lire affiche une
  erreur, jamais les données.
- Partage (tous) ou privé, actualisation automatique, export CSV d'un widget, duplication, « Add to dashboard » depuis
  SQL Studio et depuis une réponse de l'analyste IA.

## 2. Rapports planifiés et alertes (nouveau — menu *Reports & Alerts*)

- **Rapport** : envoie une requête enregistrée ou un tableau de bord par e-mail (tableau et / ou CSV) selon une planification
  (minutes, jour, semaine, mois, cron — UTC), plus une notification dans l'application.
- **Alerte** : vérifie une condition sur une requête (`sum(revenue) < 10 000`, `rows > 0`, valeur qui change…). Une seule
  notification quand la condition devient vraie, puis une quand la situation revient à la normale.
- Historique des 30 dernières exécutions, bouton « Run now », pause. Exécuté par le même planificateur (60 s) que les pipelines.

## 3. SQL Studio — améliorations

| Amélioration | Détail |
|---|---|
| Paramètres `{{nom}}` | Une barre de saisie apparaît pour chaque paramètre ; nombre, date, vrai/faux ou texte → valeur typée. Une requête enregistrée garde ses paramètres ; l'historique garde la requête réellement exécutée |
| **Ask AI** | Écrit la requête à partir d'une question (modèle local ; il ne voit que le schéma ; requête vérifiée par la garde lecture seule, une réparation au plus) |
| **Explain** | Explique une requête en langage simple (étapes, pièges) |
| **Fix with AI** | Sur une erreur, propose une requête corrigée dans un nouvel onglet |
| Format | Mise en forme du SQL (les paramètres sont conservés) |
| Profil du résultat | Onglet *Profile* : vides, valeurs distinctes, min / max / moyenne / somme, valeurs fréquentes |
| Graphiques | + camembert, nuage de points, KPI |
| Favoris | Étoile sur les requêtes enregistrées (en tête de liste) ; liens « e-mail planifié » et « alerte » |

## 4. Exploration et documentation des datasets

- **Profile** (page du dataset) : pour chaque colonne — vides, valeurs distinctes, unicité, min / max / moyenne / médiane / écart
  type, histogramme, répartition par mois pour les dates, valeurs les plus fréquentes pour le texte.
- **Compare versions** : colonnes ajoutées / retirées / changées de type ; lignes ajoutées, retirées, **modifiées** (avec une clé,
  ex. `order_id`) et colonnes qui ont changé ; exemples de lignes.
- **Documentation** : description, **tags**, **description de chaque colonne** (unité, sens).
- **Glossaire métier** (menu *Glossary*) : termes (« Chiffre d'affaires net »), définition, synonymes, liens vers datasets /
  colonnes.
- **Recherche** du catalogue : noms, descriptions, tags, colonnes, descriptions de colonnes et termes du glossaire, avec la raison
  de chaque résultat.

## 5. Analyste IA — améliorations

- Utilise les **descriptions de colonnes, les tags et le glossaire** : une question avec « turnover » applique la définition du
  terme (affichée dans *Evidence*).
- **Questions de suivi** proposées sous la dernière réponse (un clic pour les poser).
- **👍 / 👎** avec commentaire ; carte **Reliability** (part des réponses dont tous les nombres sont vérifiés, avis, temps moyen).
- Sur chaque réponse : **Save as query**, **Add to dashboard**, **Export CSV**.

## 6. Machine Learning — améliorations

- **Validation croisée** (3, 5 ou 10 plis) : moyenne ± écart type ; avertissement si le score varie beaucoup.
- **Try** : formulaire « et si ? » qui prédit un cas saisi avec un modèle du registre (avec les probabilités en classification).
- **Score a dataset** : ajoute une colonne `prediction` à toutes les lignes d'un dataset → nouvelle version Gold.
- **AutoML** : entraîne tous les modèles de la tâche sur le même découpage et les classe (meilleur = trophée), puis comparaison.

## Tests

`tests/test_analyst_workspace.py` (tableaux de bord, paramètres SQL, assistance IA, profil, comparaison, documentation, glossaire,
contexte de l'IA, favoris) et `tests/test_analyst_reports_ml_ai.py` (rapport e-mail, alerte qui se déclenche une fois et revient,
rapport de tableau de bord, prédiction / notation / AutoML / validation croisée, suggestions, avis et statistiques de l'IA).
Voir le cahier de tests, section 14.

## Accès et fraîcheur

- L'analyste lit Silver et Gold. Un dataset Bronze lui est ouvert seulement si `allowed_roles` contient `analyst`.
- SQL Studio et les tableaux de bord affichent un avertissement quand un dataset lu dépasse `ORBIT_STALE_AFTER_HOURS`.
- SQL Studio repère les tables `fact`, `dimension` et `mart` et propose les jointures du modèle.
- L'analyste IA utilise les relations du star schema pour écrire ses jointures.
