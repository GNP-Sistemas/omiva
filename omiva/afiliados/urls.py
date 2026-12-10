from django.urls import path

from omiva.afiliados import views
from omiva.usuarios.views import dados_recebimento_view

app_name = "afiliados"
urlpatterns = [
    path("", views.VitrineView.as_view(), name="vitrine"),
    path("painel/", views.PainelView.as_view(), name="painel"),
    path("minhas/", views.MinhasAfiliacoesView.as_view(), name="minhas"),
    path("recebimento/", dados_recebimento_view, name="recebimento"),
    path(
        "produtos/<int:pk>/afiliar/",
        views.AfiliarView.as_view(),
        name="afiliar",
    ),
]
