from django.urls import path
from django.views.generic import RedirectView

from .views import UsuarioDetalharAdminView
from .views import UsuarioListarAdminView
from .views import usuario_redirect_view
from .views_primeiro_acesso import PrimeiroAcessoSenhaView
from .views_primeiro_acesso import PrimeiroAcessoView

app_name = "usuarios"
urlpatterns = [
    path("~redirect/", view=usuario_redirect_view, name="redirect"),
    # Editar perfil mudou para /meu-perfil/editar/.
    path("~update/", RedirectView.as_view(pattern_name="meu_perfil_editar")),
    path("listar/", UsuarioListarAdminView.as_view(), name="usuario_listar_admin"),
    # Definir a senha vem antes do link com token: o conversor <str> casaria
    # "definir-senha".
    path(
        "primeiro-acesso/definir-senha/",
        PrimeiroAcessoSenhaView.as_view(),
        name="primeiro_acesso_senha",
    ),
    path(
        "primeiro-acesso/<str:token>/",
        PrimeiroAcessoView.as_view(),
        name="primeiro_acesso",
    ),
    path(
        "<int:pk>/",
        UsuarioDetalharAdminView.as_view(),
        name="usuario_detalhar_admin",
    ),
]
