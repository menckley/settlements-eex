# Notice détaillée — settlements-eex

Cette notice décrit tout ce que fait `settlements-eex` : quels contrats sont suivis, comment les settlements sont
récupérés, contrôlés et stockés, comment l'e-mail est construit, et comment ce dépôt se situe par rapport à
`power-hpfc` et `pricer`. Les noms sont ceux du code (`rapport_settlements.py`, `archive.py`).

---

## 1. Place parmi les trois dépôts

```mermaid
flowchart LR
    EEX[(API publique eex.com<br/>table-data)]
    subgraph SETTL[settlements-eex · public]
        R[rapport_settlements.py]
        M[e-mail quotidien]
    end
    subgraph SDATA[settlements-eex-data · privé]
        H[(settlements.csv)]
    end
    subgraph OTHERS[autres dépôts]
        HPFC[power-hpfc<br/>son propre client EEX]
        PRICER[pricer]
    end
    EEX --> R
    R --> H
    R --> M
    EEX --> HPFC --> PRICER
```

- **Autonome.** `settlements-eex` ne dépend d'aucun des autres dépôts de code, et aucun ne le lit. Son historique
  est dans le dépôt **privé** `menckley/settlements-eex-data` : la rediffusion des données EEX est soumise aux
  conditions de licence d'EEX. Ce dépôt est vu comme le dossier `data/` : clone local placé à cet endroit (ignoré par
  git), second `actions/checkout` dans le workflow. Le chemin du code (`data/settlements.csv`) n'a pas changé.
- **Même source que power-hpfc, code séparé.** Il interroge la même API publique `table-data` d'eex.com, avec
  sa propre implémentation. Son périmètre est différent :
  - **settlements-eex** : quelques contrats de référence en power, en gaz et en garanties d'origine, pour un
    suivi quotidien par e-mail ;
  - **power-hpfc** : tous les futures power France nécessaires à la HPFC (jours, week-ends, semaines, mois,
    trimestres, années, Base et Peak) et les options.
- **Lecture depuis un autre projet.** `archive.load_settlements` lit `data/settlements.csv`, depuis un clone du
  dépôt ou un fichier téléchargé.

---

## 2. Exécution quotidienne (GitHub Actions)

Fichier `.github/workflows/settlements.yml` :

### Déclenchement

| Lancement | Heure (Paris) | Événement GitHub | Rôle |
|---|---|---|---|
| **cron-job.org** (service externe) | 02:00 | `workflow_dispatch` | lancement principal |
| Planificateur GitHub : `cron: "0 4 * * *"`, `timezone: "Europe/Paris"` | 04:00 | `schedule` | secours, si celui de 2 h n'a pas eu lieu ou a échoué |
| Bouton *Run workflow* | à la demande | `workflow_dispatch` | relance manuelle, option `forcer` |

Le planificateur de GitHub peut avoir plusieurs heures de retard, voire ne pas lancer le workflow : d'où
cron-job.org pour le lancement principal.

**Garde-fou** (job `garde`, script `.github/deja_fait.py`). Avant chaque lancement, quelle qu'en soit l'origine,
il demande à l'API GitHub les runs réussis de `settlements.yml` :

- si un **autre** run, créé le même jour (heure de Paris), a réussi, le job `rapport` est sauté : pas de second
  e-mail ;
- un run en échec ne compte pas : le lancement suivant refait le travail (un second e-mail peut alors partir) ;
- un e-mail « [INCOMPLET] » n'est pas forcément un échec : si le run est réussi, le secours ne le refait pas ;
- si le garde-fou échoue lui-même (API GitHub indisponible, par exemple), le job `rapport` ne tourne pas.

**Option `forcer`** (case à cocher de *Run workflow*, décochée par défaut). Elle passe outre le garde-fou. Sans
elle, une relance manuelle après un run réussi le même jour ne fait rien. À l'inverse, un lancement manuel réussi
avant 2 h bloque les lancements automatiques du jour.

`concurrency` empêche deux runs simultanés ; durée maximale : 5 minutes pour `garde`, 20 minutes pour `rapport`.

### cron-job.org et son jeton GitHub

Le lancement de 2 h dépend d'un compte [cron-job.org](https://cron-job.org) et d'un jeton GitHub enregistré **chez
ce service**. Ni l'un ni l'autre n'est dans le dépôt. **Le jeton ne doit jamais être écrit** dans le code, cette
notice, une issue ou un log.

Pour (re)configurer le lancement :

1. Sur GitHub, *Settings → Developer settings → Personal access tokens → Fine-grained tokens*, créer un jeton :
   - accès limité au seul dépôt `menckley/settlements-eex` (*Only select repositories*) ;
   - droit de dépôt **Actions : Read and write**, sans autre droit à ajouter (*Metadata : Read-only* est mis
     d'office) ;
   - une date d'expiration, à noter avec un rappel avant l'échéance.

   Ce jeton est distinct de `DATA_REPO_TOKEN` (dépôt de données).
2. Sur cron-job.org, créer ou modifier la tâche :

   | Réglage | Valeur |
   |---|---|
   | URL | `https://api.github.com/repos/menckley/settlements-eex/actions/workflows/settlements.yml/dispatches` |
   | Horaire | tous les jours à 02:00, fuseau `Europe/Paris` |
   | Méthode | `POST` |
   | En-tête `Authorization` | `Bearer <jeton>` |
   | En-tête `Accept` | `application/vnd.github+json` |
   | En-tête `Content-Type` | `application/json` |
   | Corps | `{"ref":"main"}` (sans `forcer`, pour que le garde-fou reste actif) |

3. Activer la notification d'échec de la tâche.
4. Lancer un essai depuis cron-job.org : réponse 2xx (204 ou 200), et un nouveau run `workflow_dispatch` apparaît
   dans l'onglet *Actions*. Si le rapport du jour a déjà réussi, son job `rapport` est sauté : c'est normal.

**Si le jeton expire ou est révoqué**, GitHub refuse l'appel (HTTP 401) et aucun run n'est créé : GitHub n'a donc
aucun échec à signaler. Seul le secours de 4 h reste, avec les retards possibles du planificateur GitHub.

### Job `rapport`

- **Étapes :**
  0. Récupération du code, puis du dépôt de données dans `data/` (secret `DATA_REPO_TOKEN`, jeton GitHub
     *fine-grained* avec *Contents : Read and write* sur `menckley/settlements-eex-data`).
  1. Installation de Python 3.12 et de `requirements.txt` (`requests`, `pandas`).
  2. `python rapport_settlements.py` avec les secrets SMTP : collecte, stockage, e-mail.
  3. Commit dans `data/`, poussé **dans le dépôt de données**, s'il y a du nouveau : « Historique settlements EEX AAAA-MM-JJ ». Cette étape tourne
     **même si l'envoi de l'e-mail a échoué** (`if: always()`) : l'historique n'est jamais perdu.
- **Secrets GitHub** (jamais dans le code) : `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO`
  (adresses séparées par des virgules), et `EMAIL_FROM` en option (par défaut `SMTP_USER`).

---

## 3. Contrats suivis

| Marché | Contrats | Codes EEX (`shortCode`) | Paramètres |
|---|---|---|---|
| Power Base France | Month-Ahead, Cal+1, Cal+2 | F7BM (mois), F7BY (année) | `commodity=POWER`, `area=FR`, `product=Base` |
| Gaz TTF | Month-Ahead, M+2 … M+6, Cal+1 … Cal+3 | G3BM, G3BY | `commodity=NATGAS`, `area=TTF` |
| Gaz PEG | Month-Ahead, M+2 … M+6, Cal+1 … Cal+3 | G5BM, G5BY | `commodity=NATGAS`, `area=PEG` |
| GO Solaire (EU) | 3 prochaines échéances de janvier, plus celle de l'année tant qu'elle cote | EGOS | `commodity=GO`, `area=EU`, `product=Solar` |
| GO Renouvelable (EU) | idem | EGOE | `product=Renewable Power` |
| GO Hydraulique (EU) | idem | EGOH | `product=Hydro` |

- **Month-Ahead** = le mois qui suit la **séance** (`next_month`). Pour le power, les Cal sont glissants : les
  `POWER_YEARS = 2` années civiles qui suivent la séance (`Cal-27`, `Cal-28` pour une séance de 2026 ; `Cal-28`,
  `Cal-29` pour une séance de 2027).
- **Courbe gaz (TTF, PEG).** Elle est glissante, donc rien n'est à mettre à jour à la main : les
  `GAS_MONTHS = 6` mois qui suivent la séance (`Month-Ahead`, puis `M+2` … `M+6`) et les `GAS_YEARS = 3`
  années civiles suivantes (`Cal-27`, `Cal-28`, `Cal-29` pour une séance de 2026). Tout est stocké. L'e-mail
  n'affiche que les contrats marqués `in_report` : le Month-Ahead et les `GAS_REPORT_YEARS = 2` premiers Cal.
- **Un contrat, une requête.** Un même contrat change de libellé selon la séance : décembre est `M+2` en
  octobre et `Month-Ahead` en novembre. Il est interrogé une seule fois par lancement (`request_key`), et
  chaque séance de l'historique porte le libellé valable ce jour-là.
- **Garanties d'origine.** Ce sont les échéances de janvier strictement postérieures à l'année de la séance
  (`GO_MATURITIES = 3`). S'y ajoute l'échéance de janvier de l'année de la séance jusqu'à son dernier jour de
  négociation inclus (`go_last_trading_day`) : l'antépénultième jour de bourse de janvier, jour où EEX établit le
  settlement final (27/01/2027). Après ce jour, elle n'est plus suivie. Les jours de bourse sont comptés du lundi
  au vendredi. Spécification EEX : l'échéance de janvier A couvre la production de mars à décembre de
  l'année A − 1. Le contrat est donc libellé « Prod. A−1 ».
- **Séance du rapport** (`target_session`). C'est le jour ouvré précédent : lundi pour un mardi, vendredi pour un
  lundi. On peut la fixer à la main avec `DATE_SEANCE`. Les jours fériés ne sont pas traités à part : un
  settlement absent est signalé dans l'e-mail.

---

## 4. Récupération et contrôles

- **Requête.** `https://api.eex-group.com/pub/market-data/table-data` avec `shortCode`, `commodity`,
  `pricing=F`, `area`, `product`, `maturity` (AAAAMM), `startDate`, `endDate`, `maturityType` (Month/Year) et
  `isRolling=true`. Ce sont les mêmes en-têtes qu'un navigateur sur eex.com. L'API est non documentée et ne
  garde qu'environ 45 jours de séances.
- **Fenêtre** (`fetch_window`). Chaque contrat suivi est interrogé **une seule fois**, sur les `HISTORY_DAYS` =
  60 derniers jours. Pour chaque séance ouvrée de la fenêtre, on retient les contrats suivis **ce jour-là**. Le
  Month-Ahead change donc au passage du mois.
- **Débit et pannes.** Pause de 1 s entre deux requêtes. En cas de HTTP 429 ou 5xx, ou d'erreur réseau : nouvel
  essai après 15, 30, 60 s… (jusqu’à 4 nouveaux essais), ou après le délai `Retry-After` d'EEX. HTTP 401 ou 403 : arrêt,
  accès refusé. Une erreur sur un contrat n'empêche pas les autres.
- **Lecture stricte** (`parse_history`) :
  - colonnes `shortCode`, `maturityDate`, `tradeDate` et `settlPx` lues par leur nom exact ;
  - une ligne d'un autre contrat, ou deux lignes pour une même séance, est refusée ;
  - la devise et l'unité sont celles publiées par EEX (`currency`, `uOM`) ; rien n'est supposé.
- **Aucune valeur inventée.** Un contrat sans settlement à la séance du rapport apparaît dans « Données
  manquantes », avec sa dernière séance disponible, et n'est pas stocké.

---

## 5. Historique `data/settlements.csv` (`archive.py`)

Une ligne par **séance et par contrat** :

| Colonne | Contenu |
|---|---|
| `session` | date de la séance |
| `marche`, `contrat`, `echeance` | ex. `Gaz TTF`, `Cal-27`, `2027` ; `GO Solaire (EU)`, `Prod. 2026`, `janv. 2027` |
| `commodity`, `area`, `product`, `short_code`, `maturity`, `maturity_type` | identifiants EEX du contrat |
| `settlement`, `devise`, `unite` | prix et unité publiés |

**Écriture** (`upsert`), à chaque lancement, avec toutes les séances trouvées dans la fenêtre de 60 jours :
- la **clé** est (`session`, `short_code`, `maturity`, `product`) ;
- une ligne de même clé est remplacée par la nouvelle valeur publiée ;
- les lignes déjà stockées et absentes de la fenêtre sont **conservées** : l'historique ne fait que s'allonger ;
- un settlement vide ou un doublon de clé dans les nouvelles lignes est refusé ;
- l'écriture est atomique (fichier temporaire, puis renommage).

Conséquence : le premier lancement récupère d'un coup les 45 jours encore publiés, et une séance manquée est
rattrapée le lendemain.

**Lecture** (`load_settlements`) : filtres `start`, `end`, `marche`, `contrat` et `short_code`.

---

## 6. E-mail

`build_report`, envoi par `send_email` :

- **Objet.** « Settlements EEX – séance du JJ/MM/AAAA », précédé de « [INCOMPLET] » s'il manque une donnée.
- **Contenu.** Deux tableaux, *Forwards* et *Garanties d'origine (futures EEX)*. Pour chaque contrat : échéance,
  settlement, unité publiée, et **variation par rapport à la séance précédente disponible** dans la fenêtre :

$$\Delta = P_{\text{séance}} - P_{\text{précédente}}, \qquad \Delta\% = \frac{\Delta}{P_{\text{précédente}}} \times 100$$

  La hausse est affichée en vert (▲), la baisse en rouge (▼). Les nombres sont au format français. L'e-mail
  existe en version HTML et texte.
- **Encadré « Données manquantes »**, s'il y a lieu : chaque contrat absent, avec la cause.
- **Aucune donnée récupérée, ou erreur imprévue** (`build_not_found`). Un e-mail « Données non trouvées » liste
  les causes possibles (jour férié, publication retardée, API modifiée ou accès bloqué) et la trace de l'erreur.
- **SMTP.** Port 465 en SSL, sinon STARTTLS. Il faut `SMTP_USER`, `SMTP_PASSWORD` et `EMAIL_TO`, sinon erreur
  explicite.

---

## 7. Modes et commandes locales

| Commande | Effet |
|---|---|
| `python rapport_settlements.py` | mode `envoi` : collecte, stockage, e-mail |
| `MODE=apercu python rapport_settlements.py` | collecte et aperçu du mail dans `apercu_email.html` ; ni envoi ni stockage |
| `MODE=explorer python rapport_settlements.py` | affiche les réponses brutes d'EEX pour chaque contrat (diagnostic) ; rien n'est écrit |
| `python -m pytest` | tests hors ligne des trois fichiers de `tests/` (après `pip install -r requirements-dev.txt`) |

| Fichier de tests | Ce qu'il vérifie |
|---|---|
| `tests/test_rapport.py` | contrats suivis, lecture des réponses EEX, collecte, historique (`upsert`), e-mail, codes de sortie |
| `tests/test_signaux.py` | signaux, spreads et courbe TTF (`signaux.py`), et leur branchement optionnel |
| `tests/test_workflow_securite.py` | le jeton du dépôt de données ne persiste pas dans le workflow et n'est fourni qu'à l'étape de publication |

---

## 8. Limites

- **API non documentée** : elle peut changer sans préavis. Le mode `explorer` sert à le diagnostiquer.
- **Contrats fixes (power).** Les années ne sont plus fixes : les Cal glissent avec la séance (§3). Seuls les
  codes produits restent fixes ; ils sont relevés sur eex.com.
- **Gaz : contrats non couverts.** Trimestres, saisons, Day-Ahead, week-end et spot n'ont pas encore de code
  vérifié. Ils ne seront ajoutés qu'après avoir relevé sur eex.com la requête exacte (règle : rien n'est supposé).
- **Historique limité.** L'API ne publie qu'environ 45 jours de séances : l'historique commence au premier
  lancement et s'allonge ensuite. Les années antérieures ne sont pas récupérables par ce moyen.
- **Licence des données.** La rediffusion des données EEX est soumise aux conditions de licence d'EEX : c'est
  pourquoi l'historique est dans un dépôt privé.
