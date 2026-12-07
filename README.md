# ORBIT AI

Plateforme web **Lakehouse médaillon** pour données structurées et semi-structurées : ingestion multi-sources, ETL visuel,
qualité, analyse SQL et BI, Machine Learning et analyste IA local dont les chiffres sont vérifiés.

## Description

ORBIT AI couvre tout le cycle de vie de la donnée, dans une seule interface et avec trois rôles (administrateur,
data engineer, analyste).

| Module | Ce qu'il fait |
|---|---|
| **Sources et ingestion** | Import de fichiers (CSV, Excel, JSON, XML, YAML, Parquet) avec découverte du schéma ; connecteurs PostgreSQL, MySQL et API REST ; chargements complets, incrémentaux et planifiés ; streaming Kafka avec mesure du débit et du lag. |
| **Lakehouse médaillon** | Datasets versionnés et immuables en **Bronze** (brut), **Silver** (nettoyé) et **Gold** (prêt pour l'analyse), stockés en Parquet dans MinIO ; catalogue organisé par **domaine de données**, profil des colonnes, comparaison de versions, lignage. |
| **Pipelines ETL** | Éditeur visuel (42 types de nœuds) exécuté par DuckDB : nettoyage, dédoublonnage, jointures, contrôles qualité avec quarantaine, clés de substitution, SCD2, sorties vers bases, API, Kafka ou fichiers ; planification, déclencheurs, relances. |
| **Modèles Gold** | Analyse de Silver (faits, dimensions, relations, grain) et génération d'un schéma en étoile ou en flocon ; publication dans un warehouse PostgreSQL. |
| **Qualité** | Règles (non vide, unicité, plage, format, valeurs autorisées, fraîcheur, SQL), scores par dimension, suivi des anomalies. |
| **SQL Studio** | SQL en lecture seule sur les datasets autorisés : résultats, graphiques, historique, requêtes enregistrées, export CSV. |
| **BI Explorer** | Graphiques sans SQL sur les tables Gold (jusqu'à 3 dimensions, filtres, 13 types de graphiques, tableau croisé). |
| **Espace analyste** | Tableaux de bord, rapports planifiés par e-mail, alertes sur seuil, glossaire métier, favoris. |
| **Machine Learning** | Classification et régression (scikit-learn), comparaison à une base naïve, importance des variables, AutoML, registre de modèles (staging, production, archivé), prédictions. |
| **Analyste IA** | Questions en langage naturel, traduites en SQL en lecture seule par un modèle local (Ollama, `qwen3:8b`) ; chaque nombre de la réponse est vérifié dans le résultat. |
| **Supervision et sécurité** | Exécutions (étapes, journaux, relance, annulation), calendrier, notifications, tableau de bord global ; authentification JWT, rôles, droits d'accès par dataset, secrets chiffrés, journal d'audit. |

Le dossier [`data_test/novashop/`](data_test/novashop/) contient une base de test complète (8 tables CSV avec des défauts
volontaires) et les scripts d'une étude de cas de bout en bout. Le détail des tests est dans
[`docs/CAHIER_DE_TESTS.md`](docs/CAHIER_DE_TESTS.md).

## Lancement

### Prérequis

- Docker Desktop (Docker Compose v2) ;
- [Ollama](https://ollama.com) installé sur le PC, pour l'analyste IA (le reste de la plateforme fonctionne sans).

### 1. Configuration

```powershell
copy .env.example .env
```

Dans `.env`, remplacer chaque `CHANGE_ME` :

| Variable | Valeur |
|---|---|
| `ORBIT_JWT_SECRET` | longue chaîne aléatoire : `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `ORBIT_FERNET_KEY` | `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"` |
| `ORBIT_DEMO_PASSWORD` | mot de passe des 3 comptes de démonstration |
| `POSTGRES_PASSWORD` (et le même dans `ORBIT_DATABASE_URL`) | mot de passe de la base de métadonnées |
| `MINIO_ROOT_PASSWORD` (et le même dans `ORBIT_S3_SECRET_KEY`) | mot de passe MinIO, 8 caractères au moins |
| `DEMO_SOURCE_DB_PASSWORD` | mot de passe des sources de démonstration PostgreSQL et MySQL |
| `WAREHOUSE_DB_PASSWORD` (et le même dans `ORBIT_WAREHOUSE_URL`) | mot de passe du warehouse PostgreSQL |

L'API refuse de démarrer tant qu'une valeur `CHANGE_ME` reste dans le fichier.

### 2. Modèle local (analyste IA)

```powershell
ollama pull qwen3:8b       # une seule fois (≈ 5 Go)
ollama serve               # si Ollama n'est pas déjà lancé
```

### 3. Démarrage

```powershell
docker compose up -d --build
docker compose ps          # les 12 services doivent être « healthy »
```

Au premier démarrage, l'API applique les migrations et crée les comptes de démonstration ; les sources de démonstration
se remplissent automatiquement.

| Adresse | Contenu |
|---|---|
| http://localhost:3000 | interface web |
| http://localhost:8000/docs | documentation de l'API (OpenAPI / Swagger) |
| http://localhost:9001 | console MinIO |
| http://localhost:8025 | e-mails envoyés par la plateforme (Mailpit) |

Comptes (mot de passe = `ORBIT_DEMO_PASSWORD`) : `admin@orbit.local`, `engineer@orbit.local`, `analyst@orbit.local`.

### 4. Données de démonstration (facultatif)

```powershell
python data_test/novashop/etude_de_cas/executer_etude_de_cas.py --password <ORBIT_DEMO_PASSWORD> `
       --etapes import silver qualite gold analyse ml ia
```

### Arrêt

```powershell
docker compose down        # arrête en gardant les données
docker compose down -v     # arrête et supprime toutes les données
```

Si un port est déjà utilisé, changer la variable `*_HOST_PORT` correspondante dans `.env`. Lancement sans Docker, tests,
scénario de démonstration et dépannage : [`docs/GUIDE_EXPLOITATION.md`](docs/GUIDE_EXPLOITATION.md).

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        F[Fichiers]
        PG[(PostgreSQL)]
        MY[(MySQL)]
        REST[API REST]
        K[[Kafka]]
    end
    UI[Interface Next.js] -->|REST + JWT| API[API FastAPI]
    API --> META[(PostgreSQL<br/>métadonnées)]
    API -->|tâches| R[(Redis)]
    R --> W[Worker Celery<br/>+ planificateur]
    Sources --> W
    API --> DUCK[DuckDB<br/>ETL et SQL]
    W --> DUCK
    DUCK <--> S3[(MinIO<br/>Bronze · Silver · Gold<br/>Parquet)]
    W --> WH[(Warehouse<br/>PostgreSQL)]
    API --> OLL[Ollama qwen3:8b<br/>sur le PC]
    W --> MAIL[Mailpit]
```

| Service Docker | Rôle |
|---|---|
| `frontend` | interface Next.js 15, React 19, TypeScript, Tailwind CSS, Recharts, React Flow, CodeMirror |
| `api` | API REST FastAPI (Pydantic, SQLAlchemy, Alembic) ; authentification et droits ; moteur SQL DuckDB en lecture seule |
| `worker` | Celery : ingestion, pipelines, entraînements ML, rapports et alertes ; Celery beat pour les planifications et le streaming |
| `postgres` | métadonnées : utilisateurs, catalogue, versions, pipelines, exécutions, qualité, modèles, audit |
| `minio` | lakehouse : un fichier Parquet immuable par version de dataset (`landing/`, `bronze/`, `silver/`, `gold/`, `quarantine/`) |
| `redis` | file de tâches |
| `kafka` | streaming (Kafka 3.8, mode KRaft) |
| `warehouse-db` | warehouse PostgreSQL où est publié le schéma en étoile Gold |
| `mailpit` | serveur SMTP de test pour les rapports et alertes |
| `demo-source-db`, `mysql-source`, `demo-rest-api` | sources de démonstration (PostgreSQL « shop », MySQL « inventory », API REST « support desk ») |

**Flux de la donnée** : une source ou un fichier est chargé en **Bronze** (copie brute versionnée) ; un pipeline le
nettoie, le dédoublonne et le contrôle pour produire **Silver** ; un modèle en étoile produit **Gold** (faits,
dimensions, marts), publié si besoin dans le warehouse. SQL Studio, le BI Explorer, les tableaux de bord, le ML et
l'analyste IA lisent Silver et Gold, toujours en lecture seule et avec les droits de l'utilisateur. Ollama tourne sur
le PC (accès direct à la carte graphique) : les données ne quittent pas la machine.

```
├── docker-compose.yml        services de la plateforme et sources de démonstration
├── .env.example              modèle de configuration
├── backend/
│   ├── alembic/versions/     migrations de la base de métadonnées
│   ├── app/
│   │   ├── api/v1/           routes REST (auth, imports, datasets, domaines, pipelines, qualité, sources, SQL, explore, ML, IA…)
│   │   ├── connectors/       PostgreSQL, MySQL, API REST, Kafka
│   │   ├── ingestion/        lecture des fichiers et découverte du schéma
│   │   ├── lakehouse/        catalogue et stockage des versions Parquet
│   │   ├── processing/       moteur des pipelines (DuckDB), médaillon, star schema
│   │   ├── services/         logique métier (SQL, BI Explorer, ML, analyste IA, modèles Gold, domaines…)
│   │   └── worker/           tâches Celery et planificateur
│   └── tests/                tests pytest
├── frontend/
│   ├── app/(app)/            une page par module
│   ├── components/           composants (graphiques, pipelines, catalogue…)
│   └── lib/                  API, authentification, thème
├── infrastructure/           initialisation des sources de démonstration
├── samples/                  fichiers et scripts de démonstration
├── data_test/novashop/       base de test NovaShop et étude de cas
└── docs/                     cahier de tests, architecture médaillon, modèles Gold, espace analyste
```
