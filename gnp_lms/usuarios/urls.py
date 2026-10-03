from django.urls import path
from django.views.generic import RedirectView

from .views import UsuarioDetalharAdminView
from .views import UsuarioListarAdminView
from .views import usuario_redirect_view

app_name = "usuarios"
urlpatterns = [
    path("~redirect/", view=usuario_redirect_view, name="redirect"),
    # Editar perfil mudou para /meu-perfil/editar/.
    path("~update/", RedirectView.as_view(pattern_name="meu_perfil_editar")),
    path("listar/", UsuarioListarAdminView.as_view(), name="usuario_listar_admin"),
    path(
        "<int:pk>/",
        UsuarioDetalharAdminView.as_view(),
        name="usuario_detalhar_admin",
    ),
]
