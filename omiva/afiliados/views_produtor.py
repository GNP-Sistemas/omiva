"""Aba "Afiliados" do produto, na área do produtor (#10): configuração da
afiliação e as decisões sobre os afiliados. Tudo filtrado pelo produtor
logado: o produto ou a afiliação de outro produtor dá 404."""

from django.contrib import messages
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.views import View
from django.views.generic import UpdateView

from omiva.afiliados import services
from omiva.afiliados.forms import ConfiguracaoAfiliacaoForm
from omiva.afiliados.models import Afiliacao
from omiva.core.mixins import MensagemFormInvalidoMixin
from omiva.core.mixins import MensagemSucessoMixin
from omiva.usuarios.mixins import ProdutorRequeridoMixin


class ProdutoAfiliadosView(
    ProdutorRequeridoMixin,
    MensagemSucessoMixin,
    MensagemFormInvalidoMixin,
    UpdateView,
):
    form_class = ConfiguracaoAfiliacaoForm
    template_name = "afiliados/produtor/produto_afiliados.html"
    context_object_name = "produto"
    success_message = 'Afiliação de "%(objeto)s" atualizada.'

    def get_queryset(self):
        return self.produtor.produtos.all()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        afiliacoes = list(services.afiliacoes_do_produto(self.object))
        context["pendentes"] = [
            a for a in afiliacoes if a.status == Afiliacao.Status.PENDENTE
        ]
        context["aprovadas"] = [
            a for a in afiliacoes if a.status == Afiliacao.Status.APROVADA
        ]
        context["encerradas"] = [
            a
            for a in afiliacoes
            if a.status in (Afiliacao.Status.RECUSADA, Afiliacao.Status.REVOGADA)
        ]
        context["comissao_estimada"] = services.comissao_estimada(self.object)
        context.update(_ACOES)
        return context

    def get_success_url(self):
        return reverse("produtor_afiliados:produto", kwargs={"pk": self.object.pk})


def _acao(rota, rotulo, classe):
    return {"rota": f"produtor_afiliados:{rota}", "rotulo": rotulo, "classe": classe}


_APROVAR = _acao("aprovar", "Aprovar", "btn-outline-success")
_ACOES = {
    "acoes_pendentes": [_APROVAR, _acao("recusar", "Recusar", "btn-outline-danger")],
    "acoes_aprovadas": [_acao("revogar", "Revogar", "btn-outline-danger")],
    "acoes_encerradas": [_APROVAR],
}

_MENSAGENS = {
    Afiliacao.Status.APROVADA: "Afiliação de {afiliado} aprovada.",
    Afiliacao.Status.RECUSADA: "Pedido de {afiliado} recusado.",
    Afiliacao.Status.REVOGADA: (
        "Afiliação de {afiliado} revogada. As vendas já fechadas continuam dele."
    ),
}


class AfiliacaoDecidirView(ProdutorRequeridoMixin, View):
    """Aprova, recusa ou revoga (`status`) uma afiliação a um produto do
    produtor."""

    status = None

    def post(self, request, pk):
        afiliacao = get_object_or_404(
            Afiliacao.objects.select_related("usuario"),
            pk=pk,
            produto__produtor=self.produtor,
        )
        try:
            services.decidir(afiliacao, self.status)
        except services.AfiliacaoNaoPermitida as erro:
            messages.error(request, str(erro))
        else:
            nome = afiliacao.usuario.nome_completo or afiliacao.usuario.email
            messages.success(request, _MENSAGENS[self.status].format(afiliado=nome))
        return redirect("produtor_afiliados:produto", pk=afiliacao.produto_id)
