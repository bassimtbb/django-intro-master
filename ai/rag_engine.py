"""Point de contact unique avec l'API Gemini.

Trois fonctions, isolees volontairement : un seul appel reseau chacune, aucune
logique de prompt, aucun acces a la base. Tout le reste du projet (commandes,
vues) passe par ici et ne connait pas le SDK. Changer de fournisseur = changer
ce seul fichier.

C'est pour tenir cette derniere phrase que la recherche par similarite vit
dans ai/retrieval.py et non ici : elle interroge PostgreSQL, pas Gemini.

Modeles retenus (verifies dans la doc Gemini en aout 2026, pas de memoire) :

- Embedding : gemini-embedding-001. Marque "legacy" par Google au profit de
  gemini-embedding-2, mais ce dernier est encore en PREVIEW
  (gemini-embedding-2-preview) : on evite un modele qui peut changer de
  comportement sans preavis sur un projet note.
  /!\\ gemini-embedding-001 NE NORMALISE PAS les vecteurs quand on demande
  une dimension autre que 3072. On normalise donc a la main (voir _normaliser).

- Generation : gemini-3.6-flash. Les modeles gemini-2.5 sont annonces en
  arret pour octobre 2026 : les choisir aujourd'hui serait construire sur un
  modele qui disparait.
"""

import math
import os

from google import genai
from google.genai import types

MODELE_EMBEDDING = "gemini-embedding-001"
MODELE_GENERATION = "gemini-3.6-flash"

# Doit correspondre EXACTEMENT a EMBEDDING_DIM dans ai/models.py : c'est la
# taille de colonne declaree en base (vector(1536)). Un ecart ferait echouer
# l'insertion.
DIMENSION = 1536

# Nombre de textes envoyes par appel. L'API facture au TOKEN, pas a la
# requete : batcher ne change pas le cout, mais divise le nombre d'appels,
# donc le temps total et surtout la consommation de quota (les paliers
# gratuits limitent les requetes par minute).
# 8 chunks de ~400 mots ~= 5 000 tokens, sous la limite documentee de 8 192.
TAILLE_LOT = 8


# Client garde en cache au niveau du module. Deux raisons :
# 1) Correction d'un bug reel : ecrire _client().models.embed_content(...) cree
#    un client TEMPORAIRE que plus aucune reference ne retient pendant l'appel.
#    Python le collecte, son destructeur ferme le client HTTP sous-jacent, et
#    la requete echoue sur "Cannot send a request, as the client has been closed".
# 2) Un client reutilise garde son pool de connexions ouvert, au lieu d'en
#    rouvrir un a chaque appel.
_CLIENT = None


def _client():
    """Renvoie le client Gemini (cree au premier appel). Erreur claire si la cle manque."""
    global _CLIENT
    if _CLIENT is None:
        cle = os.getenv("GEMINI_API_KEY")
        if not cle:
            raise RuntimeError(
                "GEMINI_API_KEY absente ou vide. Renseigne-la dans le fichier .env "
                "(non versionne) puis relance."
            )
        _CLIENT = genai.Client(api_key=cle)
    return _CLIENT


def _normaliser(vecteur):
    """Ramene le vecteur a une norme de 1.

    Necessaire avec gemini-embedding-001 des que output_dimensionality != 3072 :
    le modele renvoie alors des vecteurs tronques mais NON renormalises.
    """
    norme = math.sqrt(sum(x * x for x in vecteur))
    if norme == 0:
        raise ValueError("Vecteur de norme nulle renvoye par l'API.")
    return [x / norme for x in vecteur]


def embed_chunks(texts, task_type="RETRIEVAL_DOCUMENT"):
    """Transforme une liste de textes en une liste de vecteurs de DIMENSION floats.

    Un seul appel reseau : l'API accepte une liste dans `contents` et renvoie
    un embedding par entree, dans le meme ordre. C'est a l'appelant de
    decouper en lots (voir TAILLE_LOT et la commande embed_chunks).

    task_type : "RETRIEVAL_DOCUMENT" pour un passage a indexer,
    "RETRIEVAL_QUERY" pour une question d'utilisateur. L'API projette les deux
    differemment afin qu'une question tombe pres des passages qui y repondent ;
    utiliser le mauvais degrade la qualite de la recherche.
    """
    if not texts:
        return []

    client = _client()
    reponse = client.models.embed_content(
        model=MODELE_EMBEDDING,
        contents=texts,
        config=types.EmbedContentConfig(
            output_dimensionality=DIMENSION,
            task_type=task_type,
        ),
    )

    if len(reponse.embeddings) != len(texts):
        raise RuntimeError(
            f"L'API a renvoye {len(reponse.embeddings)} embedding(s) "
            f"pour {len(texts)} texte(s) : correspondance impossible."
        )

    vecteurs = []
    for embedding in reponse.embeddings:
        valeurs = list(embedding.values)
        if len(valeurs) != DIMENSION:
            raise RuntimeError(
                f"Dimension inattendue : {len(valeurs)} au lieu de {DIMENSION}. "
                "output_dimensionality n'a pas ete pris en compte."
            )
        vecteurs.append(_normaliser(valeurs))
    return vecteurs


def embed_query(question):
    """Transforme UNE question d'utilisateur en vecteur, pour la recherche.

    Techniquement identique a embed_chunks sur un seul texte, avec UNE
    difference qui n'est pas cosmetique : task_type="RETRIEVAL_QUERY".

    Le modele projette une question et un passage differemment, exprès. Une
    question ("Comment deposer un dossier ?") et le passage qui y repond
    ("Le depot se fait aupres de la commission...") n'ont presque aucun mot en
    commun ; sans cette distinction, leurs vecteurs seraient eloignes. Les deux
    task_type rapprochent la question des passages qui REPONDENT, au lieu des
    passages qui se RESSEMBLENT.

    Consequence : indexer avec RETRIEVAL_DOCUMENT (voir embed_chunks) et
    chercher avec RETRIEVAL_QUERY n'est pas une incoherence, c'est la
    manipulation attendue. Utiliser le meme des deux cotes degrade la
    recherche sans lever aucune erreur.
    """
    if not question or not question.strip():
        raise ValueError("Question vide : rien a vectoriser.")
    return embed_chunks([question], task_type="RETRIEVAL_QUERY")[0]


def call_llm(prompt):
    """Envoie un prompt brut au modele et renvoie sa reponse en texte.

    Aucune mise en forme de prompt ici : c'est le role de build_prompt
    (etape 6). Cette fonction ne fait que l'appel reseau.
    """
    client = _client()
    reponse = client.interactions.create(
        model=MODELE_GENERATION,
        input=prompt,
    )
    return reponse.output_text
