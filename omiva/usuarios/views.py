from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from allauth.account.views import password_change
from allauth.account.views import password_set
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.generic import DetailView
from django.views.generic import RedirectView
from django.views.generic import TemplateView
from django.views.generic import UpdateView

from omiva.core.mixins import MENSAGEM_FORM_INVALIDO
from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.usuarios.forms import DadosCadastraisForm
from omiva.usuarios.forms import PerfilForm
from omiva.usuarios.forms import SocioAdministradorForm
from omiva.usuarios.mixins import ProdutorRequeridoMixin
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
    form_class = PerfilForm
    success_message = _("Perfil atualizado com sucesso.")

    def get_success_url(self) -> str:
        return reverse("meu_perfil_editar")

    def get_object(self, queryset: QuerySet | None = None) -> Usuario:
        assert self.request.user.is_authenticated  # type guard
        return self.request.user


usuario_update_view = UsuarioUpdateView.as_view()


class DadosCadastraisView(LoginRequiredMixin, TemplateView):
    """Base das telas dos dados cadastrais de quem recebe no gateway,
    produtor ou afiliado (#10): o mesmo formulário em três lugares (#31).
    Exige o e-mail verificado.

    - `QueroVenderView` (perfil): ativa o papel de produtor, sem aprovação;
    - `DadosProdutorView` (área do produtor): o produtor edita os dados;
    - `DadosRecebimentoView` (Área do afiliado): os dados de quem recebe
      sem vender, sem ativar o produtor."""

    template_name = "usuarios/quero_vender.html"
    layout = "usuarios/perfil_base.html"
    ativa_produtor = True
    rota = "meu_perfil_vender"
    mensagem_email_nao_verificado = _(
        "Verifique seu e-mail antes de se cadastrar para vender."
    )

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
            DadosCadastraisForm(data, instance=self.dados, usuario=self.request.user),
            SocioAdministradorForm(data, instance=socio, prefix="socio"),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if "form" not in context:
            context["form"], context["socio_form"] = self.get_forms()
        context["layout"] = self.layout
        context["eh_produtor"] = self.request.user.eh_produtor
        context["email_verificado"] = self.email_verificado
        context["ativa_produtor"] = self.ativa_produtor
        context["url_acao"] = self.request.get_full_path()
        return context

    def post(self, request, *args, **kwargs):
        if not self.email_verificado:
            messages.error(request, self.mensagem_email_nao_verificado)
            return redirect(self.rota)

        form, socio_form = self.get_forms(request.POST)
        pj = request.POST.get("tipo_pessoa") == DadosCadastrais.TipoPessoa.JURIDICA
        validos = [form.is_valid(), *([socio_form.is_valid()] if pj else [])]
        if not all(validos):
            messages.error(request, MENSAGEM_FORM_INVALIDO)
            return self.render_to_response(
                self.get_context_data(form=form, socio_form=socio_form)
            )

        with transaction.atomic():
            dados = form.save()
            if pj:
                socio = socio_form.save(commit=False)
                socio.dados_cadastrais = dados
                socio.save()
            else:
                SocioAdministrador.objects.filter(dados_cadastrais=dados).delete()
            criado = False
            if self.ativa_produtor:
                _produtor, criado = Produtor.objects.get_or_create(usuario=request.user)
            _agendar_conta_recebimento(request.user)

        messages.success(request, self.mensagem_sucesso(criado=criado))
        return redirect(self.destino())

    def mensagem_sucesso(self, *, criado):
        if criado:
            return _("Cadastro de produtor concluído.")
        return _("Dados de produtor atualizados.")

    def destino(self):
        return self.rota


class QueroVenderView(DadosCadastraisView):
    """/meu-perfil/vender/: "Quero vender", para quem ainda não é produtor.
    O produtor vai para os dados de produtor, na área dele (#31)."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.eh_produtor:
            return redirect("produtor_dados:dados")
        return super().dispatch(request, *args, **kwargs)

    def destino(self):
        return "produtor_dados:dados"


quero_vender_view = QueroVenderView.as_view()


class DadosProdutorView(ProdutorRequeridoMixin, DadosCadastraisView):
    """/produtor/dados/: os dados cadastrais do produtor, na área dele (#31)."""

    layout = "usuarios/produtor_base.html"
    rota = "produtor_dados:dados"


dados_produtor_view = DadosProdutorView.as_view()


class DadosRecebimentoView(DadosCadastraisView):
    """/afiliados/recebimento/: os dados cadastrais de quem recebe sem
    vender, como o afiliado (#10), na Área do afiliado (#31). Cria a conta
    de recebimento no gateway, sem ativar o produtor. O produtor edita os
    dados na área dele.

    Aceita `?next=` (só para este site): a vitrine de afiliação manda para
    cá quem ainda não tem o cadastro e recebe a pessoa de volta."""

    layout = "afiliados/afiliado_base.html"
    ativa_produtor = False
    rota = "afiliados:recebimento"
    mensagem_email_nao_verificado = _(
        "Verifique seu e-mail antes de informar os dados de recebimento."
    )

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.eh_produtor:
            return redirect("produtor_dados:dados")
        return super().dispatch(request, *args, **kwargs)

    def mensagem_sucesso(self, *, criado):
        return _("Dados de recebimento salvos.")

    def destino(self):
        proximo = self.request.GET.get("next", "")
        if proximo and url_has_allowed_host_and_scheme(
            proximo,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            return proximo
        return self.rota


dados_recebimento_view = DadosRecebimentoView.as_view()


def _agendar_conta_recebimento(usuario):
    """Cria, depois do commit, a conta de recebimento no gateway padrão de
    quem salvou os dados cadastrais (produtor ou afiliado), se ainda não
    houver: sem ela os produtos do produtor não ficam à venda e o afiliado
    não recebe comissão."""
    from omiva.financeiro.models import ContaRecebimento
    from omiva.financeiro.tasks import criar_conta_recebimento
    from omiva.pagamentos.gateways import provedor_padrao

    provedor = provedor_padrao()
    if (
        provedor
        and not ContaRecebimento.objects.filter(
            usuario=usuario, provedor=provedor
        ).exists()
    ):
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
