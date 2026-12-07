from django.urls import path

from omiva.afiliados import views_produtor
from omiva.afiliados.models import Afiliacao

app_name = "produtor_afiliados"
urlpatterns = [
    path(
        "produtos/<int:pk>/",
        views_produtor.ProdutoAfiliadosView.as_view(),
        name="produto",
    ),
    path(
        "<int:pk>/aprovar/",
        views_produtor.AfiliacaoDecidirView.as_view(status=Afiliacao.Status.APROVADA),
        name="aprovar",
    ),
    path(
        "<int:pk>/recusar/",
        views_produtor.AfiliacaoDecidirView.as_view(status=Afiliacao.Status.RECUSADA),
        name="recusar",
    ),
    path(
        "<int:pk>/revogar/",
        views_produtor.AfiliacaoDecidirView.as_view(status=Afiliacao.Status.REVOGADA),
        name="revogar",
    ),
]
