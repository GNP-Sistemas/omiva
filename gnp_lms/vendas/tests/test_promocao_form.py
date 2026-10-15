from __future__ import annotations

from http import HTTPStatus

import pytest
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client):
    client.force_login(UsuarioFactory(is_superuser=True, is_staff=True))
    return client


def _dados(*linhas, iniciais=0):
    """POST do formulário de promoção; cada linha é um dict com os campos de
    um PromocaoItemForm (produto, id, DELETE)."""
    dados = {
        "nome": "Black Friday",
        "tipo": "percentual",
        "valor": "10.00",
        "ativo": "on",
        "itens-TOTAL_FORMS": str(len(linhas)),
        "itens-INITIAL_FORMS": str(iniciais),
        "itens-MIN_NUM_FORMS": "0",
        "itens-MAX_NUM_FORMS": "1000",
    }
    for indice, linha in enumerate(linhas):
        for campo, valor in linha.items():
            dados[f"itens-{indice}-{campo}"] = valor
    return dados


def _valor(produto):
    return f"{produto.tipo_produto}:{produto.pk}"


def _produtos(promocao):
    return {item.produto for item in promocao.promocao_itens.all()}


class TestPromocaoProdutos:
    def test_cria_promocao_vinculando_modulo_arquivo_e_pacote(self, admin_client):
        modulo = ModuloFactory()
        arquivo = ArquivoFactory()
        pacote = PacoteFactory()

        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados(
                {"produto": _valor(modulo)},
                {"produto": _valor(arquivo)},
                {"produto": _valor(pacote)},
            ),
        )

        assert response.status_code == HTTPStatus.FOUND
        promocao = Promocao.objects.get(nome="Black Friday")
        assert _produtos(promocao) == {modulo, arquivo, pacote}

    def test_cria_promocao_sem_produtos(self, admin_client):
        response = admin_client.post(reverse("vendas:promocao_criar"), _dados({}))

        assert response.status_code == HTTPStatus.FOUND
        assert Promocao.objects.filter(nome="Black Friday").exists()
        assert not PromocaoItem.objects.exists()

    def test_tela_de_criacao_tem_formset_de_produtos(self, admin_client):
        response = admin_client.get(reverse("vendas:promocao_criar"))

        formset = response.context["formset"]
        assert formset.prefix == "itens"
        assert len(formset.forms) == 1
        conteudo = response.content.decode()
        assert "data-itens-adicionar" in conteudo
        assert "vendas/js/itens_formset.js" in conteudo
        assert "- Selecione uma opção -" in conteudo
        assert "Select an option" not in conteudo

    def test_edicao_mostra_produtos_vinculados(self, admin_client):
        modulo = ModuloFactory()
        pacote = PacoteFactory()
        promocao = Promocao.objects.create(nome="P", tipo="fixo", valor=5)
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)
        PromocaoItem.objects.create(promocao=promocao, pacote=pacote)

        response = admin_client.get(
            reverse("vendas:promocao_atualizar", kwargs={"pk": promocao.pk})
        )

        formset = response.context["formset"]
        assert {form.instance.produto for form in formset.initial_forms} == {
            modulo,
            pacote,
        }

    def test_edicao_adiciona_e_remove_produtos(self, admin_client):
        mantido = ModuloFactory()
        removido = ModuloFactory()
        arquivo_novo = ArquivoFactory()
        promocao = Promocao.objects.create(nome="P", tipo="fixo", valor=5)
        item_mantido = PromocaoItem.objects.create(promocao=promocao, modulo=mantido)
        item_removido = PromocaoItem.objects.create(promocao=promocao, modulo=removido)

        response = admin_client.post(
            reverse("vendas:promocao_atualizar", kwargs={"pk": promocao.pk}),
            _dados(
                {"id": item_mantido.pk, "produto": _valor(mantido)},
                {"id": item_removido.pk, "produto": _valor(removido), "DELETE": "on"},
                {"produto": _valor(arquivo_novo)},
                iniciais=2,
            ),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _produtos(promocao) == {mantido, arquivo_novo}
        # o item mantido não é recriado
        assert PromocaoItem.objects.filter(pk=item_mantido.pk).exists()

    @pytest.mark.parametrize("valor", ["modulo:999999", "curso:1", "modulo", "x"])
    def test_produto_invalido_e_rejeitado(self, admin_client, valor):
        response = admin_client.post(
            reverse("vendas:promocao_criar"), _dados({"produto": valor})
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["formset"].forms[0].errors["produto"]
        assert not Promocao.objects.exists()

    def test_produto_repetido_e_rejeitado(self, admin_client):
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados({"produto": _valor(modulo)}, {"produto": _valor(modulo)}),
        )

        assert response.status_code == HTTPStatus.OK
        formset = response.context["formset"]
        assert not formset.forms[0].errors
        assert formset.forms[1].errors["produto"] == [
            "Este produto já está em outra linha."
        ]
        assert not Promocao.objects.exists()

    def test_promocao_invalida_preserva_produtos_informados(self, admin_client):
        modulo = ModuloFactory()
        dados = _dados({"produto": _valor(modulo)})
        dados["valor"] = "0"

        response = admin_client.post(reverse("vendas:promocao_criar"), dados)

        assert response.status_code == HTTPStatus.OK
        assert response.context["formset"].is_bound
        assert response.context["formset"].forms[0]["produto"].value() == _valor(modulo)
        assert not Promocao.objects.exists()

    def test_promocao_criada_pelo_formulario_aparece_na_home(self, admin_client):
        pacote = PacoteFactory(preco=100)

        admin_client.post(
            reverse("vendas:promocao_criar"), _dados({"produto": _valor(pacote)})
        )
        response = admin_client.get(reverse("paginas:home"))

        assert "R$ 90,00" in response.content.decode()
