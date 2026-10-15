"""Criar pedido pelo admin com itens dinâmicos, um produto por linha (#259)."""

from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.forms import ProdutoChoiceField
from gnp_lms.vendas.forms import carregar_produtos
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

pytestmark = pytest.mark.django_db

URL = reverse("vendas:pedido_admin_criar")


@pytest.fixture
def admin_client(client):
    client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))
    return client


@pytest.fixture
def usuario():
    return UsuarioFactory()


def _valor(produto):
    return f"{produto.tipo_produto}:{produto.pk}"


def _dados(usuario, *produtos, pular_pagamento=False):
    """POST da tela; cada item de `produtos` é um produto ou um valor cru."""
    dados = {
        "usuario": usuario.pk,
        "itens-TOTAL_FORMS": str(len(produtos)),
        "itens-INITIAL_FORMS": "0",
        "itens-MIN_NUM_FORMS": "0",
        "itens-MAX_NUM_FORMS": "1000",
    }
    for indice, produto in enumerate(produtos):
        valor = produto if isinstance(produto, str) else _valor(produto)
        dados[f"itens-{indice}-produto"] = valor
    if pular_pagamento:
        dados["pular_pagamento"] = "on"
    return dados


def _mensagens(response):
    return [str(m) for m in response.context["messages"]]


class TestTela:
    def test_abre_com_uma_linha_e_o_js_do_formset(self, admin_client):
        response = admin_client.get(URL)

        formset = response.context["formset"]
        assert formset.prefix == "itens"
        assert len(formset.forms) == 1
        campos = formset.forms[0].fields
        assert "produto" in campos
        assert not {"modulo", "arquivo", "pacote"} & set(campos)
        conteudo = response.content.decode()
        assert "data-itens-adicionar" in conteudo
        assert "data-itens-remover" in conteudo
        assert "data-itens-total" in conteudo
        assert "vendas/js/itens_formset.js" in conteudo

    def test_select_agrupa_por_tipo_e_ordena_por_nome(self, admin_client):
        ModuloFactory(nome="Zeta", preco=10)
        ModuloFactory(nome="Alfa", preco=10)
        ArquivoFactory(nome="Planilha", preco=10, disponivel_avulso=True)
        PacoteFactory(nome="Combo", preco=10)

        response = admin_client.get(URL)

        campo = response.context["formset"].forms[0].fields["produto"]
        grupos = [
            (rotulo, [nome for _, nome in opcoes])
            for rotulo, opcoes in campo.choices[1:]
        ]
        assert grupos == [
            ("Módulos", ["Alfa", "Zeta"]),
            ("Arquivos", ["Planilha"]),
            ("Pacotes", ["Combo"]),
        ]
        conteudo = response.content.decode()
        assert '<optgroup label="Módulos">' in conteudo

    def test_lista_produto_fora_de_venda_marcado(self, admin_client):
        ModuloFactory(nome="Inativo", preco=10, ativo=False)
        PacoteFactory(nome="Sem preço", preco=0)

        conteudo = admin_client.get(URL).content.decode()

        assert "Inativo (fora de venda)" in conteudo
        assert "Sem preço (fora de venda)" in conteudo

    def test_opcao_traz_o_preco_promocional_para_a_previa(self, admin_client):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = Promocao.objects.create(nome="P", tipo="percentual", valor=10)
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)

        conteudo = admin_client.get(URL).content.decode()

        assert f'value="{_valor(modulo)}" data-preco="90.00"' in conteudo


class TestCriacao:
    def test_cria_com_um_item(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        response = admin_client.post(URL, _dados(usuario, modulo))

        pedido = Pedido.objects.get()
        assert response.status_code == HTTPStatus.FOUND
        assert pedido.usuario == usuario
        item = pedido.itens.get()
        assert (item.modulo, item.arquivo, item.pacote) == (modulo, None, None)
        assert item.preco == Decimal("100.00")
        assert pedido.preco == Decimal("100.00")

    def test_cria_com_varios_itens_de_tipos_diferentes(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        arquivo = ArquivoFactory(preco=Decimal("20.00"))
        pacote = PacoteFactory(preco=Decimal("150.00"))

        admin_client.post(URL, _dados(usuario, modulo, arquivo, pacote))

        pedido = Pedido.objects.get()
        assert {item.produto for item in pedido.itens.all()} == {
            modulo,
            arquivo,
            pacote,
        }
        assert pedido.preco == Decimal("270.00")

    def test_linhas_vazias_sao_ignoradas(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))

        admin_client.post(URL, _dados(usuario, "", modulo, ""))

        assert Pedido.objects.get().itens.get().modulo == modulo

    def test_promocao_vigente_vira_desconto_do_item(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = Promocao.objects.create(nome="P", tipo="percentual", valor=10)
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)

        admin_client.post(URL, _dados(usuario, modulo))

        pedido = Pedido.objects.get()
        item = pedido.itens.get()
        assert item.preco == Decimal("100.00")
        desconto = item.descontos.get()
        assert desconto.promocao == promocao
        assert desconto.valor == Decimal("10.00")
        assert pedido.preco == Decimal("90.00")

    def test_promocao_inativa_nao_entra(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        promocao = Promocao.objects.create(
            nome="P", tipo="percentual", valor=10, ativo=False
        )
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)

        admin_client.post(URL, _dados(usuario, modulo))

        pedido = Pedido.objects.get()
        assert not pedido.itens.get().descontos.exists()
        assert pedido.preco == Decimal("100.00")

    def test_cortesia_de_produto_fora_de_venda_com_pular_pagamento(
        self, admin_client, usuario
    ):
        modulo = ModuloFactory(preco=Decimal("0.00"), ativo=False)

        response = admin_client.post(URL, _dados(usuario, modulo, pular_pagamento=True))

        assert response.status_code == HTTPStatus.FOUND
        pedido = Pedido.objects.get()
        assert pedido.preco == Decimal("0.00")
        assert pedido.pagamentos.get().status == Pagamento.Status.APROVADO


class TestRecusa:
    def _assert_recusado(self, response):
        assert response.status_code == HTTPStatus.OK
        assert not Pedido.objects.exists()

    def test_produto_repetido_tem_erro_na_linha_repetida(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        arquivo = ArquivoFactory(preco=Decimal("20.00"))

        response = admin_client.post(URL, _dados(usuario, modulo, arquivo, modulo))

        self._assert_recusado(response)
        formset = response.context["formset"]
        assert not formset.forms[0].errors
        assert not formset.forms[1].errors
        assert formset.forms[2].errors["produto"] == [
            "Este produto já está em outra linha."
        ]

    @pytest.mark.parametrize(
        "valor", ["modulo:999999", "pacote:abc", "curso:1", "modulo", "1"]
    )
    def test_valor_invalido_ou_inexistente(self, admin_client, usuario, valor):
        response = admin_client.post(URL, _dados(usuario, valor))

        self._assert_recusado(response)
        assert response.context["formset"].forms[0].errors["produto"]

    def test_erro_mantem_as_linhas_preenchidas(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("100.00"))
        pacote = PacoteFactory(preco=Decimal("150.00"))

        response = admin_client.post(URL, _dados(usuario, modulo, pacote, "x"))

        self._assert_recusado(response)
        forms = response.context["formset"].forms
        assert [form["produto"].value() for form in forms] == [
            _valor(modulo),
            _valor(pacote),
            "x",
        ]
        conteudo = response.content.decode()
        assert f'value="{_valor(pacote)}" selected' in conteudo

    @pytest.mark.parametrize("produtos", [(), ("",)])
    def test_nenhum_item(self, admin_client, usuario, produtos):
        response = admin_client.post(URL, _dados(usuario, *produtos))

        self._assert_recusado(response)
        assert _mensagens(response) == ["Adicione ao menos um item ao pedido."]

    def test_abaixo_do_minimo_sem_pular_pagamento(self, admin_client, usuario):
        modulo = ModuloFactory(preco=Decimal("0.00"), ativo=False)

        response = admin_client.post(URL, _dados(usuario, modulo))

        self._assert_recusado(response)
        assert _mensagens(response) == [
            "O valor mínimo de um pedido a pagar é R$ 0,50. Para uma cortesia, "
            'marque "pular pagamento".'
        ]

    def test_consultas_nao_crescem_com_o_numero_de_linhas(self, admin_client, usuario):
        produtos = [ModuloFactory(preco=10) for _ in range(5)]

        def consultas(*linhas):
            with CaptureQueriesContext(connection) as contexto:
                admin_client.post(URL, _dados(usuario, *linhas, "x"))
            return len(contexto)

        consultas(produtos[0])  # aquece sessão e caches da requisição
        assert consultas(produtos[0]) == consultas(*produtos)


class TestProdutoChoiceField:
    def test_devolve_a_instancia_do_produto(self):
        arquivo = ArquivoFactory()
        campo = ProdutoChoiceField()
        campo.definir_produtos(carregar_produtos())

        assert campo.clean(_valor(arquivo)) == arquivo

    def test_vazio_nao_obrigatorio_devolve_none(self):
        campo = ProdutoChoiceField(required=False)
        campo.definir_produtos(carregar_produtos())

        assert campo.clean("") is None
