from itertools import chain

from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import ListView
from django.views.generic import TemplateView
from django_ratelimit.decorators import ratelimit

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Pacote

# Corta o termo da busca: ninguém digita mais que isso e um termo enorme só
# pesa na consulta.
TAMANHO_MAXIMO_BUSCA = 100
MINIMO_CARACTERES_SUGESTAO = 2
LIMITE_SUGESTOES = 8
LIMITE_VITRINE_HOME = 12

# Valor do ?tipo= do catálogo -> model. A chave é o `tipo_produto` do model.
TIPOS_CATALOGO = {model._meta.model_name: model for model in (Modulo, Arquivo, Pacote)}
ROTULOS_TIPO = {
    Modulo._meta.model_name: _("Módulo"),
    Arquivo._meta.model_name: _("Arquivo"),
    Pacote._meta.model_name: _("Pacote"),
}


def _termo_busca(request):
    return request.GET.get("q", "").strip()[:TAMANHO_MAXIMO_BUSCA]


def _produtos_a_venda(model, termo, *, so_nome=False):
    """Produtos do `model` que o público pode ver e comprar, filtrados pelo
    `termo`. Partir de `a_venda()` é o que impede a busca de expor produto
    inativo, sem preço ou arquivo que não é vendido avulso (issue #198)."""
    return model.objects.a_venda().buscar(termo, so_nome=so_nome).com_promocao()


def _ordem_catalogo(produto):
    return (produto.relevancia, produto.ordem_nome)


def _vitrine(produtos):
    """Os primeiros `LIMITE_VITRINE_HOME` produtos de uma seção da home, em
    ordem alfabética; o resto fica no "Ver todos" do catálogo (issue #247)."""
    return produtos.buscar("").com_promocao()[:LIMITE_VITRINE_HOME]


class HomePageView(TemplateView):
    template_name = "paginas/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        agora = timezone.now()
        promocao_vigente = (
            Q(vendas_promocaoitem_modulo__promocao__ativo=True)
            & (
                Q(vendas_promocaoitem_modulo__promocao__data_inicio__isnull=True)
                | Q(vendas_promocaoitem_modulo__promocao__data_inicio__lte=agora)
            )
            & (
                Q(vendas_promocaoitem_modulo__promocao__data_fim__isnull=True)
                | Q(vendas_promocaoitem_modulo__promocao__data_fim__gte=agora)
            )
        )
        context.update(
            {
                "titulo": "Página Inicial",
                "modulos_em_alta": _vitrine(
                    Modulo.objects.a_venda().filter(em_alta=True)
                ),
                "modulos_em_promocao": _vitrine(
                    Modulo.objects.a_venda().filter(promocao_vigente).distinct()
                ),
                "arquivos_disponiveis": _vitrine(Arquivo.objects.a_venda()),
                "pacotes_disponiveis": _vitrine(
                    Pacote.objects.a_venda().prefetch_related("modulos", "arquivos")
                ),
            }
        )
        return context


class CatalogoView(ListView):
    """Catálogo público: busca (?q=) e filtro por tipo (?tipo=) sobre os
    módulos, arquivos e pacotes à venda (issue #246).

    Sem ?tipo= (ou com um valor desconhecido) lista os três tipos juntos,
    intercalados pela mesma ordem de `ProdutoQuerySet.buscar`.
    """

    template_name = "paginas/catalogo.html"
    context_object_name = "produtos"
    paginate_by = 12

    def _produtos(self, model):
        produtos = _produtos_a_venda(model, self.termo)
        if model is Pacote:
            # O card do pacote lista o que vem nele.
            produtos = produtos.prefetch_related("modulos", "arquivos")
        return produtos

    def get_queryset(self):
        self.termo = _termo_busca(self.request)
        self.tipo = self.request.GET.get("tipo")
        if self.tipo in TIPOS_CATALOGO:
            return self._produtos(TIPOS_CATALOGO[self.tipo])
        self.tipo = None
        # O paginador aceita lista: os três tipos são juntados e ordenados aqui
        # porque um UNION entre models diferentes perderia o prefetch.
        return sorted(
            chain.from_iterable(
                self._produtos(model) for model in TIPOS_CATALOGO.values()
            ),
            key=_ordem_catalogo,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "titulo": _("Catálogo"),
                "termo": self.termo,
                "tipo": self.tipo,
                "tipos": [
                    (None, _("Tudo")),
                    (Modulo._meta.model_name, _("Módulos")),
                    (Arquivo._meta.model_name, _("Arquivos")),
                    (Pacote._meta.model_name, _("Pacotes")),
                ],
            }
        )
        return context


@method_decorator(
    ratelimit(key="ip", rate="60/m", method="GET", block=True), name="get"
)
class CatalogoSugestoesView(View):
    """Sugestões da caixa de busca, em JSON (issue #246).

    A página é pública e cada tecla vira uma requisição: o termo precisa de
    `MINIMO_CARACTERES_SUGESTAO` caracteres, a busca olha só o nome e a
    resposta traz no máximo `LIMITE_SUGESTOES` itens.
    """

    def get(self, request, *args, **kwargs):
        termo = _termo_busca(request)
        if len(termo) < MINIMO_CARACTERES_SUGESTAO:
            return JsonResponse({"sugestoes": []})
        produtos = sorted(
            chain.from_iterable(
                _produtos_a_venda(model, termo, so_nome=True)[:LIMITE_SUGESTOES]
                for model in TIPOS_CATALOGO.values()
            ),
            key=_ordem_catalogo,
        )[:LIMITE_SUGESTOES]
        return JsonResponse(
            {
                "sugestoes": [
                    {
                        "tipo": produto.tipo_produto,
                        "tipo_rotulo": str(ROTULOS_TIPO[produto.tipo_produto]),
                        "nome": produto.nome,
                        "url": produto.get_absolute_url(),
                        "preco": "R$ "
                        + number_format(produto.preco_promocional, decimal_pos=2),
                    }
                    for produto in produtos
                ]
            }
        )
