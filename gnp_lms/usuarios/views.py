from __future__ import annotations

from typing import TYPE_CHECKING

from allauth.account.views import password_change
from allauth.account.views import password_set
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import RedirectView
from django.views.generic import UpdateView

from gnp_lms.core.mixins import MensagemFormInvalidoMixin
from gnp_lms.usuarios.models import Usuario
from gnp_lms.usuarios.perfil import dados_perfil

if TYPE_CHECKING:
    from django.db.models import QuerySet


class UsuarioPerfilView(LoginRequiredMixin, DetailView):
    """Perfil do usuário logado. Não recebe id na URL: cada um só vê o
    próprio perfil."""

    model = Usuario
    template_name = "usuarios/meu_perfil.html"
    context_object_name = "usuario"

    def get_object(self, queryset: QuerySet | None = None) -> Usuario:
        assert self.request.user.is_authenticated  # type guard
        return self.request.user

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(dados_perfil(self.object))
        return context


usuario_perfil_view = UsuarioPerfilView.as_view()


class UsuarioUpdateView(
    LoginRequiredMixin,
    SuccessMessageMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    model = Usuario
    fields = ["nome"]
    success_message = _("Perfil atualizado com sucesso.")

    def get_success_url(self) -> str:
        return reverse("meu_perfil_editar")

    def get_object(self, queryset: QuerySet | None = None) -> Usuario:
        assert self.request.user.is_authenticated  # type guard
        return self.request.user


usuario_update_view = UsuarioUpdateView.as_view()


@login_required
def senha_view(request, *args, **kwargs):
    """/meu-perfil/senha/: troca a senha de quem tem uma e define a de quem
    não tem (cadastro por login social), com as views do allauth."""
    if request.user.has_usable_password():
        return password_change(request, *args, **kwargs)
    return password_set(request, *args, **kwargs)


class UsuarioRedirectView(LoginRequiredMixin, RedirectView):
    permanent = False
    pattern_name = "meu_perfil"


usuario_redirect_view = UsuarioRedirectView.as_view()


class UsuarioListarAdminView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    model = Usuario
    template_name = "usuarios/usuario_listar_admin.html"
    context_object_name = "usuarios"
    permission_required = ["usuarios.view_usuario"]
    paginate_by = 25

    def get_queryset(self) -> QuerySet[Usuario]:
        queryset = Usuario.objects.order_by("-date_joined", "-pk")
        self.busca = self.request.GET.get("q", "").strip()
        if self.busca:
            queryset = queryset.filter(
                Q(nome__icontains=self.busca) | Q(email__icontains=self.busca)
            )
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["busca"] = self.busca
        return context


class UsuarioDetalharAdminView(LoginRequiredMixin, PermissionRequiredMixin, DetailView):
    """Perfil de qualquer usuário, somente leitura, para a equipe."""

    model = Usuario
    template_name = "usuarios/usuario_detalhar_admin.html"
    context_object_name = "usuario"
    permission_required = ["usuarios.view_usuario"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(dados_perfil(self.object))
        return context
