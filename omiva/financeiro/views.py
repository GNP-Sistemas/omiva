"""Recebimentos (/recebimentos/, issue #6) de quem recebe no gateway,
produtor ou afiliado (#10), com layout e abas próprios (#32). Aqui ficam a
base das abas, a conta de recebimento (situação e verificação de
identidade) e o saque (#9). O Resumo, o Extrato e a Agenda ficam em
views_paineis.py (#11)."""

import logging
import uuid
from decimal import Decimal
from functools import partial
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import TemplateView
from django_ratelimit.decorators import ratelimit

from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro import paineis
from omiva.financeiro import services
from omiva.financeiro.forms import CAMPOS_DO_PERIODO
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Repasse
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.rateio import para_centavos
from omiva.pagamentos.gateways import RecebedorFalhou
from omiva.pagamentos.gateways import RepasseFalhou
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import classe_gateway
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.usuarios.mixins import RecebedorRequeridoMixin

logger = logging.getLogger(__name__)


def _em_reais(saldo):
    return {
        "disponivel": de_centavos(saldo.disponivel_centavos),
        "a_liberar": de_centavos(saldo.a_liberar_centavos),
    }


class SaqueForm(forms.Form):
    provedor = forms.CharField(widget=forms.HiddenInput)
    chave = forms.UUIDField(widget=forms.HiddenInput)
    valor = forms.DecimalField(
        label="Valor do saque (R$)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        localize=True,
        widget=forms.TextInput(attrs={"inputmode": "decimal", "class": "form-control"}),
    )


class RecebimentosMixin(RecebedorRequeridoMixin):
    """Base das abas de /recebimentos/ (#32): o layout próprio
    (`financeiro/recebimentos_base.html`) com a aba atual, os links de volta
    às áreas dos papéis do usuário e o período do Resumo e do Extrato, que
    passa de uma aba à outra."""

    aba = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "aba": self.aba,
                "papeis": paineis.papeis_do_usuario(self.request.user),
                "periodo_na_url": _periodo_na_url(self.request),
            }
        )
        return context


def _periodo_na_url(request) -> str:
    """O período do GET (atalho ou datas livres), para as abas que o usam."""
    campos = {
        campo: request.GET[campo]
        for campo in CAMPOS_DO_PERIODO
        if request.GET.get(campo)
    }
    return f"?{urlencode(campos)}" if campos else ""


class ContaView(RecebimentosMixin, TemplateView):
    """A conta de recebimento no gateway padrão: a situação e a verificação
    de identidade."""

    template_name = "financeiro/conta.html"
    aba = "conta"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        padrao = provedor_padrao()
        conta = ContaRecebimento.objects.filter(
            usuario=self.request.user, provedor=padrao
        ).first()
        if conta is not None and conta.situacao == SituacaoRecebedor.PENDENTE:
            # A tela é onde o recebedor volta depois de verificar a
            # identidade: consulta o gateway em vez de esperar o webhook.
            conta = services.sincronizar_conta(conta)
        context.update({"gateway_padrao": padrao, "conta_padrao": conta})
        return context


@method_decorator(
    ratelimit(key="user", rate="5/m", method="POST", block=True), name="post"
)
class SaqueView(RecebimentosMixin, TemplateView):
    """Saldo de cada gateway e o saque (#9): do saldo disponível para a
    conta bancária verificada no gateway. A chave do formulário torna o
    envio idempotente (duplo clique, refresh)."""

    template_name = "financeiro/saque.html"
    aba = "saque"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        padrao = provedor_padrao()
        configuracao = ConfiguracaoPagamentos.carregar()
        contas = []
        for conta in ContaRecebimento.objects.filter(usuario=usuario).order_by("pk"):
            total = _em_reais(services.saldo(usuario, conta.provedor))
            pode_sacar = (
                conta.pode_receber_repasse
                and total["disponivel"] >= configuracao.saque_minimo
            )
            contas.append(
                {
                    "conta": conta,
                    "gateway": _nome_do_gateway(conta.provedor),
                    "padrao": conta.provedor == padrao,
                    "saldo": total,
                    "saque": SaqueForm(
                        initial={
                            "provedor": conta.provedor,
                            "chave": uuid.uuid4(),
                            "valor": total["disponivel"],
                        },
                        auto_id=f"saque-{conta.pk}-%s",
                    )
                    if pode_sacar
                    else None,
                }
            )
        context.update(
            {
                "contas": contas,
                "configuracao": configuracao,
                "saques": Repasse.objects.filter(usuario=usuario).order_by("-pk")[:10],
            }
        )
        return context

    def post(self, request, *args, **kwargs):
        form = SaqueForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Informe um valor válido para o saque.")
            return redirect("recebimentos:saque")
        dados = form.cleaned_data
        try:
            services.solicitar_repasse(
                request.user,
                dados["provedor"],
                para_centavos(dados["valor"]),
                chave=f"saque-{request.user.pk}-{dados['chave']}",
            )
        except services.RepasseNaoPermitido as exc:
            messages.error(request, str(exc))
        except RepasseFalhou:
            logger.warning(
                "Falha ao pedir o saque do usuário #%s.", request.user.pk, exc_info=True
            )
            messages.error(
                request,
                "O gateway não aceitou o saque agora. Tente novamente em instantes.",
            )
        else:
            messages.success(
                request,
                "Saque solicitado. Avisaremos por e-mail quando ele for concluído.",
            )
        return redirect("recebimentos:saque")


def _nome_do_gateway(provedor):
    try:
        return classe_gateway(provedor).nome
    except ValueError:
        return provedor


@method_decorator(
    ratelimit(key="user", rate="10/m", method="POST", block=True), name="post"
)
class RecebimentosVerificarView(RecebedorRequeridoMixin, View):
    """Leva o recebedor à verificação de identidade no gateway padrão."""

    def post(self, request, *args, **kwargs):
        padrao = provedor_padrao()
        conta = ContaRecebimento.objects.filter(
            usuario=request.user, provedor=padrao
        ).first()
        if not padrao or conta is None:
            messages.error(request, "Você ainda não tem conta de recebimento.")
            return redirect("recebimentos:conta")
        try:
            link = obter_gateway(padrao).link_verificacao(conta.id_externo)
        except RecebedorFalhou:
            logger.warning(
                "Falha ao gerar o link de verificação da conta #%s.",
                conta.pk,
                exc_info=True,
            )
            messages.error(
                request,
                "Não foi possível abrir a verificação agora. Tente novamente em "
                "instantes.",
            )
            return redirect("recebimentos:conta")
        messages.info(request, "Conclua a verificação de identidade no gateway.")
        return redirect(link)


@method_decorator(
    ratelimit(key="user", rate="5/m", method="POST", block=True), name="post"
)
class RecebimentosCriarContaView(RecebedorRequeridoMixin, View):
    """Pede de novo a criação da conta no gateway padrão (a task da
    gravação dos dados cadastrais pode ter esgotado as tentativas)."""

    def post(self, request, *args, **kwargs):
        from omiva.financeiro.tasks import criar_conta_recebimento

        padrao = provedor_padrao()
        if not padrao:
            messages.error(request, "Os recebimentos ainda não estão disponíveis.")
            return redirect("recebimentos:conta")
        if not ContaRecebimento.objects.filter(
            usuario=request.user, provedor=padrao
        ).exists():
            transaction.on_commit(
                partial(criar_conta_recebimento.delay, request.user.pk, padrao)
            )
        messages.success(
            request,
            "Estamos criando sua conta de recebimento. Atualize esta página em "
            "alguns instantes.",
        )
        return redirect("recebimentos:conta")
