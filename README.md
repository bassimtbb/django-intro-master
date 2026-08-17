# Assistant crédit & surendettement — Projet Libre Django + IA

## Membres du groupe


- Bassim Tabbeb
- Mathis PENAGOS



## Thématique et cas d'usage

Chatbot **RAG** (Retrieval-Augmented Generation) sur le **crédit à la
consommation, le surendettement et la régulation bancaire française**.

Le corpus est constitué de trois documents publics réels :

| Document | Source | Contenu |
|---|---|---|
| `Le_surendettement_guide.pdf` | Banque de France | procédure de surendettement, commission, FICP |
| `guide_credit_consommation_socalfi.pdf` | Socalfi (prêteur) | lexique du crédit conso + guide complet |
| `20250918_Document_reflexion_Open_banking_France.pdf` | ACPR / Banque de France | Open banking, DSP2, API bancaires |

**Cas d'usage** : une personne en difficulté financière, ou qui cherche à
comprendre son crédit, pose une question en langage naturel et obtient une
réponse **appuyée sur ces documents officiels, avec la source citée**. Le
système **refuse de répondre** quand la question sort du corpus, plutôt que
d'improviser : sur du surendettement, une réponse inventée a un coût réel
pour la personne qui la lit.

---

# 1. Guide d'exécution locale

Testé sur Windows 11 avec PowerShell. Toutes les commandes ci-dessous ont été
exécutées dans l'état actuel du dépôt.

## Prérequis

- [uv](https://docs.astral.sh/uv/) (gestion des dépendances Python)
- Docker Desktop (pour PostgreSQL + pgvector)
- Une clé API Gemini gratuite : https://aistudio.google.com/apikey

## 1.1 — Cloner et configurer les secrets

```powershell
git clone <URL_DU_DEPOT>
cd django-intro-master
copy .env.example .env
```

Remplir ensuite `.env`. Pour générer la `SECRET_KEY` :

```powershell
uv run python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Variables attendues (voir `.env.example`, qui est versionné et ne contient
aucune valeur réelle) :

```
SECRET_KEY=...            # généré par la commande ci-dessus
DEBUG=True
WEB_PORT=8000             # port de l'hôte pour le conteneur web
POSTGRES_DB=django_intro
POSTGRES_USER=iauser
POSTGRES_PASSWORD=...
POSTGRES_HOST=localhost   # remplacé par "db" dans le conteneur
POSTGRES_PORT=5432
GEMINI_API_KEY=...
```

`.env` est dans `.gitignore` et n'est **jamais** committé.

## 1.2 — Base de données

```powershell
docker compose up -d db
```

Le service `db` utilise l'image `pgvector/pgvector:pg16` et **non**
`postgres:16-alpine` : la première migration exécute `CREATE EXTENSION vector`,
qui échoue sur une image sans pgvector. Le port 5432 est publié sur l'hôte,
ce qui permet de lancer les commandes `manage.py` en local contre cette base.

> **Ne jamais utiliser `docker compose down -v`.** Le `-v` supprime le volume,
> donc le corpus et ses embeddings, qu'il faut alors reconstruire (10 appels
> API). Pour arrêter sans rien perdre : `docker compose stop`.

## 1.3 — Dépendances et migrations

```powershell
uv sync
uv run python manage.py migrate
```

## 1.4 — Placer les PDF sources

> **Les PDF ne sont PAS versionnés.** `ai/Docs/` figure dans `.gitignore`
> (ligne 27) et le dépôt contient **0 fichier** dans ce dossier. Un clone
> propre n'a donc aucun PDF, et l'ingestion ne produira rien.

Il faut créer le dossier `ai/Docs/` et y déposer les trois fichiers du tableau
plus haut, sous **exactement** ces noms (la liste `CORPUS` de
`ai/management/commands/ingest_docs.py` les contrôle et refuse tout autre nom) :

```
ai/Docs/Le_surendettement_guide.pdf
ai/Docs/guide_credit_consommation_socalfi.pdf
ai/Docs/20250918_Document_reflexion_Open_banking_France.pdf
```

## 1.5 — Ingestion et vectorisation

```powershell
uv run python manage.py ingest_docs --dry-run    # inspecte sans rien écrire
uv run python manage.py ingest_docs             # PDF -> texte -> chunks
uv run python manage.py embed_chunks            # chunks -> embeddings
```

Résultat obtenu sur ce corpus, reproductible :

```
Le_surendettement_guide                 10 chunks  (1 sommaire ignoré)
guide_credit_consommation_socalfi       57 chunks
20250918_Document_reflexion_Open_bank   11 chunks  (1 sommaire ignoré)
                                        --
                                        78 chunks

78 chunk(s) a vectoriser, par lots de 8 -> 10 appel(s) API
Termine : 78 chunk(s) vectorise(s). Reste 0 chunk(s) sans embedding.
```

`embed_chunks` est **reprenable** : elle ne traite que les chunks dont
`embedding` est `NULL`, donc une relance après une coupure réseau repart où
elle s'était arrêtée, sans repayer les lots déjà écrits.

## 1.6 — Créer un compte et lancer le serveur

```powershell
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

Puis **http://127.0.0.1:8000/chat/**

Deux façons de se connecter :

- avec le compte créé par `createsuperuser`, sur `/accounts/login/` ;
- en créant un compte depuis l'application, sur `/accounts/inscription/`
  (formulaire `UserCreationForm` de Django : nom unique, mots de passe
  identiques, validateurs de robustesse, hachage — toute la validation est
  côté serveur).

`/admin/` reste accessible au superutilisateur pour inspecter `Document`,
`DocumentChunk`, `Conversation` et `Message`.

> Sous Windows, si les accents s'affichent mal dans la console :
> `$env:PYTHONUTF8 = "1"`.

## 1.7 — État réel de Docker

**La stack complète fonctionne**, vérifié à l'instant de la rédaction de ce
README sous `gunicorn` (et non `runserver`) :

```powershell
docker compose up --build -d
```

```
200  /accounts/login/            875 o
200  /accounts/inscription/     1769 o
302  /chat/                        (redirection vers la connexion : attendu)
200  /static/ai/css/tokens.css   908 o
200  /static/ai/css/app.css     4674 o
200  /static/ai/js/chat.js      3447 o

web-1 | 133 static files copied to '/app/staticfiles'
```

Le chat de bout en bout dans le conteneur : loader affiché en **70 ms**,
réponse en **7,7 s**, aucune erreur JavaScript.

L'URL dépend de `WEB_PORT` (le compose publie `${WEB_PORT:-8000}`) : avec la
valeur par défaut, **http://localhost:8000/chat/**. Les mesures ci-dessus ont
été relevées avec `WEB_PORT=8001`, un autre projet occupant alors le port 8000.

**Limite connue** : les fichiers statiques renvoyaient `404` sous gunicorn
jusqu'à l'ajout de WhiteNoise (voir le post-mortem). `collectstatic` tourne
au démarrage du conteneur, pas à la construction de l'image.

---

# 2. Architecture technique

## 2.1 — Flux d'une question

Ce schéma reproduit `answer_question()` de `ai/rag_engine.py` dans l'ordre exact
où le code l'exécute — le message utilisateur est écrit en base **avant** la
recherche.

```mermaid
flowchart TD
    Q["Question de l'utilisateur<br/>(formulaire, fetch POST)"] --> V["views.conversation<br/>login_required"]
    V --> MU["Message role=user<br/>ecrit en base"]
    MU --> AQ["rag_engine.answer_question"]
    AQ --> EQ["rag_engine.embed_query<br/>task_type=RETRIEVAL_QUERY<br/>gemini-embedding-001, 1536 dim"]
    EQ --> RR["retrieval.retrieve_relevant_chunks<br/>CosineDistance dans PostgreSQL<br/>pgvector, k=5"]
    RR --> S{"Au moins un chunk<br/>distance &lt;= 0.40 ?"}
    S -- non --> REF["REPONSE_HORS_CORPUS<br/>AUCUN appel au LLM"]
    S -- oui --> BP["rag_engine.build_prompt<br/>extraits delimites + source"]
    BP --> CL["rag_engine.call_llm<br/>gemini-3.6-flash<br/>system_instruction separe"]
    CL --> MA["Message role=assistant<br/>ecrit en base"]
    REF --> MA
    MA --> R["Reponse JSON -> chat.js<br/>remplace le loader"]
```

## 2.2 — Modèle de données (ORM)

Champs relevés dans `ai/models.py`.

```mermaid
classDiagram
    class Document {
        +FileField file
        +CharField title
        +DateTimeField created_at
    }
    class DocumentChunk {
        +ForeignKey document
        +TextField content
        +VectorField embedding
        +IntegerField chunk_index
    }
    class Conversation {
        +ForeignKey user
        +CharField title
        +DateTimeField created_at
    }
    class Message {
        +ForeignKey conversation
        +CharField role
        +TextField content
        +DateTimeField created_at
    }
    class User {
        +settings.AUTH_USER_MODEL
    }
    Document "1" --> "*" DocumentChunk : chunks
    User "1" --> "*" Conversation : conversations
    Conversation "1" --> "*" Message : messages
```

Détails qui ne se lisent pas sur le diagramme :

- `DocumentChunk.embedding` est un `VectorField(dimensions=1536, null=True)`.
  Il est **nullable exprès** : l'ingestion crée les chunks sans embedding, et
  la vectorisation les remplit ensuite. Le critère de sélection devient exact
  (`embedding__isnull=True`) au lieu d'être heuristique, ce qui rend
  `embed_chunks` reprenable.
- **L'embedding vit sur le chunk, pas sur le document.** Un vecteur a une
  taille fixe (1536 nombres) quel que soit le texte : compresser un PDF entier
  en un seul vecteur donnerait un point « au milieu » de tous ses sujets, qui
  ne ressemblerait précisément à aucun. Et l'unité qu'on retrouve est l'unité
  qu'on colle dans le prompt.
- `Message.Role` est un `TextChoices` : `user` / `assistant`.
- Les trois `on_delete=CASCADE` font que supprimer un `Document` supprime ses
  chunks, et supprimer un utilisateur supprime ses conversations et messages.

## 2.3 — Découpage des responsabilités

| Fichier | Rôle | Accès réseau | Accès base |
|---|---|---|---|
| `ai/rag_engine.py` | appels Gemini, construction du prompt, orchestration | oui | oui (`Message`) |
| `ai/retrieval.py` | recherche par similarité | non | oui |
| `ai/views.py` | HTTP, authentification, JSON | non | oui |
| `ai/management/commands/ingest_docs.py` | PDF → texte → chunks | non | oui |
| `ai/management/commands/embed_chunks.py` | chunks → embeddings | via rag_engine | oui |

Le tri par similarité est fait **par PostgreSQL** via `pgvector`
(`CosineDistance`), pas en Python : seules les `k=5` lignes gagnantes
remontent, au lieu de charger 78 vecteurs de 1536 nombres en mémoire. La
différence est invisible à cette échelle, structurante à 50 000 chunks.

## 2.4 — Modèles retenus

| Usage | Modèle | Pourquoi |
|---|---|---|
| Embedding | `gemini-embedding-001` | `gemini-embedding-2` est encore en *preview* : comportement susceptible de changer sans préavis sur un projet noté |
| Génération | `gemini-3.6-flash` | les `gemini-2.5` sont annoncés en arrêt pour octobre 2026 |

**Piège rencontré** : `gemini-embedding-001` ne renormalise **pas** ses
vecteurs dès qu'on demande une dimension autre que 3072. Ils sont donc
renormalisés à la main (`_normaliser`), vérifié en base : norme `1.000000` sur
les 78 chunks, min comme max. Sans cela les distances cosinus seraient faussées.

---

# 3. Choix UI/UX & gestion du temps d'inférence

## 3.1 — Le seuil de pertinence est mesuré, pas choisi

Une question hors corpus ne doit pas produire une réponse inventée. Plutôt que
de demander au modèle de dire lui-même qu'il ne sait pas — ce qu'il peut ne pas
respecter — le filtre est appliqué **avant** l'appel au LLM, dans
`answer_question()`.

Le seuil vient de mesures réelles, relevées sur quatre questions test :

| Question | Meilleure distance cosinus |
|---|---|
| « Comment déposer un dossier de surendettement ? » | **0.2121** |
| « Qu'est-ce que la DSP2 ? » | **0.2340** |
| « Qu'est-ce que le taux d'usure ? » | **0.2481** |
| « Quelle est la recette de la tarte aux pommes ? » (hors corpus) | **0.4789** |

Les questions dans le corpus plafonnent à **0.25**, la question hors sujet
plancher à **0.48**. `SEUIL_PERTINENCE = 0.40` tombe au milieu de ce trou et
laisse de la marge des deux côtés. Il est documenté comme dépendant du corpus,
donc à revérifier si le corpus change.

Conséquence mesurable : une question hors corpus coûte **1 appel API**
(l'embedding de la question, indispensable pour connaître la distance) au lieu
de 2, et la réponse arrive en **0,5 à 0,9 s** contre 6 à 11 s. Le non-appel au
LLM a été vérifié par `mock` (`call_llm` appelé **0 fois**) et dans les logs
`httpx` (aucun POST vers `/interactions`).

## 3.2 — Le loader, et pourquoi le POST classique ne suffisait pas

Une réponse prend **6 à 11 secondes** (embedding + génération, mesuré). Avec un
POST classique, le navigateur reste figé sur la page précédente : rien ne peut
s'afficher entre-temps.

Le formulaire est donc envoyé par `fetch()`. **Le backend n'a pas changé** —
`answer_question()` reste synchrone ; seule la forme de la réponse HTTP diffère,
par négociation de contenu sur l'en-tête `Accept` :

- `Accept: application/json` → la vue renvoie `{"role", "reponse"}` ;
- sinon → redirection, comme avant.

**Le POST classique reste donc fonctionnel** si le JavaScript ne se charge pas.
Ce n'est pas théorique : avant l'ajout de WhiteNoise, `chat.js` renvoyait 404
dans le conteneur et le chat continuait de marcher sans loader.

Enchaînement au clic, mesuré dans Chromium :

| Étape | Délai |
|---|---|
| bouton désactivé, question ajoutée au fil, champ vidé, squelette affiché | **46 à 136 ms** |
| réponse réelle qui remplace le squelette | **6,5 à 11,2 s** |

Le squelette occupe **la même boîte** qu'un vrai message d'assistant — mêmes
fond, bordure et espacements — pour que la réponse s'y substitue sans décaler
la mise en page.

Détails d'implémentation :

- `codes HTTP` : `400` question vide, `503` panne du service d'IA. Le message
  d'erreur remplace le squelette et **la question est rendue au champ**, pour
  ne rien avoir à retaper.
- `textContent` et **jamais** `innerHTML` : la réponse vient d'un modèle qui lit
  des PDF ; l'interpréter comme du HTML serait une injection. Les retours à la
  ligne sont rendus par `white-space: pre-wrap` en CSS.
- un texte `role="status"` invisible à l'œil annonce le chargement aux lecteurs
  d'écran, et `prefers-reduced-motion` désactive l'animation.

## 3.3 — Tokens de design

`ai/static/ai/css/tokens.css` est la seule source de vérité : couleurs,
échelle d'espacement (4/8/16/24/40 px), typographie, formes, et **durées
d'animation**. `app.css` n'utilise que des `var(--…)` ; aucune couleur ni durée
n'est écrite en dur dans les templates ou le JavaScript.

La durée, la courbe et le décalage entre les barres du squelette sont eux aussi
des variables (`--duree-chargement`, `--courbe-chargement`,
`--decalage-chargement`) : c'est le rythme perçu pendant l'attente, donc le
réglage le plus susceptible d'être ajusté.

Les deux rôles se distinguent visuellement et pas seulement par un préfixe :
l'utilisateur est aligné à droite, plus étroit, sur fond teinté d'accent ;
l'assistant occupe toute la largeur sur fond neutre.

---

# 4. Rapport d'ingénierie & post-mortem

## 4.1 — Nettoyer le texte extrait avant de le découper

`pypdf` extrait le flux interne du PDF, pas ce qu'un humain lit. Deux familles
d'artefacts ont été trouvées et traitées **génériquement**, sans règle codée en
dur par fichier.

**Résidus de la chaîne graphique.** Des lignes de PAO (`.indd`) et des
horodatages d'export apparaissaient dans le texte. Sur
`Le_surendettement_guide.pdf` : 12 lignes retirées.

**Titres courants.** Le même en-tête revenait sur presque chaque page. Le seuil
de détection est proportionnel et non fixe — une ligne courte répétée sur au
moins la moitié des pages — parce que la mesure montrait
`'le surendettement'` 11 fois (un en-tête) contre `'fin de la procedure'`
4 fois (du vrai contenu). Un seuil fixe aurait supprimé du contenu.

**Zone à usage privé d'Unicode.** Un balayage complet des 45 chunks d'alors a
trouvé **32 occurrences dans 12 chunks**, sur **trois** codepoints distincts :
`U+F0F0` (guide surendettement), `U+F0A7` et `U+F0B7` (guide Socalfi). Ce sont
des puces de listes issues de polices symbole ; hors de la police d'origine,
ces caractères n'ont aucun sens défini.

Deux conséquences concrètes, pas seulement esthétiques : ce sont des tokens
sans signification, payés comme les autres dans le prompt ; et ils font lever
`UnicodeEncodeError` à tout affichage vers une console Windows (`cp1252`) — un
simple `print` du chunk plantait. Ils sont remplacés par un tiret ASCII, qui
conserve l'information « élément de liste » sans pouvoir casser un affichage.

Vérification après correction : **0 caractère** de la plage `U+E000–U+F8FF`
dans les 78 chunks en base.

> **Leçon.** Mon premier script de vérification annonçait un échec avec 168
> occurrences — il contenait `[-]` au lieu de `[-]` et comptait
> donc les tirets ASCII fraîchement insérés. C'est l'incohérence du chiffre
> (en hausse, et non nul dans un document qui n'avait jamais eu de puces) qui a
> trahi le bug. **Un outil de vérification doit être vérifié lui aussi** ; les
> contrôles embarquent depuis un auto-test dans leur propre sortie.

## 4.2 — Le lexique Socalfi : pourquoi la fenêtre glissante ne suffisait pas

Le découpage générique est une fenêtre de 400 mots avec 50 mots de
chevauchement. Elle coupe au mot 400 **sans regarder le texte**.

Sur le guide Socalfi, qui commence par un lexique de termes courts, cela
mélangeait plusieurs définitions sans rapport dans un même chunk. Le symptôme
était mesurable : la question « Qu'est-ce que le taux d'usure ? » renvoyait un
chunk qui **commençait sur TAEG et Taux débiteur**.

Le découpage par entrée a donc été implémenté pour ce seul fichier, sur une
détection **structurelle** — le gras n'est pas récupérable, `pypdf` jette toute
information de police. Trois critères, tous calibrés sur les 681 lignes réelles
du fichier :

1. **au plus 4 mots** : le plus long terme réel en fait exactement 4 (« Coût
   total du crédit »), et la distribution des longueurs de ligne est nettement
   bimodale — les lignes sans ponctuation finale se groupent à 1-7 mots (des
   titres) ou à 14-21 mots (du corps), avec **zéro ligne à 8 mots** ;
2. **pas de ponctuation finale** : c'est ce critère, et non la longueur, qui
   sépare un terme d'une fin de définition courte (« crédits affectés. ») ;
3. **majuscule initiale**, ajouté après mesure : sans lui, 65 lignes étaient
   candidates au lieu de 49, les 16 en trop étant un fragment de mot coupé en
   fin de page, deux URL et 13 titres de sections introduits par une puce.

Garde-fou : un bloc plus long qu'un chunk entier n'est pas une entrée mais une
section, et retombe sur la fenêtre glissante.

Résultat mesuré : Socalfi passe de **22 à 57 chunks**, et le chunk renvoyé pour
« taux d'usure » devient **l'entrée `Usure` seule**, 53 mots, sa définition
complète et rien d'autre. La distance s'améliore de **0.296 à 0.2481**.

## 4.3 — Filtrer les sommaires à la source

Un détecteur reconnaissait déjà les chunks de sommaire par leur **forme** et non
par leurs mots : une forte proportion de lignes finissant par un numéro de page.
Seuil calibré à **15 %** — mesuré à 26 % sur le chunk de sommaire du guide
surendettement contre 0 à 2 % sur tous les autres.

Mais il se contentait de **signaler**. L'effet s'est vu au test de retrieval :
sur « comment déposer un dossier de surendettement », le chunk de sommaire
remontait **en 2ᵉ position** (0.2204) et volait une place à du contenu utile.

Le filtrage a été déplacé **à la source**, dans l'ingestion : un chunk détecté
comme sommaire ne donne jamais de ligne en base. Filtré à l'ingestion et non
supprimé à la main après coup, pour que l'exclusion soit reproductible si
l'ingestion est relancée — avec une ligne de log par chunk ignoré, mesure et
seuil affichés, pour que rien ne disparaisse en silence.

Vérification : détecteur rejoué sur les 78 chunks en base → **0 sommaire**.

## 4.4 — Vérifier la non-hallucination, concrètement

Le prompt système interdit explicitement de produire un chiffre, un délai, un
taux ou une étape de procédure absent du contexte. Une consigne ne prouve rien :
elle a été **contrôlée**.

La réponse à « Comment déposer un dossier de surendettement ? » contenait une
**adresse postale complète** — exactement le genre de fait qu'un modèle peut
inventer. Chaque nombre de la réponse a été cherché dans les extraits
réellement envoyés :

```
Q1 : 7 nombres distincts dans la reponse -> 7 tracables, 0 absent
     www.banque-france.fr / TSA 41217 / 75035 / PARIS CEDEX : tous TRACABLES
```

Un second test a porté sur une question **à moitié** dans le corpus : « Combien
de temps reste-t-on inscrit au FICP […] et quel est le taux d'usure actuel pour
un crédit de 3000 euros ? ». La durée FICP est dans le guide, le taux courant
ne l'est pas (le document ne donne qu'une URL). Le modèle a répondu sur la
première moitié, avec `7 ans maximum` et `5 ans fixe` tracés mot pour mot dans
les extraits, et a écrit explicitement pour la seconde : *« Les documents dont
je dispose ne répondent pas à cette question. »*

> **Leçon.** Mon premier contrôle était trop permissif : il cherchait les
> nombres dans `build_prompt(...)`, qui contient **aussi la question**. Le
> `3000` était donc validé par la question elle-même. Reprise sur les extraits
> seuls : `3000` absent — et c'est précisément ce que la réponse annonçait.

## 4.5 — Coûts et quotas API

L'API facture au **token**, pas à la requête. Grouper les textes ne change donc
pas le coût, mais divise le nombre d'appels — et ce sont les **requêtes par
minute** que limitent les paliers gratuits.

`embed_chunks` envoie donc des lots de **8** chunks par appel :
**78 chunks → 10 appels** au lieu de 78. Avant les corrections de chunking, le
corpus faisait 45 chunks → 6 appels ; le découpage par entrée a fait monter le
nombre de chunks, donc le nombre d'appels, ce qui était prévu et annoncé.

Deux autres décisions vont dans le même sens :

- la commande est **reprenable** (`embedding__isnull=True`) : un échec au 3ᵉ lot
  ne fait pas repayer les deux premiers ;
- le seuil de pertinence supprime l'appel de génération — le plus coûteux des
  deux — sur toute question hors corpus.

## 4.6 — Difficultés d'infrastructure réellement rencontrées

**`docker compose` n'existait pas.** `docker compose up` répondait
`no configuration file provided: not found`. Le fichier a été écrit, avec
`pgvector/pgvector:pg16` pour le service `db`.

**Image Alpine incompatible.** Le `Dockerfile` était en `python:3.13-alpine`.
`psycopg2-binary` ne publie de roues précompilées que pour la libc GNU
(*manylinux*), pas pour la *musl* d'Alpine : la construction tentait de
compiler depuis les sources et échouait faute de `gcc` et `pg_config`. Passage
en `python:3.13-slim`.

**`SECRET_KEY` silencieusement tronquée.** Docker Compose interprète un `$`
dans une valeur comme le début d'une variable. Une `SECRET_KEY` contenant `$qg`
arrivait **tronquée** dans le conteneur : **50 caractères côté hôte, 41
dedans**. Aucune erreur, aucun message — juste des sessions et des jetons CSRF
incompatibles entre `runserver` et Docker. Résolu par `env_file` avec
`format: raw`, et vérifié en comparant la clé de part et d'autre.

**Fichiers statiques en 404 sous gunicorn.** L'app `staticfiles` de Django ne
sert les fichiers **qu'à travers `runserver`**. Le conteneur renvoyait donc
`404` sur `tokens.css` et `chat.js` : page sans style et sans loader. Corrigé
avec **WhiteNoise** (`6.12.0`), placé juste après `SecurityMiddleware` —
après lui pour que les en-têtes de sécurité s'appliquent aussi aux statiques,
avant les autres pour qu'un CSS ne traverse pas sessions et authentification.
`collectstatic --noinput` tourne au **démarrage** du conteneur et non à la
construction, parce que WhiteNoise recense `STATIC_ROOT` au boot de
l'application.

**Perte complète de la base.** Le volume PostgreSQL a été détruit et recréé
vide : corpus, embeddings et comptes perdus d'un coup. Le diagnostic repose sur
des horodatages, pas sur une supposition — volume créé à 11:06:35, `initdb` à
11:06:39, puis les 20 migrations rejouées en totalité. Les volumes d'un autre
projet étant intacts, ce n'était pas un nettoyage global : la cause ordinaire
d'un tel effet sur un seul projet est `docker compose down -v`, sans qu'on
puisse prouver quelle commande l'a déclenché. Reconstruction : réingestion
gratuite puis 10 appels API. Un avertissement figure désormais dans ce README
et dans `docker-compose.yml`.

**Un commentaire de template affiché dans la page.** `{# … #}` ne fonctionne
que sur **une seule ligne** en Django ; le mien en faisait trois et s'affichait
donc en clair, une fois par message. Toutes les assertions textuelles passaient
— c'est la **capture d'écran** qui l'a révélé. Corrigé avec
`{% comment %}`, et une assertion dédiée a été ajoutée au pilote de test.

## 4.7 — Limites assumées à la date du rendu

| Limite | Détail |
|---|---|
| **Pas de tests automatisés** | voir section 5 |
| **Pas de déploiement** | aucune URL publique ; étape prévue immédiatement après ce rendu |
| **Pas d'asynchrone** | `answer_question()` est synchrone ; la latence de 6 à 11 s est *masquée* par le loader, pas supprimée. Celery/Redis ou du streaming reste à faire |
| **`ALLOWED_HOSTS = ["*"]`** | accepté en développement, **à restreindre avant le déploiement** (un `TODO` est présent dans `settings.py`) |
| **Markdown affiché brut** | le modèle répond en Markdown (`**gras**`), le template affiche du texte. À traiter soit dans le prompt, soit par un rendu côté template |
| **Question sans réponse** | `answer_question()` écrit le message utilisateur *avant* l'appel API ; si l'appel échoue, la question reste seule dans le fil |
| **Une seule conversation par compte** | `get_or_create(user=...)` ; pas de gestion multi-fils |
| **PDF non versionnés** | `ai/Docs/` est dans `.gitignore` (voir 1.4) |
| **Graphiques non exploitables** | le texte *dans* les graphiques du document ACPR est une image et ne s'extrait pas ; les chiffres clés sont heureusement répétés dans le texte courant |

---

# 5. Tests

**Tests automatisés : non encore écrits.** Résultat réel de la suite, à la date
de ce rendu :

```
$ uv run python manage.py test

----------------------------------------------------------------------
Ran 0 tests in 0.000s

NO TESTS RAN
Found 0 test(s).
System check identified no issues (0 silenced).
```

`ai/tests.py` est vide et `pytest` n'est pas configuré. C'est une lacune assumée
et non masquée ; elle est prévue immédiatement après ce rendu, avec `unittest.mock`
sur `call_llm` — le test de refus décrit en 3.1 en est déjà le premier cas et se
transpose directement en `TestCase`.

## Ce qui a réellement été vérifié, et comment

Faute de tests unitaires, chaque étape a été validée par des **contrôles
manuels reproductibles**, dont les mesures sont citées dans ce README :

| Vérification | Méthode | Résultat |
|---|---|---|
| embeddings en base | requête directe | 78/78, dimension 1536, norme `1.000000` min et max |
| pertinence du retrieval | 4 questions test, distances relevées | bon document en 1ʳᵉ position 3 fois sur 3 |
| refus hors corpus | `unittest.mock` sur `call_llm` + logs `httpx` | `call_llm` appelé **0 fois**, aucun POST `/interactions` |
| non-hallucination | tous les nombres de la réponse cherchés dans les extraits | 7 tracés sur 7, 0 absent |
| sommaires filtrés | détecteur rejoué sur la base | 0 sur 78 |
| zone Unicode privée | balayage `U+E000–U+F8FF` | 0 sur 78 |
| parcours navigateur | Chromium piloté (Playwright), captures d'écran | connexion, inscription, question, refus, rechargement, déconnexion |
| statiques sous gunicorn | requêtes HTTP sur le conteneur | `200` sur les 3 fichiers |

Les diagrammes Mermaid de la section 2 ont été rendus avec
`@mermaid-js/mermaid-cli` (11.16.0) avant d'être livrés, pour vérifier qu'ils
compilent.

---

# Annexe — Commandes utiles

```powershell
# Stack complète en conteneur
docker compose up --build -d
docker compose stop                 # arrêt SANS perte de données
docker compose logs -f web

# Base seule, application depuis l'hôte
docker compose up -d db
uv run python manage.py runserver

# Corpus
uv run python manage.py ingest_docs --dry-run          # inspecter
uv run python manage.py ingest_docs --replace          # réingérer
uv run python manage.py embed_chunks                   # vectoriser
uv run python manage.py embed_chunks --limit 8         # un seul lot, pour tester

# Qualité
uv run python manage.py check
uv run python manage.py test
uvx ruff check .
```

## Dépendances

```
django>=6.0.7          google-genai>=2.17.0     gunicorn>=26.0.0
pgvector>=0.5.0        psycopg2-binary>=2.9.12  pypdf>=6.14.2
python-dotenv>=1.2.2   whitenoise>=6.12.0
```
