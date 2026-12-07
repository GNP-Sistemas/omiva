from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.db.models import Exists
from django.db.models import OuterRef
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import DetailView
from django.views.generic import ListView
from django_ratelimit.decorators import ratelimit

from omiva.pagamentos.gateways import classe_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.pagamentos.gateways.base import MEIOS_DO_CHECKOUT
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import Reembolso
from omiva.pagamentos.services import pagamento_aprovado
from omiva.pagamentos.services import pagamentos_reembolsaveis
from omiva.pagamentos.services import pode_pedir_reembolso
from omiva.pagamentos.services import sincronizar_cobrancas_do_pedido
from omiva.vendas.acesso import lembrar_pedido
from omiva.vendas.acesso import pedido_do_link
from omiva.vendas.acesso import pedidos_visiveis
from omiva.vendas.models import Pedido


class PedidoUsuarioListarView(LoginRequiredMixin, ListView):
    model = Pedido
    template_name = "vendas/pedido_usuario_listar.html"
    context_object_name = "pedidos"

    def get_queryset(self):
        reembolsavel = pagamentos_reembolsaveis().filter(pedido=OuterRef("pk"))
        return (
            Pedido.objects.filter(usuario=self.request.user)
            .annotate(reembolsavel=Exists(reembolsavel))
            .order_by("-data_criacao")
        )


class PedidoDetalharView(DetailView):
    """Página do pedido: da conta logada, guardado na sessão (compra sem
    conta, vendas.acesso) ou, para o suporte, qualquer um. Sem acesso, quem
    não está logado vai para o login."""

    model = Pedido
    template_name = "vendas/pedido_detalhar.html"
    context_object_name = "pedido"

    def get_queryset(self):
        return pedidos_visiveis(self.request, super().get_queryset())

    def get(self, request, *args, **kwargs):
        if (
            not request.user.is_authenticated
            and not self.get_queryset().filter(pk=kwargs["pk"]).exists()
        ):
            return redirect_to_login(request.get_full_path())
        return super().get(request, *args, **kwargs)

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
        context["pagamento_aprovado"] = pagamento_aprovado(self.object)
        context["pode_pedir_reembolso"] = pode_pedir_reembolso(
            self.object, self.request.user
        )
        context["em_garantia"] = (
            pagamentos_reembolsaveis().filter(pedido=self.object).exists()
        )
        context["reembolso"] = (
            Reembolso.objects.filter(pagamento__pedido=self.object)
            .select_related("pagamento")
            .order_by("-pk")
            .first()
        )
        return context


@method_decorator(
    ratelimit(key="ip", rate="30/m", method="GET", block=True), name="get"
)
class PedidoAcessarView(View):
    """Link do e-mail "pedido recebido": põe o pedido na sessão (vendas.acesso)
    e abre a página dele, sem login. Vale pelo prazo de pagamento."""

    def get(self, request, *args, **kwargs):
        pedido = pedido_do_link(kwargs["token"])
        if pedido is None:
            messages.error(
                request,
                "Este link do pedido venceu. Entre na sua conta para ver os seus "
                "pedidos.",
            )
            return redirect("account_login")
        lembrar_pedido(request, pedido)
        return redirect("vendas:pedido_detalhar", pk=pedido.pk)


def _meios_de_pagamento():
    """Meios que o checkout oferece e o gateway padrão aceita, para os
    botões de pagamento. Vazio sem gateway padrão."""
    provedor = provedor_padrao()
    if not provedor:
        return []
    meios = classe_gateway(provedor).capacidades.meios
    return [meio for meio in MEIOS_DO_CHECKOUT if meio in meios]
