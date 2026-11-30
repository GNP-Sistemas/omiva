from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.urls import reverse_lazy
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import UpdateView

from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.core.mixins import MensagemSucessoMixin
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.services import sincronizar_cobrancas_do_pedido
from omiva.vendas.forms import CupomForm
from omiva.vendas.mixins import PedidoDoUsuarioMixin
from omiva.vendas.models import Cupom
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
        return context


class CupomListarAdminView(PermissionRequiredMixin, ListView):
    model = Cupom
    template_name = "vendas/cupom_listar_admin.html"
    context_object_name = "cupons"
    permission_required = ["vendas.view_cupom"]


class CupomCriarView(
    PermissionRequiredMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, CreateView
):
    model = Cupom
    template_name = "vendas/cupom_form.html"
    form_class = CupomForm
    success_url = reverse_lazy("vendas:cupom_listar_admin")
    permission_required = ["vendas.add_cupom"]
    success_message = 'Cupom "%(objeto)s" criado com sucesso.'


class CupomAtualizarView(
    PermissionRequiredMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, UpdateView
):
    model = Cupom
    template_name = "vendas/cupom_form.html"
    form_class = CupomForm
    success_url = reverse_lazy("vendas:cupom_listar_admin")
    permission_required = ["vendas.change_cupom"]
    success_message = 'Cupom "%(objeto)s" atualizado com sucesso.'


class CupomExcluirView(PermissionRequiredMixin, MensagemSucessoMixin, DeleteView):
    model = Cupom
    template_name = "vendas/cupom_excluir.html"
    success_url = reverse_lazy("vendas:cupom_listar_admin")
    permission_required = ["vendas.delete_cupom"]
    success_message = 'Cupom "%(objeto)s" excluído com sucesso.'
