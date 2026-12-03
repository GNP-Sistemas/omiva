from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import ListView
from django.views.generic import TemplateView
from django_ratelimit.decorators import ratelimit

from omiva.conteudos.models import Produto

# Corta o termo da busca: ninguém digita mais que isso e um termo enorme só
# pesa na consulta.
TAMANHO_MAXIMO_BUSCA = 100
MINIMO_CARACTERES_SUGESTAO = 2
LIMITE_SUGESTOES = 8
LIMITE_VITRINE_HOME = 12


def _termo_busca(request):
    return request.GET.get("q", "").strip()[:TAMANHO_MAXIMO_BUSCA]


def _produtos_a_venda(termo, *, so_nome=False):
    """Produtos que o público pode ver e comprar, filtrados pelo `termo`.
    Partir de `a_venda()` é o que impede a busca de expor rascunho, produto
    suspenso, sem preço ou de produtor inativo."""
    return (
        Produto.objects.a_venda()
        .select_related("produtor__usuario")
        .buscar(termo, so_nome=so_nome)
    )


def _vitrine(produtos):
    """Os primeiros `LIMITE_VITRINE_HOME` produtos de uma seção da home, em
    ordem alfabética; o resto fica no "Ver todos" do catálogo."""
    return produtos[:LIMITE_VITRINE_HOME]


class HomePageView(TemplateView):
    template_name = "paginas/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        produtos = _produtos_a_venda("")
        context.update(
            {
                "titulo": "Página Inicial",
                "produtos_em_alta": _vitrine(produtos.filter(em_alta=True)),
                "ebooks": _vitrine(produtos.filter(tipo=Produto.Tipo.EBOOK)),
            }
        )
        return context


class CatalogoView(ListView):
    """Catálogo público: busca (?q=) e filtro por tipo (?tipo=) sobre os
    produtos à venda. Sem ?tipo= (ou com um valor desconhecido) lista todos.
    """

    template_name = "paginas/catalogo.html"
    context_object_name = "produtos"
    paginate_by = 12

    def get_queryset(self):
        self.termo = _termo_busca(self.request)
        self.tipo = self.request.GET.get("tipo")
        produtos = _produtos_a_venda(self.termo)
        if self.tipo in Produto.Tipo.values:
            return produtos.filter(tipo=self.tipo)
        self.tipo = None
        return produtos

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "titulo": _("Catálogo"),
                "termo": self.termo,
                "tipo": self.tipo,
                "tipos": [
                    (None, _("Tudo")),
                    (Produto.Tipo.CURSO, _("Cursos")),
                    (Produto.Tipo.EBOOK, _("E-books")),
                ],
            }
        )
        return context


@method_decorator(
    ratelimit(key="ip", rate="60/m", method="GET", block=True), name="get"
)
class CatalogoSugestoesView(View):
    """Sugestões da caixa de busca, em JSON.

    A página é pública e cada tecla vira uma requisição: o termo precisa de
    `MINIMO_CARACTERES_SUGESTAO` caracteres, a busca olha só o nome e a
    resposta traz no máximo `LIMITE_SUGESTOES` itens.
    """

    def get(self, request, *args, **kwargs):
        termo = _termo_busca(request)
        if len(termo) < MINIMO_CARACTERES_SUGESTAO:
            return JsonResponse({"sugestoes": []})
        produtos = _produtos_a_venda(termo, so_nome=True)[:LIMITE_SUGESTOES]
        return JsonResponse(
            {
                "sugestoes": [
                    {
                        "tipo": produto.tipo,
                        "tipo_rotulo": produto.get_tipo_display(),
                        "nome": produto.nome,
                        "url": produto.get_absolute_url(),
                        "preco": "R$ " + number_format(produto.preco, decimal_pos=2),
                    }
                    for produto in produtos
                ]
            }
        )
