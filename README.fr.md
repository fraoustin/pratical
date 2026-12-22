# pratical

*[English version](README.md)*

Briques de base partagées par les projets Python :

- **logs** : quatre niveaux de log supplémentaires (`ANALYZE`, `METRIC`, `AUDIT`, `SECURITY`), les
  décorateurs `@logging.metric` et `@logging.analyze` (synchrones et asynchrones), `setup_logging()` et `mask()` ;
- **config** : un `ConfigParser` dont les sections héritent les unes des autres via une option `from`, et
  `cast_value()` pour convertir une valeur en bool, int ou float ;
- **singletons** : une classe de base `Singleton` et un décorateur `@singleton` : une seule instance par classe ;
- **DictAsClass** : un dict dont les clés sont aussi des attributs, récursivement ;
- **décorateurs** : appliquer un décorateur à toute une classe, un module ou une fonction en un appel ;
- **dbpool** (optionnel) : un pool de connexions SQLAlchemy pour toute base de données (MariaDB/MySQL,
  PostgreSQL, SQL Server, Oracle, SQLite…) ;
- **mcp** (optionnel) : la couche HTTP commune aux serveurs MCP : endpoints `/version` et `/health`, CORS,
  authentification par jeton Bearer, configuration des logs d'uvicorn.

Nécessite Python 3.12 ou plus récent.

## Installation

```bash
pip install pratical            # logs, ConfigParser, Singleton, DictAsClass, décorateurs
pip install "pratical[db]"      # + pool de connexions (SQLAlchemy)
pip install "pratical[mcp]"     # + couche HTTP des serveurs MCP (SDK MCP v2)
pip install "pratical[db,mcp]"  # tout
```

Le pool de connexions a aussi besoin du pilote de votre base, par exemple `pymysql` (MariaDB/MySQL) ou
`psycopg` (PostgreSQL).

## Logs

Quatre niveaux de log supplémentaires, disponibles partout via `logging` dès que `pratical` est importé.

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
logger = logging.getLogger(__name__)
logger.security(f"Using API key {mask(api_key)}")   # '****x7Kq2' : jamais de secret en clair
```

- `setup_logging(level="METRIC", fmt=..., datefmt=..., rich_output=False)` : une seule sortie pour tous
  les loggers du programme.
- `mask(secret)` : masque un secret en ne gardant que ses derniers caractères.
- Le fichier et la ligne affichés dans les logs sont ceux de votre code, même à travers les décorateurs.
- Ne mettez pas `@logging.analyze` sur une fonction qui reçoit des secrets : il logue ses arguments.

## Configuration avec héritage

Le `ConfigParser` standard, dans lequel une section peut **hériter** des options d'une autre avec `from`.

```ini
[DEFAULT]
vara = default vara

[modeone]
varb = varb
varc = varc from mode one

[modetwo]
from = modeone
varb = varb from modetwo
vard = vard
```

```python
from pratical import ConfigParser

config = ConfigParser()
config.read("config.ini", encoding="utf-8")

config["modetwo"]["varc"]          # 'varc from mode one'  (hérité de modeone)
config["modetwo"]["varb"]          # 'varb from modetwo'   (redéfini dans modetwo)
config["modetwo"]["vara"]          # 'default vara'        (section DEFAULT)
config.get("modetwo", "varc")      # idem avec get() ; getint(), getboolean()… fonctionnent aussi
dict(config["modetwo"])            # toutes les options, héritées comprises
config.ancestors("modetwo")        # ['modeone'] : les sections parentes, la plus proche d'abord

config.set("modetwo", "vard", "nouvelle valeur")
config.write()                     # réécrit dans config.ini
```

- Héritage sur plusieurs niveaux : une section peut hériter d'une section qui hérite elle-même.
- La valeur la plus proche l'emporte : la section, puis ses parents, puis `DEFAULT`.
- L'interpolation suit la section lue : avec `url = http://%(host)s:%(port)s` dans le parent, un enfant
  qui redéfinit `port` obtient sa propre URL.
- Une section parente inexistante ou une boucle (`a` hérite de `b`, `b` de `a`) lève `InheritanceError`.
- `ConfigParser(inherited="extends")` utilise un autre nom d'option que `from`.
- `write()` sans argument réécrit dans le fichier lu ; `write(fp)` écrit dans n'importe quel objet fichier.

`cast_value()` convertit une valeur de configuration dans son type Python :

```python
from pratical import ConfigParser, cast_value

cast_value("true")                   # True
cast_value("8080")                   # 8080
cast_value("3.14")                   # 3.14
cast_value("localhost")              # 'localhost'  (inchangé)

config = ConfigParser(converters={"value": cast_value})    # ajoute getvalue()
config.read_string("[base]\nport = 8080\ndebug = true\n[dev]\nfrom = base\n")
config.getvalue("dev", "port")       # 8080
config["dev"].getvalue("debug")      # True
```

## Singletons

Une classe qui n'a qu'une seule instance : le premier appel la crée, les suivants la renvoient. Héritez de
`Singleton` ou décorez la classe avec `@singleton`, au choix.

```python
from pratical import Singleton, singleton


class Settings(Singleton):          # 1. hériter de Singleton
    def __init__(self, path: str = "config.ini") -> None:
        self.path = path


@singleton                          # 2. ou décorer la classe
class Cache:
    def __init__(self) -> None:
        self.data = {}


a = Settings("prod.ini")
b = Settings("other.ini")           # les arguments des appels suivants sont ignorés
a is b                              # True
b.path                              # 'prod.ini'
Cache() is Cache()                  # True

Settings.get_instance()             # l'instance, ou None si elle n'existe pas encore
Settings.reset_instance()           # l'oublier : le prochain Settings(...) en crée une nouvelle
```

- Thread-safe.
- Chaque classe a sa propre instance, sous-classes comprises.
- Une classe décorée avec `@singleton` reste une classe normale : `isinstance()`, l'héritage, les méthodes
  de classe, `abc.ABC`… continuent de fonctionner.

## DictAsClass

Un dict dont les clés sont aussi des attributs : `config.db.host` au lieu de `config["db"]["host"]`.
Pratique pour une configuration ou une réponse JSON.

```python
from pratical import DictAsClass

config = DictAsClass.from_dict({"db": {"host": "localhost", "port": 3306}, "users": [{"name": "ada"}]})

config.db.host            # 'localhost'  (lecture, au lieu de config["db"]["host"])
config.users[0].name      # 'ada'        (les dicts contenus dans les listes sont convertis aussi)
config.db.port = 3307     # écriture d'une clé existante, comme config["db"]["port"] = 3307
config.timeout = 30       # ajout d'une nouvelle clé, comme config["timeout"] = 30
config.to_dict()          # {'db': {'host': 'localhost', 'port': 3307}, 'users': [{'name': 'ada'}], 'timeout': 30}
config["items"]           # une clé qui porte le nom d'une méthode de dict ne s'atteint que comme ça
```

## Décorateurs

Appliquer un décorateur à toute une classe, un module ou une fonction en un appel.

```python
import logging

from pratical import add_decorator, decorate_all_methods, decorate_module_classes, decorate_module_functions


@decorate_all_methods(logging.metric)   # toutes les méthodes sauf les __dunder__
class Service:
    def run(self): ...


add_decorator("requests.api", logging.analyze)       # un module, par objet ou par nom
add_decorator(Service, logging.metric)               # une classe
add_decorator(my_function, logging.metric)           # une fonction
add_decorator(instance.method, logging.metric)       # une méthode, pour toutes les instances

decorate_module_functions("my_module", logging.metric, exclude=("main",))   # les fonctions d'un module
decorate_module_classes("my_module", logging.metric)                         # les méthodes de ses classes
```

Seul le code qui appelle l'objet via son module ou sa classe voit la version décorée : un nom déjà importé
avec `from x import f` garde l'original.

## Pool de connexions (`pratical[db]`)

Un pool de connexions partagé par tout le programme, pour toute base de données : il suffit de changer l'URL.

```python
from pratical import close_db, get_db, init_db

db = init_db("mysql+pymysql://user:password@host/base", pool_size=10, timeout=30)   # une fois, au démarrage
# ou, avec des arguments supplémentaires pour le pilote :
# init_db("mysql+pymysql://user:password@host/base", charset="utf8mb4", ssl={"ca": "/etc/ssl/ca.pem"})
# ou pour create_engine() de SQLAlchemy :
# init_db("mssql+pyodbc://user:password@dsn", engine_args={"fast_executemany": True})
# init_db("postgresql+psycopg2://user:password@host/base", engine_args={"executemany_mode": "values_plus_batch"})
db.check()                # échoue tout de suite si l'URL, le pilote ou les identifiants sont faux
db.dialect                # 'MariaDB 10.11'

with get_db().connection() as conn:       # une transaction : validée à la fin, annulée en cas d'erreur
    conn.exec_driver_sql("UPDATE person SET active = 1")
with get_db().locked(f"person-{id}") as conn:   # idem, un seul thread à la fois par clé
    ...

get_db().engine           # le moteur SQLAlchemy, pour tout le reste
close_db()                # à la fin du programme
```

- `init_db()` une fois, puis `get_db()` partout dans le programme.
- Au plus `pool_size` connexions, avec une attente d'au plus `timeout` secondes qu'une se libère.
- Tout autre argument de `init_db()` est transmis au pilote de la base à l'ouverture d'une connexion
  (SSL, jeu de caractères, délai de connexion…).
- `engine_args` est transmis à `create_engine()` de SQLAlchemy (`fast_executemany`, `executemany_mode`,
  `echo`, `isolation_level`…).
- Les connexions perdues sont remplacées automatiquement.

### Exemple d'usage : fonctions de requête

Des fonctions de requête à écrire dans votre projet, avec des paramètres nommés (`:nom`, les mêmes pour
toutes les bases) :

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

Tout ce que partagent les serveurs MCP construits sur le [SDK MCP Python](https://pypi.org/project/mcp/) v2.
Le `main.py` d'un serveur devient :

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

`build_app()` renvoie l'application, avec :

- l'endpoint MCP sur `/mcp` ;
- `GET /version` : `{"name", "version", "env", "log"}` ;
- `GET /health` : `{"status": "ok"}`, pour le `HEALTHCHECK` Docker ;
- un CORS ouvert à toutes les origines ;
- si `token` est donné, l'authentification par jeton Bearer : une requête sans
  `Authorization: Bearer <token>` reçoit un `401`, sauf sur `/version`, `/health` et `/favicon.ico`.
  Chaque tentative est loguée, sans le jeton en clair.

L'authentification peut aussi s'ajouter à n'importe quelle application Starlette :

```python
from pratical.mcp import TokenAuthMiddleware

app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/version", "/health"))
```

`uvicorn_log_config()` envoie les logs d'uvicorn vers la sortie mise en place par `setup_logging()`.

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
