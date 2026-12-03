"""Cupons do produtor, na área do produtor (/produtor/cupons/, issue #5)."""

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import ListView
from django.views.generic import UpdateView

from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.core.mixins import MensagemSucessoMixin
from omiva.usuarios.mixins import ProdutorRequeridoMixin
from omiva.vendas.forms import CupomForm
from omiva.vendas.models import Cupom


class CupomDoProdutorMixin(ProdutorRequeridoMixin):
    """Só os cupons do produtor logado; o de outro dá 404."""

    success_url = reverse_lazy("produtor_cupons:cupons")

    def get_queryset(self):
        return Cupom.objects.filter(produtor=self.produtor)


class _CupomFormMixin(MensagemSucessoMixin, MensagemFormInvalidoMixin):
    form_class = CupomForm
    template_name = "vendas/produtor/cupom_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["produtor"] = self.produtor
        return kwargs


class CupomListarView(CupomDoProdutorMixin, ListView):
    template_name = "vendas/produtor/cupom_listar.html"
    context_object_name = "cupons"

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .prefetch_related("produtos")
            .order_by("-data_criacao")
        )


class CupomCriarView(CupomDoProdutorMixin, _CupomFormMixin, CreateView):
    model = Cupom
    success_message = 'Cupom "%(objeto)s" criado.'


class CupomEditarView(CupomDoProdutorMixin, _CupomFormMixin, UpdateView):
    success_message = 'Cupom "%(objeto)s" atualizado.'


class CupomExcluirView(CupomDoProdutorMixin, MensagemSucessoMixin, DeleteView):
    """Cupom já usado num pedido não é apagado (o desconto do pedido o
    referencia): a tela orienta a desativar."""

    template_name = "vendas/produtor/cupom_excluir.html"
    success_message = 'Cupom "%(objeto)s" excluído.'

    def form_valid(self, form):
        if self.object.pedido_descontos.exists():
            messages.error(
                self.request,
                "Este cupom já foi usado em pedidos e não pode ser excluído. "
                "Desative-o para que não seja mais aceito.",
            )
            return redirect(self.success_url)
        return super().form_valid(form)
