"""Telas do afiliado (#10): o link de divulgação, a vitrine de afiliação, o
pedido de afiliação, "Minhas afiliações" e o painel com cliques, vendas e
comissões (#11)."""

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import ListView
from django_ratelimit.core import is_ratelimited
from django_ratelimit.decorators import ratelimit

from omiva.afiliados import services
from omiva.afiliados.models import Afiliacao
from omiva.conteudos.models import Produto
from omiva.financeiro import paineis
from omiva.financeiro.views_paineis import PeriodoMixin
from omiva.financeiro.views_paineis import dados_do_grafico
from omiva.pagamentos.gateways import Papel

# Cliques contados por IP: acima disso o visitante segue para a página, só o
# clique deixa de contar (decisão 10).
LIMITE_CLIQUES = "30/m"


class LinkView(View):
    """`/a/<codigo>/`: conta o clique, grava o cookie do produto e leva à
    página de vendas. Uma afiliação que não atribui mais (pendente,
    recusada, revogada, produto fora de venda) só redireciona."""

    def get(self, request, codigo):
        afiliacao = (
            Afiliacao.objects.select_related("usuario", "produto__produtor__usuario")
            .filter(codigo=codigo)
            .first()
        )
        if afiliacao is None:
            raise Http404
        response = HttpResponseRedirect(services.destino_do_link(afiliacao))
        if services.afiliacao_que_atribui(afiliacao):
            limitado = is_ratelimited(
                request,
                group="afiliados.link",
                key="ip",
                rate=LIMITE_CLIQUES,
                increment=True,
            )
            services.registrar_clique(afiliacao, contar=not limitado)
            services.gravar_cookie(response, request, afiliacao)
        return response


class VitrineView(LoginRequiredMixin, ListView):
    """Produtos de outros produtores que aceitam afiliados, com a comissão
    em % e a estimativa em reais de uma venda à vista."""

    template_name = "afiliados/vitrine.html"
    context_object_name = "produtos"
    paginate_by = 24

    def get_queryset(self):
        self.termo = self.request.GET.get("q", "").strip()
        return services.vitrine(self.request.user, self.termo)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for produto in context["produtos"]:
            produto.comissao_estimada = services.comissao_estimada(produto)
        context["termo"] = self.termo
        return context


class PainelView(LoginRequiredMixin, PeriodoMixin, ListView):
    """Cliques, vendas e comissões do período, por produto e por dia, e o
    saldo de afiliado pelo livro-razão. Sem dados do comprador (decisão 9
    da #11)."""

    template_name = "afiliados/painel.html"
    context_object_name = "comissoes"
    paginate_by = 50

    def get_queryset(self):
        return paineis.comissoes_do_afiliado(self.request.user, self.periodo)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        resumo = paineis.resumo_do_afiliado(self.request.user, self.periodo)
        context.update(
            {
                "resumo": resumo,
                "saldo": paineis.saldo_do_papel(self.request.user, Papel.AFILIADO),
                "grafico": dados_do_grafico(
                    resumo.dias,
                    [
                        {
                            "rotulo": "Cliques",
                            "valores": [dia.cliques for dia in resumo.dias],
                            "tipo": "bar",
                            "eixo": "y",
                        },
                        {
                            "rotulo": "Vendas",
                            "valores": [dia.vendas for dia in resumo.dias],
                            "tipo": "line",
                            "eixo": "y",
                        },
                    ],
                ),
            }
        )
        return context


class MinhasAfiliacoesView(LoginRequiredMixin, ListView):
    template_name = "afiliados/minhas.html"
    context_object_name = "afiliacoes"
    paginate_by = 50

    def get_queryset(self):
        return services.afiliacoes_do_usuario(self.request.user)


@method_decorator(
    ratelimit(key="user", rate="10/m", method="POST", block=True), name="post"
)
class AfiliarView(LoginRequiredMixin, View):
    """Pedido de afiliação a um produto da vitrine."""

    def post(self, request, pk):
        produto = get_object_or_404(
            Produto.objects.select_related("produtor__usuario"), pk=pk
        )
        try:
            afiliacao = services.solicitar_afiliacao(request.user, produto)
        except services.SemDadosDeRecebimento as erro:
            messages.info(request, str(erro))
            destino = reverse("meu_perfil_recebimento")
            return redirect(
                f"{destino}?{urlencode({'next': reverse('afiliados:vitrine')})}"
            )
        except services.AfiliacaoNaoPermitida as erro:
            messages.error(request, str(erro))
            return redirect("afiliados:vitrine")
        if afiliacao.aprovada:
            messages.success(
                request,
                f'Você é afiliado de "{produto.nome}". Copie seu link abaixo.',
            )
        else:
            messages.success(
                request,
                f'Pedido de afiliação a "{produto.nome}" enviado ao produtor.',
            )
        return redirect("afiliados:minhas")
