from django.urls import path

from omiva.financeiro import views

app_name = "produtor_recebimentos"
urlpatterns = [
    path("", views.RecebimentosView.as_view(), name="recebimentos"),
    path(
        "verificar-identidade/",
        views.RecebimentosVerificarView.as_view(),
        name="verificar_identidade",
    ),
    path(
        "criar-conta/", views.RecebimentosCriarContaView.as_view(), name="criar_conta"
    ),
    path("saque/", views.RecebimentosSaqueView.as_view(), name="saque"),
]
