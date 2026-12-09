from django.urls import path

from omiva.conteudos import views_produtor as views

app_name = "produtor"
urlpatterns = [
    path("produtos/", views.ProdutoListarView.as_view(), name="produtos"),
    path("produtos/novo/", views.ProdutoCriarView.as_view(), name="produto_criar"),
    path("produtos/<int:pk>/", views.ProdutoGerenciarView.as_view(), name="produto"),
    path(
        "produtos/<int:pk>/editar/",
        views.ProdutoEditarView.as_view(),
        name="produto_editar",
    ),
    path(
        "produtos/<int:pk>/publicar/",
        views.ProdutoPublicarView.as_view(),
        name="produto_publicar",
    ),
    path(
        "produtos/<int:pk>/despublicar/",
        views.ProdutoDespublicarView.as_view(),
        name="produto_despublicar",
    ),
    path(
        "produtos/<int:pk>/excluir/",
        views.ProdutoExcluirView.as_view(),
        name="produto_excluir",
    ),
    path(
        "produtos/<int:produto_pk>/modulos/novo/",
        views.ModuloCriarView.as_view(),
        name="modulo_criar",
    ),
    path(
        "modulos/<int:pk>/editar/",
        views.ModuloEditarView.as_view(),
        name="modulo_editar",
    ),
    path(
        "modulos/<int:pk>/excluir/",
        views.ModuloExcluirView.as_view(),
        name="modulo_excluir",
    ),
    path(
        "modulos/<int:pk>/mover/", views.ModuloMoverView.as_view(), name="modulo_mover"
    ),
    path(
        "modulos/<int:modulo_pk>/aulas/nova/",
        views.AulaCriarView.as_view(),
        name="aula_criar",
    ),
    path("aulas/<int:pk>/editar/", views.AulaEditarView.as_view(), name="aula_editar"),
    path(
        "aulas/<int:pk>/excluir/", views.AulaExcluirView.as_view(), name="aula_excluir"
    ),
    path("aulas/<int:pk>/mover/", views.AulaMoverView.as_view(), name="aula_mover"),
    path(
        "aulas/<int:pk>/video/reprocessar/",
        views.VideoReprocessarView.as_view(),
        name="video_reprocessar",
    ),
    path(
        "produtos/<int:produto_pk>/arquivos/novo/",
        views.ArquivoCriarView.as_view(),
        name="arquivo_criar",
    ),
    path(
        "arquivos/<int:pk>/editar/",
        views.ArquivoEditarView.as_view(),
        name="arquivo_editar",
    ),
    path(
        "arquivos/<int:pk>/excluir/",
        views.ArquivoExcluirView.as_view(),
        name="arquivo_excluir",
    ),
    path("envios/", views.EnvioCriarView.as_view(), name="envio_criar"),
    path(
        "envios/<uuid:pk>/partes/", views.EnvioParteView.as_view(), name="envio_parte"
    ),
]
