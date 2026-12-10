from django.urls import path

from omiva.core import views_equipe as views

app_name = "equipe"
urlpatterns = [
    path("", views.PainelEquipeView.as_view(), name="painel"),
    path("usuarios/", views.UsuarioListarView.as_view(), name="usuarios"),
    path("usuarios/<int:pk>/", views.UsuarioDetalharView.as_view(), name="usuario"),
    path(
        "usuarios/<int:pk>/suspender/",
        views.UsuarioSuspenderView.as_view(),
        name="usuario_suspender",
    ),
    path(
        "usuarios/<int:pk>/reativar/",
        views.UsuarioReativarView.as_view(),
        name="usuario_reativar",
    ),
    path("produtores/", views.ProdutorListarView.as_view(), name="produtores"),
    path(
        "produtores/<int:pk>/suspender/",
        views.ProdutorSuspenderView.as_view(),
        name="produtor_suspender",
    ),
    path(
        "produtores/<int:pk>/reativar/",
        views.ProdutorReativarView.as_view(),
        name="produtor_reativar",
    ),
    path("produtos/", views.ProdutoListarView.as_view(), name="produtos"),
    path("produtos/<int:pk>/", views.ProdutoDetalharView.as_view(), name="produto"),
    path(
        "produtos/<int:pk>/suspender/",
        views.ProdutoSuspenderView.as_view(),
        name="produto_suspender",
    ),
    path(
        "produtos/<int:pk>/reativar/",
        views.ProdutoReativarView.as_view(),
        name="produto_reativar",
    ),
    path("divergencias/", views.DivergenciaListarView.as_view(), name="divergencias"),
    path(
        "divergencias/<int:pk>/conferir/",
        views.DivergenciaConferirView.as_view(),
        name="divergencia_conferir",
    ),
    path(
        "contas-recusadas/",
        views.ContaRecusadaListarView.as_view(),
        name="contas_recusadas",
    ),
    path(
        "contas/<int:pk>/consultar/",
        views.ContaConsultarView.as_view(),
        name="conta_consultar",
    ),
]
