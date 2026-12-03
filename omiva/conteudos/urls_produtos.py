from django.urls import path

from omiva.conteudos.views import ProdutoDetalharView

app_name = "produtos"
urlpatterns = [
    path("<int:pk>/", ProdutoDetalharView.as_view(), name="detalhar"),
]
