"""Rotas sob settings.MIDIA_PROTEGIDA_URL, o único prefixo que o Traefik
manda ao nginx (secure_link) antes de chegar ao Django — ver
compose/production/nginx/. Toda URL aqui exige assinatura válida."""

from django.urls import path

from gnp_lms.conteudos.views import arquivo_servir
from gnp_lms.conteudos.views import segmento_hls

app_name = "midia_protegida"
urlpatterns = [
    path(
        "videos/<int:pk>/<str:segmento>",
        segmento_hls,
        name="segmento_hls",
    ),
    path("arquivos/<int:pk>/", arquivo_servir, name="arquivo"),
]
