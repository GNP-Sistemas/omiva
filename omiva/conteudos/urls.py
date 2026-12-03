from django.urls import path

from omiva.conteudos.views import AulaConcluirView
from omiva.conteudos.views import AulaProgressoRegistrarView
from omiva.conteudos.views import AulaUsuarioEstudarView
from omiva.conteudos.views import MeusConteudosView
from omiva.conteudos.views import arquivo_baixar
from omiva.conteudos.views import playlist_hls

app_name = "conteudos"
urlpatterns = [
    path("meus-conteudos/", MeusConteudosView.as_view(), name="meus_conteudos"),
    path(
        "aulas/<int:pk>/", AulaUsuarioEstudarView.as_view(), name="aula_usuario_estudar"
    ),
    path(
        "aulas/<int:pk>/progresso/",
        AulaProgressoRegistrarView.as_view(),
        name="aula_progresso",
    ),
    path("aulas/<int:pk>/concluir/", AulaConcluirView.as_view(), name="aula_concluir"),
    path(
        "aulas/videos/<int:pk>/playlist.m3u8",
        playlist_hls,
        name="video_playlist_hls",
    ),
    path(
        "arquivos/<int:pk>/baixar/",
        arquivo_baixar,
        name="arquivo_baixar",
    ),
]
