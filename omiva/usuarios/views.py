from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from allauth.account.views import password_change
from allauth.account.views import password_set
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import RedirectView
from django.views.generic import TemplateView
from django.views.generic import UpdateView

from omiva.core.mixins import MENSAGEM_FORM_INVALIDO
from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.usuarios.forms import DadosCadastraisForm
from omiva.usuarios.forms import SocioAdministradorForm
from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import SocioAdministrador
from omiva.usuarios.models import Usuario
from omiva.usuarios.perfil import dados_perfil
from omiva.usuarios.perfil import email_verificado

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


class QueroVenderView(LoginRequiredMixin, TemplateView):
    """/meu-perfil/vender/: "Quero vender". Ativa o papel de produtor, sem
    aprovação, junto com os dados cadastrais do recebedor; depois da
    ativação, a mesma tela edita esses dados. Exige o e-mail verificado."""

    template_name = "usuarios/quero_vender.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.dados = (
                DadosCadastrais.objects.filter(usuario=request.user)
                .select_related("socio_administrador")
                .first()
            )
            self.email_verificado = email_verificado(request.user)
        return super().dispatch(request, *args, **kwargs)

    def get_forms(self, data=None):
        socio = None
        if self.dados is not None:
            try:
                socio = self.dados.socio_administrador
            except SocioAdministrador.DoesNotExist:
                pass
        return (
            DadosCadastraisForm(data, instance=self.dados),
            SocioAdministradorForm(data, instance=socio, prefix="socio"),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if "form" not in context:
            context["form"], context["socio_form"] = self.get_forms()
        context["eh_produtor"] = self.request.user.eh_produtor
        context["email_verificado"] = self.email_verificado
        return context

    def post(self, request, *args, **kwargs):
        if not self.email_verificado:
            messages.error(
                request, _("Verifique seu e-mail antes de se cadastrar para vender.")
            )
            return redirect("meu_perfil_vender")

        form, socio_form = self.get_forms(request.POST)
        pj = request.POST.get("tipo_pessoa") == DadosCadastrais.TipoPessoa.JURIDICA
        validos = [form.is_valid(), *([socio_form.is_valid()] if pj else [])]
        if not all(validos):
            messages.error(request, MENSAGEM_FORM_INVALIDO)
            return self.render_to_response(
                self.get_context_data(form=form, socio_form=socio_form)
            )

        with transaction.atomic():
            dados = form.save(commit=False)
            dados.usuario = request.user
            dados.save()
            if pj:
                socio = socio_form.save(commit=False)
                socio.dados_cadastrais = dados
                socio.save()
            else:
                SocioAdministrador.objects.filter(dados_cadastrais=dados).delete()
            _produtor, criado = Produtor.objects.get_or_create(usuario=request.user)
            if criado:
                _agendar_conta_recebimento(request.user)

        messages.success(
            request,
            _("Cadastro de produtor concluído.")
            if criado
            else _("Dados de produtor atualizados."),
        )
        return redirect("meu_perfil_vender")


quero_vender_view = QueroVenderView.as_view()


def _agendar_conta_recebimento(usuario):
    """Cria, depois do commit, a conta de recebimento do novo produtor no
    gateway padrão: sem ela os produtos dele não ficam à venda."""
    from omiva.financeiro.tasks import criar_conta_recebimento
    from omiva.pagamentos.gateways import provedor_padrao

    provedor = provedor_padrao()
    if provedor:
        transaction.on_commit(
            partial(criar_conta_recebimento.delay, usuario.pk, provedor)
        )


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
