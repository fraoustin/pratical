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
- **dbpool** : un pool de connexions partagé par tout le programme, pour SQLite, PostgreSQL, MariaDB/MySQL…, créé à partir des arguments du pilote ou d'une URL ;
- **mcp** (optionnel) : la couche HTTP commune aux serveurs MCP : endpoints `/version` et `/health`,
  authentification par jeton, CORS, logs d'uvicorn.

Nécessite Python 3.12 ou plus récent.

## Installation

```bash
pip install pratical            # logs, ConfigParser, Singleton, DictAsClass, décorateurs, pool de connexions
pip install "pratical[mcp]"     # + couche HTTP des serveurs MCP
```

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

Chaque classe a sa propre instance, sous-classes comprises.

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

Appelez la fonction décorée via son module (`my_module.f()`) : un nom importé avant avec
`from my_module import f` garde la version d'origine.

## Pool de connexions

Un pool de connexions partagé par tout le programme : créez-le une fois au démarrage, puis utilisez-le
partout. SQLite fonctionne tel quel ; pour PostgreSQL ou MariaDB/MySQL, installez `psycopg` ou `pymysql`.

```python
from pratical import close_db, get_db, init_db

db = init_db("data/app.db")             # SQLite, une fois, au démarrage

with get_db().connection() as conn:     # une transaction : validée à la fin, annulée en cas d'erreur
    conn.cursor().execute("UPDATE person SET active = 1")

with get_db().locked(f"person-{id}") as conn:   # idem, mais un seul thread à la fois par clé
    ...

close_db()                              # à la fin du programme
```

PostgreSQL (`pip install "psycopg[binary]"`) :

```python
import psycopg

from pratical import init_db

db = init_db(driver=psycopg, host="db.example.com", port=5432, dbname="app",
             user="app", password=DB_PASSWORD, pool_size=10)
```

MariaDB / MySQL (`pip install pymysql`) :

```python
import pymysql

from pratical import init_db

db = init_db(driver=pymysql, host="db.example.com", port=3306, database="app",
             user="app", password=DB_PASSWORD, charset="utf8mb4", pool_size=10)
```

- `init_db()` une fois, puis `get_db()` partout dans le programme ; il échoue tout de suite si la base est
  injoignable (sauf avec `lazy=True`).
- Les arguments de connexion (`host`, `user`, `password`, `ssl`…) sont ceux du pilote de la base.
- `pool_size` (5) : nombre de connexions ; `timeout` (30 s) : attente maximale d'une connexion libre.
- `recycle` (3600 s) : âge au-delà duquel une connexion est remplacée, avant que le serveur ne la coupe ;
  `None` pour la garder.
- `on_connect` : une fonction appelée avec chaque nouvelle connexion, par exemple pour régler la session.
- `lazy` (False) : ouvrir chaque connexion à sa première utilisation plutôt que tout de suite, pour que le
  programme démarre même si la base est arrêtée ; les erreurs sont alors levées par `connection()`.
- `ping` (None) : requête SQL exécutée sur une connexion avant de la prêter, par exemple `"SELECT 1"`
  (`"SELECT 1 FROM DUAL"` pour Oracle < 23) ; une connexion coupée par le serveur est remplacée par une
  nouvelle au lieu d'échouer.
- `sqlite_wal` (True) : avec SQLite, passer la base en journal WAL, réglage enregistré dans le fichier de la
  base ; `False` pour laisser telle quelle une base qui ne vous appartient pas.
- `db.check()` : vérifie que la base est joignable.

```python
db = init_db(driver=pymysql, host="db.example.com", database="app", user="app", password=DB_PASSWORD,
             lazy=True, ping="SELECT 1")   # démarre même si MariaDB est arrêtée, résiste à ses redémarrages
```

### À partir d'une URL

Le même pool, créé à partir d'une URL au format SQLAlchemy, par exemple lue dans une variable d'environnement
`DB_URL`. Seul le pilote de la base doit être installé : s'il manque, une `ImportError` indique le paquet à
installer.

```python
import logging

from pratical import get_db, init_db_url, mask_url, server_version

db = init_db_url(DB_URL, pool_size=10, lazy=True)    # une fois, au démarrage
logging.info(f"Database {mask_url(DB_URL)}: {server_version()}")   # 'MariaDB 11.8', mot de passe masqué
```

| Base | URL | Pilote |
|---|---|---|
| MariaDB / MySQL | `mysql://user:pwd@host:3306/db?charset=utf8mb4` (aussi `mariadb://`, `mysql+pymysql://`) | `pymysql` |
| PostgreSQL | `postgresql://user:pwd@host:5432/db?sslmode=require` (aussi `postgres://`, `postgresql+psycopg://`) | `psycopg[binary]` |
| Oracle | `oracle://user:pwd@host:1521/?service_name=XE` (aussi `oracle+oracledb://`) | `oracledb` |
| SQL Server | `mssql://user:pwd@host:1433/db?driver=ODBC+Driver+18+for+SQL+Server` (aussi `mssql+pyodbc://`) | `pyodbc` |
| SQLite | `sqlite:///relatif.db`, `sqlite:////absolu.db`, `sqlite://` (en mémoire) | aucun |

- Les options après `?` sont transmises au pilote ; les caractères spéciaux de l'utilisateur et du mot de passe
  sont encodés pour une URL (`@` → `%40`, `:` → `%3A`, `/` → `%2F`).
- `init_db_url(url, **options)` : les options sont celles d'`init_db()`. `ping` vaut par défaut la requête de la
  base (`SELECT 1`, `SELECT 1 FROM DUAL` pour Oracle, aucune pour SQLite) ; `False` le désactive. Les autres
  arguments du pilote, qui ne s'écrivent pas dans une URL (un contexte `ssl`…), sont passés en mots-clés et
  remplacent ceux de l'URL.
- `get_db().backend` : la base du pool (`backend.key` vaut `"mysql"`, `"postgresql"`, `"oracle"`, `"mssql"` ou
  `"sqlite"` ; `backend.name` son nom lisible), `None` pour un pool créé par `init_db()`.
- `server_version(conn=None)` : nom et version du serveur, lus sur `conn` ou sur une connexion du pool.
- `mask_url(url)` : l'URL avec son mot de passe remplacé par `***`, pour l'écrire dans un log.
- `parse_db_url(url)` : la base et les arguments du pilote, sans se connecter. Ses erreurs (`ValueError`) et
  son `repr()` ne contiennent jamais le mot de passe.

### Exemple d'usage : fonctions de requête

Des fonctions de requête à écrire dans votre projet. Les paramètres dépendent de la base : `%s` ou
`%(nom)s` pour PostgreSQL et MariaDB, `?` ou `:nom` pour SQLite.

```python
import logging

from pratical import get_db


def fetch_all(sql: str, params: dict | tuple = ()) -> list[dict]:
    """Run a query and return the rows as dicts."""
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(sql, params)
            columns = [col[0] for col in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            cursor.close()


def fetch_one(sql: str, params: dict | tuple = ()) -> dict | None:
    """Like fetch_all(), but return only the first row, or None."""
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: dict | tuple | list = ()) -> int:
    """Run a write statement in its own transaction; return the number of rows affected.

    A list of parameter sets runs the statement once per set.
    """
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        cursor = conn.cursor()
        try:
            if isinstance(params, list):
                cursor.executemany(sql, params)
            else:
                cursor.execute(sql, params)
            return cursor.rowcount
        finally:
            cursor.close()


rows = fetch_all("SELECT id, name FROM person WHERE name = %(name)s", {"name": "Ada"})   # liste de dicts
row = fetch_one("SELECT * FROM person WHERE id = %s", (1,))                                # dict ou None
count = execute("UPDATE person SET name = %(name)s WHERE id = %(id)s", {"name": "Ada", "id": 1})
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
- si `token` est donné, chaque requête doit envoyer `Authorization: Bearer <token>`, sauf `/version`
  et `/health` ;
- le CORS, pour les clients qui tournent dans un navigateur (voir ci-dessous).

### CORS

Le CORS ne concerne que les clients qui appellent le serveur **depuis un navigateur** (MCP Inspector,
un front web…). Un serveur appelé uniquement par d'autres serveurs (par ex. le backend d'Open WebUI)
n'en a pas besoin. `build_app()` le règle avec `cors_origins` :

| `cors_origins` | Résultat |
|---|---|
| `"*"` (défaut) | toutes les origines sont autorisées |
| `["https://chat.example.com"]` ou `"https://a.example.com, https://b.example.com"` | uniquement ces origines |
| `None`, `""` ou `[]` | CORS désactivé : aucun en-tête `Access-Control-*` |

```python
import os

# MCP_CORS_ORIGINS="" désactive le CORS, "*" autorise toutes les origines, "https://a, https://b" le restreint
app = build_app(mcp, token=MCP_TOKEN, host=MCP_HOST, cors_origins=os.getenv("MCP_CORS_ORIGINS", "*"))
```

`parse_origins()` donne les origines normalisées, telles que `build_app()` les utilise : les blancs,
les éléments vides, les doublons et les `/` finaux sont retirés, et `*` parmi d'autres origines
signifie toutes les origines.

```python
from pratical.mcp import parse_origins

parse_origins("https://a.example.com/, https://b.example.com")   # ('https://a.example.com', 'https://b.example.com')
parse_origins("")                                                # () : CORS désactivé
```

Les origines autorisées (ou `CORS disabled`) sont loguées au niveau SECURITY à la construction de
l'application. Avec un jeton, les requêtes préliminaires CORS (`OPTIONS` avec un en-tête
`Access-Control-Request-Method`) passent sans lui uniquement si le CORS est activé ; toute autre
requête `OPTIONS` demande le jeton.

### Authentification sur n'importe quelle application Starlette

L'authentification peut aussi s'ajouter à n'importe quelle application Starlette :

```python
from pratical.mcp import TokenAuthMiddleware

app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/version", "/health"))
```

`allow_preflight=False` impose aussi le jeton aux requêtes préliminaires CORS (pour une application
sans CORS).

### Logs d'uvicorn

`uvicorn_log_config()` affiche les logs d'uvicorn au même format que le reste du programme.

## Développement

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt   # la librairie en mode éditable, tous les extras, outils de test, de build et de qualité
.venv/bin/python -m unittest                # lancer les tests
.venv/bin/flake8 pratical tests             # vérifier le code (configuration dans .flake8)
```

## Licence

MIT, voir [LICENSE](LICENSE).
