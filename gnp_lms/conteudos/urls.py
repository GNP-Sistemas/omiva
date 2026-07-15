from django.urls import path

from gnp_lms.conteudos.views import ModuloCreateView
from gnp_lms.conteudos.views import ModuloDeleteView
from gnp_lms.conteudos.views import ModuloDetailView
from gnp_lms.conteudos.views import ModuloListView
from gnp_lms.conteudos.views import ModuloUpdateView

app_name = "conteudos"
urlpatterns = [
    path("", ModuloListView.as_view(), name="modulo_list"),
    path("modulo/novo/", ModuloCreateView.as_view(), name="modulo_create"),
    path("modulo/<int:pk>/", ModuloDetailView.as_view(), name="modulo_detail"),
    path("modulo/<int:pk>/editar/", ModuloUpdateView.as_view(), name="modulo_update"),
    path("modulo/<int:pk>/excluir/", ModuloDeleteView.as_view(), name="modulo_delete"),
]
