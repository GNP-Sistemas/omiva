"""Páginas de simulação do GatewayFalso (só com PAGAMENTOS_GATEWAY_FALSO:
ambiente local e testes). Fazem o papel do provedor: aprovam ou recusam um
Pix e a verificação de identidade, gerando o mesmo evento que um webhook
geraria e aplicando-o por `services.processar_evento`."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.views import View

from omiva.financeiro.models import ContaRecebimento
from omiva.pagamentos.gateways import GATEWAYS
from omiva.pagamentos.gateways import PROVEDOR_FALSO
from omiva.pagamentos.gateways import Assunto
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.gateways.falso import evento_de_payload
from omiva.pagamentos.gateways.falso import payload_de_cobranca
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import Reembolso
from omiva.pagamentos.services import processar_evento
from omiva.vendas.acesso import pedidos_do_comprador


class _SoComGatewayFalso:
    def dispatch(self, request, *args, **kwargs):
        if PROVEDOR_FALSO not in GATEWAYS:
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class GatewayFalsoCobrancaView(_SoComGatewayFalso, View):
    """Simula o provedor confirmando ou recusando a cobrança de um
    Pagamento PENDENTE de um pedido do comprador (conta logada ou pedido
    guardado na sessão, como na compra sem conta), e confirmando o estorno
    de um reembolso pedido pelo comprador (#9)."""

    acoes = {"aprovar": Pagamento.Status.APROVADO, "recusar": Pagamento.Status.RECUSADO}

    def _pagamento(self, request, pk):
        return get_object_or_404(
            Pagamento,
            pk=pk,
            provedor=PROVEDOR_FALSO,
            pedido__in=pedidos_do_comprador(request),
        )

    def get(self, request, *args, **kwargs):
        pagamento = self._pagamento(request, kwargs["pagamento_pk"])
        return render(
            request, "pagamentos/gateway_falso_cobranca.html", {"pagamento": pagamento}
        )

    def post(self, request, *args, **kwargs):
        pagamento = self._pagamento(request, kwargs["pagamento_pk"])
        if request.POST.get("acao") == "confirmar_reembolso":
            return self._confirmar_reembolso(request, pagamento)
        status = self.acoes.get(request.POST.get("acao", ""))
        if status is None or pagamento.status != Pagamento.Status.PENDENTE:
            messages.error(request, "Nada a simular para este pagamento.")
            return redirect("pagamentos:pagamento_retorno", pagamento_pk=pagamento.pk)
        evento = evento_de_payload(payload_de_cobranca(pagamento, status))
        processar_evento(GatewayFalso(), evento)
        messages.success(request, "Pagamento simulado.")
        return redirect("pagamentos:pagamento_retorno", pagamento_pk=pagamento.pk)

    def _confirmar_reembolso(self, request, pagamento):
        reembolso = Reembolso.objects.filter(pagamento=pagamento).first()
        if reembolso is None or pagamento.status != Pagamento.Status.APROVADO:
            messages.error(request, "Nada a simular para este pagamento.")
            return redirect("vendas:pedido_detalhar", pk=pagamento.pedido_id)
        evento = evento_de_payload(
            payload_de_cobranca(
                pagamento,
                Pagamento.Status.ESTORNADO,
                estorno=(reembolso.id_externo, reembolso.centavos),
            )
        )
        processar_evento(GatewayFalso(), evento)
        messages.success(request, "Reembolso simulado.")
        return redirect("vendas:pedido_detalhar", pk=pagamento.pedido_id)


class GatewayFalsoRecebedorView(_SoComGatewayFalso, LoginRequiredMixin, View):
    """Simula a verificação de identidade da conta de recebimento do
    próprio usuário: aprovada (conta ativa) ou recusada."""

    acoes = {"aprovar": SituacaoRecebedor.ATIVA, "recusar": SituacaoRecebedor.RECUSADA}

    def _conta(self, request, id_recebedor):
        return get_object_or_404(
            ContaRecebimento,
            provedor=PROVEDOR_FALSO,
            id_externo=id_recebedor,
            usuario=request.user,
        )

    def get(self, request, *args, **kwargs):
        conta = self._conta(request, kwargs["id_recebedor"])
        return render(
            request, "pagamentos/gateway_falso_recebedor.html", {"conta": conta}
        )

    def post(self, request, *args, **kwargs):
        conta = self._conta(request, kwargs["id_recebedor"])
        situacao = self.acoes.get(request.POST.get("acao", ""))
        if situacao is None:
            messages.error(request, "Ação de simulação inválida.")
            return redirect("produtor_recebimentos:recebimentos")
        evento = evento_de_payload(
            {
                "assunto": Assunto.RECEBEDOR,
                "id_recebedor": conta.id_externo,
                "situacao": situacao,
            }
        )
        processar_evento(GatewayFalso(), evento)
        messages.success(request, "Verificação de identidade simulada.")
        return redirect("produtor_recebimentos:recebimentos")
