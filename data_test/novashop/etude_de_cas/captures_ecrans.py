"""Captures 16:9 (1600x900, rendu x1.5), thème clair, des écrans de l'étude de cas semaine 6.

Usage (depuis la racine du dépôt orbit-ai, après executer_etude_de_cas.py) :
    python data_test/novashop/etude_de_cas/captures_ecrans.py --password <ORBIT_DEMO_PASSWORD> --out <dossier> [nom1 nom2 ...]
Sans nom : toutes les captures. Par défaut, elles sont écrites dans etude_de_cas/captures/ (même nom = remplacée).
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

WEB, API = "http://localhost:3000", "http://localhost:8000/api/v1"
HERE = Path(__file__).parent
OUT = HERE / "captures"
RES = json.loads((HERE / "resultats_plateforme.json").read_text(encoding="utf-8"))
SQL = """SELECT strftime(c.date_commande, '%Y-%m') AS mois,
       count(DISTINCT c.commande_id) AS commandes,
       round(sum(l.montant_net), 2) AS ca_net
FROM silver.commandes c
JOIN silver.lignes_commande l ON l.commande_id = c.commande_id
WHERE c.statut = 'livree'
GROUP BY 1 ORDER BY 1"""


def tab(label: str):
    def act(p: Page):
        p.get_by_role("button", name=label, exact=True).first.click()
        p.wait_for_timeout(2500)
    return act


def field_row(p: Page, label: str):
    return p.locator("div[draggable=true]").filter(has=p.locator("span", has_text=re.compile(f"^{re.escape(label)}$"))).first


def place(p: Page, label: str, action: str):
    row = field_row(p, label)
    row.scroll_into_view_if_needed()
    row.hover()
    row.get_by_role("button", name=action, exact=True).click()
    p.wait_for_timeout(700)


def explorer_reset(p: Page, limit: str = "5000"):
    p.get_by_role("button", name="Clear").click()
    p.locator("select[aria-label=Limit]").select_option(value=limit)


def explorer_3d(p: Page):
    """2 dimensions + filtre : CA net livré par mois et par catégorie."""
    explorer_reset(p)
    place(p, "Montant net", "Value")
    place(p, "Date", "Axis")
    place(p, "Nom categorie", "Colour")
    add_filter_livree(p)
    p.get_by_role("button", name="Stacked columns").click()
    p.wait_for_timeout(3000)


def explorer_pivot(p: Page):
    """Tableau croisé ville × catégorie (commandes livrées), avec totaux."""
    explorer_reset(p)
    place(p, "Montant net", "Value")
    place(p, "Ville", "Axis")
    place(p, "Nom categorie", "Colour")
    add_filter_livree(p)
    p.get_by_role("button", name="Pivot table").click()
    p.wait_for_timeout(3000)


def explorer_trois(p: Page):
    """3 dimensions : mois × ville × catégorie, en heatmap (lignes = ville · catégorie)."""
    explorer_reset(p)
    place(p, "Montant net", "Value")
    place(p, "Date", "Axis")
    p.locator("select:has(option[value=quarter])").first.select_option("quarter")
    p.wait_for_timeout(800)
    place(p, "Ville", "Colour")
    field_row(p, "Nom categorie").drag_to(p.get_by_text("Detail (3rd dimension)"))
    p.wait_for_timeout(800)
    add_filter_livree(p)
    p.get_by_role("button", name="Heatmap").click()
    p.wait_for_timeout(3000)


def add_filter_livree(p: Page):
    place(p, "Statut commande", "Filter")
    p.locator("label", has_text="livree").first.click()
    p.get_by_role("button", name="Apply").click()
    p.wait_for_timeout(1500)


def sql_studio(p: Page):
    p.locator(".cm-content").click()
    p.keyboard.press("Control+A")
    p.keyboard.press("Delete")
    p.keyboard.insert_text(SQL)
    p.keyboard.press("Control+Enter")
    p.wait_for_timeout(4000)


def sql_chart(p: Page):
    sql_studio(p)
    btn = p.get_by_role("button", name="Chart", exact=True)
    if btn.count():
        btn.first.click()
    p.wait_for_timeout(1500)
    p.locator("button.font-mono", has_text=re.compile("^ca_net$")).click()
    p.locator("button.font-mono", has_text=re.compile("^commandes$")).click()
    p.get_by_role("button", name="Area", exact=True).first.click()
    p.wait_for_timeout(2000)


def ia(p: Page):
    p.get_by_text("Quel est le chiffre d'affaires net").first.click()
    p.wait_for_timeout(4000)
    p.mouse.move(1500, 500)
    p.mouse.wheel(0, -20000)
    p.wait_for_timeout(1500)


def ia_bas(p: Page):
    ia(p)
    p.get_by_text("Evidence: interpretation, query and datasets").last.click()
    p.wait_for_timeout(1000)
    p.get_by_text("Evidence: interpretation, query and datasets").last.scroll_into_view_if_needed()
    p.mouse.wheel(0, 350)
    p.wait_for_timeout(1500)


def zoom(p: Page):
    p.locator(".react-flow__controls-zoomin").click()
    p.wait_for_timeout(1200)


def catalogue(p: Page):
    seg = p.get_by_role("button", name="By domain", exact=True)
    if seg.count():
        seg.first.click()
    p.wait_for_timeout(2500)
    p.get_by_role("button", name="Demo Shop").click()  # replié : NovaShop visible en entier
    p.wait_for_timeout(1000)


def gold_models(p: Page):
    p.locator("select[aria-label='Data domain']").select_option(label="Domain: NovaShop")
    p.wait_for_timeout(9000)


def gold_models_tables(p: Page):
    gold_models(p)
    p.get_by_role("button", name="Silver tables (8)").click()
    p.wait_for_timeout(2000)


def theme_sombre(p: Page):
    p.evaluate("localStorage.setItem('orbit-theme','dark')")
    p.reload()
    p.wait_for_timeout(3500)


def shots() -> dict:
    b, s, g = RES["bronze"], RES["silver"], RES["gold"]
    imp = RES.get("imports", {})
    return {
        "01_connexion": ("/login", None),
        "02_imports": ("/imports", None),
        "03_import_clients": (f"/imports/{imp['clients']['id']}", None) if "clients" in imp else ("/imports", None),
        "04_bronze_commandes": (f"/datasets/{b['commandes']['id']}", None),
        "05_catalogue_domaines": ("/datasets", catalogue),
        "06_pipeline_clients": (f"/pipelines/{RES['silver_runs']['clients']['pipeline_id']}", zoom),
        "07_pipeline_lignes": (f"/pipelines/{RES['silver_runs']['lignes_commande']['pipeline_id']}", zoom),
        "08_run_lignes": (f"/runs/{RES['silver_runs']['lignes_commande']['run_id']}", None),
        "09_silver_clients_profil": (f"/datasets/{s['clients']['id']}", tab("Profile")),
        "10_qualite": ("/quality", tab("Anomalies")),
        "11_gold_models": ("/gold-models", gold_models),
        "12_gold_tables_silver": ("/gold-models", gold_models_tables),
        "13_pipeline_gold": (f"/pipelines/{RES['gold_run']['pipeline_id']}", None),
        "14_fact_lignes": (f"/datasets/{g['fact_lignes_commande']['id']}", None),
        "15_fact_lignes_modele": (f"/datasets/{g['fact_lignes_commande']['id']}", tab("Data model")),
        "16_fact_lignes_lignage": (f"/datasets/{g['fact_lignes_commande']['id']}", tab("Lineage")),
        "17_warehouse": ("/warehouse", None),
        "18_sql_studio": ("/sql", sql_studio),
        "19_sql_graphique": ("/sql", sql_chart),
        "20_explorer": (f"/explore?dataset={g['fact_lignes_commande']['id']}", explorer_3d),
        "21_explorer_pivot": (f"/explore?dataset={g['fact_lignes_commande']['id']}", explorer_pivot),
        "21b_explorer_3_dimensions": (f"/explore?dataset={g['fact_lignes_commande']['id']}", explorer_trois),
        "22_dashboard": (f"/dashboards/{RES['dashboard_id']}", None),
        "23_rapports_alertes": ("/reports", None),
        "24_glossaire": ("/glossary", None),
        "25_ml": ("/ml", None),
        "26_ia_analyste": ("/ai-analyst", ia),
        "27_ia_analyste_suite": ("/ai-analyst", ia_bas),
        "28_notifications": ("/notifications", None),
        "29_admin_audit": ("/admin", None),
        "30_dashboard_accueil": ("/dashboard", None),
        "31_theme_sombre": (f"/dashboards/{RES['dashboard_id']}", theme_sombre),
    }


def login(page: Page, email: str, pw: str):
    page.goto(WEB + "/login")
    page.locator("input").first.fill(email)
    page.locator("input[type=password]").fill(pw)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/dashboard", timeout=30000)


ANALYST = {"18_sql_studio", "19_sql_graphique", "20_explorer", "21_explorer_pivot", "21b_explorer_3_dimensions", "25_ml", "26_ia_analyste", "27_ia_analyste_suite"}
ADMIN = {"29_admin_audit"}


def main(pw: str, only: set[str], out: Path = OUT):
    global OUT
    OUT = out
    OUT.mkdir(parents=True, exist_ok=True)
    todo = {k: v for k, v in shots().items() if not only or k in only}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for email, names in (("engineer@orbit.local", [k for k in todo if k not in ANALYST | ADMIN]),
                             ("analyst@orbit.local", [k for k in todo if k in ANALYST]), ("admin@orbit.local", [k for k in todo if k in ADMIN])):
            if not names:
                continue
            ctx = browser.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=1.5, locale="fr-FR")
            ctx.add_init_script("if (!sessionStorage.getItem('shot-theme')) { localStorage.setItem('orbit-theme', 'light'); }")
            page = ctx.new_page()
            if names != ["01_connexion"]:
                login(page, email, pw)
            for name in names:
                url, action = todo[name]
                if name == "01_connexion":
                    page.goto(WEB + "/login") if email != "engineer@orbit.local" else None
                    c2 = browser.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=1.5)
                    c2.add_init_script("localStorage.setItem('orbit-theme', 'light')")
                    lp = c2.new_page()
                    lp.goto(WEB + "/login")
                    lp.wait_for_timeout(3000)
                    lp.screenshot(path=str(OUT / f"{name}.png"))
                    c2.close()
                    print("ok", name)
                    continue
                if name == "31_theme_sombre":
                    page.evaluate("sessionStorage.setItem('shot-theme','dark')")
                page.goto(WEB + url)
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(2500)
                try:
                    if action:
                        action(page)
                except Exception as exc:  # noqa: BLE001
                    print("action failed", name, str(exc).splitlines()[0][:200])
                page.screenshot(path=str(OUT / f"{name}.png"))
                print("ok", name)
            ctx.close()
        browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--password", required=True)
    ap.add_argument("--out", type=Path, default=OUT, help="dossier des captures (ex. le dossier figures du compte rendu)")
    ap.add_argument("names", nargs="*")
    a = ap.parse_args()
    main(a.password, set(a.names), a.out)
