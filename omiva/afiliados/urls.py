from django.urls import path

from omiva.afiliados import views

app_name = "afiliados"
urlpatterns = [
    path("", views.VitrineView.as_view(), name="vitrine"),
    path("painel/", views.PainelView.as_view(), name="painel"),
    path("minhas/", views.MinhasAfiliacoesView.as_view(), name="minhas"),
    path(
        "produtos/<int:pk>/afiliar/",
        views.AfiliarView.as_view(),
        name="afiliar",
    ),
]
