#!/usr/bin/env python3
"""Garde-fou : ce workflow a-t-il déjà réussi aujourd'hui (heure de Paris) ?

Le workflow est lancé à heure précise par cron-job.org (workflow_dispatch) ; l'horaire
GitHub, souvent en retard de plusieurs heures, ne sert que de secours. Ce script évite un
second passage (e-mail en double) : il écrit `deja=oui` dans GITHUB_OUTPUT si un autre run
de ce workflow a déjà réussi aujourd'hui, `deja=non` sinon.

Entrée : runs.json (réponse de l'API GitHub « runs réussis du workflow »), RUN_ID.
"""
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def deja_fait(runs: list[dict], run_id: int, aujourd_hui) -> bool:
    for run in runs:
        if run.get("id") == run_id or run.get("conclusion") != "success":
            continue
        cree = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")).astimezone(PARIS)
        if cree.date() == aujourd_hui:
            return True
    return False


def main() -> None:
    runs = json.load(open(sys.argv[1] if len(sys.argv) > 1 else "runs.json")).get("workflow_runs", [])
    deja = deja_fait(runs, int(os.environ["RUN_ID"]), datetime.now(PARIS).date())
    print("Déjà fait aujourd'hui : rien à faire." if deja else "Pas encore fait aujourd'hui : on y va.")
    with open(os.environ["GITHUB_OUTPUT"], "a") as sortie:
        sortie.write(f"deja={'oui' if deja else 'non'}\n")


if __name__ == "__main__":
    main()
