from django.urls import path

from gnp_lms.core.views import ConfiguracoesView

app_name = "core"
urlpatterns = [
    path("configuracoes/", ConfiguracoesView.as_view(), name="configuracoes"),
]
