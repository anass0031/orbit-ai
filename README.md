# ORBIT AI — Semaine 5

Plateforme ORBIT AI à la fin de la **semaine 5** du cahier des charges : tout ce qui existait en semaines 3 et 4, plus
l'**ingestion multi-sources** (PostgreSQL, MySQL, API REST), le **chargement incrémental**, la **planification** des chargements
et le **streaming Kafka** vers la couche Bronze avec mesure du **débit** et du **lag**.

**Livrable de la semaine (cahier des charges)** : *ingestion multi-sources fonctionnelle, streaming Kafka vers Bronze avec
métriques de débit et de lag* → voir le scénario de démonstration (section 4).

| Tâche semaine 5 | Réalisation |
|---|---|
| Développer le connecteur PostgreSQL | Test de connexion, découverte des tables (types, clés primaires et nullabilité lus dans le catalogue), sessions en lecture seule avec délai maximal, chargement complet et incrémental |
| Développer le connecteur MySQL | Mêmes fonctions que PostgreSQL (PyMySQL) |
| Développer le connecteur API REST | Authentification Bearer / clé d'API / Basic, pagination par page ou par curseur, objets imbriqués aplatis, filtre incrémental côté API, protection contre les adresses de métadonnées cloud |
| Gérer le chargement incrémental | Colonne *watermark* (ex. `updated_at`) : seules les lignes plus récentes que la dernière valeur chargée sont lues, puis **ajoutées** à la version précédente du dataset Bronze ; la valeur avance après chaque chargement réussi ; remise à zéro possible |
| Planifier les chargements | Chargements complets ou incrémentaux répétés toutes les N minutes ; un planificateur (Celery beat, toutes les 60 s) lance les jobs arrivés à échéance ; pause / reprise |
| Connecter les flux Kafka | Connecteur Kafka (découverte du schéma des messages JSON), jobs de streaming en micro-lots appendés en Bronze, *offsets* validés **après** l'écriture (au moins une fois), messages invalides mis de côté, gestion des topics, producteur d'événements de démonstration |
| Mesurer le débit et le lag | Toutes les 10 s, échantillonnage des *offsets* de chaque topic et de chaque groupe de consommateurs : messages produits / s, consommés / s, lag (messages non lus) — sur 15 min, 1 h ou 24 h |

Les identifiants des sources (mots de passe, jetons) sont **chiffrés** (Fernet) avant d'être stockés et ne sont jamais renvoyés
par l'API (affichés `••••••••`).

**Repris des semaines précédentes** : authentification JWT et 3 rôles, import de fichiers CSV / Excel / JSON / Parquet avec découverte du
schéma, Bronze versionné dans MinIO, pipelines ETL visuels (DuckDB) vers Silver / Gold, règles de qualité, scores et anomalies,
suivi des exécutions, tableau de bord. Les règles de qualité d'un dataset Bronze s'appliquent aussi aux chargements des sources.



## Nouveautés de cette version

> **Base créée avant cette version :** la chaîne de migrations a changé. Recréez la base avec `docker compose down -v`
> (**cela efface les données de cette semaine**), puis `docker compose up -d --build`.

**Repris de la semaine 4 :** import Parquet, règles médaillon R1 à R3, modèle Bronze → Silver, lignage, star schema, outils de pipeline, automatisation et catalogue (voir `docs/NOUVEAUX_OUTILS.md`, `docs/ESPACE_ANALYSTE.md` et `docs/ARCHITECTURE_MEDAILLON.md`).

**Ajouts de la semaine 5 :**

- **Nœuds de sources et destinations :** *Source connector*, *Database output* (après autorisation sur la page de la source), *Kafka output*, *REST API output* avec les identifiants d'une source. Au total 38 types de nœuds.
- **Lignage de l'ingestion :** une version Bronze écrite par ingestion affiche un lien vers son exécution.
- **Warehouse PostgreSQL :** service `warehouse-db` (base `orbit_warehouse`, schéma `warehouse`, port `5436`), nœud *Warehouse publish*, page *Warehouse* avec l'historique des publications.

### Parcours complet de la boutique

La pile étant démarrée, depuis le dossier de cette semaine (avec `httpx` installé, par exemple dans le venv du backend) :

```powershell
python samples/demo_shop_star.py --url http://localhost:8000 --password <ORBIT_DEMO_PASSWORD> --source-password <DEMO_SOURCE_DB_PASSWORD>
```

Le script enchaîne : `bronze.shop_*` → `silver.*_clean` → `gold.dim_customer` (historique SCD2), `dim_product`, `dim_date`, `dim_status`, `fact_orders`, `revenue_by_region_month` → copie dans `warehouse.*`.

Pour vérifier le résultat directement dans le warehouse :

```powershell
docker compose exec warehouse-db psql -U orbit_warehouse -d orbit_warehouse -c "SELECT count(*), sum(amount) FROM warehouse.fact_orders"
```

---

## 1. Prérequis

- **Docker Desktop** (démarré), avec au moins **6 Go de mémoire** alloués (10 conteneurs, dont Kafka et MySQL).
- Pour lancer sans Docker ou exécuter les tests : **Python 3.11** et **Node.js 20+** (testé avec Node 22).

## 2. Lancement avec Docker (méthode recommandée)

Toutes les commandes se lancent depuis le dossier `orbit_ai_semaine5`.

**Étape 1 — le fichier `.env`**

Un `.env` déjà rempli est fourni : il reprend celui de la semaine 4, avec en plus une clé de chiffrement (`ORBIT_FERNET_KEY`) et un
mot de passe pour les bases de démonstration (`DEMO_SOURCE_DB_PASSWORD`), générés aléatoirement. Pour repartir de zéro :

```powershell
copy .env.example .env
```

puis remplacer **chaque** `CHANGE_ME` :

| Variable | Valeur à mettre |
|---|---|
| `ORBIT_JWT_SECRET` | une longue chaîne aléatoire : `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `ORBIT_FERNET_KEY` | `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` |
| `ORBIT_DEMO_PASSWORD` | le mot de passe des 3 comptes de démo (ex. `orbit-demo-2026`) |
| `POSTGRES_PASSWORD` | un mot de passe pour PostgreSQL |
| `ORBIT_DATABASE_URL` | remplacer `CHANGE_ME` par le **même** mot de passe PostgreSQL (sert seulement hors Docker) |
| `MINIO_ROOT_PASSWORD` | un mot de passe d'au moins 8 caractères pour MinIO |
| `ORBIT_S3_SECRET_KEY` | le **même** mot de passe que `MINIO_ROOT_PASSWORD` (sert seulement hors Docker) |
| `DEMO_SOURCE_DB_PASSWORD` | un mot de passe pour les bases de démo PostgreSQL « shop » et MySQL « inventory » |

L'API refuse de démarrer si une valeur `CHANGE_ME` est restée.

> Ne changez pas `ORBIT_FERNET_KEY` une fois des sources créées : leurs identifiants ne pourraient plus être déchiffrés
> (il faudrait les ressaisir).

**Étape 2 — arrêter la semaine 4 si elle tourne** (mêmes ports) :

```powershell
cd ..\orbit_ai_semaine4
docker compose down        # garde les données de la semaine 4
cd ..\orbit_ai_semaine5
```

**Étape 3 — construire et démarrer**

```powershell
docker compose up -d --build
```

Le premier lancement prend plusieurs minutes (images Kafka, MySQL…). L'API applique les migrations Alembic (`0001`, `0002`, `0003`)
et crée les comptes de démo ; les bases de démonstration sont remplies automatiquement à leur premier démarrage.

**Étape 4 — vérifier**

```powershell
docker compose ps
```

Les 10 services doivent être `healthy` :

| Service | Rôle |
|---|---|
| `postgres` | base de métadonnées d'ORBIT |
| `minio` | stockage du lakehouse (Parquet) |
| `redis` | file de tâches |
| `kafka` | streaming (Kafka 3.8, mode KRaft) |
| `api` | API FastAPI |
| `worker` | exécution des chargements et des pipelines + planificateur (Celery beat) |
| `frontend` | interface Next.js |
| `demo-source-db` | source de démo PostgreSQL « shop » (clients, produits, commandes) |
| `mysql-source` | source de démo MySQL « inventory » (entrepôts, niveaux de stock) |
| `demo-rest-api` | source de démo API REST « support desk » (tickets, agents, événements) |

**Étape 5 — ouvrir l'application**

| Service | Adresse |
|---|---|
| Interface web | http://localhost:3000 |
| Documentation de l'API (Swagger) | http://localhost:8000/docs |
| Santé (base, stockage, file de tâches, Kafka) | http://localhost:8000/api/v1/health |
| Console MinIO | http://localhost:9001 — identifiant `orbitminio`, mot de passe = `MINIO_ROOT_PASSWORD` |

**Arrêter**

```powershell
docker compose down        # arrête, en GARDANT les données
docker compose down -v     # arrête et SUPPRIME toutes les données (bases, fichiers MinIO, Kafka, Redis)
```

> Si un port est déjà pris, changez dans `.env` la variable `*_HOST_PORT` correspondante (`FRONTEND`, `API`, `POSTGRES`, `REDIS`,
> `KAFKA`, `MINIO_*`, `DEMO_SOURCE`, `MYSQL`, `DEMO_REST`). Si vous changez le port de l'API ou de l'interface, mettez aussi à jour
> `NEXT_PUBLIC_API_URL` et `ORBIT_CORS_ORIGINS`, puis relancez avec `--build`.

**Dépannage**

| Problème | Cause et solution |
|---|---|
| Un job planifié ne se relance pas / « No offset sample… the stream tick is not running » sur la page Kafka | Le worker (qui contient le planificateur Celery beat) ne tourne pas : `docker compose ps`, puis `docker compose logs worker`. |
| Une exécution reste « queued » | Le worker ou Redis ne tourne pas (voir ci-dessus). |
| Le test d'une source PostgreSQL / MySQL échoue | Dans Docker, l'hôte est le nom du service (`demo-source-db` port `5432`, `mysql-source` port `3306`), pas `localhost`. Le mot de passe est `DEMO_SOURCE_DB_PASSWORD`. MySQL met environ 30 s à être prêt au premier démarrage. |
| `npm ci` échoue pendant le build du `frontend` (« package.json and package-lock.json … are in sync », souvent avec `picomatch`) | Régénérer le fichier avec l'image Docker : `docker run --rm -v "${PWD}\frontend:/app" -w /app node:22-alpine npm install --package-lock-only`, puis `docker compose up -d --build`. |
| L'API ne démarre pas : erreur d'authentification PostgreSQL | PostgreSQL ne fixe son mot de passe qu'au **premier** démarrage. Si `POSTGRES_PASSWORD` (ou `DEMO_SOURCE_DB_PASSWORD`) a changé ensuite, faire `docker compose down -v` (supprime les données) puis `docker compose up -d`. |
| L'API refuse de démarrer (« Unsafe configuration ») | Une valeur `CHANGE_ME` est restée dans `.env`, ou `ORBIT_FERNET_KEY` n'est pas une clé Fernet valide. |
| « Cannot reach the ORBIT API » dans le navigateur | Ouvrir l'application sur `http://localhost:3000` ou `http://127.0.0.1:3000`, sans transfert de port VS Code. |

## 3. Comptes de démonstration et rôles

Mot de passe = valeur de `ORBIT_DEMO_PASSWORD` dans `.env`.

| Email | Rôle | Ce qu'il peut faire |
|---|---|---|
| `admin@orbit.local` | Administrateur | tout, plus gestion des utilisateurs / rôles et journal d'audit |
| `engineer@orbit.local` | Data Engineer | connecter des sources, créer / lancer / planifier des chargements, gérer les topics Kafka et le producteur de démo, importer des fichiers, pipelines, règles de qualité |
| `analyst@orbit.local` | Analyste | tout consulter (sources, jobs, exécutions, streaming, catalogue, pipelines, qualité) et traiter les anomalies de qualité |

## 4. Scénario de démonstration (livrable semaine 5, ~15 minutes)

Connecté avec `engineer@orbit.local`. Dans l'assistant **Data Sources → Connect a source**, chaque source passe par :
connexion → **test** → **découverte du schéma** → **job d'ingestion**.

**A. PostgreSQL — chargement complet**
1. Connecteur **PostgreSQL** : nom « Shop », hôte `demo-source-db`, port `5432`, base `shop`, utilisateur `shop_reader`,
   mot de passe = `DEMO_SOURCE_DB_PASSWORD`. **Test** → OK.
2. Découverte : `public.customers`, `public.orders`, `public.products` (types, clé primaire **PK**, colonnes candidates au
   *watermark*). Choisir `public.orders` → mode **Full load** → **Activate the source & create the job** : ~9 000 lignes en Bronze.

**B. PostgreSQL — chargement incrémental planifié**
3. Sur la page de la source → **New job** → `public.customers`, mode **Incremental**, watermark `updated_at`,
   cocher **Repeat automatically** toutes les `1` minute.
4. Le premier chargement lit toutes les lignes ; les suivants (lancés par le planificateur, déclencheur `schedule`) ne lisent
   que les lignes plus récentes que le *watermark* affiché dans le job — ici 0 tant que la source ne change pas.

**C. MySQL**
5. Connecteur **MySQL** : hôte `mysql-source`, port `3306`, base `inventory`, utilisateur `inventory_reader`, même mot de passe.
   Table `stock_levels`, mode **Incremental** sur `updated_at`.

**D. API REST**
6. Connecteur **REST API** : URL `http://demo-rest-api:8080`, endpoints `/api/tickets` et `/api/agents` (une ligne chacun),
   authentification **bearer**, jeton `orbit-demo-token`, pagination **page** (`page`, `limit`, taille `100`).
7. `/api/tickets` en mode **Scheduled full load** toutes les 1 minute : 1 200 tickets lus sur 12 pages ; les agents (objets
   imbriqués) sont aplatis en colonnes (`team_name`, `team_region`…).

**E. Kafka — streaming vers Bronze, débit et lag**
8. **Kafka Streaming** → **Demo producer** : 25 événements / s pendant 300 s, 4 % de messages invalides → **Start producing**
   (le topic `orbit.demo.order_events` est créé automatiquement).
9. **Connect a Kafka topic** : laisser *Bootstrap servers* vide (= broker de la plateforme), topic `orbit.demo.order_events`.
   La découverte déduit le schéma des messages JSON (`order_amount` double, `occurred_at` timestamp…).
10. Mode **Streaming**, lot toutes les `5` secondes. Toutes les 10 s, le *stream tick* mesure les *offsets* et lance un lot s'il
    y a des messages non lus : sur la page **Kafka Streaming**, suivre en direct
    - les messages **produits / s** et **consommés / s**, et le **lag** (graphique et indicateurs) ;
    - le job : lag, lots et lignes de la dernière heure, messages mis de côté (JSON invalide, mauvais type) ;
    - le topic (clic) : partitions, *offsets*, groupes de consommateurs et leur lag, derniers messages.
11. Arrêter le producteur : le lag redescend à 0 ; `bronze.<nom>` a une nouvelle version par lot (mode *append*), chaque ligne
    garde `kafka_partition` et `kafka_offset`.

**F. Suivi**
12. **Ingestion Jobs** : tous les jobs (mode, planification, prochaine exécution), l'historique des exécutions (déclencheur
    `manual` / `schedule` / `stream` / `retry`), le détail d'une exécution (journaux, lignes mises de côté, *watermark* ou *offsets*),
    relance et annulation.
13. **Dashboard** : sources actives, ingestion sur 7 jours, chargements planifiés, lag Kafka, jobs en échec répété.
14. Connecté avec `analyst@orbit.local` : tout est visible, mais créer une source ou lancer un job est refusé ; le mot de passe
    d'une source n'est jamais affiché.

Bonus : les pipelines de la semaine 4 peuvent maintenant partir de ces datasets Bronze (ex. `bronze.order_events` →
agrégation par région → `gold`).

## 5. Lancement sans Docker pour l'application

L'infrastructure et les sources de démo tournent dans Docker, l'application sur le PC :

```powershell
# 1. Infrastructure + sources de démo
docker compose up -d postgres minio redis kafka demo-source-db mysql-source demo-rest-api

# 2. Backend — API (terminal 1)
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
python -m app.db.seed
uvicorn app.main:app --reload --port 8000

# 3. Backend — worker + planificateur (terminal 2, même venv). --pool=solo est nécessaire sous Windows.
cd backend
.venv\Scripts\activate
celery -A app.worker.celery_app worker -B -l info --pool=solo

# 4. Frontend (terminal 3)
cd frontend
npm ci
npm run dev
```

Depuis le PC, les sources de démo s'atteignent par `localhost` : PostgreSQL `localhost:5434`, MySQL `localhost:3307`,
API REST `http://localhost:8089`, Kafka `localhost:9094`.

## 6. Tests et qualité du code

```powershell
cd backend
.venv\Scripts\activate
pytest            # 216 tests
ruff check .

cd ..\frontend
npm run typecheck
npm run lint
npm run build
```

Les tests n'ont besoin d'aucun conteneur pour la plupart (SQLite, dossier temporaire, API REST de démo lancée dans le processus).
Les tests PostgreSQL, MySQL, Kafka et warehouse utilisent les conteneurs de démo et sont **ignorés** s'ils ne tournent pas :

```powershell
docker compose up -d demo-source-db mysql-source kafka
```

| Fichier de tests | Ce qui est vérifié |
|---|---|
| `test_connectors.py` | catalogue des connecteurs, rôles, API REST (authentification, pagination page / curseur, objets imbriqués, adresses interdites, incrémental, planification), PostgreSQL (types et clés du catalogue, incrémental, session en lecture seule, mauvais mot de passe), MySQL (incrémental) |
| `test_streaming.py` | décodage et typage des messages, mise de côté des messages invalides, validation, topics, lots de streaming, *offsets* et lag, au moins une fois (écriture Bronze en échec → mêmes messages relus), métriques, producteur de démo |
| `test_auth_roles.py`, `test_imports.py`, `test_schema_discovery.py`, `test_pipelines.py`, `test_quality.py` | semaines 3 et 4 |

## 7. API (ajouts de la semaine 5)

Documentation complète : http://localhost:8000/docs

| Méthode et route | Rôle requis | Description |
|---|---|---|
| `GET /api/v1/connectors` | connecté | connecteurs disponibles et leurs champs de configuration |
| `GET /api/v1/sources`, `GET …/{id}`, `GET …/{id}/objects` | tous | sources, objets découverts (schéma, échantillon) |
| `POST /api/v1/sources`, `PATCH …/{id}`, `DELETE …/{id}` | admin, data engineer | créer / modifier / supprimer une source (identifiants chiffrés) |
| `POST /api/v1/sources/{id}/test`, `…/discover`, `…/activate`, `…/disable` | admin, data engineer | tester, découvrir le schéma, activer, désactiver |
| `GET /api/v1/ingestion-jobs`, `GET …/{id}` | tous | jobs d'ingestion |
| `POST /api/v1/ingestion-jobs`, `PATCH …/{id}`, `DELETE …/{id}` | admin, data engineer | créer (complet / incrémental / planifié / streaming), modifier la planification, supprimer |
| `POST /api/v1/ingestion-jobs/{id}/run`, `…/pause`, `…/resume`, `…/reset-watermark` | admin, data engineer | lancer, mettre en pause, reprendre, remettre le *watermark* à zéro |
| `GET /api/v1/ingestion-runs`, `GET …/{id}`, `GET …/{id}/quarantine` | tous | historique, détail (journaux), lignes mises de côté |
| `POST /api/v1/ingestion-runs/{id}/retry`, `…/cancel` | admin, data engineer | relancer, annuler |
| `GET /api/v1/streaming/cluster`, `…/topics`, `…/topics/{name}`, `…/topics/{name}/messages` | tous | broker, topics, partitions, groupes et lag, derniers messages |
| `GET /api/v1/streaming/metrics?window=15m\|1h\|24h`, `GET …/jobs` | tous | débit et lag, jobs de streaming |
| `POST /api/v1/streaming/topics`, `…/demo-producer`, `…/demo-producer/stop`, `…/tick` | admin, data engineer | créer un topic, producteur de démo, lancer un *tick* immédiatement |

## 8. Fonctionnement

### Sources et sécurité
- Une source est créée en **brouillon**, ne devient **active** qu'après un test réussi, et repasse en brouillon si sa configuration
  change. Seule une source active peut être chargée.
- Les champs secrets (mot de passe, jeton) sont séparés de la configuration et chiffrés avec `ORBIT_FERNET_KEY`. L'API renvoie
  `••••••••` ; renvoyer cette valeur (ou un champ vide) conserve le secret enregistré.
- Les connecteurs base de données ouvrent des sessions **en lecture seule** avec un délai maximal ; les noms de tables sont vérifiés
  dans le catalogue (pas d'injection SQL). Le connecteur REST refuse les adresses *link-local* (métadonnées cloud) et une page
  suivante qui pointerait vers un autre hôte.

### Modes de chargement
| Mode | Lecture | Écriture en Bronze | Déclenchement |
|---|---|---|---|
| Full load | tout | nouvelle version qui **remplace** les données | à la demande |
| Scheduled full load | tout | nouvelle version qui remplace | planificateur, toutes les N minutes |
| Incremental | lignes dont *watermark* > dernière valeur | nouvelle version = précédente **+** nouvelles lignes | à la demande et / ou toutes les N minutes |
| Streaming (Kafka) | messages non lus du groupe de consommateurs | nouvelle version = précédente + lot | *stream tick* (10 s), si lag > 0 |

- Chaque exécution ajoute trois colonnes techniques : `_ingested_at`, `_source`, `_ingestion_run_id`.
- Les enregistrements illisibles sont mis de côté dans `quarantine/` (MinIO) et comptés ; les règles de qualité du dataset Bronze
  (semaine 4) s'appliquent avant l'écriture (avertir / mettre de côté / bloquer).

### Kafka : livraison, débit et lag
- Un job de streaming = un groupe de consommateurs. Un lot lit à partir des *offsets* validés jusqu'à la fin des partitions
  (ou `max_batch_messages`), écrit en Bronze, **puis** valide les *offsets* : si l'écriture échoue, rien n'est validé et les mêmes
  messages sont relus (livraison **au moins une fois** ; dédoublonner sur `kafka_partition` + `kafka_offset`).
- Le schéma est déduit des messages (type retenu si ≥ 90 % des valeurs le respectent) ; les nouveaux champs sont ajoutés, les
  valeurs de mauvais type et le JSON invalide sont mis de côté.
- Toutes les 10 s, l'*offset* de fin de chaque topic et la position validée de chaque job sont enregistrés (`stream_metrics`,
  conservés 24 h). **Débit produit** = Δ *offset* de fin / Δt ; **débit consommé** = Δ position validée / Δt ;
  **lag** = *offset* de fin − position validée. Aucune valeur n'est estimée.
- Un job de streaming en échec répété ralentit automatiquement (intervalle × 2 par échec consécutif, au plus 1 h).

## 9. Structure du projet

```
orbit_ai_semaine5/
├── docker-compose.yml          10 services (plateforme + sources de démo)
├── .env.example                modèle de configuration (copier en .env)
├── infrastructure/
│   ├── demo-source/            init.sql (PostgreSQL « shop »), mysql-init.sql (MySQL « inventory »)
│   └── demo-rest-api/          server.py (API REST « support desk », bibliothèque standard uniquement)
├── samples/                    fichiers de démonstration (import de fichiers)
├── backend/
│   ├── alembic/versions/       0001 (semaine 3), 0002 (semaine 4), 0003 (sources, ingestion, streaming)
│   ├── app/
│   │   ├── connectors/         PostgreSQL / MySQL (sql.py), API REST (rest.py), Kafka (kafka.py), base commune, inférence
│   │   ├── services/           sources, ingestion, scheduler (planification), streaming (métriques, producteur), + semaines 3-4
│   │   ├── worker/             Celery : exécutions, planificateur (60 s), stream tick (10 s), producteur de démo
│   │   └── api/v1/             + sources, ingestion, streaming
│   └── tests/                  216 tests (pytest)
└── frontend/app/(app)/         + sources (liste, assistant, détail), ingestion (jobs, exécutions), streaming
```

## 10. Créer le dépôt Git

Le dossier n'est pas un dépôt Git. Pour le créer :

```powershell
git init
git add .
git commit -m "Semaine 5 : connecteurs PostgreSQL / MySQL / REST, incrémental, planification, streaming Kafka (débit, lag)"
```

Le fichier `.env` (secrets) est exclu par `.gitignore` et ne doit jamais être commité.

## Modèles Gold et scénarios de données

- L'écran **Gold Models** analyse Silver et génère des schémas en étoile ou en flocon : voir [docs/MODELES_GOLD.md](docs/MODELES_GOLD.md).
- Les aperçus, profils et graphiques Gold affichent les noms métier au lieu des clés techniques.
- Les 80 scénarios de traitement sont décrits dans [docs/SCENARIOS_DONNEES.md](docs/SCENARIOS_DONNEES.md) et vérifiés par `backend/tests/test_data_scenarios.py`.
