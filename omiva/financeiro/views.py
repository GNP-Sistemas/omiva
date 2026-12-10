"""Recebimentos (/recebimentos/, issue #6) de quem recebe no gateway,
produtor ou afiliado (#10): situação da conta de recebimento, verificação de
identidade e saldo pelo livro-razão; saque e lista de saques (#9). O extrato
e a agenda de recebíveis ficam em views_paineis.py (#11)."""

import logging
import uuid
from decimal import Decimal
from functools import partial

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import TemplateView
from django_ratelimit.decorators import ratelimit

from omiva.financeiro import services
from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Repasse
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.rateio import para_centavos
from omiva.pagamentos.gateways import Papel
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


class RecebimentosView(RecebedorRequeridoMixin, TemplateView):
    template_name = "financeiro/recebimentos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        padrao = provedor_padrao()
        conta_padrao = None
        contas = []
        minimo = ConfiguracaoPagamentos.carregar().saque_minimo
        for conta in ContaRecebimento.objects.filter(usuario=usuario).order_by("pk"):
            if conta.provedor == padrao:
                if conta.situacao == SituacaoRecebedor.PENDENTE:
                    # A tela é onde o recebedor volta depois de verificar a
                    # identidade: consulta o gateway em vez de esperar o webhook.
                    conta = services.sincronizar_conta(conta)
                conta_padrao = conta
            total = _em_reais(services.saldo(usuario, conta.provedor))
            pode_sacar = conta.pode_receber_repasse and total["disponivel"] >= minimo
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
                    "como_produtor": _em_reais(
                        services.saldo(usuario, conta.provedor, papel=Papel.PRODUTOR)
                    ),
                    "como_afiliado": _em_reais(
                        services.saldo(usuario, conta.provedor, papel=Papel.AFILIADO)
                    ),
                }
            )
        context.update(
            {
                "eh_produtor": usuario.eh_produtor,
                "gateway_padrao": padrao,
                "conta_padrao": conta_padrao,
                "contas": contas,
                "configuracao": ConfiguracaoPagamentos.carregar(),
                "saques": Repasse.objects.filter(usuario=usuario).order_by("-pk")[:10],
            }
        )
        return context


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
            return redirect("recebimentos:recebimentos")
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
            return redirect("recebimentos:recebimentos")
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
            return redirect("recebimentos:recebimentos")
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
        return redirect("recebimentos:recebimentos")


@method_decorator(
    ratelimit(key="user", rate="5/m", method="POST", block=True), name="post"
)
class RecebimentosSaqueView(RecebedorRequeridoMixin, View):
    """Saque pedido pelo recebedor (#9): do saldo disponível para a conta
    bancária verificada no gateway. A chave do formulário torna o envio
    idempotente (duplo clique, refresh)."""

    def post(self, request, *args, **kwargs):
        form = SaqueForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Informe um valor válido para o saque.")
            return redirect("recebimentos:recebimentos")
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
        return redirect("recebimentos:recebimentos")
