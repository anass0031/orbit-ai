# Nouveaux outils des pipelines ETL

Ce dossier (`orbit_ai_semaine6_new_features`) est une copie de `orbit_ai_semaine6` à laquelle on a ajouté des outils pour
faire passer un pipeline **de A à Z** — de n'importe quelle source jusqu'à n'importe quelle destination, pas seulement
Silver / Gold — et pour l'**automatiser** (planification, déclencheurs, relances, alertes).

Tout est dans l'éditeur visuel (`ETL Pipelines → un pipeline`) : la bibliothèque de gauche a maintenant 5 catégories
(Sources, Transform, Quality, ML & AI, Destinations) et un bouton **Automation** en haut.

> Les paramètres `{{run_date}}`, `{{start_date}}`, `{{end_date}}`, `{{run_id}}` et ceux déclarés dans
> *Automation → Parameters* sont utilisables dans les filtres, le SQL, les colonnes calculées, les noms de fichiers et les
> sujets d'e-mail. Dans le SQL ils deviennent des **valeurs typées** (`'Europe'`, `DATE '2026-11-16'`, `42`) : une valeur ne
> peut jamais être interprétée comme du SQL.

## 1. Déclencher le pipeline automatiquement (Automation)

| Outil | Ce qu'il fait | Où le régler | Test |
|---|---|---|---|
| **Planification** | Toutes les N minutes, chaque jour, certains jours de la semaine, chaque mois, ou expression **cron** (`*/15 8-18 * * 1-5`). Heures en UTC. Pause = décocher | Automation → Schedule | `test_schedule_maths`, `test_schedule_and_skip_if_no_new_data` |
| **Nouvelles données** | Lance le pipeline quand un dataset d'entrée reçoit une nouvelle version (import, ingestion, lot Kafka, autre pipeline) ou quand un fichier est déposé | Automation → Triggers | `test_new_data_and_file_drop_triggers` |
| **Après un autre pipeline** | Enchaîne les pipelines (A → B) après un succès, ou après toute fin. Les boucles A → B → A sont refusées | Automation → Triggers | `test_after_pipeline_chain_and_api_trigger` |
| **Déclencheur API** | URL `POST /api/v1/pipelines/{id}/trigger` + en-tête `X-Orbit-Trigger-Token` (jeton affiché une seule fois, révocable), paramètres dans le corps | Automation → Triggers | idem |
| **Conditions** | Ne pas lancer si aucune entrée n'a changé ; si la qualité d'une entrée est sous un seuil ; si un run est actif : ignorer ou lancer juste après | Automation → Conditions & retry | `test_schedule_and_skip_if_no_new_data`, `test_queue_when_a_run_is_active` |

Le planificateur existant (Celery beat, toutes les 60 s) fait aussi ce travail : il n'y a pas de nouveau processus.
Chaque décision (lancé, ignoré et pourquoi, mis en attente…) est écrite dans le journal *Automation → Log*.

## 2. Lire plus de sources (Sources)

| Outil | Ce qu'il fait | Test |
|---|---|---|
| **Source connector** | Lit directement une source PostgreSQL / MySQL / REST / Kafka (complet ou incrémental) sans job d'ingestion ; une copie brute est gardée en Bronze (avec `_ingested_at`, `_source`…) | conteneurs (même code que l'ingestion) |
| **Incremental input** | Ne lit que les lignes d'un dataset plus récentes que la dernière valeur traitée (colonne *watermark*) ; la valeur avance après chaque run réussi | `test_incremental_input_and_parameters` |
| **File drop folder** | Lit chaque nouveau fichier déposé dans `dropzone/<dossier>/` (MinIO) : CSV, Excel, JSON, Parquet ; chaque fichier n'est lu qu'une fois ; colonne `_source_file` | `test_file_drop_input` |
| **Date dimension** | Génère une table calendrier : jour, semaine ISO, mois, trimestre, week-end, jours fériés fixes (France, Maroc, USA) + liste personnalisée | `test_calendar_dimension_and_subpipeline` |
| **Sub-pipeline** | Exécute un autre pipeline publié et réutilise une de ses étapes (rien n'est écrit par lui) ; 3 niveaux au plus, pas de boucle | idem |

## 3. Transformations (Transform)

| Outil | Ce qu'il fait | Test |
|---|---|---|
| **Clean** | Supprime les espaces en trop, change la casse (majuscules, minuscules, Titre), vide les valeurs « NA, N/A, null, -, ? », convertit les nombres (`12,50`, `1 234,50`, `€9.90`) et les dates (`05/01/2024`, `15.03.2024`…) | `test_cleaning_chain` |
| **Fill missing values** | Valeur fixe, zéro, texte vide, moyenne, médiane, valeur la plus fréquente, valeur précédente ou suivante (éventuellement par groupe) | idem |
| **Derived column** | Ajoute ou remplace des colonnes calculées (`amount * 1.2`, `year(order_date)`) ; une colonne peut utiliser la précédente | idem |
| **Split column / Merge columns** | `full_name` → prénom + nom (le dernier morceau garde le reste) ; plusieurs colonnes → une seule | idem |
| **Lookup / map values** | Codes → libellés avec une liste (`FR → France`) ou une table de référence en 2ᵉ entrée ; valeur par défaut ou valeur d'origine si pas de correspondance | idem |
| **Sort / Top N** | Tri et N premières lignes, éventuellement par groupe (meilleure région de chaque mois) | `test_window_sort_pivot_unpivot` |
| **Pivot / Unpivot** | Lignes → colonnes (une par mois) et inverse ; liste de valeurs fixe possible, sinon colonnes déterminées par les données (vérifiées au moment du run) | idem |
| **Window functions** | Cumul, moyenne / somme mobile, rang, valeur précédente / suivante (`lag` / `lead`), premier / dernier, % du total | idem |
| **History (SCD2)** | Historique des changements : `valid_from`, `valid_to`, `is_current` (ex. un client qui change de ville) ; option « fermer les lignes disparues » | `test_history_upsert_and_append` |
| **Upsert / Append** | Le nœud *Dataset output* a maintenant 3 modes : remplacer, **ajouter**, **fusionner sur une clé** (upsert) | idem |
| **Python transform** | `def transform(df): … return df` (pandas). Bac à sable : imports limités, pas de fichiers / réseau / système, processus séparé, 60 s max | `test_python_transform` |

## 4. Contrôles en cours de route (Quality)

| Outil | Ce qu'il fait | Test |
|---|---|---|
| **Schema check** | Arrête (ou avertit) si une colonne attendue manque, change de type, ou a disparu depuis le run précédent | `test_schema_check_and_row_count_comparison` |
| **Row count comparison** | Compare le nombre de lignes au run précédent : baisse / hausse maximale en %, minimum de lignes | idem |
| **Anomaly detection** | Valeurs anormales (z-score ou IQR, éventuellement par groupe) : marquer, retirer ou arrêter le run | `test_branch_and_anomalies` |
| **Branch (if / else)** | Deux sorties : les lignes qui respectent la condition partent par le port vert `true`, les autres par le port rouge `false` | idem |

## 5. Sorties finales autres que Silver / Gold (Destinations, ML & AI)

| Outil | Ce qu'il fait | Test |
|---|---|---|
| **Export file** | CSV, Excel, JSON ou Parquet dans MinIO (`exports/…`) avec un bouton de téléchargement sur la page du run ; copie dans un dossier partagé (`ORBIT_EXPORT_DIR`, Docker : `./exports`) | `test_export_files_and_download` |
| **Database output** | Écrit dans une table PostgreSQL / MySQL : ajout, remplacement, upsert ; crée la table (clé primaire = clés) et ajoute les colonnes manquantes. Interdit tant qu'un engineer n'a pas cliqué **Allow pipelines to write** sur la source | `test_database_output_upsert_into_postgres` (conteneur) |
| **REST API output** | Envoie les lignes en JSON (par lots ou une par une) à une URL ou à une source REST (avec ses identifiants) ; en-têtes personnalisés ; adresses link-local / métadonnées cloud refusées | `test_rest_output_batches_errors_and_blocked_hosts` |
| **Kafka output** | Publie chaque ligne en JSON sur un topic (clé optionnelle), crée le topic s'il n'existe pas | `test_kafka_output` (conteneur) |
| **Email report** | Tableau dans l'e-mail et / ou CSV en pièce jointe, sujet avec paramètres ; Docker inclut **Mailpit** (boîte de réception locale : http://localhost:8025) | `test_email_report` |
| **Refresh saved query** | Ré-exécute une requête enregistrée de SQL Studio ; le résultat apparaît sur le tableau de bord (« Reports refreshed by pipelines ») | `test_saved_query_refresh_and_dashboard` |
| **ML scoring** | Ajoute une colonne `prediction` (et la probabilité) avec un modèle du registre (production, staging ou dernier) | `test_ml_scoring_and_retraining` |
| **ML training** | Réentraîne un modèle (paramètres d'une expérience modèle) sur la version que le pipeline vient d'écrire ; l'enregistre et le passe en staging / production **seulement s'il est meilleur** (R² ou F1) | idem |
| **AI summary** | Résumé court écrit par l'analyste IA local (Ollama) ; chaque nombre est vérifié dans les données ; envoyé en notification / e-mail. Si Ollama est arrêté : avertissement, le run continue | `test_ai_summary_grounded_and_unavailable` |

Chaque destination a l'option **If this step fails** : arrêter le run (par défaut) ou avertir et continuer. Les datasets
écrits avant restent écrits. Le résultat de chaque destination (fichier, nombre de requêtes, e-mail, modèle, résumé) est
affiché sur la page du run (« Deliveries »).

## 6. Automatisation et suivi

| Outil | Ce qu'il fait | Test |
|---|---|---|
| **Notifications** | Échec, relance prévue, avertissements, succès, SLA manqué : dans l'application (cloche, page *Notifications*), par e-mail, par webhook Slack / Teams | `test_retry_with_backoff_and_notifications` |
| **Relance automatique** | Jusqu'à 5 relances avec une attente qui grandit (ex. 60 s × 2 → 60 s, 120 s, 240 s) ; pas de relance pour un contrôle qualité bloquant | idem |
| **Temps limite** | Arrête un run qui dépasse N minutes (`run_timeout`) | `test_time_limit` |
| **Backfill** | Rejoue le pipeline sur une période passée, un run par jour / semaine / mois, l'un après l'autre (366 au plus) | `test_backfill_queue_and_calendar` |
| **Sub-pipeline** | Réutiliser un pipeline dans un autre (voir Sources) | `test_calendar_dimension_and_subpipeline` |
| **Run Calendar** | Page *Run Calendar* : runs passés de la semaine et runs prévus par les planifications | `test_backfill_queue_and_calendar` |
| **SLA / fraîcheur** | Alerte si le dataset de sortie n'est pas mis à jour avant une heure donnée chaque jour, ou s'il a plus de N heures (une alerte par retard) | `test_sla_alert` |

## Exemple de bout en bout

`File drop folder` (factures déposées chaque jour) → `Clean` → `Fill missing values` → `Lookup` (codes pays) →
`Schema check` → `Branch` (montant > 10 000 ?) → port *true* : `Email report` à la direction ; port *false* :
`Dataset output` (silver.invoices, upsert sur `invoice_id`) → `ML training` (prévision des montants) ; en parallèle
`Export file` (Excel) et `REST API output` (ERP). *Automation* : déclencheur « nouvelles données » + relance ×3 +
notification d'échec sur Teams + SLA à 08:00.

## Star schema et warehouse

- **Surrogate key :** clé numérique stable calculée depuis la clé métier.
- **Dataset output (Gold) :** rôle `fact`, `dimension` ou `mart`, clé primaire et relations.
- **Warehouse publish :** copie le star schema dans le warehouse PostgreSQL, en une seule transaction.

Les règles sont décrites dans `ARCHITECTURE_MEDAILLON.md`.
