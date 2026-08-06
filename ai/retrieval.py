"""Recherche par similarite : d'une question aux passages qui y repondent.

Frontiere volontaire avec rag_engine.py : ce module interroge la BASE, l'autre
n'interroge que l'API Gemini. Le seul point de contact est embed_query().

Le tri est fait par PostgreSQL, pas par Python. C'est tout l'interet de
pgvector : l'operateur de distance travaille a cote des donnees, on ne
rapatrie que les k lignes gagnantes au lieu de charger 45 vecteurs de 1536
nombres en memoire pour les comparer soi-meme. La difference est invisible sur
45 chunks, structurante sur 50 000.
"""

from pgvector.django import CosineDistance

from ai.models import DocumentChunk
from ai.rag_engine import embed_query

# Nombre de passages renvoyes par defaut. Compromis a assumer devant le jury :
# trop peu (1-2) et la reponse manque un passage complementaire ; trop
# (15-20) et on noie la phrase utile dans du bruit tout en gonflant le prompt,
# donc le cout et la latence. 5 chunks de ~400 mots ~= 2 000 mots de contexte.
NB_CHUNKS_PAR_DEFAUT = 5


def retrieve_relevant_chunks(question, k=NB_CHUNKS_PAR_DEFAUT):
    """Renvoie les k DocumentChunk les plus proches de `question`, du plus proche au plus loin.

    Chaque objet renvoye porte un attribut `.distance` ajoute par la requete :
    la DISTANCE cosinus, entre 0 et 2. 0 = sens identique, 1 = aucun rapport.
    C'est l'inverse d'une similarite (distance = 1 - similarite), donc on trie
    en ordre CROISSANT.

    Pourquoi la distance cosinus et pas la distance euclidienne : le cosinus
    compare l'ORIENTATION des vecteurs, en ignorant leur longueur. C'est ce
    qu'on veut, car la longueur d'un embedding depend de la taille du texte,
    pas de son sens. Ici les vecteurs sont de toute facon tous normalises a 1
    (voir _normaliser dans rag_engine), donc les deux distances classeraient
    dans le meme ordre -- mais le cosinus reste le choix qui exprime
    l'intention, et il ne depend pas de cette hypothese de normalisation.

    L'appelant recoit la distance et decide quoi en faire : l'etape 6 s'en sert
    pour refuser de repondre quand meme le meilleur passage est trop loin,
    plutot que de laisser le LLM inventer.
    """
    vecteur = embed_query(question)

    return list(
        DocumentChunk.objects
        # Un chunk non vectorise n'a rien a quoi se comparer. Sans ce filtre,
        # PostgreSQL renverrait NULL comme distance, et l'ordre serait faux.
        .filter(embedding__isnull=False)
        # select_related : on affiche presque toujours le titre du document
        # source (citation de la source). Sans lui, k requetes SQL de plus.
        .select_related("document")
        .annotate(distance=CosineDistance("embedding", vecteur))
        .order_by("distance")[:k]
    )
