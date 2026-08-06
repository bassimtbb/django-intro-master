from django.conf import settings
from django.db import models
from pgvector.django import VectorField

# Dimension du vecteur d'embedding.
#
# /!\ VALEUR PROVISOIRE - A CONFIRMER A L'ETAPE 4 /!\
# Cette valeur n'est PAS un choix libre : elle doit correspondre EXACTEMENT au
# nombre de dimensions que produit le modele d'embedding qu'on choisira.
# Quelques valeurs courantes, pour situer l'ordre de grandeur :
#   - 1536  : dimension la plus repandue (celle qu'on prend en attendant)
#   - 3072  : modeles "large"
#   - 1024  : plusieurs modeles europeens / multilingues
#   -  384  : petits modeles locaux type sentence-transformers MiniLM
# Si on change ce nombre APRES avoir rempli la base, il faudra une migration
# ET recalculer tous les embeddings deja stockes : un vecteur de 1536 nombres
# n'est pas convertible en vecteur de 1024, il faut refaire passer le texte
# dans le nouveau modele.
EMBEDDING_DIM = 1536


class Document(models.Model):
    """Un PDF source du corpus (credit conso, surendettement, regulation)."""

    file = models.FileField(upload_to="documents/")
    title = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class DocumentChunk(models.Model):
    """Un morceau de texte decoupe dans un Document, avec son embedding.

    ------------------------------------------------------------------
    POURQUOI L'EMBEDDING VIT SUR LE CHUNK ET PAS SUR LE DOCUMENT ENTIER
    ------------------------------------------------------------------

    Un embedding est un vecteur de nombres qui encode le SENS d'un texte :
    deux textes qui parlent de la meme chose ont des vecteurs proches.
    La taille du vecteur est FIXE (ici 1536 nombres), que le texte fasse
    trois lignes ou quatre-vingts pages.

    C'est exactement la raison pour laquelle on ne peut pas embedder un
    Document entier. Deux problemes distincts :

    1. Une limite technique. Les modeles d'embedding ont une taille d'entree
       maximale (quelques milliers de mots). Un PDF entier ne rentre pas
       dedans : il serait tronque, et tout ce qui depasse serait ignore.

    2. Une perte d'information, plus grave. Comprimer un PDF entier en UN
       seul vecteur, c'est faire la moyenne de tous les sujets qu'il aborde.
       Un de nos PDF parle a la fois du taux d'usure, de la procedure de
       surendettement et du role de la Banque de France. Son vecteur unique
       serait un point "au milieu" de ces trois sujets : il ne ressemblerait
       precisement a AUCUN d'entre eux. Une question pointue sur le taux
       d'usure ne le retrouverait pas bien.

    QU'EST-CE QU'ON COMPARE AU MOMENT DE LA RECHERCHE ?

    On ne compare jamais deux documents entre eux. Au moment ou l'utilisateur
    pose sa question, on fait passer SA QUESTION dans le MEME modele
    d'embedding, ce qui donne un vecteur de la question. Puis on cherche dans
    la base les chunks dont le vecteur est le plus PROCHE de celui-la
    (distance cosinus, calculee par pgvector cote PostgreSQL).

    Donc la comparaison est : vecteur(question) <-> vecteur(passage de texte).
    Question contre PASSAGE, pas question contre document.

    ET SURTOUT : l'unite qu'on retrouve est l'unite qu'on donne au LLM.

    Le but final n'est pas juste de trouver le bon PDF, c'est de coller le
    passage pertinent dans le prompt envoye au LLM pour qu'il reponde en
    s'appuyant dessus. Un PDF entier ne tiendrait pas dans le prompt, et
    meme s'il tenait, il noierait la phrase utile dans du bruit. Un chunk de
    quelques centaines de mots, lui, se colle tel quel dans le prompt.

    Conclusion : le chunk est l'unite de recherche, donc l'unite d'embedding.
    Le Document ne sert plus qu'a garder la trace du fichier d'origine, pour
    pouvoir citer la source de la reponse.
    """

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    content = models.TextField()
    embedding = VectorField(dimensions=EMBEDDING_DIM)
    # Position du chunk dans le document (0, 1, 2...) : permet de remettre
    # les morceaux dans l'ordre et de retrouver le contexte autour d'un chunk.
    chunk_index = models.IntegerField()

    class Meta:
        ordering = ["document", "chunk_index"]

    def __str__(self):
        return f"{self.document.title} [chunk {self.chunk_index}]"


class Conversation(models.Model):
    """Un fil de discussion entre un utilisateur et le chatbot."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversations",
    )
    title = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class Message(models.Model):
    """Un message dans une Conversation, envoye par l'utilisateur ou le bot."""

    class Role(models.TextChoices):
        USER = "user", "Utilisateur"
        ASSISTANT = "assistant", "Assistant"

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.role}: {self.content[:50]}"
