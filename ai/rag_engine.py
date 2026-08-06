"""Moteur RAG : appels a l'API Gemini, construction du prompt, orchestration.

Organisation du fichier, en trois couches qui ne se melangent pas :

1. Appels reseau bruts (_client, embed_chunks, embed_query, call_llm) : un
   seul appel chacun, aucune logique metier. C'est la seule partie a reecrire
   pour changer de fournisseur.
2. Construction du prompt (PROMPT_SYSTEME, GABARIT_PROMPT, build_prompt) :
   du texte, rien d'autre. Aucun reseau, aucune base.
3. Orchestration (answer_question) : enchaine recherche, prompt, generation,
   et ecrit les Message en base.

/!\\ La couche 3 rompt volontairement la promesse "aucun acces a la base" que
portait ce fichier aux etapes 4-5. Consequence a connaitre : ce fichier n'est
plus le seul a devoir changer si l'on change de fournisseur, il faut aussi
regarder ce que fait answer_question. La recherche par similarite reste, elle,
dans ai/retrieval.py, et answer_question l'importe DANS son corps car
retrieval importe deja embed_query d'ici : au niveau du module, les deux
imports formeraient un cycle.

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

import logging
import math
import os

from google import genai
from google.genai import types

from ai.models import Message

logger = logging.getLogger(__name__)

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

# Distance cosinus maximale pour qu'un passage soit juge pertinent.
#
# Valeur MESUREE a l'etape 5, pas choisie a vue. Meilleure distance obtenue
# sur trois questions dont la reponse est dans le corpus : 0.212
# (surendettement), 0.234 (DSP2), 0.248 (taux d'usure). Meilleure distance sur
# une question hors sujet ("recette de la tarte aux pommes") : 0.479. Le trou
# entre 0.25 et 0.48 est net ; 0.40 tombe au milieu et laisse de la marge des
# deux cotes.
#
# A relire si le corpus change : le seuil depend du corpus, pas du modele.
SEUIL_PERTINENCE = 0.40

# Reponse renvoyee SANS appeler le LLM quand aucun passage ne passe le seuil.
# Repondre "je ne sais pas" nous coute une phrase ; laisser le modele improviser
# sur une procedure de surendettement peut couter beaucoup plus a la personne
# qui lit.
REPONSE_HORS_CORPUS = (
    "Je n'ai pas trouve d'information sur ce sujet dans mes documents. "
    "Ceux-ci portent sur le credit a la consommation, le surendettement et la "
    "regulation bancaire en France."
)

# --- Couche 2 : construction du prompt -------------------------------------

# Instructions envoyees dans le champ system_instruction de l'API, donc dans un
# champ DISTINCT du contexte et de la question (voir call_llm). Ce n'est pas
# une preference de mise en forme : le modele traite ce champ comme des
# consignes et non comme des donnees, ce qui rend plus difficile de les
# contourner avec du texte venu d'un PDF.
#
# Regle 4 est la regle anti-hallucination reellement verifiable : elle porte
# sur des elements factuels (chiffre, delai, taux) qu'on peut retrouver, ou
# pas, dans le contexte fourni.
PROMPT_SYSTEME = """Tu es un assistant qui repond a des questions sur le credit a la
consommation, le surendettement et la regulation bancaire en France, en
t'appuyant EXCLUSIVEMENT sur les extraits de documents officiels fournis.

Regles imperatives :

1. Ne reponds QU'A PARTIR DU CONTEXTE fourni. N'utilise aucune connaissance
   exterieure, meme si la reponse te parait evidente.
2. Si le contexte ne permet pas de repondre, dis-le explicitement :
   "Les documents dont je dispose ne repondent pas a cette question."
   Ne comble jamais un manque par une supposition.
3. Si le contexte ne repond QU'EN PARTIE, reponds sur ce qui est couvert et
   indique clairement ce qui manque. Une reponse partielle annoncee comme
   telle vaut mieux qu'une reponse complete inventee.
4. Ne produis AUCUN chiffre, delai, taux, montant, adresse ni etape de
   procedure qui ne figure pas dans le contexte.
5. Indique la source de ce que tu affirmes, en nommant le document.
6. Reponds en francais, simplement et directement : la personne qui te lit
   est peut-etre en difficulte financiere."""

# Le contexte et la question, eux, partent dans le champ `input`. Les separer
# ainsi permet de retoucher les consignes sans toucher au format des extraits,
# et inversement.
GABARIT_PROMPT = """CONTEXTE
========
{contexte}

QUESTION
========
{question}"""

# Delimiteurs explicites autour de chaque extrait. Deux raisons : le modele
# doit voir ou commence et finit chaque passage pour ne pas fusionner deux
# sources, et il doit disposer du titre du document pour pouvoir citer sa
# source comme le demande la regle 5.
GABARIT_EXTRAIT = "[EXTRAIT {n} | source : {source}]\n{contenu}\n[FIN EXTRAIT {n}]"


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


def call_llm(prompt, system_instruction=None):
    """Envoie un prompt au modele et renvoie sa reponse en texte.

    Aucune mise en forme ici : c'est le role de build_prompt. Cette fonction
    ne fait que l'appel reseau.

    system_instruction part dans un champ de requete DISTINCT de `input`
    (verifie dans le schema du SDK : CreateModelInteraction accepte les deux).
    Concatener les consignes au contexte aurait "marche" aussi, mais les deux
    seraient alors indistinguables pour le modele, alors qu'ici les consignes
    ne sont pas de la donnee.
    """
    client = _client()
    corps = {"model": MODELE_GENERATION, "input": prompt}
    if system_instruction:
        corps["system_instruction"] = system_instruction
    reponse = client.interactions.create(**corps)
    return reponse.output_text


def build_prompt(question, chunks):
    """Assemble les passages retrouves et la question en un seul texte.

    Ne contient PAS les consignes : elles partent dans system_instruction
    (voir PROMPT_SYSTEME et call_llm). Ce decoupage permet de retoucher l'un
    sans relire l'autre.

    Chaque extrait est encadre de delimiteurs numerotes et porte le titre de
    son document d'origine, ce qui donne au modele de quoi citer sa source.
    L'ordre est celui du retrieval, donc du plus proche au plus loin : le
    passage le plus pertinent est en premier.

    La distance n'est volontairement PAS mise dans le prompt : c'est une
    mesure interne, et l'y faire figurer invite le modele a la recopier dans
    sa reponse.
    """
    extraits = [
        GABARIT_EXTRAIT.format(
            n=n,
            source=chunk.document.title,
            contenu=chunk.content.strip(),
        )
        for n, chunk in enumerate(chunks, start=1)
    ]
    return GABARIT_PROMPT.format(
        contexte="\n\n".join(extraits),
        question=question.strip(),
    )


# --- Couche 3 : orchestration ----------------------------------------------


def answer_question(conversation, question):
    """Repond a `question` dans `conversation` et renvoie le Message assistant.

    Enchaine : recherche des passages -> filtre de pertinence -> generation.
    Les deux Message (utilisateur puis assistant) sont ecrits en base dans
    l'ordre, pour que le fil reste relisable meme quand on a refuse de
    repondre.

    Le filtre est le point important : si AUCUN passage n'est sous
    SEUIL_PERTINENCE, on renvoie REPONSE_HORS_CORPUS et on n'appelle pas le
    LLM du tout. Deux raisons de couper ici plutot que de laisser le modele
    dire lui-meme qu'il ne sait pas :
    - on ne peut pas se faire contredire par un modele qui, malgre la consigne,
      repondrait quand meme de memoire ;
    - un appel reseau et des tokens economises a chaque question hors sujet.
    """
    # Import differe, pas au niveau du module : ai/retrieval.py importe
    # embed_query depuis ce fichier, donc un import croise au niveau module
    # formerait un cycle et echouerait au chargement.
    from ai.retrieval import retrieve_relevant_chunks

    Message.objects.create(
        conversation=conversation,
        role=Message.Role.USER,
        content=question,
    )

    chunks = retrieve_relevant_chunks(question)
    retenus = [c for c in chunks if c.distance <= SEUIL_PERTINENCE]
    meilleure = f"{chunks[0].distance:.4f}" if chunks else "aucun chunk"

    if not retenus:
        logger.info(
            "Question hors corpus (meilleure distance %s > seuil %.2f) : "
            "aucun appel au LLM.", meilleure, SEUIL_PERTINENCE,
        )
        contenu = REPONSE_HORS_CORPUS
    else:
        logger.info(
            "%d passage(s) retenu(s) sur %d (meilleure distance %s, seuil %.2f).",
            len(retenus), len(chunks), meilleure, SEUIL_PERTINENCE,
        )
        contenu = call_llm(
            build_prompt(question, retenus),
            system_instruction=PROMPT_SYSTEME,
        )

    return Message.objects.create(
        conversation=conversation,
        role=Message.Role.ASSISTANT,
        content=contenu,
    )
