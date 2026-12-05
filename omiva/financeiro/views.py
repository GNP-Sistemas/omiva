"""Recebimentos do produtor (/produtor/recebimentos/, issue #6): situação da
conta de recebimento no gateway, verificação de identidade e saldo pelo
livro-razão. A tela completa de extrato e saque fica na #9 e na #11."""

import logging
from functools import partial

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import TemplateView
from django_ratelimit.decorators import ratelimit

from omiva.financeiro import services
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import RecebedorFalhou
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import classe_gateway
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.usuarios.mixins import ProdutorRequeridoMixin

logger = logging.getLogger(__name__)


def _em_reais(saldo):
    return {
        "disponivel": de_centavos(saldo.disponivel_centavos),
        "a_liberar": de_centavos(saldo.a_liberar_centavos),
    }


class RecebimentosView(ProdutorRequeridoMixin, TemplateView):
    template_name = "financeiro/produtor/recebimentos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        padrao = provedor_padrao()
        conta_padrao = None
        contas = []
        for conta in ContaRecebimento.objects.filter(usuario=usuario).order_by("pk"):
            if conta.provedor == padrao:
                if conta.situacao == SituacaoRecebedor.PENDENTE:
                    # A tela é onde o produtor volta depois de verificar a
                    # identidade: consulta o gateway em vez de esperar o webhook.
                    conta = services.sincronizar_conta(conta)
                conta_padrao = conta
            contas.append(
                {
                    "conta": conta,
                    "gateway": _nome_do_gateway(conta.provedor),
                    "padrao": conta.provedor == padrao,
                    "saldo": _em_reais(services.saldo(usuario, conta.provedor)),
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
                "gateway_padrao": padrao,
                "conta_padrao": conta_padrao,
                "contas": contas,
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
class RecebimentosVerificarView(ProdutorRequeridoMixin, View):
    """Leva o produtor à verificação de identidade no gateway padrão."""

    def post(self, request, *args, **kwargs):
        padrao = provedor_padrao()
        conta = ContaRecebimento.objects.filter(
            usuario=request.user, provedor=padrao
        ).first()
        if not padrao or conta is None:
            messages.error(request, "Você ainda não tem conta de recebimento.")
            return redirect("produtor_recebimentos:recebimentos")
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
            return redirect("produtor_recebimentos:recebimentos")
        messages.info(request, "Conclua a verificação de identidade no gateway.")
        return redirect(link)


@method_decorator(
    ratelimit(key="user", rate="5/m", method="POST", block=True), name="post"
)
class RecebimentosCriarContaView(ProdutorRequeridoMixin, View):
    """Pede de novo a criação da conta no gateway padrão (a task da
    inscrição como produtor pode ter esgotado as tentativas)."""

    def post(self, request, *args, **kwargs):
        from omiva.financeiro.tasks import criar_conta_recebimento

        padrao = provedor_padrao()
        if not padrao:
            messages.error(request, "Os recebimentos ainda não estão disponíveis.")
            return redirect("produtor_recebimentos:recebimentos")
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
        return redirect("produtor_recebimentos:recebimentos")
