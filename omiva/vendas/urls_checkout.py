from django.urls import path

from omiva.vendas.views_checkout import CheckoutCupomView
from omiva.vendas.views_checkout import CheckoutView

# Montado em /checkout/ (config/urls.py): o link curto que a página do
# produto e, na #10, o link de afiliado usam.
app_name = "checkout"
urlpatterns = [
    path("<slug:slug>/", CheckoutView.as_view(), name="produto"),
    path("<slug:slug>/cupom/", CheckoutCupomView.as_view(), name="cupom"),
]
