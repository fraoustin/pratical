# AGENTS.md — Librairie `pratical`

Ce dépôt est la librairie Python **`pratical`**, publiée sur PyPI. Elle regroupe les briques de base
partagées par les autres projets (logs, pool de connexions, couche HTTP des serveurs MCP, utilitaires).
Toute modification suit les règles ci-dessous.

## Stack

- Python **>= 3.12** (`Logger.getChildren()` est utilisé par `clean_log`).
- Packaging : `pyproject.toml` (setuptools), version lue dans `pratical/__init__.py` (`__version__`).
- Dépendance obligatoire unique : `rich`. Tout le reste est un **extra optionnel** :
  | Extra | Dépendances | Module |
  |---|---|---|
  | `db` | `sqlalchemy>=2.0,<3` | `pratical/dbpool.py` |
  | `mcp` | `mcp>=2,<3` (SDK MCP, apporte Starlette et uvicorn) | `pratical/mcp.py` |
  | `test` | les deux précédents + `httpx` | tests |
  | `dev` | `test` + `build`, `twine` | publication |
- Tests : `unittest` uniquement (pas de pytest obligatoire).

## Structure

```
pratical/                    # racine du dépôt
├── pratical/
│   ├── __init__.py          # __version__, DictAsClass, décorateurs, exports, import paresseux de dbpool
│   ├── logs.py              # niveaux ANALYZE/METRIC/AUDIT/SECURITY, @logging.metric/@logging.analyze, setup_logging, mask
│   ├── dbpool.py            # extra [db] : pool SQLAlchemy (DBPool, init_db, get_db, close_db)
│   └── mcp.py               # extra [mcp] : couche HTTP des serveurs MCP (build_app, TokenAuthMiddleware, /version, /health, uvicorn_log_config)
├── tests/
│   ├── __init__.py
│   └── test_<module>.py     # un fichier de tests par module de pratical/
├── pyproject.toml
├── requirements.txt         # environnement de dev : -e .[db,mcp,dev]
├── README.md                # documentation en anglais (affichée sur PyPI)
├── README.fr.md             # documentation en français, même contenu
├── LICENSE                  # MIT
├── MANIFEST.in              # fichiers ajoutés à l'archive source (README.fr.md, tests)
├── .gitignore
└── .tarignore
```

- Un nouveau module va dans `pratical/<sujet>.py`, avec son fichier `tests/test_<sujet>.py`.
- Pas d'application dans ce dépôt (`main.py`, `.env`) : les exemples d'usage vont dans les README.

## Règles de code

- **Aucun effet de bord à l'import, sauf dans `logs.py`** : l'installation des niveaux de log sur le
  module `logging` et le thème Rich sont la raison d'être de ce module, et ils sont documentés.
- **Dépendances optionnelles** : un module qui dépend d'un extra lève, à l'import, un `ImportError` qui
  indique l'extra à installer (`pip install 'pratical[db]'`). `import pratical` doit toujours fonctionner
  avec la seule dépendance `rich`. Les noms d'un module optionnel exposés par `pratical` passent par le
  `__getattr__` paresseux de `__init__.py` et ne figurent pas dans `__all__`.
- **Compatibilité** : les projets existants utilisent `from pratical import init_db, get_db`,
  `from pratical.logs import clean_log`, `from pratical.mcp import build_app, mask, setup_logging, uvicorn_log_config`,
  `logging.metric`, `logging.analyze`… Ne jamais supprimer ou renommer un nom public sans garder un alias
  et sans changer la version majeure (ou mineure tant qu'on est en 0.x) ; le signaler dans la réponse.
- **Logs** : les messages passent par `pratical.logs._log` (ou un `stacklevel` équivalent) pour que la
  ligne affichée soit celle du code appelant, pas celle de `pratical`.
- **Secrets** : jamais en clair dans un log, toujours via `mask()`.
- Jamais de `print()`.
- Code, docstrings et messages de log en anglais ; docstring de module et de chaque fonction publique ;
  annotations de type ; imports stdlib / tiers / locaux séparés par une ligne vide.

## Tests

- Chaque fonction ou classe publique a des tests, y compris les cas d'erreur.
- Les tests d'un module optionnel sont ignorés (`unittest.skipUnless`) si son extra n'est pas installé.
- `dbpool` se teste avec SQLite dans un dossier temporaire : jamais de vraie base ni de réseau.
- Un test qui modifie un état global (`logging`, `sys.modules`, singleton) le restaure (`tearDown`, `addCleanup`).
- Lancer : `.venv/bin/python -m unittest`.

## Version et publication

- La version est **uniquement** `__version__` dans `pratical/__init__.py` (et le test qui la vérifie).
- Versionnage sémantique. Toute modification publiée change la version.
- Ne jamais lancer `twine upload` sans demande explicite de l'utilisateur : une version publiée sur PyPI
  ne peut pas être remplacée.

## Documentation

- `README.md` (anglais) et `README.fr.md` (français) ont **le même contenu** : toute modification de l'un
  est reportée dans l'autre, dans le même changement.
- Chaque fonction publique est documentée dans les README avec un exemple.

## Vérifications avant de terminer

- [ ] `.venv/bin/python -m unittest` passe, sans test ignoré dans l'environnement de dev.
- [ ] `python -c "import pratical"` fonctionne dans un environnement avec seulement `rich` installé.
- [ ] `rm -rf dist && .venv/bin/python -m build && .venv/bin/twine check dist/*` passe sans avertissement.
- [ ] Chaque nouvelle fonction publique a des tests et figure dans les deux README.
- [ ] Les deux README sont à jour et cohérents.
- [ ] Aucune dépendance obligatoire ajoutée sans le signaler (nom et raison) ; préférer un extra.
- [ ] Aucun secret en clair dans le code, les tests ou les logs.
- [ ] Tout fichier généré (`dist/`, `build/`, `*.egg-info/`…) est dans `.gitignore` et `.tarignore`.
