from django.urls import path

from omiva.vendas import views_produtor as views

app_name = "produtor_cupons"
urlpatterns = [
    path("", views.CupomListarView.as_view(), name="cupons"),
    path("novo/", views.CupomCriarView.as_view(), name="cupom_criar"),
    path("<int:pk>/editar/", views.CupomEditarView.as_view(), name="cupom_editar"),
    path("<int:pk>/excluir/", views.CupomExcluirView.as_view(), name="cupom_excluir"),
]
