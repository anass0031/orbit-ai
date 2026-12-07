"""Étude de cas semaine 6 : la base NovaShop (8 tables CSV) traverse toute la plateforme ORBIT AI.

    1. domaine « NovaShop » ; import des 8 CSV en Bronze (File Import)
    2. Silver : pipelines personnalisés (clients, commandes, lignes) et modèle « Clean to Silver » (5 petites tables)
    3. règles de qualité sur Silver
    4. Gold : modèle en étoile proposé par l'écran Gold Models ; publication dans le warehouse PostgreSQL
    5. analyse : requête SQL Studio enregistrée, tableau de bord, glossaire, alerte, ML, analyste IA
Chaque étape écrit ses chiffres dans resultats_plateforme.json (comparés à resultats_attendus.json).

Usage (depuis la racine du dépôt orbit-ai, la stack Docker lancée) :
    python data_test/novashop/etude_de_cas/executer_etude_de_cas.py --password <ORBIT_DEMO_PASSWORD> \
           --etapes import silver qualite gold analyse ml ia
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx

API = "http://localhost:8000/api/v1"
DATA = Path(__file__).resolve().parent.parent  # data_test/novashop : les 8 CSV
OUT = Path(__file__).parent / "resultats_plateforme.json"
TABLES = ["categories", "fournisseurs", "produits", "magasins", "clients", "commandes", "lignes_commande", "paiements"]
KEYS = {"categories": "categorie_id", "fournisseurs": "fournisseur_id", "produits": "produit_id", "magasins": "magasin_id",
        "clients": "client_id", "commandes": "commande_id", "lignes_commande": "ligne_id", "paiements": "paiement_id"}


class Orbit:
    def __init__(self, password: str, email: str = "engineer@orbit.local"):
        self.password = password
        self.c = httpx.Client(base_url=API, timeout=900)
        tok = self.ok(self.c.post("/auth/login", json={"email": email, "password": password}))["access_token"]
        self.h = {"Authorization": f"Bearer {tok}"}

    @staticmethod
    def ok(r):
        if r.status_code >= 300:
            raise RuntimeError(f"{r.request.method} {r.request.url} → {r.status_code}: {r.text[:600]}")
        return r.json() if r.content else None

    def get(self, path, **kw):
        return self.ok(self.c.get(path, headers=self.h, **kw))

    def post(self, path, body=None, **kw):
        return self.ok(self.c.post(path, headers=self.h, json=body, **kw))

    def put(self, path, body):
        return self.ok(self.c.put(path, headers=self.h, json=body))

    def dataset(self, layer, name):
        return next((d for d in self.get("/datasets", params={"layer": layer}) if d["name"] == name), None)

    def wait_run(self, run):
        for _ in range(600):
            if run["status"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(1)
            run = self.get(f"/runs/{run['id']}")
        if run["status"] != "succeeded":
            raise RuntimeError(f"Run {run['id']} {run['status']}: {run.get('error_message')}")
        return run

    def pipeline(self, name, graph):
        found = next((p for p in self.get("/pipelines") if p["name"] == name), None)
        p = self.put(f"/pipelines/{found['id']}", {"graph": graph}) if found else self.post("/pipelines", {"name": name, "graph": graph})
        return p, self.wait_run(self.post(f"/pipelines/{p['id']}/run"))


def load():
    return json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}


def save(res):
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def node(i, t, x, y=160, label=None, **config):
    return {"id": i, "type": t, "label": label or i, "position": {"x": x, "y": y}, "config": config}


def chain(*nodes):
    return {"nodes": list(nodes), "edges": [{"source": a["id"], "target": b["id"]} for a, b in zip(nodes, nodes[1:])]}


# ── 1. Bronze ──
def etape_import(o: Orbit, res: dict):
    dom = next((d for d in o.get("/domains") if d["name"] == "NovaShop"), None) or o.post(
        "/domains", {"name": "NovaShop", "description": "Boutique en ligne NovaShop : catalogue, clients, commandes et paiements", "color": "blue"})
    res["domaine_id"] = dom["id"]
    res["bronze"] = {}
    for t in TABLES:
        name = f"ns_{t}"
        ds = o.dataset("bronze", name)
        if ds is None:
            f = DATA / f"{t}.csv"
            imp = o.ok(o.c.post("/imports", headers=o.h, files={"file": (f.name, f.read_bytes(), "text/csv")}))
            res.setdefault("imports", {})[t] = {"id": imp["id"], "warnings": imp["warnings"], "pk": imp["inferred_primary_key"],
                                               "schema": [{k: c.get(k) for k in ("name", "type", "nullable")} for c in imp["schema"]]}
            ds = o.post(f"/imports/{imp['id']}/ingest", {"dataset_name": name, "description": f"Export brut NovaShop : {t}", "domain_id": dom["id"]})["dataset"]
        res["bronze"][t] = {"id": ds["id"], "rows": ds["row_count"]}
        print("bronze", name, ds["row_count"])


# ── 2. Silver ──
def etape_silver(o: Orbit, res: dict):
    b = {t: v["id"] for t, v in res["bronze"].items()}
    # méthode 1 : modèle « Clean to Silver » en un clic (petites tables de référence)
    for t in ("categories", "fournisseurs", "produits", "magasins", "paiements"):
        name = f"NovaShop · {t} → Silver"
        found = next((p for p in o.get("/pipelines") if p["name"] == name), None)
        p = found or o.post("/pipelines/templates/bronze-to-silver", {"dataset_id": b[t], "keys": [KEYS[t]], "name": name, "silver_name": t})
        o.wait_run(o.post(f"/pipelines/{p['id']}/run"))
    # méthode 2 : pipelines construits nœud par nœud
    clients = chain(
        node("bronze", "dataset_input", 40, label="bronze.ns_clients", dataset_id=b["clients"]),
        node("textes", "clean", 280, label="Noms et villes : espaces + casse", columns=["prenom", "nom", "ville"], case="title"),
        node("dates", "clean", 520, label="Dates : 2 formats → DATE", columns=["email"], case="lower", date_columns=["date_inscription", "date_naissance"],
             date_formats=["%Y-%m-%d", "%d/%m/%Y"]),
        node("telephone", "derived_column", 760, label="Téléphone en texte (+212…)", columns=[
            {"name": "telephone", "expression": "CASE WHEN telephone IS NULL THEN NULL ELSE '+' || CAST(telephone AS VARCHAR) END"}]),
        node("dedoublonner", "dedupe", 1000, keys=["client_id"]),
        node("controle", "quality_check", 1240, label="Contrôle qualité", rules=[
            {"name": "client_id renseigné", "type": "not_null", "column": "client_id", "on_failure": "fail"},
            {"name": "e-mail valide", "type": "regex", "column": "email", "params": {"pattern": r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$"}, "on_failure": "warn"}]),
        node("silver", "output", 1480, label="silver.clients", layer="silver", name="clients"))
    commandes = chain(
        node("bronze", "dataset_input", 40, label="bronze.ns_commandes", dataset_id=b["commandes"]),
        node("statut", "derived_column", 280, label="Statut normalisé", columns=[
            {"name": "statut", "expression": "replace(lower(strip_accents(trim(statut))), ' ', '_')"}]),
        node("dedoublonner", "dedupe", 520, keys=["commande_id"]),
        node("controle", "quality_check", 760, label="Contrôle qualité", rules=[
            {"name": "commande_id renseigné", "type": "not_null", "column": "commande_id", "on_failure": "fail"},
            {"name": "statut connu", "type": "allowed_values", "column": "statut", "params": {"values": ["livree", "en_cours", "annulee", "retournee"]}, "on_failure": "fail"}]),
        node("silver", "output", 1000, label="silver.commandes", layer="silver", name="commandes"))
    lignes = chain(
        node("bronze", "dataset_input", 40, label="bronze.ns_lignes_commande", dataset_id=b["lignes_commande"]),
        node("quantite", "filter", 280, label="quantite > 0", condition="quantite > 0"),
        node("montant", "derived_column", 520, label="Montant net", columns=[
            {"name": "montant_net", "expression": "round(quantite * prix_unitaire * (1 - coalesce(remise_pct, 0) / 100), 2)"}]),
        node("statut", "lookup", 760, label="Statut de la commande", column="commande_id", ref_key="commande_id", ref_value="statut", into="statut_commande"),
        node("dedoublonner", "dedupe", 1000, keys=["ligne_id"]),
        node("controle", "quality_check", 1240, label="Produit connu → quarantaine", rules=[
            {"name": "ligne_id renseigné", "type": "not_null", "column": "ligne_id", "on_failure": "fail"},
            {"name": "produit renseigné", "type": "not_null", "column": "produit_id", "on_failure": "quarantine"}]),
        node("silver", "output", 1480, label="silver.lignes_commande", layer="silver", name="lignes_commande"))
    commandes_silver = o.dataset("silver", "commandes")
    lignes["nodes"].append(node("commandes", "dataset_input", 520, 330, label="silver.commandes", dataset_id=commandes_silver["id"]) if commandes_silver else None)
    lignes["nodes"] = [n for n in lignes["nodes"] if n]
    if commandes_silver:
        lignes["edges"].append({"source": "commandes", "target": "statut"})
    else:  # première exécution : la commande Silver n'existe pas encore
        lignes = {"nodes": [n for n in lignes["nodes"] if n["id"] != "statut"], "edges": [e for e in lignes["edges"] if "statut" not in (e["source"], e["target"])] + [{"source": "montant", "target": "dedoublonner"}]}
    res["silver_runs"] = {}
    for t, g in (("clients", clients), ("commandes", commandes), ("lignes_commande", lignes)):
        p, run = o.pipeline(f"NovaShop · {t} → Silver (personnalisé)", g)
        res["silver_runs"][t] = {"pipeline_id": p["id"], "run_id": run["id"]}
    res["silver"] = {}
    for t in TABLES:
        ds = o.dataset("silver", t)
        res["silver"][t] = {"id": ds["id"], "rows": ds["row_count"]}
        print("silver", t, ds["row_count"])


# ── 3. qualité ──
def etape_qualite(o: Orbit, res: dict):
    s = {t: v["id"] for t, v in res["silver"].items()}
    rules = [
        (s["clients"], {"name": "E-mail client valide", "rule_type": "regex", "column": "email", "params": {"pattern": r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$"}, "severity": "medium"}),
        (s["clients"], {"name": "Ville client renseignée", "rule_type": "not_null", "column": "ville", "severity": "low"}),
        (s["commandes"], {"name": "Client de la commande renseigné", "rule_type": "not_null", "column": "client_id", "severity": "high"}),
        (s["commandes"], {"name": "Frais de livraison positifs", "rule_type": "range", "column": "frais_livraison", "params": {"min": 0, "max": 100}, "severity": "low"}),
        (s["produits"], {"name": "Prix produit renseigné", "rule_type": "not_null", "column": "prix_unitaire", "severity": "high"}),
        (s["lignes_commande"], {"name": "Remise entre 0 et 50 %", "rule_type": "range", "column": "remise_pct", "params": {"min": 0, "max": 50}, "severity": "medium"}),
        (s["paiements"], {"name": "Montant du paiement renseigné", "rule_type": "not_null", "column": "montant", "severity": "medium"}),
    ]
    existing = {r["name"] for r in o.get("/quality/rules")}
    for ds_id, r in rules:
        if r["name"] not in existing:
            o.post("/quality/rules", {"dataset_id": ds_id, **r})
    names = {r["id"]: r["name"] for r in o.get("/quality/rules")}
    res["qualite"] = {}
    for t in ("clients", "commandes", "produits", "lignes_commande", "paiements"):
        out = o.post(f"/quality/datasets/{s[t]}/run")
        res["qualite"][t] = [{"regle": names.get(x["rule_id"], x["rule_id"]), "score": x.get("score"), "echecs": x.get("failed_count"), "total": x.get("total_count")} for x in out]
    print(json.dumps(res["qualite"], ensure_ascii=False)[:1500])


# ── 4. Gold ──
def etape_gold(o: Orbit, res: dict):
    dom = res["domaine_id"]
    a = o.get("/gold-models/analysis", params={"domain_id": dom})
    res["gold_analyse"] = {"tables": {t["name"]: t["role"] for t in a["silver_tables"]},
                           "relations": [{"join": r["join"], "orphelins": r.get("orphan_rows")} for r in a["relationships"]],
                           "modeles": [{"id": m["id"], "type": m["schema_type"], "faits": [f["name"] for f in m["facts"]], "dimensions": [d["name"] for d in m["dimensions"]]} for m in a["models"]]}
    star = next(m for m in a["models"] if m["schema_type"] == "star")
    name = "NovaShop · modèle en étoile"
    found = next((p for p in o.get("/pipelines") if p["name"] == name), None)
    if found is None:
        out = o.post("/gold-models/generate", {"model_id": star["id"], "domain_id": dom, "name": name, "run": False})
        found = {"id": out["pipeline_id"]}
    p = o.get(f"/pipelines/{found['id']}")
    graph = p["graph"]
    outs = [n for n in graph["nodes"] if n["type"] == "output"]
    if not any(n["type"] == "warehouse_publish" for n in graph["nodes"]):  # méthode 2 : on complète le pipeline généré
        x = max(n.get("position", {}).get("x", 0) for n in graph["nodes"]) + 280
        graph["nodes"].append(node("warehouse", "warehouse_publish", x, 200, label="Publication warehouse PostgreSQL"))
        graph["edges"] += [{"source": n["id"], "target": "warehouse"} for n in outs]
        o.put(f"/pipelines/{p['id']}", {"graph": graph})
    run = o.wait_run(o.post(f"/pipelines/{p['id']}/run"))
    res["gold_run"] = {"pipeline_id": p["id"], "run_id": run["id"], "artefacts": [x.get("message") for x in run.get("artifacts") or []]}
    res["gold"] = {d["name"]: {"id": d["id"], "rows": d["row_count"], "role": d.get("model_role")} for d in o.get("/datasets", params={"layer": "gold"})
                   if d.get("domain_id") == dom}
    print(json.dumps(res["gold"], ensure_ascii=False, indent=1), res["gold_run"]["artefacts"])


# ── 5. analyse ──
SQL_MOIS = """SELECT strftime(c.date_commande, '%Y-%m') AS mois,
       count(DISTINCT c.commande_id) AS commandes,
       round(sum(l.montant_net), 2) AS ca_net
FROM silver.commandes c
JOIN silver.lignes_commande l ON l.commande_id = c.commande_id
WHERE c.statut = 'livree'
GROUP BY 1
ORDER BY 1"""


def explore(o: Orbit, fid: str, body: dict) -> dict:
    return o.post(f"/explore/{fid}/query", body)


def etape_analyse(o: Orbit, res: dict):
    g = {k: v["id"] for k, v in res["gold"].items()}
    lignes = g["fact_lignes_commande"]
    livree = [{"field": "statut_commande.statut_commande", "op": "in", "values": ["livree"]}]
    # domaines : le reste du catalogue (démo) est regroupé automatiquement
    res["domaines_plan"] = o.post("/domains/organize", {"apply": False})
    o.post("/domains/organize", {"apply": True})
    # SQL Studio : requête enregistrée
    saved = next((q for q in o.get("/sql/saved") if q["title"] == "NovaShop · CA net livré par mois"), None) or o.post(
        "/sql/saved", {"title": "NovaShop · CA net livré par mois", "sql": SQL_MOIS})
    r = o.post("/sql/execute", {"sql": SQL_MOIS})
    res["sql_mois"] = {"saved_id": saved["id"], "rows": r["rows"], "duration_ms": r["duration_ms"]}
    # BI Explorer : les mêmes chiffres sans SQL
    res["explore"] = {
        "categorie": explore(o, lignes, {"dimensions": [{"field": "produit.nom_categorie"}], "measures": [{"field": "montant_net"}], "filters": livree}),
        "ville": explore(o, lignes, {"dimensions": [{"field": "client.ville"}], "measures": [{"field": "montant_net"}], "filters": livree, "limit": 5}),
        "mois_canal": explore(o, g["fact_commandes"], {"dimensions": [{"field": "date_commande.date", "grain": "month"}, {"field": "canal.canal"}], "measures": [{"field": "__rows"}]}),
        "total": explore(o, lignes, {"measures": [{"field": "montant_net"}, {"field": "commande_id", "aggregation": "count_distinct"}], "filters": livree}),
    }
    for k, v in res["explore"].items():
        res["explore"][k] = {"sql": v["sql"], "dimensions": v["dimensions"], "measures": v["measures"], "rows": v["rows"]}
    # tableau de bord construit à partir des vues de l'explorateur
    widgets = [
        {"title": "CA net livré", "type": "kpi", "source": {"sql": res["explore"]["total"]["sql"]}, "y": res["explore"]["total"]["measures"], "width": 4, "height": "sm"},
        {"title": "CA net livré par mois", "type": "area", "source": {"saved_query_id": saved["id"]}, "x": "mois", "y": ["ca_net"], "width": 8, "height": "sm"},
        {"title": "CA net livré par catégorie", "type": "donut", "source": {"sql": res["explore"]["categorie"]["sql"]}, "x": res["explore"]["categorie"]["dimensions"][0],
         "y": res["explore"]["categorie"]["measures"], "width": 4},
        {"title": "Top 5 villes (CA net livré)", "type": "bar_horizontal", "source": {"sql": res["explore"]["ville"]["sql"]}, "x": res["explore"]["ville"]["dimensions"][0],
         "y": res["explore"]["ville"]["measures"], "width": 4},
        {"title": "Commandes par mois et par canal", "type": "bar_stacked", "source": {"sql": res["explore"]["mois_canal"]["sql"]}, "x": res["explore"]["mois_canal"]["dimensions"][0],
         "y": res["explore"]["mois_canal"]["measures"], "options": {"series": res["explore"]["mois_canal"]["dimensions"][1:]}, "width": 4},
    ]
    title = "NovaShop · Ventes"
    found = next((d for d in o.get("/dashboards") if d["title"] == title), None)
    body = {"title": title, "description": "Commandes livrées, à partir du modèle en étoile Gold", "widgets": widgets}
    d = o.put(f"/dashboards/{found['id']}", body) if found else o.post("/dashboards", body)
    res["dashboard_id"] = d["id"]
    # glossaire
    if not any(t["name"] == "CA net" for t in o.get("/glossary")):
        o.post("/glossary", {"name": "CA net", "definition": "Chiffre d'affaires des commandes livrées : somme de quantité × prix unitaire × (1 − remise). Hors frais de livraison, annulations et retours.",
                             "synonyms": ["chiffre d'affaires net", "revenu net"], "links": [{"dataset": "gold.fact_lignes_commande", "column": "montant_net"}]})
    # rapport hebdomadaire et alerte
    subs = {s["title"] for s in o.get("/reports")}
    if "Rapport hebdomadaire NovaShop" not in subs:
        o.post("/reports", {"kind": "report", "title": "Rapport hebdomadaire NovaShop", "dashboard_id": d["id"], "schedule": {"enabled": True, "kind": "weekly", "weekdays": [1], "time": "07:00"},
                            "channels": {"in_app": True, "emails": ["direction@novashop.ma"], "format": "both"}})
    if "Alerte : CA mensuel sous 150 000 MAD" not in subs:
        a = o.post("/reports", {"kind": "alert", "title": "Alerte : CA mensuel sous 150 000 MAD", "saved_query_id": saved["id"], "schedule": {"enabled": True, "kind": "daily", "time": "08:00"},
                                "condition": {"column": "ca_net", "op": "<", "value": 150000, "aggregate": "min"}, "channels": {"in_app": True, "emails": [], "format": "table"}})
        o.post(f"/reports/{a['id']}/run")
    print(json.dumps({k: v["rows"][:6] for k, v in res["explore"].items()}, ensure_ascii=False))


def etape_ml(o: Orbit, res: dict):
    o = Orbit(o.password, "analyst@orbit.local")  # entraîner un modèle : rôle analyste (permission ml.write)
    lignes = res["gold"]["fact_lignes_commande"]["id"]
    runs = o.post("/ml/automl", {"dataset_id": lignes, "task": "regression", "target": "montant_net", "features": ["quantite", "prix_unitaire", "remise_pct"]})
    res["ml_automl"] = runs
    print(json.dumps(runs, ensure_ascii=False)[:800])


def etape_ia(o: Orbit, res: dict):
    o = Orbit(o.password, "analyst@orbit.local")
    q = "Quel est le chiffre d'affaires net des commandes livrées par catégorie de produit ?"
    a = o.post("/ai/ask", {"question": q})
    res["ia"] = a
    print(json.dumps(a, ensure_ascii=False)[:2500])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--password", required=True)
    ap.add_argument("--etapes", nargs="*", default=["import", "silver", "qualite"])
    a = ap.parse_args()
    o, res = Orbit(a.password), load()
    for e in a.etapes:
        globals()[f"etape_{e}"](o, res)
        save(res)


if __name__ == "__main__":
    main()
