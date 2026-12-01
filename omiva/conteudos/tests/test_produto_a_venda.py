"""Só é vendido o que está à venda (issue #198): módulo ativo e arquivo
avulso, sempre com preço maior que zero."""

from __future__ import annotations

from decimal import Decimal

import pytest

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Modulo
from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import ModuloFactory

pytestmark = pytest.mark.django_db

PRECO = Decimal("100.00")

A_VENDA = [
    lambda: ModuloFactory(preco=PRECO),
    lambda: ArquivoFactory(preco=PRECO, disponivel_avulso=True),
]

FORA_DE_VENDA = [
    lambda: ModuloFactory(preco=PRECO, ativo=False),
    lambda: ModuloFactory(preco=Decimal("0.00")),
    lambda: ArquivoFactory(preco=PRECO, disponivel_avulso=False),
    lambda: ArquivoFactory(preco=Decimal("0.00"), disponivel_avulso=True),
]
IDS_FORA_DE_VENDA = [
    "modulo_inativo",
    "modulo_preco_zero",
    "arquivo_nao_avulso",
    "arquivo_preco_zero",
]


class TestProdutoAVenda:
    @pytest.mark.parametrize("fabricar", A_VENDA, ids=["modulo", "arquivo"])
    def test_produto_a_venda(self, fabricar):
        produto = fabricar()

        assert produto.a_venda
        assert list(type(produto).objects.a_venda()) == [produto]

    @pytest.mark.parametrize("fabricar", FORA_DE_VENDA, ids=IDS_FORA_DE_VENDA)
    def test_produto_fora_de_venda(self, fabricar):
        produto = fabricar()

        assert not produto.a_venda
        assert not type(produto).objects.a_venda().exists()

    def test_modulo_existente_continua_ativo_por_padrao(self):
        assert Modulo().ativo is True
        assert Arquivo().disponivel_avulso is False
