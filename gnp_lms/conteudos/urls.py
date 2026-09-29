from django.urls import path

from gnp_lms.conteudos.views import ArquivoAtualizarView
from gnp_lms.conteudos.views import ArquivoCriarView
from gnp_lms.conteudos.views import ArquivoExcluirView
from gnp_lms.conteudos.views import ArquivoListarAdminView
from gnp_lms.conteudos.views import AulaCriarView
from gnp_lms.conteudos.views import AulaExcluirView
from gnp_lms.conteudos.views import AulaListarAdminView
from gnp_lms.conteudos.views import AulaUsuarioListarView
from gnp_lms.conteudos.views import AulaUsuarioEstudarView
from gnp_lms.conteudos.views import AulaUpdateView
from gnp_lms.conteudos.views import ModuloAtualizarView
from gnp_lms.conteudos.views import ModuloCriarView
from gnp_lms.conteudos.views import ModuloDetalharView
from gnp_lms.conteudos.views import ModuloExcluirView
from gnp_lms.conteudos.views import ModuloListarView
from gnp_lms.conteudos.views import ModuloListarAdminView
from gnp_lms.conteudos.views import ModuloUsuarioListarView

app_name = "conteudos"
urlpatterns = [
    path("modulos/", ModuloListarView.as_view(), name="modulo_listar"),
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
    path(
        "modulos/meus-modulos/",
        ModuloUsuarioListarView.as_view(),
        name="modulo_usuario_listar",
    ),
    path("aulas/listar/", AulaListarAdminView.as_view(), name="aula_listar_admin"),
    path("aulas/criar/", AulaCriarView.as_view(), name="aula_criar"),
    path("aulas/<int:pk>/editar/", AulaUpdateView.as_view(), name="aula_atualizar"),
    path("aulas/<int:pk>/excluir/", AulaExcluirView.as_view(), name="aula_excluir"),
    path(
        "aulas/minhas-aulas/",
        AulaUsuarioListarView.as_view(),
        name="aula_usuario_listar",
    ),
    path(
        "aulas/<int:pk>/", AulaUsuarioEstudarView.as_view(), name="aula_usuario_estudar"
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
]
