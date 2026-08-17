"""Vues du chatbot. Etape 7 : le minimum pour qu'un humain parle au RAG.

Volontairement pauvre : aucun style, aucun asynchrone, aucune gestion
multi-conversations. Une reponse bloque la requete pendant 5 a 10 secondes,
et c'est visible a l'usage -- c'est le probleme que les etapes 8 et 9 doivent
traiter, pas celui-ci.

Toute l'intelligence est dans ai/rag_engine.py. Ces vues ne font que passer
la question a answer_question() et reafficher le fil.
"""

import logging

from django.contrib import messages as flash
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.http import JsonResponse
from django.shortcuts import redirect, render

from ai.models import Conversation
from ai.rag_engine import answer_question

logger = logging.getLogger(__name__)


def inscription(request):
    """Cree un compte, puis connecte directement la personne.

    S'appuie sur UserCreationForm de Django plutot que sur un formulaire
    maison. Ce n'est pas de la paresse : ce formulaire fait deja, cote
    SERVEUR, tout ce qu'il ne faut pas rater sur une inscription --

    - il refuse un nom d'utilisateur deja pris (contrainte unique + message) ;
    - il verifie que les deux mots de passe sont identiques ;
    - il applique les AUTH_PASSWORD_VALIDATORS de settings.py : longueur
      minimale, mot de passe trop courant, entierement numerique, ou trop
      proche du nom d'utilisateur ;
    - il HACHE le mot de passe (set_password), il ne le stocke jamais en clair.

    Un formulaire HTML seul ne protege de rien : le champ `required` du
    navigateur se contourne en une seconde. Toute la validation qui compte est
    donc ici, cote serveur.

    login() apres save() evite de demander de retaper le mot de passe qu'on
    vient juste de choisir.
    """
    if request.user.is_authenticated:
        return redirect("ai:conversation")

    if request.method == "POST":
        formulaire = UserCreationForm(request.POST)
        if formulaire.is_valid():
            utilisateur = formulaire.save()
            login(request, utilisateur)
            logger.info("Nouveau compte cree : %s", utilisateur.get_username())
            flash.success(
                request,
                f"Compte « {utilisateur.get_username()} » cree. Tu peux poser "
                f"ta premiere question.",
            )
            return redirect("ai:conversation")
    else:
        formulaire = UserCreationForm()

    return render(request, "registration/inscription.html", {"formulaire": formulaire})


def _conversation_de(utilisateur):
    """Renvoie LA conversation de cet utilisateur, en la creant au besoin.

    Une seule conversation par utilisateur a cette etape : il n'y a donc rien
    a selectionner, et l'URL n'a pas besoin d'identifiant. Le jour ou l'on
    voudra plusieurs fils, c'est cette fonction et l'URL qui changeront, pas
    le moteur.
    """
    conversation, _ = Conversation.objects.get_or_create(
        user=utilisateur,
        defaults={"title": f"Conversation de {utilisateur.get_username()}"},
    )
    return conversation


def _attend_du_json(request):
    """Le client demande-t-il du JSON plutot qu'une page ?

    Negociation de contenu classique, sur l'en-tete Accept que chat.js envoie
    explicitement. Un navigateur qui soumet le formulaire normalement envoie
    text/html : il recoit alors la redirection, comme a l'etape 7.

    Consequence voulue : si le JavaScript ne se charge pas ou echoue, le
    formulaire continue de fonctionner. Le comportement verifie a l'etape 7
    devient le filet de securite au lieu d'etre remplace.
    """
    return "application/json" in request.headers.get("Accept", "")


@login_required
def conversation(request):
    """Affiche le fil (GET) et pose une question (POST).

    Une seule URL pour les deux, avec redirection apres le POST
    (POST-redirect-GET). Deux raisons concretes :

    - sans la redirection, recharger la page apres une reponse renverrait le
      formulaire et REPOSERAIT la question, donc deux appels API payes pour
      rien et un doublon dans le fil ;
    - les messages sont lus depuis la base a chaque GET, donc l'historique
      s'affiche apres rechargement sans code supplementaire.
    """
    fil = _conversation_de(request.user)

    if request.method == "POST":
        json_attendu = _attend_du_json(request)
        question = (request.POST.get("question") or "").strip()

        if not question:
            if json_attendu:
                return JsonResponse(
                    {"erreur": "Pose une question avant d'envoyer."}, status=400
                )
            flash.error(request, "Pose une question avant d'envoyer.")
            return redirect("ai:conversation")

        try:
            message = answer_question(fil, question)
        except Exception:
            logger.exception("answer_question a echoue pour la question : %r", question)
            erreur = (
                "Le service d'IA n'a pas repondu (quota depasse, ou probleme "
                "reseau). Ta question est bien enregistree : reessaie dans un "
                "moment."
            )
            if json_attendu:
                return JsonResponse({"erreur": erreur}, status=503)
            flash.error(request, erreur)
            return redirect("ai:conversation")

        if json_attendu:
            return JsonResponse({"role": message.role, "reponse": message.content})

        return redirect("ai:conversation")

    return render(
        request,
        "ai/conversation.html",
        {
            "fil": fil,
            "echanges": fil.messages.all(),
        },
    )
