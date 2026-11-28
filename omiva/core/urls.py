from django.urls import path

from omiva.core.views import ConfiguracoesView

app_name = "core"
urlpatterns = [
    path("configuracoes/", ConfiguracoesView.as_view(), name="configuracoes"),
]
