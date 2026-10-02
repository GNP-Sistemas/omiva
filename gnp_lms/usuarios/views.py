from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView
from django.views.generic import RedirectView
from django.views.generic import UpdateView

from gnp_lms.core.mixins import MensagemFormInvalidoMixin
from gnp_lms.usuarios.models import Usuario

if TYPE_CHECKING:
    from django.db.models import QuerySet


class UsuarioDetailView(LoginRequiredMixin, DetailView):
    model = Usuario
    slug_field = "id"
    slug_url_kwarg = "id"


usuario_detail_view = UsuarioDetailView.as_view()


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
        assert self.request.user.is_authenticated  # type guard
        return self.request.user.get_absolute_url()

    def get_object(self, queryset: QuerySet | None = None) -> Usuario:
        assert self.request.user.is_authenticated  # type guard
        return self.request.user


usuario_update_view = UsuarioUpdateView.as_view()


class UsuarioRedirectView(LoginRequiredMixin, RedirectView):
    permanent = False

    def get_redirect_url(self) -> str:
        return reverse("usuarios:detail", kwargs={"pk": self.request.user.pk})


usuario_redirect_view = UsuarioRedirectView.as_view()
