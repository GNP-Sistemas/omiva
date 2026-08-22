from django.urls import path

from gnp_lms.conteudos.views import AulaCriarView
from gnp_lms.conteudos.views import AulaDetalharView
from gnp_lms.conteudos.views import AulaExcluirView
from gnp_lms.conteudos.views import AulaListarAdminView
from gnp_lms.conteudos.views import AulaListarView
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
        "modulos/meus-modulos/", ModuloUsuarioListarView.as_view(), name="modulo_listar_usuario"
    ),
    path("aulas/listar/", AulaListarAdminView.as_view(), name="aula_listar_admin"),
    path("aulas/minhas-aulas/", AulaListarView.as_view(), name="aula_listar"),
    path("aulas/criar/", AulaCriarView.as_view(), name="aula_criar"),
    path("aulas/<int:pk>/", AulaDetalharView.as_view(), name="aula_detalhar"),
    path("aulas/<int:pk>/editar/", AulaUpdateView.as_view(), name="aula_atualizar"),
    path("aulas/<int:pk>/excluir/", AulaExcluirView.as_view(), name="aula_excluir"),
]
