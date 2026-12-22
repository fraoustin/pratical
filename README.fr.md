# pratical

*[English version](README.md)*

Briques de base partagées par les projets Python :

- **logs** : quatre niveaux de log supplémentaires (`ANALYZE`, `METRIC`, `AUDIT`, `SECURITY`), les
  décorateurs `@logging.metric` et `@logging.analyze` (synchrones et asynchrones), `setup_logging()` et `mask()` ;
- **DictAsClass** : un dict dont les clés sont aussi des attributs, récursivement ;
- **décorateurs** : appliquer un décorateur à toute une classe, un module ou une fonction en un appel ;
- **dbpool** (optionnel) : un pool de connexions SQLAlchemy pour toute base de données (MariaDB/MySQL,
  PostgreSQL, SQL Server, Oracle, SQLite…) ;
- **mcp** (optionnel) : la couche HTTP commune aux serveurs MCP : endpoints `/version` et `/health`, CORS,
  authentification par jeton Bearer, configuration des logs d'uvicorn.

Nécessite Python 3.12 ou plus récent.

## Installation

```bash
pip install pratical            # logs, DictAsClass, décorateurs
pip install "pratical[db]"      # + pool de connexions (SQLAlchemy)
pip install "pratical[mcp]"     # + couche HTTP des serveurs MCP (SDK MCP v2)
pip install "pratical[db,mcp]"  # tout
```

Le pool de connexions a aussi besoin du pilote de votre base, par exemple `pymysql` (MariaDB/MySQL) ou
`psycopg` (PostgreSQL).

## Logs

Importer `pratical` installe les niveaux supplémentaires : ils sont ensuite disponibles partout via le
module `logging`, comme fonctions (`logging.audit(...)`) et comme méthodes des loggers (`logger.audit(...)`).

| Niveau | Valeur | Usage |
|---|---|---|
| `logging.analyze()` | 15 | détail de debug : payloads, données intermédiaires ; aussi **décorateur** |
| `logging.metric()` | 16 | compteurs et durées ; aussi **décorateur** |
| `logging.info/warning/error/critical` | standard | cycle de vie, erreurs |
| `logging.audit()` | 60 | changement d'état notable (fichier écrit, donnée modifiée…) |
| `logging.security()` | 80 | accès, authentification, utilisation d'un secret |

```python
import logging

import pratical
from pratical import mask, setup_logging

setup_logging("METRIC", rich_output=True)   # console Rich ; rich_output=False pour du texte brut


@logging.metric          # log de l'appel (INFO), de la durée (METRIC) et de l'erreur éventuelle (ERROR)
def load(path: str) -> int:
    ...


@logging.analyze         # log de chaque argument et du résultat (ANALYZE)
async def fetch(url: str) -> dict:
    ...


logging.audit("File report.csv written")
logging.security(f"Using API key {mask(api_key)}")   # jamais de secret en clair : '****x7Kq2'
```

- `setup_logging(level="METRIC", fmt=..., datefmt=..., rich_output=False)` met un seul handler sur le
  logger racine et retire les handlers des autres loggers (`clean_log()`), qui remontent alors vers lui.
  Un niveau inconnu devient `INFO`.
- `mask(secret)` ne garde que les 5 derniers caractères d'un secret (ou le masque entièrement s'il est court).
- Le fichier et la ligne affichés dans les logs sont ceux de votre code, même à travers les décorateurs.
- `@logging.analyze` écrit les arguments et le résultat avec `repr()` : ne pas l'utiliser sur des
  fonctions qui reçoivent des secrets.

## DictAsClass

Un dict dont les clés se lisent et s'écrivent aussi comme des attributs : `config.db.host` au lieu de
`config["db"]["host"]`. Pratique pour manipuler une configuration ou une réponse JSON.

```python
from pratical import DictAsClass

config = DictAsClass.from_dict({"db": {"host": "localhost", "port": 3306}, "users": [{"name": "ada"}]})

config.db.host            # 'localhost'  (lecture, au lieu de config["db"]["host"])
config.users[0].name      # 'ada'        (les dicts contenus dans les listes sont convertis aussi)
config.db.port = 3307     # écriture d'une clé existante, comme config["db"]["port"] = 3307
config.timeout = 30       # ajout d'une nouvelle clé, comme config["timeout"] = 30
config.to_dict()          # {'db': {'host': 'localhost', 'port': 3307}, 'users': [{'name': 'ada'}], 'timeout': 30}
```

Lire un attribut absent lève `AttributeError`. Une clé qui porte le nom d'une méthode de dict (`items`,
`keys`, `copy`…) n'est accessible que par `config["items"]`.

## Décorateurs

```python
import logging

from pratical import add_decorator, decorate_all_methods


@decorate_all_methods(logging.metric)   # toutes les méthodes sauf les __dunder__
class Service:
    def run(self): ...


add_decorator("requests.api", logging.analyze)       # un module, par objet ou par nom
add_decorator(Service, logging.metric)               # une classe
add_decorator(my_function, logging.metric)           # une fonction, remplacée dans son module
add_decorator(instance.method, logging.metric)       # une méthode, remplacée dans sa classe
```

`decorate_module_functions(module_name, decorator, exclude=())` et
`decorate_module_classes(module_name, decorator, exclude=())` agissent sur un module déjà importé.
Seul le code qui passe par le module ou la classe voit la version décorée : un nom déjà importé
ailleurs avec `from x import f` garde la fonction d'origine.

## Pool de connexions (`pratical[db]`)

Un pool de connexions SQLAlchemy partagé par tout le programme, pour toute base de données : le choix de
la base se fait uniquement par l'URL.

```python
from pratical import get_db, init_db

db = init_db("mysql+pymysql://user:password@host/base", pool_size=10, timeout=30)   # une fois, au démarrage
db.check()                # échoue tout de suite si l'URL, le pilote ou les identifiants sont faux
db.dialect                # 'MariaDB 10.11'

with get_db().connection() as conn:       # une transaction : validée à la fin, annulée en cas d'erreur
    conn.exec_driver_sql("UPDATE person SET active = 1")
with get_db().locked(f"person-{id}") as conn:   # idem, un seul thread à la fois par clé (dans ce processus)
    ...
```

- Le pool est un singleton : `init_db()` le crée une fois, `get_db()` le renvoie partout,
  `close_db()` le ferme.
- Les connexions sont vérifiées avant usage (`pool_pre_ping`) et renouvelées toutes les heures ; le pool
  n'ouvre jamais plus de `pool_size` connexions et attend au plus `timeout` secondes qu'une se libère.
- `get_db().engine` donne accès au moteur SQLAlchemy complet, pour tout le reste.
- SQLite en mémoire (`sqlite://`) utilise une seule connexion partagée par tous les threads, sinon chaque
  connexion verrait sa propre base vide.

### Exemple d'usage : fonctions de requête

La librairie ne fournit que le pool. Les fonctions de requête dépendent de chaque projet ; voici celles
qu'on peut écrire dans son code, avec des paramètres nommés (`:nom`, la même syntaxe pour toutes les bases) :

```python
import logging

from sqlalchemy import text

from pratical import get_db


def fetch_all(sql: str, params: dict | None = None) -> list[dict]:
    """Run a query with named parameters (':name') and return the rows as dicts."""
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


def fetch_one(sql: str, params: dict | None = None) -> dict | None:
    """Like fetch_all(), but return only the first row, or None."""
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: dict | list[dict] | None = None) -> int:
    """Run a write statement in its own transaction; return the number of rows affected.

    A list of dicts as `params` runs the statement once per dict.
    """
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        return conn.execute(text(sql), params or {}).rowcount


rows = fetch_all("SELECT id, name FROM person WHERE name = :name", {"name": "Ada"})   # liste de dicts
row = fetch_one("SELECT * FROM person WHERE id = :id", {"id": 1})                      # dict ou None
count = execute("UPDATE person SET name = :name WHERE id = :id", {"name": "Ada", "id": 1})
```

## Couche HTTP des serveurs MCP (`pratical[mcp]`)

Tout ce que partagent les serveurs MCP construits sur le [SDK MCP Python](https://pypi.org/project/mcp/) v2 :
les endpoints `/version` et `/health`, le CORS, l'authentification par jeton Bearer et la configuration
des logs d'uvicorn. Le `main.py` d'un serveur devient :

```python
import logging

import uvicorn
from mcp.server.mcpserver import MCPServer

from pratical.mcp import build_app, mask, setup_logging, uvicorn_log_config

mcp = MCPServer("MCP Server Example", version="1.0.0")
# mcp.add_tool(...)

setup_logging(LOG_LEVEL, LOG_FORMAT, DATE_FORMAT, rich_output=(ENV == "dev"))
if MCP_TOKEN:
    logging.security(f"Authentication by token {mask(MCP_TOKEN)}")
app = build_app(mcp, token=MCP_TOKEN, host=MCP_HOST, env=ENV, log_level=LOG_LEVEL)
uvicorn.run(app, host=MCP_HOST, port=MCP_PORT,
            log_config=uvicorn_log_config(LOG_LEVEL, LOG_FORMAT, DATE_FORMAT))
```

- `build_app(mcp, token="", *, host="127.0.0.1", public_paths=PUBLIC_PATHS, env="prod", log_level="INFO",
  stateless_http=True)` renvoie l'application Starlette : l'endpoint MCP sur `/mcp`, plus
  - `GET /version` : `{"name", "version", "env", "log"}`, nom et version tirés du `MCPServer` ;
  - `GET /health` : `{"status": "ok"}`, pour le `HEALTHCHECK` Docker ;
  - un CORS ouvert à toutes les origines, qui expose l'en-tête `mcp-session-id` ;
  - l'authentification par jeton, **seulement si `token` n'est pas vide**.
- `TokenAuthMiddleware` s'utilise aussi seul :
  `app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/version", "/health"))`.
  Chaque requête doit porter `Authorization: Bearer <token>`, sinon elle reçoit un `401`. Les chemins de
  `public_paths` (par défaut `PUBLIC_PATHS` : `/version`, `/health`, `/favicon.ico`) et les requêtes CORS de
  pré-vérification (`OPTIONS`) passent sans jeton. Chaque tentative est loguée au niveau `SECURITY` avec
  l'outil ou la méthode MCP appelé ; le corps JSON des requêtes authentifiées est logué au niveau `ANALYZE` ;
  les jetons ne sont jamais écrits en clair.
- `uvicorn_log_config(level, fmt, datefmt)` est le `log_config` de `uvicorn.run()` : les loggers `uvicorn` et
  `mcp` remontent vers le handler mis en place par `setup_logging()`.
- `mask` et `setup_logging` sont réexportés : `from basic import ...` devient `from pratical.mcp import ...`.

## Développement

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt   # la librairie en mode éditable, tous les extras, outils de test et de build
.venv/bin/python -m unittest                # lancer les tests
```

Les tests n'utilisent que `unittest` ; ceux de `dbpool` et de `mcp` sont ignorés si leur extra n'est pas
installé. `dbpool` est testé avec SQLite, aucun serveur de base n'est nécessaire.

## Licence

MIT, voir [LICENSE](LICENSE).
