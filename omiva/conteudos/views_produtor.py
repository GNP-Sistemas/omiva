"""Área do produtor (/produtor/, issue #5): produtos, módulos, aulas,
arquivos e o upload em partes.

Tudo é filtrado pelo produtor logado (ProdutorRequeridoMixin): o produto,
módulo, aula ou arquivo de outro produtor dá 404.
"""

from django.urls import reverse
from django.views.generic import ListView

from omiva.usuarios.mixins import ProdutorRequeridoMixin


def _url_produto(produto):
    return reverse("produtor:produto", kwargs={"pk": produto.pk})


# Produtos


class ProdutoListarView(ProdutorRequeridoMixin, ListView):
    template_name = "conteudos/produtor/produto_listar.html"
    context_object_name = "produtos"

    def get_queryset(self):
        return self.produtor.produtos.order_by("-data_atualizacao", "-pk")
