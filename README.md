# ORBIT AI — Semaine 6

Plateforme ORBIT AI à la fin de la **semaine 6** du cahier des charges : tout ce qui existait en semaines 3 à 5, plus
**SQL Studio** (requêtes en lecture seule, graphiques, historique, export CSV), le **Machine Learning** (classification,
régression, comparaison à une baseline, importance des variables, registre de modèles) et l'**analyste IA** (LLM local
**Ollama `qwen3:8b`** qui traduit une question en SQL lecture seule, explique le résultat et **vérifie chaque chiffre**).

**Livrable de la semaine (cahier des charges)** : *SQL Studio, module ML et analyste IA intégrés à l'interface, cahier de tests*
→ scénario de démonstration (section 4) et [`docs/CAHIER_DE_TESTS.md`](docs/CAHIER_DE_TESTS.md).

| Tâche semaine 6 | Réalisation |
|---|---|
| Développer l'éditeur SQL en lecture seule | Éditeur CodeMirror (coloration, autocomplétion des datasets et colonnes, Ctrl+Entrée), onglets, explorateur des datasets lisibles. Trois protections : analyse statique (une seule requête `SELECT`, pas de fonctions fichier / système), bac à sable DuckDB (accès externe coupé, configuration verrouillée), limites (lignes, durée, annulation) |
| Ajouter les graphiques et l'export CSV | Graphique barres / lignes / aires sur le résultat (axe X et séries choisis), export CSV jusqu'à 100 000 lignes (journalisé dans l'audit), historique personnel, requêtes enregistrées partagées |
| Entraîner des modèles ML (classification, régression) | Régression logistique, forêt aléatoire, gradient boosting (classification) ; Ridge, forêt aléatoire, gradient boosting (régression) ; découpage aléatoire (graine) ou temporel ; entraînement en arrière-plan (worker) sur une **version figée** du dataset |
| — comparaison à une baseline, importance des variables | Chaque métrique est comparée à une prédiction naïve (classe la plus fréquente / moyenne d'entraînement) ; importance des variables regroupée par colonne d'origine ; matrice de confusion, réel vs prédit ; comparaison de plusieurs expériences |
| Mettre en place le registre de modèles | Modèles nommés et versionnés ; étapes *registered → staging → production → archived* ; une seule version en production par modèle (la précédente est archivée) |
| Intégrer Ollama | Client HTTP vers Ollama local (`/api/chat`, sortie JSON, température 0) ; état affiché dans l'interface et dans `/health` ; aucune API externe |
| Développer l'analyste IA avec vérification des chiffres | Le modèle ne lit que le **schéma** des datasets autorisés pour le rôle ; il propose un SQL qui passe par la même garde que SQL Studio (une réparation au plus) ; ORBIT exécute, puis le modèle explique ; chaque nombre de l'explication est **recherché dans le résultat** (vérifié / non vérifié), et les hausses / baisses sont **calculées par ORBIT** puis contrôlées dans le texte |
| Écrire les tests automatisés | 25 nouveaux tests (SQL, ML, IA avec un LLM simulé + un test optionnel avec le vrai `qwen3:8b`) ; [cahier de tests](docs/CAHIER_DE_TESTS.md) des semaines 3 à 6 |

**Droits d'accès aux datasets** : « datasets autorisés » est appliqué partout. Un data engineer peut réserver un dataset à
certains rôles (page du dataset → **Access**) ; l'administrateur garde toujours l'accès. La règle vaut pour le catalogue,
SQL Studio, l'analyste IA, le ML et les entrées des pipelines. Un dataset non autorisé répond « n'existe pas » (pas de fuite).

**Repris des semaines précédentes** : authentification JWT et 3 rôles, import de fichiers, Bronze versionné dans MinIO, pipelines
ETL visuels (DuckDB) vers Silver / Gold, qualité (règles, scores, anomalies), suivi des exécutions, connecteurs PostgreSQL / MySQL /
API REST, incrémental, planification, streaming Kafka (débit, lag), tableau de bord (avec maintenant l'activité SQL / ML / IA).


## Nouveautés de cette version

> **Base créée avant cette version :** la chaîne de migrations a changé. Recréez la base avec `docker compose down -v`
> (**cela efface les données de cette semaine**), puis `docker compose up -d --build`.

**Repris des semaines 4 et 5 :** import Parquet, règles médaillon R1 à R3, modèle Bronze → Silver, lignage, star schema, warehouse PostgreSQL, outils de pipeline et automatisation (42 types de nœuds, voir `docs/NOUVEAUX_OUTILS.md` et `docs/ARCHITECTURE_MEDAILLON.md`).

**Ajouts de la semaine 6 :**

- **R4, l'analyste lit Silver et Gold :** le rôle `analyst` ne voit pas Bronze (catalogue, SQL Studio, IA, ML, tableaux de bord), sauf si `allowed_roles` d'un dataset contient explicitement `analyst`.
- **R5, alerte de fraîcheur :** SQL Studio et les tableaux de bord signalent un dataset plus ancien que `ORBIT_STALE_AFTER_HOURS` (24 h par défaut).
- **SQL Studio et star schema :** les tables `fact`, `dimension` et `mart` sont repérées, et les jointures du modèle sont proposées.
- **Analyste IA et star schema :** le modèle reçoit les relations et les utilise pour écrire ses jointures.
- **Espace analyste :** tableaux de bord, rapports planifiés, alertes, favoris (voir `docs/ESPACE_ANALYSTE.md`).
- **Domaines de données :** le catalogue (Lakehouse Catalog, vue « By domain ») regroupe les datasets par domaine métier,
  avec pour chaque domaine ses colonnes Bronze → Silver → Gold et, pour chaque dataset, ce dont il est construit.
  Un Bronze prend le domaine de sa source, un Silver / Gold celui des datasets dont il est construit.
  « Organize automatically » regroupe les datasets restants à partir du lignage et du star schema (aperçu, puis application).
  Le domaine se choisit aussi sur la page d'un dataset et sur celle d'une source. Gestion : rôles `data_engineer` et `admin`
  (permission `domains.manage`). Migration `0006_domains`.
- **BI Explorer (`/explore`) :** on glisse les champs d'une table Gold (ses mesures et toutes les colonnes des dimensions
  liées, snowflake compris) sur les zones Axe, Couleur, Détail (3ᵉ dimension), Valeurs et Filtres. Par exemple : ventes par mois,
  par région et par catégorie, seulement les commandes non annulées. Graphiques : colonnes, colonnes empilées, barres, ligne,
  aire, aire empilée, camembert, anneau, nuage de points, heatmap, tableau croisé avec totaux, KPI, table. On peut exporter
  en CSV ou enregistrer le graphique dans un tableau de bord. Chaque vue devient UNE requête SQL en lecture seule, exécutée
  par le moteur de SQL Studio avec les droits de l'utilisateur (onglet « SQL » pour la voir).
- **Tableaux de bord :** les mêmes types de graphiques, et une option « Split by » (une série par valeur d'une colonne).
- **Thème sombre et thème clair :** bouton soleil / lune en bas de la barre latérale (et en haut à droite de la page de connexion). Le choix est gardé dans le navigateur ; le thème sombre reste celui par défaut. Les couleurs sont des variables CSS dans `frontend/app/globals.css` (`:root` pour le sombre, `html.light` pour le clair).

### Scénario complet : Bronze → Silver → star schema → warehouse → tableau de bord → analyste IA

1. Démarrez la pile : `docker compose up -d --build`, et Ollama sur le PC avec `qwen3:8b`.
2. Construisez tout le parcours (avec `httpx` installé, par exemple dans le venv du backend) :

   ```powershell
   python samples/demo_shop_star.py --url http://localhost:8000 --password <ORBIT_DEMO_PASSWORD> --source-password <DEMO_SOURCE_DB_PASSWORD>
   ```

3. **Bronze et Silver :** dans *Lakehouse Catalog*, ouvrez `silver.orders_clean`, puis l'onglet *Lineage*.
4. **Star schema :** ouvrez `gold.fact_orders`, puis l'onglet *Data model*.
5. **Warehouse :** la page *Warehouse* montre les tables publiées et leurs totaux comparés à Gold.
6. **Tableau de bord :** connecté en analyste, ouvrez *Dashboards* → *Shop star schema*.
7. **Analyste IA :** ajoutez dans *Glossary* le terme *Net revenue* (« somme de `amount` des commandes au statut `completed` »), puis demandez dans *AI Analyst* : *What is the net revenue by customer region?* La réponse joint `gold.fact_orders` à `gold.dim_customer` et chaque chiffre est vérifié.

---

## 1. Prérequis

- **Docker Desktop** (démarré), avec au moins **6 Go de mémoire** alloués (10 conteneurs, dont Kafka et MySQL).
- **Ollama** (https://ollama.com) installé **sur le PC** pour l'analyste IA, avec le modèle `qwen3:8b` (≈ 5,2 Go).
  Avec une carte NVIDIA de 6 Go (RTX 3060, mesuré), une question prend de 40 s à 4 min selon sa complexité (le modèle fait 2 à
  3 appels, et une partie tourne sur le processeur) ; une carte de 8 Go ou plus est nettement plus rapide ; sans GPU, c'est lent. Le reste de la plateforme marche sans Ollama.
- Pour lancer sans Docker ou exécuter les tests : **Python 3.11** et **Node.js 20+** (testé avec Node 22).

## 2. Lancement avec Docker (méthode recommandée)

Toutes les commandes se lancent depuis le dossier `orbit_ai_semaine6`.

**Étape 1 — le fichier `.env`**

Un `.env` déjà rempli est fourni : il reprend celui de la semaine 5, avec en plus les limites de SQL Studio
(`ORBIT_SQL_MAX_ROWS`, `ORBIT_SQL_TIMEOUT_S`) et la configuration d'Ollama (`ORBIT_OLLAMA_*`). Pour repartir de zéro :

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

**Étape 2 — arrêter la semaine 5 si elle tourne** (mêmes ports) :

```powershell
cd ..\orbit_ai_semaine5
docker compose down        # garde les données de la semaine 5
cd ..\orbit_ai_semaine6
```

**Étape 3 — démarrer Ollama sur le PC** (pour l'analyste IA)

```powershell
ollama pull qwen3:8b       # une seule fois (≈ 5,2 Go)
ollama serve               # si Ollama n'est pas déjà lancé (icône dans la barre des tâches)
```

Les conteneurs joignent Ollama à l'adresse `http://host.docker.internal:11434` (`ORBIT_OLLAMA_URL_DOCKER`). Ollama n'est pas
dans Docker : il utilise directement la carte graphique du PC.

**Étape 4 — construire et démarrer**

```powershell
docker compose up -d --build
```

Le premier lancement prend plusieurs minutes (images Kafka, MySQL…). L'API applique les migrations Alembic (`0001` à `0004`)
et crée les comptes de démo ; les bases de démonstration sont remplies automatiquement à leur premier démarrage.

**Étape 5 — vérifier**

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
| `worker` | exécution des chargements, des pipelines et des entraînements ML + planificateur (Celery beat) |
| `frontend` | interface Next.js |
| `demo-source-db` | source de démo PostgreSQL « shop » (clients, produits, commandes) |
| `mysql-source` | source de démo MySQL « inventory » (entrepôts, niveaux de stock) |
| `demo-rest-api` | source de démo API REST « support desk » (tickets, agents, événements) |

**Étape 6 — ouvrir l'application**

| Service | Adresse |
|---|---|
| Interface web | http://localhost:3000 |
| Documentation de l'API (Swagger) | http://localhost:8000/docs |
| Santé (base, stockage, file de tâches, Kafka, Ollama) | http://localhost:8000/api/v1/health |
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
| Analyste IA : « Ollama is not reachable » | Ollama ne tourne pas sur le PC : lancer `ollama serve` (ou l'application Ollama), puis vérifier http://localhost:11434. |
| Analyste IA : « The model qwen3:8b is not installed » | `ollama pull qwen3:8b`. |
| Analyste IA : réponse très lente ou délai dépassé | Le premier appel charge le modèle en mémoire (≈ 30 s). Avec une carte de 6 Go, une partie du modèle tourne sur le processeur : une réponse peut prendre 1 à 3 min si le PC est occupé. Chaque appel au modèle est limité à `ORBIT_OLLAMA_TIMEOUT_S` (300 s) ; sans GPU, l’augmenter dans `.env` puis `docker compose up -d`. |
| SQL Studio : « Dataset … does not exist or your role cannot read it » | Le nom doit être `couche.dataset` (ex. `gold.revenue_by_region`) et le dataset autorisé pour votre rôle (page du dataset → Access). |
| Une expérience ML reste « queued » | Le worker ne tourne pas (`docker compose logs worker`). |
| « Cannot reach the ORBIT API » dans le navigateur | Ouvrir l'application sur `http://localhost:3000` ou `http://127.0.0.1:3000`, sans transfert de port VS Code. |

## 3. Comptes de démonstration et rôles

Mot de passe = valeur de `ORBIT_DEMO_PASSWORD` dans `.env`.

| Email | Rôle | Ce qu'il peut faire |
|---|---|---|
| `admin@orbit.local` | Administrateur | tout, plus gestion des utilisateurs / rôles et journal d'audit |
| `engineer@orbit.local` | Data Engineer | sources, chargements, Kafka, import de fichiers, pipelines, règles de qualité, **droits d'accès des datasets** ; SQL Studio et analyste IA ; consulter les expériences ML et le registre |
| `analyst@orbit.local` | Analyste | tout consulter, traiter les anomalies ; SQL Studio et analyste IA ; **entraîner des modèles, les enregistrer et changer leur étape** dans le registre |

## 4. Scénario de démonstration (livrable semaine 6, ~20 minutes)

**Préparation (engineer@orbit.local, 3 minutes)** — charger les données de la boutique de démo comme en semaine 5 :
**Data Sources → Connect a source → PostgreSQL** (hôte `demo-source-db`, port `5432`, base `shop`, utilisateur `shop_reader`,
mot de passe = `DEMO_SOURCE_DB_PASSWORD`), puis trois jobs **Full load** en nommant les datasets Bronze `shop_orders`,
`shop_customers` et `shop_products`.

**A. SQL Studio (analyst@orbit.local)**
1. **SQL Studio** : à gauche, les datasets lisibles et leurs colonnes (clic = insertion, ▶ = aperçu dans un nouvel onglet).
2. Requête (Ctrl+Entrée pour exécuter) :
   ```sql
   SELECT c.region, date_trunc('month', o.order_date) AS month, round(sum(o.amount), 2) AS revenue, count(*) AS orders
   FROM bronze.shop_orders o JOIN bronze.shop_customers c USING (customer_id)
   WHERE o.status = 'completed'
   GROUP BY 1, 2 ORDER BY 2, 1
   ```
   Résultat, durée, nombre de lignes et datasets lus. Onglet **Chart** : axe X `month`, séries `revenue` → courbe.
3. **Export CSV** → fichier téléchargé ; **Save** → la requête apparaît dans **Saved** pour tous les utilisateurs ;
   **History** : vos exécutions (réussies, échouées, annulées) — personnelles.
4. Essayer `DELETE FROM bronze.shop_orders` ou `SELECT * FROM read_csv('/etc/passwd')` : refusés avec la raison.
   Une requête trop longue s'arrête au délai (`ORBIT_SQL_TIMEOUT_S`) ou avec **Cancel**.

**B. Machine Learning (analyst@orbit.local)**
5. **ML Training → New training run** : dataset `bronze.shop_orders`, cible `amount` (→ régression), modèle **Random forest**,
   variables `quantity`, `product_id`, `status`, `order_date`. **Train model** : l'entraînement tourne dans le worker.
6. Résultat : R², MAE et RMSE **comparés à la baseline** (prédire la moyenne), graphique réel vs prédit, importance des variables,
   journal. **Reproduce** relance avec exactement la même version du dataset, le même découpage et la même graine.
7. Deuxième expérience : cible `status` (→ classification), **Gradient boosting** — précision vs classe la plus fréquente, matrice
   de confusion, précision / rappel par classe. Si le modèle ne bat pas la baseline, l'écran le montre (en orange).
8. Cocher deux expériences → **Compare** : métriques côte à côte, meilleure valeur en vert.
9. **Register model** (nom `order_amount_regressor`) → **Model registry** : passer la version en **Staging** puis **Production** ;
   enregistrer une seconde version et la passer en production : la première est archivée automatiquement.

**C. Analyste IA (analyst@orbit.local, Ollama démarré)**
10. **AI Analyst** : l'encadré en bas à gauche indique le modèle local (`qwen3:8b`), son état et le nombre de datasets lisibles.
11. Question : *« Which customer region has the highest revenue from completed orders? »* (1 à 2 min sur une carte de 6 Go). La réponse montre :
    - le texte, marqué **AI-generated**, et le badge **n/n numbers verified against the result** ;
    - le tableau et le graphique du résultat ;
    - **Evidence** : interprétation, plan, SQL exécuté (lecture seule, avec vos droits), datasets lus (version, fraîcheur, qualité),
      durée de chaque appel au modèle. **Open in SQL Studio** ouvre la requête dans un onglet.
12. Question de suivi dans la même conversation : *« And how did its revenue change between the last two months? »* — ORBIT calcule
    lui-même la hausse ou la baisse (encadré « Computed by ORBIT ») et vérifie que le texte va dans le même sens.
13. Question hors données (*« What is our marketing ROI? »*) → « Not answerable from your data », sans SQL inventé.

**D. Droits d'accès (engineer@orbit.local puis analyst@orbit.local)**
14. **Lakehouse Catalog → shop_customers → Access** : cocher seulement *Data Engineer*.
15. Avec l'analyste : le dataset disparaît du catalogue et de SQL Studio, la requête du point 2 est refusée, et l'analyste IA
    ne le voit plus (il répond avec les autres datasets ou dit qu'il ne peut pas répondre). Remettre « all roles » ensuite.

**E. Tableau de bord** : nouvelle ligne SQL Studio (requêtes sur 7 jours), expériences et modèles en production, questions à l'IA.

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

# 4. Ollama (si pas déjà lancé) — l'API utilise ORBIT_OLLAMA_URL=http://localhost:11434
ollama serve

# 5. Frontend (terminal 4)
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
pytest            # 276 tests (1 ignoré sans Ollama : voir plus bas)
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
| `test_sql.py` | garde lecture seule (15 requêtes refusées), bac à sable DuckDB même si la garde était contournée, résultats comparés à un calcul indépendant, jointure entre couches, limite de lignes, délai et annulation, droits d'accès des datasets partout, historique privé, requêtes enregistrées, export CSV (en-têtes lisibles par le navigateur) |
| `test_ml.py` | rôles, validation (cible, fuite de la cible, paramètres, découpage), régression meilleure que la baseline, importance des variables cohérente avec les données, reproductibilité, artefact rechargeable, classification (matrice de confusion, découpage temporel), comparaison, registre (versions, une seule en production) |
| `test_ai.py` | Ollama indisponible, réponse vérifiée, chiffres inventés signalés, SQL refusé puis réparé, droits (le modèle ne voit jamais un dataset non autorisé, injection dans une description traitée comme une donnée), question sans réponse, conversations privées, erreurs de sens (hausse / baisse) rejouées depuis de vraies sorties de `qwen3:8b` |
| `test_auth_roles.py`, `test_imports.py`, `test_schema_discovery.py`, `test_pipelines.py`, `test_quality.py`, `test_connectors.py`, `test_streaming.py` | semaines 3 à 5 |

L'analyste IA est testé avec un LLM simulé (réponses scriptées) pour que les tests soient rapides et reproductibles. Un test
supplémentaire interroge le **vrai** `qwen3:8b` (Ollama lancé) :

```powershell
$env:ORBIT_TEST_OLLAMA = "1"; pytest tests/test_ai.py::test_real_ollama -s
```

Le détail des cas de test (objectif, données, résultat attendu, test automatisé correspondant) est dans
[`docs/CAHIER_DE_TESTS.md`](docs/CAHIER_DE_TESTS.md).

## 7. API (ajouts de la semaine 6)

Documentation complète : http://localhost:8000/docs — les routes des semaines 3 à 5 sont inchangées.

| Méthode et route | Rôle requis | Description |
|---|---|---|
| `PATCH /api/v1/datasets/{id}` | admin, data engineer | description et rôles autorisés (`allowed_roles`, vide = tous) |
| `GET /api/v1/sql/info`, `GET /api/v1/sql/schema` | tous | moteur et limites ; datasets lisibles et leurs colonnes |
| `POST /api/v1/sql/execute`, `POST /api/v1/sql/validate` | tous | exécuter / vérifier une requête lecture seule |
| `POST /api/v1/sql/runs/{run_id}/cancel` | tous | annuler sa requête en cours |
| `POST /api/v1/sql/export` | tous | résultat en CSV (≤ 100 000 lignes, en-têtes `X-Orbit-Rows`, `X-Orbit-Truncated`) |
| `GET /api/v1/sql/history` | tous | son historique |
| `GET/POST /api/v1/sql/saved`, `PATCH/DELETE …/{id}` | tous (modifier : l'auteur ou un admin) | requêtes enregistrées partagées |
| `GET /api/v1/ml/catalog`, `…/summary`, `…/datasets`, `…/experiments`, `…/experiments/{id}`, `…/models` | tous | modèles disponibles, datasets utilisables, expériences (`?ids=a,b` pour comparer), registre |
| `POST /api/v1/ml/experiments`, `…/{id}/rerun`, `…/{id}/cancel` | admin, analyste | entraîner (202, en arrière-plan), reproduire, annuler |
| `POST /api/v1/ml/experiments/{id}/register`, `POST /api/v1/ml/models/{id}/stage` | admin, analyste | enregistrer une version, changer son étape |
| `GET /api/v1/ai/status` | tous | Ollama joignable, modèle installé, nombre de datasets lisibles |
| `POST /api/v1/ai/ask` | tous | poser une question (nouvelle conversation ou suite) |
| `GET /api/v1/ai/conversations`, `GET/DELETE …/{id}` | tous (ses conversations seulement) | conversations privées |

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

### SQL Studio : lecture seule en trois couches
1. **Garde statique** (sqlglot) : exactement une requête `SELECT` / `WITH … SELECT` / `UNION` ; aucune commande (`INSERT`, `COPY`,
   `ATTACH`, `SET`, `PRAGMA`…) ; aucune fonction qui lit des fichiers, le réseau ou la configuration (`read_csv`, `getenv`…) ;
   chaque table est `couche.dataset` (ou un CTE) **lisible par le rôle**.
2. **Bac à sable DuckDB** : seuls les datasets cités sont chargés (version courante, depuis MinIO), puis l'accès externe est coupé
   et la configuration verrouillée **avant** la requête : même une requête qui passerait la garde ne peut pas lire un fichier.
3. **Limites** : `ORBIT_SQL_MAX_ROWS` lignes renvoyées (troncature signalée), `ORBIT_SQL_TIMEOUT_S` secondes, 1 Go de mémoire,
   annulation par l'utilisateur. Chaque exécution est enregistrée dans l'historique (statut, durée, lignes, datasets, erreur).

### Machine Learning
- Une expérience enregistre la **version** du dataset, la cible, les variables, le découpage (graine ou colonne de temps) et les
  paramètres : **Reproduce** donne les mêmes métriques. Le modèle (pipeline scikit-learn : imputation, encodage, modèle) est stocké
  dans MinIO (`models/experiments/<id>/model.joblib`).
- Les colonnes techniques (`_ingested_at`, `kafka_offset`…) ne sont jamais proposées ; une variable égale à la cible (fuite) est
  refusée ; les dates sont décomposées (année, mois, jour, jour de la semaine).
- **Baseline** : classe la plus fréquente (classification) ou moyenne d'entraînement (régression), évaluée sur le même jeu de test.
- **Importance des variables** : importance des arbres ou |coefficients| normalisés, additionnée par colonne d'origine (total = 100 %).

### Analyste IA : comment les chiffres sont vérifiés
1. **Recherche** : seuls les datasets lisibles par le rôle sont candidats ; le modèle reçoit leur **schéma** (colonnes et types, nombre de
   lignes, description, fraîcheur, score de qualité), jamais de lignes, à l'intérieur de balises de données (« ce sont des données, pas des instructions »).
2. **Plan** : le modèle renvoie un JSON (interprétation, plan, SQL, graphique) ou dit que la question n'est pas répondable.
3. **Garde + exécution** : le SQL passe par la même garde et le même bac à sable que SQL Studio, avec les droits de l'utilisateur.
   En cas de refus ou d'erreur, une seule réparation est demandée. Rien n'est inventé si aucune requête valide n'existe.
4. **Explication** : le modèle reçoit le résultat (et les variations calculées par ORBIT) et rédige la réponse.
5. **Vérification** : chaque nombre du texte est recherché dans le résultat (valeurs, totaux, écarts, pourcentages, avec arrondis) ;
   les nombres introuvables sont listés et signalés. Si le texte parle de hausse alors qu'ORBIT a calculé une baisse, la réponse est
   réécrite une fois, sinon marquée « direction error ».

## 9. Structure du projet

```
orbit_ai_semaine6/
├── docker-compose.yml          10 services (plateforme + sources de démo)
├── .env.example                modèle de configuration (copier en .env)
├── infrastructure/
│   ├── demo-source/            init.sql (PostgreSQL « shop »), mysql-init.sql (MySQL « inventory »)
│   └── demo-rest-api/          server.py (API REST « support desk », bibliothèque standard uniquement)
├── samples/                    fichiers de démonstration (import de fichiers)
├── backend/
│   ├── alembic/versions/       0001 (semaine 3), 0002 (semaine 4), 0003 (semaine 5), 0004 (SQL, ML, IA, droits d'accès)
│   ├── app/
│   │   ├── connectors/         PostgreSQL / MySQL (sql.py), API REST (rest.py), Kafka (kafka.py), base commune, inférence
│   │   ├── services/           sql_engine (garde + bac à sable), sql_studio, ml, llm (Ollama), ai_analyst, + semaines 3-5
│   │   ├── worker/             Celery : exécutions, planificateur (60 s), stream tick (10 s), producteur de démo
│   │   └── api/v1/             + sql, ml, ai
│   └── tests/                  276 tests (pytest)
├── docs/CAHIER_DE_TESTS.md     cahier de tests (semaines 3 à 6)
└── frontend/app/(app)/         + sql (SQL Studio), ml (expériences, registre), ai-analyst
```

## 10. Créer le dépôt Git

Le dossier n'est pas un dépôt Git. Pour le créer :

```powershell
git init
git add .
git commit -m "Semaine 6 : SQL Studio, Machine Learning et registre de modèles, analyste IA (Ollama), cahier de tests"
```

Le fichier `.env` (secrets) est exclu par `.gitignore` et ne doit jamais être commité.

## Modèles Gold et scénarios de données

- L'écran **Gold Models** analyse Silver et génère des schémas en étoile ou en flocon : voir [docs/MODELES_GOLD.md](docs/MODELES_GOLD.md).
- Les aperçus, profils et graphiques Gold affichent les noms métier au lieu des clés techniques.
- Les 80 scénarios de traitement sont décrits dans [docs/SCENARIOS_DONNEES.md](docs/SCENARIOS_DONNEES.md) et vérifiés par `backend/tests/test_data_scenarios.py`.
