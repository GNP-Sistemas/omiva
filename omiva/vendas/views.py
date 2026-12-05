from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView
from django.views.generic import ListView

from omiva.pagamentos.gateways import classe_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.pagamentos.gateways.base import MEIOS_DO_CHECKOUT
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.services import sincronizar_cobrancas_do_pedido
from omiva.vendas.mixins import PedidoDoUsuarioMixin
from omiva.vendas.models import Pedido


class PedidoUsuarioListarView(LoginRequiredMixin, ListView):
    model = Pedido
    template_name = "vendas/pedido_usuario_listar.html"
    context_object_name = "pedidos"

    def get_queryset(self):
        return Pedido.objects.filter(usuario=self.request.user).order_by(
            "-data_criacao"
        )


class PedidoDetalharView(LoginRequiredMixin, PedidoDoUsuarioMixin, DetailView):
    model = Pedido
    template_name = "vendas/pedido_detalhar.html"
    context_object_name = "pedido"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Antes de olhar o banco: o webhook pode estar atrasado, e oferecer
        # "Pagar agora" para uma cobrança já paga ou em compensação levaria
        # o cliente a pagar de novo (issue #197).
        context["pagamento_em_processamento"] = sincronizar_cobrancas_do_pedido(
            self.object
        )
        context["tem_pagamento_aprovado"] = self.object.pagamentos.filter(
            status=Pagamento.Status.APROVADO,
        ).exists()
        context["prazo_pagamento_vencido"] = self.object.prazo_pagamento_vencido
        context["meios_de_pagamento"] = _meios_de_pagamento()
        return context


def _meios_de_pagamento():
    """Meios que o checkout oferece e o gateway padrão aceita, para os
    botões de pagamento. Vazio sem gateway padrão."""
    provedor = provedor_padrao()
    if not provedor:
        return []
    meios = classe_gateway(provedor).capacidades.meios
    return [meio for meio in MEIOS_DO_CHECKOUT if meio in meios]
