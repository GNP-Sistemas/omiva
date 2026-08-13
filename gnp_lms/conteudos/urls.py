from django.urls import path

from gnp_lms.conteudos.views import AulaCriarView
from gnp_lms.conteudos.views import AulaDetalharView
from gnp_lms.conteudos.views import AulaExcluirView
from gnp_lms.conteudos.views import AulaListarAdminView
from gnp_lms.conteudos.views import AulaUpdateView
from gnp_lms.conteudos.views import ModuloAtualizarView
from gnp_lms.conteudos.views import ModuloCriarView
from gnp_lms.conteudos.views import ModuloDetalharView
from gnp_lms.conteudos.views import ModuloExcluirView
from gnp_lms.conteudos.views import ModuloListarView
from gnp_lms.conteudos.views import ModuloListarAdminView

app_name = "conteudos"
urlpatterns = [
    path("modulos/", ModuloListarView.as_view(), name="modulo_listar"),
    path(
        "cadastros/modulos/",
        ModuloListarAdminView.as_view(),
        name="modulo_listar_admin",
    ),
    path("modulo/novo/", ModuloCriarView.as_view(), name="modulo_criar"),
    path("modulo/<int:pk>/", ModuloDetalharView.as_view(), name="modulo_detalhar"),
    path(
        "modulo/<int:pk>/editar/",
        ModuloAtualizarView.as_view(),
        name="modulo_atualizar",
    ),
    path(
        "modulo/<int:pk>/excluir/",
        ModuloExcluirView.as_view(),
        name="modulo_excluir",
    ),
    path("cadastros/aulas/", AulaListarAdminView.as_view(), name="aula_listar_admin"),
    path("aula/novo/", AulaCriarView.as_view(), name="aula_criar"),
    path("aula/<int:pk>/", AulaDetalharView.as_view(), name="aula_detalhar"),
    path("aula/<int:pk>/editar/", AulaUpdateView.as_view(), name="aula_atualizar"),
    path("aula/<int:pk>/excluir/", AulaExcluirView.as_view(), name="aula_excluir"),
]
