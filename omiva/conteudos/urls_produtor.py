from django.urls import path

from omiva.conteudos import views_produtor as views

app_name = "produtor"
urlpatterns = [
    path("", views.ProdutoListarView.as_view(), name="produtos"),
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
    path("envios/", views.EnvioCriarView.as_view(), name="envio_criar"),
    path(
        "envios/<uuid:pk>/partes/", views.EnvioParteView.as_view(), name="envio_parte"
    ),
]
