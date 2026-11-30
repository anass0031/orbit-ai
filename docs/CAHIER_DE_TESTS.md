# Cahier de tests — ORBIT AI, semaine 5

## Résultats de l'intégration (18/11/2026)

| Contrôle | Résultat |
|---|---|
| `pytest` avec les conteneurs de démonstration | **126 réussis, 0 ignoré(s), 0 échec** |
| `ruff check .`, `tsc --noEmit`, `next lint`, `next build` | Sans erreur |
| Migrations : `upgrade head`, `check`, `downgrade -1`, `upgrade head` | Réussies sur SQLite et PostgreSQL |
| Pile Docker complète sur les ports de test | Tous les services `healthy` |
| Scénario réel via l'API | **60 contrôles sur 60** (en plus : tables PostgreSQL, messages Kafka, contraintes et totaux vérifiés en SQL dans `warehouse-db`) |

Limite connue : les pages répondent 200, mais l'interface n'a pas été parcourue dans un vrai navigateur.

La semaine 5 ajoute les connecteurs, le streaming, les destinations base de données et Kafka, le star schema de la boutique et le warehouse. Les tests du warehouse utilisent le vrai service `warehouse-db` (variable `ORBIT_WAREHOUSE_URL`).
