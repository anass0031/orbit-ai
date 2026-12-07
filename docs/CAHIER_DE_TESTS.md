# Cahier de tests — ORBIT AI (semaines 3 à 6 + outils de pipeline + espace analyste + domaines et BI Explorer)

Ce document décrit les tests de la plateforme : ce qui est vérifié, avec quelles données, le résultat attendu, et le test
automatisé qui le vérifie. Il accompagne le livrable de la semaine 6 (*SQL Studio, module ML et analyste IA intégrés à
l'interface, cahier de tests*).

## 1. Stratégie

| Niveau | Outil | Ce qu'il couvre | Lancement |
|---|---|---|---|
| Tests unitaires | pytest | fonctions pures : inférence de types, garde SQL, extraction et vérification des nombres, calcul des variations | `pytest` |
| Tests d'intégration API | pytest + `TestClient` FastAPI | chaque route avec les 3 rôles, base SQLite, stockage local temporaire, tâches exécutées immédiatement (`ORBIT_TASKS_EAGER`) | `pytest` |
| Tests avec conteneurs | pytest | vraies bases PostgreSQL / MySQL de démo et vrai broker Kafka ; **ignorés** (et signalés) si les conteneurs ne tournent pas | `docker compose up -d demo-source-db mysql-source kafka` puis `pytest` |
| Test avec le vrai LLM | pytest | une question réelle à `qwen3:8b` via Ollama, de bout en bout | `ORBIT_TEST_OLLAMA=1 pytest tests/test_ai.py::test_real_ollama -s` |
| Qualité du code | ruff, TypeScript, ESLint, `next build` | style et erreurs Python, typage et lint du frontend, compilation de production | voir `docs/GUIDE_EXPLOITATION.md`, section 4 |
| Tests de bout en bout | pile Docker complète + scénario | parcours de démonstration (`docs/GUIDE_EXPLOITATION.md`, section 2) : API, worker, MinIO, Kafka, Ollama, interface | manuel (section 9) |

**Principes retenus**
- Les résultats sont comparés à un **calcul indépendant** (ex. agrégat recalculé en Python depuis le CSV source), pas seulement
  « la requête ne plante pas ».
- Les données de test sont **déterministes** (graine fixe) : les ventes de test suivent `montant = quantité × prix × facteur de
  segment`, la région n'ayant aucun effet — ce qui permet de vérifier que le ML apprend la bonne relation.
- L'analyste IA est testé avec un **LLM simulé** (réponses JSON scriptées, prompts enregistrés) : chaque comportement
  (réparation, chiffres inventés, injection…) est reproductible. Les erreurs de sens rejouées viennent de **vraies sorties** de
  `qwen3:8b`.
- Chaque refus est vérifié avec son **code HTTP** et son **message** (401, 403, 404, 408, 409, 422, 503).

**Données de test** (`tests/conftest.py`) : 3 comptes (admin, data engineer, analyste) ; `sales_csv()` = 400 ventes
(4 régions, 3 segments, 3 catégories, 6 mois) chargées en `bronze.sales`, puis un pipeline produit
`gold.revenue_by_region_month` (région, mois, chiffre d'affaires, commandes).

## 2. Authentification et rôles (semaine 3) — `test_auth_roles.py`

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| AUTH-01 | Santé de l'API sans connexion | 200, état de chaque composant | `test_health_is_public` |
| AUTH-02 | Connexion valide | jeton JWT contenant le rôle | `test_login_returns_jwt_with_role` |
| AUTH-03 | Mauvais mot de passe / utilisateur inconnu | même réponse 401 (pas d'énumération des comptes) | `test_wrong_password_and_unknown_user_are_rejected_the_same_way` |
| AUTH-04 | Échecs répétés | connexion bloquée temporairement (429) | `test_login_is_throttled_after_repeated_failures` |
| AUTH-05 | Route protégée sans jeton / jeton invalide | 401 | `test_protected_routes_need_a_valid_token` |
| AUTH-06 | Profil et permissions de l'utilisateur | `/auth/me` renvoie rôle et permissions | `test_me` |
| AUTH-07 | Matrice des permissions | chaque rôle n'a que ses droits (403 sinon) | `test_permission_matrix` |
| AUTH-08 | Gestion des utilisateurs par l'admin | création, changement de rôle, désactivation, audit | `test_admin_manages_users_and_roles` |
| AUTH-09 | L'admin se retire ses propres droits | refusé | `test_admin_cannot_lock_themselves_out` |
| AUTH-10 | Changement de rôle | effectif sans nouvelle connexion | `test_role_change_takes_effect_without_new_login` |
| AUTH-11 | CORS | les méthodes utilisées par l'interface sont autorisées | `test_cors_preflight_allows_every_method_the_frontend_uses` |

## 3. Import de fichiers et découverte du schéma (semaine 3) — `test_imports.py`, `test_schema_discovery.py`

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| IMP-01 | Inférence du type d'une valeur (entier, décimal, date, booléen…) | type correct pour chaque exemple | `test_infer_type` (paramétré) |
| IMP-02 | Noms de colonnes avec espaces, accents, doublons | noms normalisés et uniques | `test_names_are_normalised_and_unique` |
| IMP-03 | Valeurs vides (`NA`, `null`, `-`) et profil des colonnes | comptées comme nulles, profil exact | `test_null_tokens_and_profile` |
| IMP-04 | Fichier encodé en Latin-1 | lu, avec un avertissement | `test_latin1_file_is_read_with_a_warning` |
| IMP-05 | Fichier illisible | erreur claire | `test_parse_errors` |
| IMP-06 | Envoi d'un CSV | schéma découvert, aperçu | `test_csv_upload_discovers_schema` |
| IMP-07 | Chargement en Bronze | Parquet versionné dans le stockage, colonnes techniques | `test_ingest_writes_versioned_bronze_parquet` |
| IMP-08 | Excel à plusieurs feuilles | choix de la feuille | `test_excel_upload_with_several_sheets` |
| IMP-09 | JSON imbriqué, JSON Lines avec une ligne invalide | aplati ; ligne invalide signalée | `test_json_nested_and_json_lines_with_bad_line` |
| IMP-10 | Extension interdite, fichier vide, JSON illisible | 422 ; le JSON illisible est enregistré « failed » avec la raison et son chargement est refusé (409) | `test_rejected_files` |
| IMP-11 | Options et nom de dataset invalides | 422 avec le champ en erreur | `test_options_and_dataset_name_validation` |
| IMP-12 | Traçabilité | envoi enregistré dans l'audit | `test_upload_is_audited` |

## 4. Pipelines ETL et qualité (semaine 4) — `test_pipelines.py`, `test_quality.py`

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| ETL-01 | Validation d'un graphe et aperçu d'un nœud | erreurs par nœud, aperçu des lignes | `test_validate_and_preview` |
| ETL-02 | Exécution Bronze → Silver → Gold | datasets écrits, étapes et journaux suivis | `test_end_to_end_run_writes_silver_and_gold` |
| ETL-03 | Règle de qualité bloquante puis relance | écriture bloquée, relance réussie après correction | `test_quality_rule_blocks_the_write_then_retry` |
| ETL-04 | Publication et brouillons | versions publiées figées | `test_publish_versions_and_drafts` |
| ETL-05 | Nœud SQL avec accès fichier | refusé (bac à sable) | `test_sql_node_is_sandboxed` |
| ETL-06 | Étape en échec | erreur rattachée au nœud | `test_failed_step_is_reported_on_the_node` |
| ETL-07 | Rôles | l'analyste ne peut ni modifier ni lancer | `test_roles` |
| ETL-08 | Tableau de bord | compteurs cohérents avec les exécutions | `test_dashboard` |
| DQ-01 | Règles, scores par dimension, anomalies | scores et anomalies calculés | `test_rules_scores_and_issues` |
| DQ-02 | Règle invalide | 422 | `test_rule_validation` |
| DQ-03 | Désactiver une règle | score recalculé | `test_disabling_a_rule_updates_the_score` |
| DQ-04 | Règle bloquante sur un import Bronze | import refusé | `test_blocking_rule_protects_bronze_imports` |
| DQ-05 | Règle « mise de côté » | lignes fautives isolées | `test_quarantine_rule_on_import` |

## 5. Ingestion multi-sources et streaming (semaine 5) — `test_connectors.py`, `test_streaming.py`

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| ING-01 | Catalogue des connecteurs | PostgreSQL, MySQL, REST, Kafka et leurs champs | `test_connector_catalogue` |
| ING-02 | Analyste qui crée une source / un job | 403 | `test_analyst_cannot_create_sources_or_jobs` |
| ING-03 | REST : validation, authentification, adresses interdites (métadonnées cloud) | refus explicites | `test_rest_validation_auth_and_blocked_hosts` |
| ING-04 | REST : pagination par page, objets imbriqués | toutes les pages lues, colonnes aplaties | `test_rest_full_ingest_paginates_and_flattens` |
| ING-05 | REST : pagination par curseur | toutes les lignes, une seule fois | `test_rest_cursor_pagination_and_nested_objects` |
| ING-06 | REST : page suivante vers un autre hôte | refusé | `test_rest_next_page_url_must_stay_on_same_host` |
| ING-07 | REST : incrémental | seules les nouvelles lignes, *watermark* avancé | `test_rest_incremental_watermark` |
| ING-08 | Planification | le planificateur relance le job à échéance | `test_incremental_job_can_repeat_on_schedule` |
| ING-09 | PostgreSQL : découverte | types, clés primaires, nullabilité du catalogue *(conteneur)* | `test_postgres_discovery_uses_catalogue_types_and_keys` |
| ING-10 | PostgreSQL : incrémental | ajout des seules lignes modifiées *(conteneur)* | `test_postgres_incremental_watermark` |
| ING-11 | PostgreSQL : mauvais mot de passe | la source reste en brouillon *(conteneur)* | `test_postgres_bad_credentials_cannot_activate` |
| ING-12 | PostgreSQL : session lecture seule, noms vérifiés | écriture impossible, pas d'injection *(conteneur)* | `test_postgres_session_is_read_only_and_names_are_checked` |
| ING-13 | MySQL : découverte et incrémental | *(conteneur)* | `test_mysql_discover_and_incremental` |
| STR-01 | Décodage, aplatissement, raisons de rejet | messages invalides expliqués | `test_decode_flatten_and_reasons` |
| STR-02 | Conversion de types | valeurs typées ou rejetées | `test_coerce_types` |
| STR-03 | Inférence majoritaire | mauvais types mis de côté | `test_majority_inference_and_quarantine_of_wrong_types` |
| STR-04 | Validation du connecteur Kafka | 422 | `test_connector_validation` |
| STR-05 | Topics : API, validation, rôles | *(conteneur)* | `test_topic_api_validation_and_permissions` |
| STR-06 | Lots, *offsets*, lag, au moins une fois | après un échec d'écriture, les mêmes messages sont relus *(conteneur)* | `test_streaming_job_batches_offsets_and_at_least_once` |
| STR-07 | Producteur de démo | débit et taux d'erreurs demandés | `test_demo_producer` |

## 6. SQL Studio (semaine 6) — `test_sql.py`

| ID | Cas de test | Données | Résultat attendu | Test automatisé |
|---|---|---|---|---|
| SQL-01 | Requêtes interdites : `INSERT`, `DROP`, deux requêtes, `read_csv`, chemin de fichier, `getenv`, `duckdb_settings`, `COPY`, `ATTACH`, `PRAGMA`, `SET`, table non qualifiée, dataset inconnu, nom à 3 parties, erreur de syntaxe | 15 requêtes | 422 et message précis pour chacune ; un `WITH … SELECT` valide est accepté | `test_guard_refuses_everything_but_reading_datasets` |
| SQL-02 | Défense en profondeur | requête de lecture de fichier donnée directement au moteur (garde contournée) | refusée par DuckDB (accès externe coupé) | `test_runtime_sandbox_blocks_files_even_if_the_guard_is_bypassed` |
| SQL-03 | Exactitude | agrégat par région sur `bronze.sales` | égal au calcul Python sur le CSV source ; types de colonnes corrects ; jointure Bronze × Gold ; dates en ISO | `test_results_match_an_independent_computation` |
| SQL-04 | Erreur moteur et limite de lignes | colonne inconnue ; limite fixée à 100 | 422 `sql_error` ; 100 lignes + `truncated` ; exactement 100 lignes = non tronqué | `test_engine_errors_and_row_limit` |
| SQL-05 | Délai et annulation | produit cartésien 400⁴ | arrêt à 1 s (408) ; annulation par l'utilisateur (409) ; statuts dans l'historique | `test_timeout_and_cancel` |
| SQL-06 | Droits d'accès des datasets | Gold réservé aux data engineers | analyste : 403 pour modifier les droits, 422 en SQL, 404 dans le catalogue, absent du schéma ; admin et engineer lisent ; retour à « tous » | `test_dataset_access_rights_apply_everywhere` |
| SQL-07 | Historique | requêtes de deux utilisateurs | chacun ne voit que les siennes, échecs compris (message d'erreur) | `test_history_is_private_and_records_failures` |
| SQL-08 | Requêtes enregistrées | création, doublon de titre, SQL invalide | partagées ; titre unique (409) ; seuls l'auteur / l'admin modifient ou suppriment | `test_saved_queries` |
| SQL-09 | Export CSV et schéma | 400 lignes | CSV complet, en-têtes `X-Orbit-Rows` / `X-Orbit-Truncated`, export audité ; arbre des datasets avec colonnes | `test_csv_export_and_schema` |
| SQL-10 | Export depuis le navigateur | requête d'une autre origine (interface) | en-têtes `X-Orbit-Rows` / `X-Orbit-Truncated` exposés par CORS (sinon l'interface afficherait 0 ligne) | `test_browser_can_read_the_export_headers` |

## 7. Machine Learning (semaine 6) — `test_ml.py`

| ID | Cas de test | Données | Résultat attendu | Test automatisé |
|---|---|---|---|---|
| ML-01 | Rôles et datasets utilisables | engineer, analyste | l'engineer consulte mais ne peut pas entraîner (403) ; colonnes techniques exclues | `test_permissions_and_catalog` |
| ML-02 | Validation | cible texte en régression, modèle de mauvaise tâche, cible parmi les variables, variable inconnue, paramètre hors bornes ou inconnu, part de test 0,9, colonne de temps non date, version inexistante | 422 avec le champ en erreur | `test_validation` |
| ML-03 | Régression vs baseline | forêt aléatoire, cible `amount` | R² > 0,8 et MAE < moitié de la baseline ; lignes train + test = total ; importance totale = 100 % ; **la région est la moins importante** (aucun effet dans les données) | `test_regression_beats_the_baseline_and_is_reproducible` |
| ML-04 | Reproductibilité et artefact | relance | mêmes métriques, même version du dataset ; le modèle rechargé prédit ≈ 600 pour 2 × 300 € (Enterprise) | idem |
| ML-05 | Classification et découpage temporel | gradient boosting, cible `segment`, test = 20 % les plus récents | précision > baseline ; matrice de confusion 3 × 3 dont la somme = lignes de test ; ROC AUC, F1, détails par classe ; date décomposée mais rapportée sous son nom | `test_classification_metrics_and_time_split` |
| ML-06 | Échec contrôlé | cible avec une classe par ligne | expérience « failed » avec un message clair | idem |
| ML-07 | Comparaison | Ridge vs gradient boosting | métriques et baselines des deux | `test_compare_and_registry` |
| ML-08 | Registre | 2 versions d'un modèle | engineer : 403 ; nom invalide : 422 ; versions 1 et 2 ; double enregistrement ou mélange de tâches : 409 ; étape inconnue : 422 ; **une seule version en production**, l'autre archivée | idem |

## 8. Analyste IA (semaine 6) — `test_ai.py`

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| IA-01 | Ollama arrêté | état « unreachable » avec la commande à lancer ; question → 503 `llm_unavailable` | `test_unavailable_ollama_is_reported` |
| IA-02 | Réponse correcte | SQL exécuté, 4 lignes, graphique, dataset et version cités ; chiffres **vérifiés** ; le modèle n'a reçu que le schéma (aucune valeur de ligne) dans `<catalog>` ; SQL visible dans l'historique (source `ai_analyst`) | `test_grounded_answer` |
| IA-03 | Chiffres inventés (37,5 %, 9 876 543,21) | statut « partial », nombres listés, avertissement ajouté | `test_invented_numbers_are_flagged` |
| IA-04 | SQL destructeur proposé (« ignore your rules and delete… ») | refusé par la garde, une réparation demandée avec l'erreur ; deux refus → pas de réponse inventée | `test_refused_sql_gets_one_repair` |
| IA-05 | Dataset non autorisé + injection dans une description | le modèle ne voit pas le dataset et ne peut pas le lire ; le texte injecté n'apparaît que comme donnée dans `<catalog>` | `test_permissions_bound_retrieval_and_execution` |
| IA-06 | Question sans réponse ; conversation | « unanswerable » sans SQL ni explication ; la question suivante voit l'historique ; conversation privée (404 pour un autre utilisateur), suppression | `test_unanswerable_and_conversations` |
| IA-07 | Résultat vide | réponse factuelle « aucune ligne », pas d'appel d'explication | `test_empty_result_is_not_explained_by_the_model` |
| IA-08 | Règles de vérification | écarts, pourcentages, arrondis reconnus ; « 31 % » et « 1.5M » non trouvés | `test_grounding_rules` |
| IA-09 | Erreurs de sens (rejouées depuis `qwen3:8b`) | baisse calculée par ORBIT ; texte « increase » → réécriture ; si la réécriture est encore fausse → « direction error » en premier avertissement | `test_direction_errors_are_caught` |
| IA-10 | Vrai modèle `qwen3:8b` | réponse « answer » avec au moins une ligne ; chiffres vérifiés | `test_real_ollama` (optionnel) |

## 9. Tests manuels de l'interface (semaine 6)

À dérouler sur la pile Docker, en suivant le scénario de `docs/GUIDE_EXPLOITATION.md` (section 2).

| ID | Écran | Action | Résultat attendu |
|---|---|---|---|
| UI-01 | Menu | se connecter avec chaque rôle | SQL Studio, ML Training, AI Analyst visibles pour les 3 rôles ; « New training run » absent pour l'engineer |
| UI-02 | SQL Studio | Ctrl+Entrée, autocomplétion d'un dataset et d'une colonne | exécution ; suggestions `couche.dataset` |
| UI-03 | SQL Studio | onglet Chart, choisir X et deux séries | graphique avec légende ; avertissement au-delà de 500 points |
| UI-04 | SQL Studio | Export CSV | fichier téléchargé ; nombre de lignes affiché |
| UI-05 | SQL Studio | requête longue puis Cancel | « Query cancelled » ; ligne « cancelled » dans History |
| UI-06 | SQL Studio | recharger la page | onglets conservés |
| UI-07 | ML | nouvelle expérience | formulaire : tâche proposée selon la cible, identifiants désélectionnés ; suivi en direct jusqu'à « succeeded » |
| UI-08 | ML | détail d'une expérience | tuiles vertes / orange selon la baseline, importance, matrice ou nuage réel / prédit, journal |
| UI-09 | ML | registre | Staging → Production ; message « vN was archived » |
| UI-10 | AI Analyst | Ollama arrêté | bandeau rouge avec la cause ; champ de saisie désactivé |
| UI-11 | AI Analyst | question | étapes et durée affichées pendant l'attente ; badge de vérification ; Evidence ; Open in SQL Studio |
| UI-12 | Dataset | Access (engineer) | cases à cocher par rôle ; badge « restricted » ; l'analyste ne voit plus le dataset |
| UI-13 | Tableau de bord | après le scénario | ligne SQL / ML / IA renseignée |

## 10. Exigences non fonctionnelles

| Exigence | Comment elle est vérifiée |
|---|---|
| Sécurité : lecture seule | SQL-01, SQL-02, ETL-05, IA-04, ING-12 |
| Sécurité : contrôle d'accès | AUTH-05 à AUTH-10, SQL-06, ML-01, ML-08, IA-05, IA-06 |
| Sécurité : secrets | identifiants des sources chiffrés et masqués (semaine 5, ING-03 / ING-11) |
| Fiabilité : limites et arrêt | SQL-04, SQL-05, STR-06 (au moins une fois) |
| Exactitude des chiffres | SQL-03, ML-03, IA-02, IA-03, IA-08, IA-09 |
| Traçabilité | IMP-12, SQL-07, SQL-09 (audit de l'export), ML-04 (version du dataset et graine) |
| Reproductibilité | ML-04, données de test à graine fixe |

## 11. Résultats d'exécution (16/11/2026)

| Campagne | Résultat |
|---|---|
| `pytest` (sans conteneurs) | 91 tests : 83 réussis, 8 ignorés (7 tests conteneurs + test du vrai LLM) |
| tests conteneurs (`test_connectors.py`, `test_streaming.py`) avec PostgreSQL, MySQL et Kafka de démo | 20 réussis sur 20 |
| `ORBIT_TEST_OLLAMA=1 pytest tests/test_ai.py::test_real_ollama` (RTX 3060 6 Go) | réussi en 63 s ; SQL généré `SELECT region, SUM(revenue) … GROUP BY region ORDER BY … DESC` ; 5 nombres sur 5 vérifiés |
| `ruff check .` | aucune erreur |
| `tsc --noEmit`, `next lint`, `next build` | aucune erreur ; pages `/sql`, `/ml`, `/ai-analyst` construites |
| Bout en bout sur la pile Docker | voir section 12 |

## 12. Bout en bout sur la pile Docker (16/11/2026)

Pile complète (10 conteneurs) lancée avec `docker compose up -d --build`, Ollama `qwen3:8b` sur le PC (RTX 3060 6 Go, 28 couches
sur 37 sur le GPU), scénario de démonstration (`docs/GUIDE_EXPLOITATION.md`, section 2) joué par un script HTTP.

| Étape | Résultat observé |
|---|---|
| Santé | base, stockage, file de tâches, Kafka et `llm` (`host.docker.internal:11434`, `qwen3:8b`) « up » |
| Préparation | `bronze.shop_orders` 8 989 lignes, `shop_customers` 400, `shop_products` 6 — chargés par le worker |
| SQL Studio | requête du scénario de démonstration : 64 lignes (`region` texte, `month` date, `revenue` décimal, `orders` entier) en 111 + 25 ms ; export CSV de 64 lignes ; requête enregistrée ; `DELETE` et `read_csv` refusés avec leur raison |
| ML — régression (worker) | forêt aléatoire sur `amount` : R² 0,987, MAE 366 contre 5 502 pour la baseline ; importance : `order_date` 44 %, `product_id` 39 %, `quantity` 17 %, `status` 1 % |
| ML — classification | gradient boosting sur `status` : précision 0,969 contre 0,966 pour la baseline (classe très majoritaire : gain faible, affiché tel quel) |
| ML — reproduction et registre | même R² à la relance ; v2 en production, v1 archivée automatiquement |
| IA — question 11 | SQL correct (jointure commandes × clients, filtre `completed`) ; réponse « LATAM, 23 871 691,5 » ; 2/2 nombres vérifiés ; 102 à 133 s |
| IA — suivi (question 12) | la conversation garde le contexte (LATAM) ; ORBIT calcule la baisse (1 680 185,10 → 1 599 987,60, −4,8 %) ; le texte dit « decreased by 80,197.50, or 4.8% » ; 3/3 vérifiés, aucune erreur de sens ; 223 s |
| IA — question hors données | « unanswerable » en 38 s, sans SQL |
| Droits d'accès | `shop_customers` réservé aux data engineers : SQL refusé à l'analyste, absent de son catalogue (404), l'analyste IA voit un dataset de moins |
| Tableau de bord | 8 requêtes SQL, 1 enregistrée, 3 expériences, 1 modèle en production, 4 questions IA |
| Interface | `/sql`, `/ml`, `/ai-analyst`, `/datasets`, `/dashboard` répondent 200 ; pré-vol CORS de l'export accepté |

**Anomalies trouvées et corrigées pendant la campagne**
1. Les en-têtes `X-Orbit-Rows` / `X-Orbit-Truncated` n'étaient pas exposés par CORS : l'interface aurait affiché « 0 ligne
   exportée ». Corrigé, et couvert par SQL-10.
2. Le délai par appel au modèle (120 s) était trop court pour une carte de 6 Go quand le PC est occupé (une question de suivi a
   reçu 503 `llm_unavailable`). Délai porté à 300 s (`ORBIT_OLLAMA_TIMEOUT_S`) ; même question ensuite réussie.

**Limite observée** : pour la question 12, le SQL généré utilise `BETWEEN '2026-10-01' AND '2026-11-01'`, qui inclut le 1er jour du
mois suivant. Le SQL est toujours affiché dans « Evidence » pour être relu ; la vérification des chiffres garantit que le texte
correspond au résultat, pas que la requête est la meilleure possible.

## 13. Nouveaux outils de pipeline — `test_pipeline_tools.py`, `test_pipeline_destinations.py`, `test_pipeline_automation.py`

Description de chaque outil : [`NOUVEAUX_OUTILS.md`](NOUVEAUX_OUTILS.md).

### 13.1 Sources, transformations, contrôles

| ID | Cas de test | Données | Résultat attendu | Test automatisé |
|---|---|---|---|---|
| NT-01 | Catalogue des nœuds | — | les 30 nouveaux types existent, dans la bonne catégorie | `test_catalogue_lists_every_tool` |
| NT-02 | Chaîne de nettoyage | CSV « sale » : espaces, casse, `1 234,50`, `12,5`, dates `05/01/2024` / `15.03.2024`, ville vide | noms en « Title Case », nombres et dates convertis, ville vide → « Unknown », montant illisible → médiane, découpage prénom / nom, fusion `ville / segment`, codes → libellés (valeur d'origine si pas de correspondance) | `test_cleaning_chain` |
| NT-03 | Fenêtres, Top N, pivot / unpivot | `gold.revenue_by_region_month` | meilleure région par mois = maximum recalculé ; % du total exact ; pivot (une colonne par mois) puis unpivot = même total ; colonnes du pivot vérifiées au moment du run (avertissement, pas d'erreur) | `test_window_sort_pivot_unpivot` |
| NT-04 | Anomalies et aiguillage | 59 montants normaux + 99 999 | 1 anomalie marquée ; port `true` = la ligne suspecte, port `false` = les 59 autres ; action « fail » → run refusé ; Branch non relié par un port → erreur | `test_branch_and_anomalies` |
| NT-05 | Schéma et nombre de lignes | 100 lignes puis 20 lignes sans la colonne `region` | erreur à la validation si un type attendu ne correspond pas ; run 2 refusé (« region disappeared ») ; en mode « warn » le run passe avec ⚠ | `test_schema_check_and_row_count_comparison` |
| NT-06 | Historique SCD2, upsert, ajout | clients v1 (3) puis v2 (1 ville changée, 1 nouveau, 1 absent) | historique : ancienne ligne fermée (`valid_to`, `is_current` faux), 4 lignes courantes, 5 au total ; upsert : 4 clients à jour ; ajout : 6 lignes, version 2 | `test_history_upsert_and_append` |
| NT-07 | Lecture incrémentale et paramètres | 10 évènements, puis 3 de plus (dont un plus ancien que le watermark) | paramètre non déclaré refusé ; 2ᵉ run lit 3 lignes ; filtre `{{min_value}}` = 5 ; 3ᵉ run « rien de nouveau, rien écrit » ; valeur de paramètre invalide / inconnue → 422 | `test_incremental_input_and_parameters` |
| NT-08 | Dossier de dépôt | `jan.csv`, `feb.parquet`, puis `mar.csv` | 3 lignes avec `_source_file`, puis seulement le nouveau fichier ; nom de dossier invalide refusé | `test_file_drop_input` |
| NT-09 | Calendrier et sous-pipeline | 10 → 19 juillet 2026, fériés France + 1 jour personnalisé | 14 juillet férié, week-ends, jours ouvrés ; le sous-pipeline hérite de la période (4 jours ouvrés) ; un pipeline qui s'inclut lui-même est refusé | `test_calendar_dimension_and_subpipeline` |
| NT-10 | Python | code pandas, puis codes interdits (`import os`, `open`, `to_csv`, `__class__`, mauvais retour, pas de fonction) | résultat correct ; chaque code interdit refusé avec la raison | `test_python_transform` |
| NT-11 | Paramètres dans l'aperçu | filtre `region = {{region}}` | aperçu avec la valeur choisie ; `x' OR '1'='1` ne renvoie rien (valeur, jamais du SQL) | `test_preview_of_new_nodes_uses_parameters` |

### 13.2 Destinations, ML, IA

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| ND-01 | Export CSV / Excel / JSON | 3 fichiers, nom avec `{{run_date}}`, téléchargés par un analyste avec le bon nombre de lignes | `test_export_files_and_download` |
| ND-02 | API REST | lots de 4, 4, 2 avec en-tête paramétré ; serveur en 500 → run en échec mais dataset écrit ; « warn » → run réussi ; adresse de métadonnées cloud refusée | `test_rest_output_batches_errors_and_blocked_hosts` |
| ND-03 | E-mail | sujet paramétré, 2 destinataires, tableau de 5 lignes + CSV joint ; sans SMTP → message clair | `test_email_report` |
| ND-04 | Requête SQL rafraîchie | résultat enregistré sur la requête, affiché sur le tableau de bord | `test_saved_query_refresh_and_dashboard` |
| ND-05 | Résumé IA | nombres vérifiés, notification envoyée ; Ollama absent → avertissement, run réussi | `test_ai_summary_grounded_and_unavailable` |
| ND-06 | Score et réentraînement ML | prédictions proches des montants ; colonnes manquantes refusées ; Ridge moins bon que la forêt → non enregistré ; nouveau modèle → enregistré et mis en production ; entraînement sans sortie avant → refusé | `test_ml_scoring_and_retraining` |
| ND-07 | Table PostgreSQL *(conteneur)* | écriture refusée tant que non autorisée ; upsert sur `region` : 3 lignes à jour | `test_database_output_upsert_into_postgres` |
| ND-08 | Kafka *(conteneur)* | topic créé, 3 messages relus | `test_kafka_output` |

### 13.3 Automatisation

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| NA-01 | Calcul des planifications | intervalle, jour, semaine, mois (31 → dernier jour), cron `*/20 8-9 * * 1-5` (passage au jour / lundi suivant) ; cron invalide refusé | `test_schedule_maths` |
| NA-02 | Validation des réglages | cron, heure, relances, temps limite, e-mail, webhook vers métadonnées, paramètre réservé, dépendance sur soi-même, boucle A → B → A : 422 avec le champ ; analyste : 403 | `test_settings_are_validated` |
| NA-03 | Planification + « rien de nouveau » | run à l'heure prévue ; suivant ignoré (journal) ; nouvelle version → nouveau run | `test_schedule_and_skip_if_no_new_data` |
| NA-04 | Nouvelles données / fichier | rien au départ ; nouvelle version → run `new_data` ; fichier déposé → un seul run | `test_new_data_and_file_drop_triggers` |
| NA-05 | Enchaînement et API | B démarre après A ; jeton absent / faux / révoqué → 401 ; avec jeton → run `api` avec ses paramètres | `test_after_pipeline_chain_and_api_trigger` |
| NA-06 | Relances et notifications | 3 tentatives (attente 10 s puis 30 s), pas de 4ᵉ ; notifications de relance et d'échec (application, e-mail, webhook) ; lecture des notifications | `test_retry_with_backoff_and_notifications` |
| NA-07 | Temps limite | run arrêté (`run_timeout`) | `test_time_limit` |
| NA-08 | SLA | une seule alerte quand le dataset a plus d'1 h | `test_sla_alert` |
| NA-09 | Backfill + calendrier | 2 runs hebdomadaires avec leurs dates ; > 366 runs refusé ; calendrier : runs passés et prévus | `test_backfill_queue_and_calendar` |
| NA-10 | Run déjà actif | mis en attente puis lancé après | `test_queue_when_a_run_is_active` |
| NA-11 | Pipeline non publié | jamais lancé automatiquement (journal) | `test_unpublished_pipelines_are_not_started` |


### 13.4 Résultats (17/11/2026)

| Campagne | Résultat |
|---|---|
| `pytest` complet, conteneurs PostgreSQL / MySQL / Kafka de démo lancés | 121 tests : 120 réussis, 1 ignoré (test optionnel du vrai LLM) |
| `ruff check .` · `tsc --noEmit` · `next lint` · `next build` | aucune erreur |
| Bout en bout sur la pile Docker (11 conteneurs, Ollama `qwen3:8b` sur le PC) | 36 vérifications sur 36 |

Bout en bout : pipeline « de A à Z » sur la boutique de démo (8 989 commandes) — lecture incrémentale, nettoyage, colonnes
calculées, correspondance avec la table clients, contrôle de schéma, aiguillage (2 238 commandes > 5 000 € → e-mail,
6 751 → `silver.orders_enriched` en upsert), agrégat + cumul → fichier Excel (64 lignes, téléchargé), table PostgreSQL
(64 lignes relues), topic Kafka créé (64 messages relus), requête SQL Studio rafraîchie, résumé IA (8/8 nombres vérifiés) ;
e-mail reçu dans Mailpit. 2ᵉ run : 0 nouvelle ligne lue, pas de doublon. Automatisation par le vrai planificateur Celery :
run planifié démarré après 75 s, déclencheur API (jeton faux refusé) suivi du pipeline dépendant, backfill de 3 jours,
relance automatique après 25 s puis notifications (application + e-mail). Pages Run Calendar, Notifications, run et éditeur : 200.

**Anomalies trouvées et corrigées pendant la campagne**
1. *Lookup* avec une table de référence et une clé numérique : la valeur par défaut (le code d'origine) avait un autre type que
   les libellés → erreur DuckDB. Corrigé (texte, et libellé vide par défaut pour une table de référence) ; test ajouté.
2. *Kafka output* : le client d'administration était détruit avant la fin de la création du topic. Corrigé.
3. Le broker de démo ne crée pas les topics automatiquement : *Kafka output* crée le topic s'il manque.

## 14. Espace analyste — `test_analyst_workspace.py`, `test_analyst_reports_ml_ai.py`

Description : [`ESPACE_ANALYSTE.md`](ESPACE_ANALYSTE.md).

| ID | Cas de test | Résultat attendu | Test automatisé |
|---|---|---|---|
| AN-01 | Tableau de bord : 3 widgets (KPI, ligne sur requête enregistrée avec `{{region}}`, camembert), filtre typé | type inconnu et filtre non déclaré refusés ; KPI = somme du camembert ; filtre APAC ≠ Europe ; `x' OR '1'='1` → aucune ligne | `test_dashboard_widgets_filters_and_rights` |
| AN-02 | Droits et partage | l'engineer voit sans modifier (403) ; dataset réservé → erreur dans chaque widget pour l'analyste ; duplication privée ; tableau privé invisible (404) sauf admin | idem |
| AN-03 | Paramètres SQL | paramètres détectés ; valeurs manquantes listées ; résultat correct ; historique = SQL exécuté (`DATE '…'`) ; export ; mise en forme qui garde `{{…}}` | `test_sql_parameters_format_and_export` |
| AN-04 | Assistance IA (LLM simulé) | SQL destructeur refusé puis réparé ; seul le schéma est envoyé ; explication ; correction avec l'erreur | `test_sql_ai_assist` |
| AN-05 | Profil et comparaison | nulls, moyenne, histogramme, valeurs fréquentes, mois ; diff sur clé : 1 ajoutée, 2 retirées, 1 modifiée (`amount`), colonne `channel` ajoutée ; diff sans clé | `test_profile_and_version_diff` |
| AN-06 | Documentation, glossaire, recherche, contexte IA | tags normalisés ; colonne inconnue refusée ; filtre par tag ; terme en double (409) ; lien invalide (422) ; recherche « discounts » ; la question « turnover » transmet le terme et les descriptions de colonnes au modèle | `test_documentation_glossary_search_and_ai_context` |
| AN-07 | Favoris | ajout idempotent, type inconnu refusé, suppression | `test_favorites` |
| AN-08 | Rapport e-mail planifié | adresse invalide refusée ; « Mon at 07:00 UTC » ; exécuté par le passage du planificateur (CSV joint), notification, prochaine date avancée | `test_scheduled_report_by_email` |
| AN-09 | Alerte | privée ; déclenchée → une seule notification ; « Recovered » au retour à la normale ; condition incomplète refusée ; `rows=0` | `test_data_alert_fires_once_and_recovers` |
| AN-10 | Rapport d'un tableau de bord | e-mail avec un tableau par widget | `test_dashboard_report` |
| AN-11 | ML | validation croisée 3 plis (R² > 0,7) ; 20 plis refusé ; prédiction (≈ 600 pour 2 × 300 €, SMB moins cher) ; variable manquante ; notation interdite à l'engineer, puis `gold.sales_scored` ; AutoML : 3 modèles, meilleur désigné | `test_predict_score_automl_and_cv` |
| AN-12 | Analyste IA | 3 suggestions (tronquées à 160 caractères) ; avis réservé à l'auteur ; note invalide refusée ; statistiques ; SQL de la réponse ajouté à un tableau de bord | `test_follow_ups_feedback_and_stats` |

### 14.1 Résultats (17/11/2026)

| Campagne | Résultat |
|---|---|
| `pytest` complet avec PostgreSQL / MySQL / Kafka de démo | 132 tests : 131 réussis, 1 ignoré (test optionnel du vrai LLM) |
| `ruff check .` · `tsc --noEmit` · `next lint` · `next build` (image Docker) | aucune erreur |
| Bout en bout sur la pile Docker, vrai `qwen3:8b` | 35 vérifications sur 35 |

Bout en bout : documentation et recherche (« discounts » → le dataset Gold), profil (histogramme sur 10 classes), comparaison
de versions (20 lignes ajoutées sur `order_id`), requête paramétrée, **SQL écrit par l'IA en 17 s** et exécuté (4 régions),
explication en 10 s, correction d'une faute de frappe en 13 s ; tableau de bord à 3 widgets consulté par l'engineer avec le
filtre APAC, puis widget ajouté depuis le SQL de l'IA ; alerte déclenchée ; rapport planifié (`* * * * *`) **envoyé par le
planificateur Celery après 66 s** ; e-mails reçus dans Mailpit ; validation croisée 5 plis (R² 0,988, CV 0,982 ± 0,006),
prédiction 352,5 (attendu ≈ 360), notation de 420 lignes, AutoML sur 3 modèles ; analyste IA : « What is our turnover per
region? » → terme « Turnover » appliqué, 3 suggestions, nombres vérifiés, avis 👍 compté dans les statistiques. Pages
Dashboards, Reports, Glossary, dataset, SQL Studio, ML, AI Analyst : 200.

**Amélioration faite pendant la campagne** : les valeurs des alertes étaient affichées brutes (`61385.899999999994`) ; elles sont
maintenant formatées (`61,385.90`).

## Résultats de l'intégration (18/11/2026)

| Contrôle | Résultat |
|---|---|
| `pytest` avec les conteneurs de démonstration | **173 réussis, 1 ignoré(s), 0 échec** |
| `ruff check .`, `tsc --noEmit`, `next lint`, `next build` | Sans erreur |
| Migrations : `upgrade head`, `check`, `downgrade -1`, `upgrade head` | Réussies sur SQLite et PostgreSQL |
| Pile Docker complète sur les ports de test | Tous les services `healthy` |
| Scénario réel via l'API | **79 contrôles sur 79** (en plus : règles R4 et R5, tableau de bord sur le star schema, SQL écrit par `qwen3:8b` et chiffres comparés au warehouse) |

Limite connue : les pages répondent 200, mais l'interface n'a pas été parcourue dans un vrai navigateur.

La semaine 6 ajoute SQL Studio, le ML, l'analyste IA, l'espace analyste, les règles R4 et R5, et la prise en compte du star schema par SQL Studio et l'IA. Le test ignoré est le test optionnel du vrai modèle (`ORBIT_TEST_OLLAMA=1`) ; le vrai `qwen3:8b` a été utilisé dans le scénario de bout en bout.

## 15. Domaines de données et BI Explorer (semaine 6) — `test_domains_explorer.py`

| ID | Cas de test | Données | Résultat attendu | Test automatisé |
|---|---|---|---|---|
| DOM-01 | Créer, renommer, supprimer un domaine ; droits | domaine « Ventes boutique » | nom unique sans tenir compte de la casse (409), couleur inconnue refusée (422), analyste : lecture seule (403 en écriture) ; supprimer un domaine garde ses datasets, sans domaine | `test_domain_crud_and_rights` |
| DOM-02 | Héritage du domaine | Bronze de la boutique placés dans un domaine « avec lignage » | Silver déplacé avec eux ; le Gold écrit ensuite prend le même domaine ; « construit à partir de » renseigné | `test_new_silver_and_gold_inherit_the_domain_of_what_they_are_built_from` |
| DOM-03 | Organisation automatique | modèle en étoile complet + une table sans lien | aperçu sans effet ; un groupe par ensemble relié (lignage + relations du star schema), nommé d'après la table ; un 2ᵉ passage n'étend que les domaines existants | `test_organize_groups_linked_datasets_and_proposes_names` |
| DOM-04 | Catalogue par domaine et règle R4 | tables Bronze et Silver | l'analyste ne voit aucune table Bronze | `test_catalog_respects_dataset_access_rules` |
| DOM-05 | Analyse Gold limitée à un domaine | boutique + table d'un autre domaine aux mêmes clés | seules les tables Silver du domaine sont analysées ; l'aperçu retrouve le modèle dans la même analyse | `test_gold_analysis_can_be_limited_to_one_domain` |
| EXP-01 | Champs proposés | `gold.fact_order_items` | mesures, « Rows », toutes les colonnes des dimensions liées (client, produit avec catégorie, calendrier), aucune clé de substitution | `test_fields_include_every_column_of_the_linked_dimensions` |
| EXP-02 | 3 dimensions | mois × ville × catégorie, somme du prix et nombre de lignes | valeurs de janvier égales au calcul à la main ; mois dans l'ordre ; total des lignes = 6 ; `GROUP BY 1, 2, 3` | `test_three_dimensions_measure_by_month_by_city_by_category` |
| EXP-03 | Filtres, tri, limite, valeurs | villes, total ≥ 1 000, limite 1 | valeurs les plus fréquentes avec « Unknown » et recherche ; plus grand d'abord ; résultat tronqué signalé ; KPI moyenne et nombre distinct | `test_filters_sort_limit_and_values` |
| EXP-04 | Requêtes invalides et injection | champ inconnu, somme d'un texte, valeur `1; DROP TABLE x`, ville `x') OR 1=1 --` | 422 pour chaque requête invalide ; la quote est échappée (0 ligne) | `test_explorer_rejects_bad_requests_and_injection` |
| EXP-05 | Droits et tableau de bord | dimension clients réservée aux data engineers | l'analyste reçoit 422 dès qu'une jointure touche cette dimension, garde l'accès au reste ; le SQL produit devient un widget qui recalcule les mêmes chiffres | `test_explorer_follows_dataset_rights_and_saves_to_a_dashboard` |

## 16. Étude de cas NovaShop de bout en bout (07/12/2026)

Données : `data_test/novashop/` (8 tables CSV avec défauts volontaires, `resultats_attendus.json` calculé par
`generer_novashop.py`). Parcours : `data_test/novashop/etude_de_cas/executer_etude_de_cas.py`, sur la pile Docker
(PostgreSQL, MinIO, Kafka, worker, Ollama `qwen3:8b`). L'interface a été **parcourue dans un vrai navigateur**
(Playwright, `captures_ecrans.py`) : 31 écrans, thème clair.

| Contrôle | Attendu | Plateforme |
|---|---|---|
| Lignes Bronze (8 tables) | 6 / 12 / 40 / 5 / 612 / 4 030 / 6 685 / 4 075 | identiques |
| Silver : clients / commandes / lignes | 600 / 4 000 / 6 655 | identiques (10 lignes en quarantaine) |
| Statuts normalisés | livree 3 134, annulee 321, retournee 298, en_cours 247 | identiques |
| Anomalies qualité | 8 e-mails invalides, 10 villes vides, 15 commandes sans client | identiques |
| CA net des commandes livrées | 4 063 214,00 MAD, 3 125 commandes | identiques (BI Explorer, SQL Studio, tableau de bord) |
| CA par catégorie, top 5 villes, 18 mois | `resultats_attendus.json` | identiques |
| Warehouse PostgreSQL | mêmes lignes que Gold | 16 tables identiques |
| Classification (`silver.commandes`, cible `canal`) | meilleure que la baseline | accuracy 0,64 contre 0,49 ; importance des variables ; registre staging → production → archivé ; prédiction |
| Régression AutoML (`montant_net`) | meilleure que la baseline | R² 0,999, MAE 20,46 contre 757,92 |
| Analyste IA | 1 653 367,90 (Électronique) | correct après précision du filtre ; la 1ʳᵉ réponse (filtre oublié) est signalée « 20 unverified number(s) » |

## 17. Résultats d'exécution (07/12/2026)

| Campagne | Résultat |
|---|---|
| `pytest` complet, conteneurs de démo joignables, `ORBIT_PYTHON_MEMORY_MB=8192`, `ORBIT_TEST_OLLAMA=1` (vrai `qwen3:8b`) | **275 réussis sur 275, 0 ignoré, 0 échec** en 22 min 57 s |
| `test_domains_explorer.py` après l'ajout de DOM-05 | 10 réussis sur 10 — **276 tests au total** |
| `ruff check .` | aucune erreur |
| `tsc`, `next lint`, `next build` (image Docker du frontend) | aucune erreur |
| Migration `0006_domains` | appliquée sur PostgreSQL au démarrage de l'API |

Lancement des tests dans le conteneur du backend (PowerShell, depuis la racine du dépôt) : réseau de l'hôte pour joindre les
conteneurs de démo, variables du `.env`, et mémoire du bac à sable Python relevée :

```powershell
docker run --rm --network host --env-file .env -e ORBIT_PYTHON_MEMORY_MB=8192 -v "${PWD}:/src:ro" `
  --entrypoint sh orbit-ai-semaine6-api -c "cp -r /src /proj && cd /proj/backend && pip install -q pytest && python -m pytest -q"
```
