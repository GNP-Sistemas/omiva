from django.urls import path

from omiva.conteudos import views_produtor as views

app_name = "produtor"
urlpatterns = [
    path("", views.ProdutoListarView.as_view(), name="produtos"),
]
