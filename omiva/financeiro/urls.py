from django.urls import path

from omiva.financeiro import views
from omiva.financeiro import views_paineis

app_name = "recebimentos"
urlpatterns = [
    path("", views_paineis.ResumoView.as_view(), name="recebimentos"),
    path("conta/", views.ContaView.as_view(), name="conta"),
    path(
        "verificar-identidade/",
        views.RecebimentosVerificarView.as_view(),
        name="verificar_identidade",
    ),
    path(
        "criar-conta/", views.RecebimentosCriarContaView.as_view(), name="criar_conta"
    ),
    path("saque/", views.SaqueView.as_view(), name="saque"),
    path("extrato/", views_paineis.ExtratoView.as_view(), name="extrato"),
    path("extrato.csv", views_paineis.ExtratoCsvView.as_view(), name="extrato_csv"),
    path("agenda/", views_paineis.AgendaView.as_view(), name="agenda"),
    path(
        "agenda/contestar/",
        views_paineis.ContestarView.as_view(),
        name="contestar",
    ),
]
