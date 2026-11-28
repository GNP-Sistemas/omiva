from django.urls import path
from django.urls import reverse_lazy
from django.utils.text import format_lazy
from django.views.generic import RedirectView

from omiva.conteudos.views import ArquivoAtualizarView
from omiva.conteudos.views import ArquivoCriarView
from omiva.conteudos.views import ArquivoDetalharView
from omiva.conteudos.views import ArquivoExcluirView
from omiva.conteudos.views import ArquivoListarAdminView
from omiva.conteudos.views import MeusConteudosView
from omiva.conteudos.views import AulaConcluirView
from omiva.conteudos.views import AulaCriarView
from omiva.conteudos.views import AulaProgressoRegistrarView
from omiva.conteudos.views import AulaExcluirView
from omiva.conteudos.views import AulaListarAdminView
from omiva.conteudos.views import AulaUsuarioEstudarView
from omiva.conteudos.views import AulaUpdateView
from omiva.conteudos.views import ModuloAtualizarView
from omiva.conteudos.views import ModuloCriarView
from omiva.conteudos.views import ModuloDetalharView
from omiva.conteudos.views import ModuloExcluirView
from omiva.conteudos.views import ModuloListarAdminView
from omiva.conteudos.views import PacoteAtualizarView
from omiva.conteudos.views import PacoteCriarView
from omiva.conteudos.views import PacoteDetalharView
from omiva.conteudos.views import PacoteExcluirView
from omiva.conteudos.views import PacoteListarAdminView
from omiva.conteudos.views import arquivo_baixar
from omiva.conteudos.views import playlist_hls

app_name = "conteudos"
urlpatterns = [
    # A vitrine de módulos virou o catálogo público (issue #246).
    path(
        "modulos/",
        RedirectView.as_view(
            url=format_lazy("{}?tipo=modulo", reverse_lazy("paginas:catalogo")),
            permanent=True,
        ),
        name="modulo_listar",
    ),
    path(
        "modulos/listar/",
        ModuloListarAdminView.as_view(),
        name="modulo_listar_admin",
    ),
    path("modulos/criar/", ModuloCriarView.as_view(), name="modulo_criar"),
    path("modulos/<int:pk>/", ModuloDetalharView.as_view(), name="modulo_detalhar"),
    path(
        "modulos/<int:pk>/editar/",
        ModuloAtualizarView.as_view(),
        name="modulo_atualizar",
    ),
    path(
        "modulos/<int:pk>/excluir/",
        ModuloExcluirView.as_view(),
        name="modulo_excluir",
    ),
    path("meus-conteudos/", MeusConteudosView.as_view(), name="meus_conteudos"),
    # Rotas antigas de "Meus módulos" e "Minhas aulas" (issue #207).
    path(
        "modulos/meus-modulos/",
        RedirectView.as_view(pattern_name="conteudos:meus_conteudos", permanent=True),
    ),
    path("aulas/listar/", AulaListarAdminView.as_view(), name="aula_listar_admin"),
    path("aulas/criar/", AulaCriarView.as_view(), name="aula_criar"),
    path("aulas/<int:pk>/editar/", AulaUpdateView.as_view(), name="aula_atualizar"),
    path("aulas/<int:pk>/excluir/", AulaExcluirView.as_view(), name="aula_excluir"),
    path(
        "aulas/minhas-aulas/",
        RedirectView.as_view(pattern_name="conteudos:meus_conteudos", permanent=True),
    ),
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
    path("arquivos/<int:pk>/", ArquivoDetalharView.as_view(), name="arquivo_detalhar"),
    path(
        "arquivos/<int:pk>/baixar/",
        arquivo_baixar,
        name="arquivo_baixar",
    ),
    path(
        "arquivos/listar/",
        ArquivoListarAdminView.as_view(),
        name="arquivo_listar_admin",
    ),
    path("arquivos/criar/", ArquivoCriarView.as_view(), name="arquivo_criar"),
    path(
        "arquivos/<int:pk>/editar/",
        ArquivoAtualizarView.as_view(),
        name="arquivo_atualizar",
    ),
    path(
        "arquivos/<int:pk>/excluir/",
        ArquivoExcluirView.as_view(),
        name="arquivo_excluir",
    ),
    path(
        "pacotes/listar/",
        PacoteListarAdminView.as_view(),
        name="pacote_listar_admin",
    ),
    path("pacotes/criar/", PacoteCriarView.as_view(), name="pacote_criar"),
    path("pacotes/<int:pk>/", PacoteDetalharView.as_view(), name="pacote_detalhar"),
    path(
        "pacotes/<int:pk>/editar/",
        PacoteAtualizarView.as_view(),
        name="pacote_atualizar",
    ),
    path(
        "pacotes/<int:pk>/excluir/",
        PacoteExcluirView.as_view(),
        name="pacote_excluir",
    ),
]
