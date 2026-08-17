"""
URL configuration for django_intro project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path

from ai.views import inscription
from ehlo.views import index

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/inscription/", inscription, name="inscription"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("chat/", include("ai.urls")),
    path("", index, name="ehlo"),
]
