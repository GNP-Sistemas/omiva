from django.urls import path

from omiva.financeiro import views_paineis

# Painel do produtor (#11): a página inicial de /produtor/.
app_name = "produtor_painel"
urlpatterns = [
    path("", views_paineis.PainelProdutorView.as_view(), name="painel"),
    path("vendas.csv", views_paineis.VendasCsvView.as_view(), name="vendas_csv"),
]
