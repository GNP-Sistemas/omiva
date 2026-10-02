from django.urls import path

from .views import UsuarioDetalharAdminView
from .views import UsuarioListarAdminView
from .views import usuario_redirect_view
from .views import usuario_update_view

app_name = "usuarios"
urlpatterns = [
    path("~redirect/", view=usuario_redirect_view, name="redirect"),
    path("~update/", view=usuario_update_view, name="update"),
    path("listar/", UsuarioListarAdminView.as_view(), name="usuario_listar_admin"),
    path(
        "<int:pk>/",
        UsuarioDetalharAdminView.as_view(),
        name="usuario_detalhar_admin",
    ),
]
