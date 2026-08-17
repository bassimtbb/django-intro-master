"""Routes de l'app ai.

Une seule route : le fil de conversation, en GET et en POST sur la meme URL.
Voir la vue pour la justification (POST-redirect-GET).

app_name permet de nommer les URL "ai:conversation" et evite toute collision
avec les routes d'une autre app.
"""

from django.urls import path

from ai import views

app_name = "ai"

urlpatterns = [
    path("", views.conversation, name="conversation"),
]
