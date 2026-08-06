# Feuille de route — Projet Django IA (LLM + RAG sur la doc Django)

Décisions déjà prises, pour référence :
- Tooling : `pip` + `requirements.txt`
- Corpus : crédit à la consommation, surendettement et régulation bancaire
  française — 4 PDF réels fournis par l'utilisateur (voir Étape 0 pour le
  détail et les pièges d'extraction propres à chacun)
- Stockage des embeddings : `pgvector` sur le même PostgreSQL
- Chunking : ~300-500 mots par chunk, ~50 mots de chevauchement pour la
  plupart des documents ; découpage par entrée pour le lexique du guide
  Socalfi (voir Étape 0)
- Fournisseur LLM/embeddings : à trancher à l'étape 4
- Extraction de texte PDF : `pypdf` par défaut (pur Python, simple) —
  vérifier à la main l'ordre d'extraction sur le guide surendettement
  (mise en page à colonnes/encadrés) avant d'automatiser

---

## Étape 0 — Source des documents : tranchée (changement de sujet)

**Nouveau corpus, confirmé** : quatre documents PDF réels sur le crédit et
la régulation bancaire française, fournis par l'utilisateur —
1. `Le_surendettement_guide.pdf` — Banque de France, guide grand public sur
   la procédure de surendettement (12 pages)
2. `guide_credit_consommation_socalfi.pdf` — lexique + guide complet du
   crédit à la consommation (prêteur privé, très long, dense)
3. `20250918_Document_reflexion_Open_banking_France.pdf` — ACPR/Banque de
   France, document de réflexion sur l'Open Banking (13 pages, contient des
   graphiques et notes de bas de page)
4. `brochure_de_la_fiscalite_francaise_2023.pdf` — brochure fiscalité (pas
   encore lu en détail)

**Sujet du chatbot, tel qu'il découle du corpus** : assistant sur le crédit
à la consommation, le surendettement et la régulation bancaire en France.
Sujet cohérent, réel, avec une vraie utilité (quelqu'un en difficulté
financière, ou qui veut comprendre son crédit, pourrait vraiment poser ces
questions) — bon argument pour la "valeur métier" notée dans le brief.

**Corpus plus petit que l'option Django docs** — quatre documents de
quelques pages à quelques dizaines de pages chacun, pas 2813 pages. Pas de
découpage par plage de pages nécessaire : ingère les quatre documents en
entier.

**Pièges d'extraction spécifiques à surveiller, propres à CES PDF (pas
génériques)** :
- `Le_surendettement_guide.pdf` a une mise en page à colonnes avec des
  encadrés latéraux ("La Banque de France est votre interlocuteur
  unique...", "Et si mon dossier est recevable ?"). `pypdf` extrait le
  texte dans l'ordre du flux interne du PDF, qui ne correspond pas
  forcément à l'ordre de lecture visuel — un encadré peut se retrouver
  inséré au milieu d'une phrase du texte principal. **Vérifie le texte
  extrait à la main sur ce fichier en particulier** avant de faire
  confiance au chunking automatique.
- `20250918_Document_reflexion_Open_banking_France.pdf` contient des
  graphiques (barres, camemberts) et des notes de bas de page numérotées.
  Le texte DANS les graphiques (légendes d'axes, valeurs) ne s'extrait pas
  via `pypdf` — c'est une image. Les chiffres clés sont heureusement aussi
  répétés dans le texte courant (ex. "58% de l'activité déclarée"), donc
  ce n'est pas bloquant, mais le chatbot ne pourra pas répondre à des
  questions qui ne portent que sur un graphique sans équivalent textuel.
  Les notes de bas de page (ex. "DSP2⁵") risquent de s'extraire hors
  contexte, loin de l'appel de note correspondant — vérifie ce cas
  précisément lors du test manuel de l'étape 3.
- `guide_credit_consommation_socalfi.pdf` est structuré comme un lexique
  (entrées alphabétiques courtes) suivi de sections longues. Un chunk de
  300-500 mots risque de mélanger plusieurs entrées de lexique différentes
  si le découpage ne respecte pas les frontières naturelles (une entrée =
  un terme). **Option à considérer à l'étape 3** : découper ce document
  spécifiquement par entrée de lexique (chaque terme en gras = un chunk),
  plutôt que par nombre de mots fixe — meilleure qualité de retrieval pour
  ce fichier précis.

Chaque étape suit le même principe que le projet poker : tu écris le code
réel, tu le montres ici, on relit ensemble avant de passer à la suite. Ne
saute pas d'étape même si elle semble triviale — c'est l'ordre qui évite de
construire sur une fondation qui ne marche pas encore.

---

## Étape 1 — Squelette du projet

- `django-admin startproject iaproject .`
- `python manage.py startapp chatbot`
- Ajoute `chatbot` à `INSTALLED_APPS`
- `requirements.txt` de départ : `Django`, `psycopg2-binary`, `python-dotenv`
  (le reste — client LLM, pgvector — vient étape par étape, pas tout d'un coup)
- `.env` / `.env.example` / `.gitignore` (`.env` dedans dès le premier commit,
  pas après — c'est la règle "éliminatoire" du prof)
- Vérifie que `python manage.py runserver` tourne sur un projet vide avant
  d'aller plus loin.

**Sortie attendue avant l'étape 2 :** un projet Django vide qui démarre, avec
git initialisé et un premier commit propre.

---

## Étape 2 — `models.py`

Comme discuté : `Document`, `DocumentChunk` (avec la question de conception
sur pourquoi l'embedding vit sur le chunk), `Conversation`, `Message`.

`Document` change par rapport à un corpus texte brut : ajoute un champ
`file = models.FileField(upload_to="documents/")` pour stocker le PDF
lui-même (traçabilité, et ça te force à régler `MEDIA_ROOT`/`MEDIA_URL`
tôt plutôt qu'en surprise plus tard — même leçon que `tokens.css` non
servi en Docker sur le projet poker). Garde aussi un champ texte si tu
veux stocker le texte déjà extrait à côté du fichier source, pour ne pas
re-parser le PDF à chaque fois.

Avant de coder `DocumentChunk.embedding` : installe l'extension `pgvector`
dans PostgreSQL (`CREATE EXTENSION vector;`, à faire dans le conteneur `db`
ou via une migration), et le package Python `pgvector` (`pip install pgvector`)
qui fournit `VectorField` pour Django.

**Sortie attendue avant l'étape 3 :** migrations générées et appliquées,
`python manage.py shell` te permet de créer un `Document` et un
`DocumentChunk` à la main pour vérifier que ça persiste correctement.

---

## Étape 3 — Ingestion : des PDF à `DocumentChunk`

Le pipeline gagne une étape par rapport à un corpus texte brut :
**PDF → extraction texte → découpage → (étape 4) vectorisation.**

1. Place les PDF choisis (Étape 0) quelque part accessible au script
   d'ingestion (dossier local, ou upload via l'admin Django une fois
   `Document.file` en place).
2. Écris une fonction/commande de management (`python manage.py ingest_docs`)
   qui, pour chaque PDF :
   - crée le `Document` (sauvegarde le fichier via `FileField`)
   - extrait le texte avec `pypdf` (`PdfReader`, `page.extract_text()`
     pour chaque page) — **vérifie le texte extrait à la main sur 1-2 PDF
     avant d'automatiser** : certains PDF (scans, mise en page complexe)
     donnent un texte extrait illisible ou vide, et il vaut mieux le savoir
     tout de suite qu'après avoir tout ingéré
   - découpe le texte extrait en chunks (300-500 mots, chevauchement 50 mots)
   - crée les `DocumentChunk` correspondants
   - **ne calcule PAS encore d'embedding à cette étape** — sépare "extraire/
     découper" de "vectoriser", deux problèmes différents, plus facile à
     déboguer séparément.
3. Lance la commande sur 1-2 PDF seulement d'abord, vérifie à la main dans
   le shell que le texte extrait est propre et que les chunks ont un sens
   (ne coupent pas une phrase en plein milieu de façon absurde, gardent le
   contexte) avant de lancer sur tout le corpus.

**Sortie attendue avant l'étape 4 :** une commande d'ingestion qui tourne
sur le sous-ensemble complet choisi, des `DocumentChunk` en base cohérents,
zéro embedding pour l'instant.

---

## Étape 4 — Choisir et brancher le fournisseur LLM/embeddings

Décide maintenant, parmi la liste du brief (HuggingFace, Mistral AI, NVIDIA
NIM, Replicate, OpenAI) :
- Un modèle d'embedding (transforme texte → vecteur)
- Un modèle de génération (LLM qui répond à la question)

Ça peut être le même fournisseur pour les deux, ou pas. Vérifie les coûts/
quotas gratuits de chacun avant de choisir — c'est un projet étudiant, pas
un budget d'entreprise.

Écris `rag_engine.py` avec `embed_chunks()` et `call_llm()` isolées, comme
prévu dans l'architecture — teste `embed_chunks()` sur les chunks déjà en
base (étape 3), remplis `DocumentChunk.embedding`.

**Sortie attendue avant l'étape 5 :** tous les `DocumentChunk` ont un
embedding non-nul en base, vérifié par une requête directe.

---

## Étape 5 — Retrieval : de la question à "quels chunks sont pertinents"

- `embed_query()`, `retrieve_relevant_chunks()` dans `rag_engine.py`
- Teste manuellement dans le shell : pose une question dont tu connais la
  réponse (ex. "comment définir une clé étrangère dans un modèle Django ?")
  et vérifie que les chunks récupérés sont VRAIMENT pertinents avant
  d'aller plus loin. Si le retrieval est mauvais, tout ce qui suit sera
  mauvais aussi — ne passe pas à l'étape 6 avec un retrieval non vérifié.

**Sortie attendue avant l'étape 6 :** confirmation manuelle, sur plusieurs
questions test, que les chunks récupérés sont pertinents.

---

## Étape 6 — Génération : `build_prompt()` + `call_llm()` bout en bout

- Assemble question + chunks récupérés dans un prompt
- Appelle le LLM, vérifie que la réponse s'appuie bien sur le contexte
  fourni (pas juste sa mémoire d'entraînement — teste avec une question
  dont TU sais que la doc a une réponse précise et compare)
- `answer_question()` qui orchestre tout, écrit les `Message`

**Sortie attendue avant l'étape 7 :** une fonction Python (testée en shell,
pas encore via une vue web) qui prend une question et retourne une réponse
grounded dans la doc Django.

---

## Étape 7 — Vues et interface minimale

- Vue de conversation (liste des messages, formulaire d'envoi)
- Branche `answer_question()` derrière la vue
- Pas encore de style, pas encore d'async — l'objectif ici est: est-ce que
  ça marche dans un navigateur, du clic au texte affiché.

**Sortie attendue avant l'étape 8 :** un chat fonctionnel dans le navigateur,
moche mais qui répond correctement.

---

## Étape 8 — Asynchrone (Celery+Redis ou streaming)

Décision à prendre (voir §4 de l'architecture) une fois que le reste
fonctionne en synchrone — ne complexifie pas avant d'avoir une base qui
marche.

---

## Étape 9 — UI/UX : loaders, streaming visuel, gestion d'erreurs, tokens.css

Même logique que le projet poker : design tokens centralisés, retours
visuels pour la latence IA, messages d'erreur explicites.

---

## Étape 10 — Tests

`unittest.mock` sur `call_llm` partout où c'est testé. Tests sur
`chunk_document`, `retrieve_relevant_chunks` (avec des embeddings courts
et déterministes en local, pas l'API réelle), tests de vues.

---

## Étape 11 — Docker, docker-compose (avec pgvector), CI

Reprends le pattern du projet poker (Dockerfile, whitenoise, gunicorn,
entrypoint) + les corrections trouvées dans le repo de démo du prof
(`python:3.13-slim`, pas alpine ; `.dockerignore` ; pas de `SECRET_KEY`
en dur). L'image PostgreSQL doit supporter `pgvector` — utilise
`pgvector/pgvector:pg16` comme image de base du service `db` au lieu de
`postgres:16-alpine`.

---

## Étape 12 — Déploiement réel (obligatoire, contrairement au projet poker)

Render, Railway, Fly.io ou Hugging Face Spaces — URL publique fonctionnelle
avec HTTPS. C'est un critère éliminatoire ici, pas optionnel comme le
`docker compose up` local du projet poker.

---

## Étape 13 — README (structure différente du projet poker, voir §9 de
l'architecture) : noms + URL prod + cas d'usage, guide d'exécution,
schéma de flux Django↔DB↔IA, ERD, retours visuels, et le Rapport
d'Ingénierie & Post-Mortem — à écrire au fur et à mesure, pas à la fin.

---

## Règle transversale, à ne pas oublier en cours de route

Ne commite jamais une clé d'API. Vérifie `.gitignore` dès l'étape 1, pas
en fin de projet. C'est la seule règle qu'il a qualifiée deux fois
d'éliminatoire à l'oral.
