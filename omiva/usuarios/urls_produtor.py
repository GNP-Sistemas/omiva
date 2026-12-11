"""Dados de produtor na área do produtor (#31): /produtor/dados/."""

from django.urls import path

from omiva.usuarios.views import dados_produtor_view

app_name = "produtor_dados"
urlpatterns = [
    path("dados/", dados_produtor_view, name="dados"),
]
