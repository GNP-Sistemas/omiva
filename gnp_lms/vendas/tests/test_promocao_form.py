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
    um PromocaoItemForm (modulo/arquivo/pacote, id, DELETE)."""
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
                {"modulo": modulo.pk}, {"arquivo": arquivo.pk}, {"pacote": pacote.pk}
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
        assert 'id="promocao-item-adicionar"' in conteudo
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
                {"id": item_mantido.pk, "modulo": mantido.pk},
                {"id": item_removido.pk, "modulo": removido.pk, "DELETE": "on"},
                {"arquivo": arquivo_novo.pk},
                iniciais=2,
            ),
        )

        assert response.status_code == HTTPStatus.FOUND
        assert _produtos(promocao) == {mantido, arquivo_novo}
        # o item mantido não é recriado
        assert PromocaoItem.objects.filter(pk=item_mantido.pk).exists()

    def test_linha_com_mais_de_um_produto_e_rejeitada(self, admin_client):
        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados({"modulo": ModuloFactory().pk, "pacote": PacoteFactory().pk}),
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["formset"].errors[0]
        assert not Promocao.objects.exists()

    def test_produto_repetido_e_rejeitado(self, admin_client):
        modulo = ModuloFactory()

        response = admin_client.post(
            reverse("vendas:promocao_criar"),
            _dados({"modulo": modulo.pk}, {"modulo": modulo.pk}),
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["formset"].non_form_errors()
        assert not Promocao.objects.exists()

    def test_promocao_invalida_preserva_produtos_informados(self, admin_client):
        modulo = ModuloFactory()
        dados = _dados({"modulo": modulo.pk})
        dados["valor"] = "0"

        response = admin_client.post(reverse("vendas:promocao_criar"), dados)

        assert response.status_code == HTTPStatus.OK
        assert response.context["formset"].is_bound
        assert response.context["formset"].forms[0]["modulo"].value() == str(modulo.pk)
        assert not Promocao.objects.exists()

    def test_promocao_criada_pelo_formulario_aparece_na_home(self, admin_client):
        pacote = PacoteFactory(preco=100)

        admin_client.post(
            reverse("vendas:promocao_criar"), _dados({"pacote": pacote.pk})
        )
        response = admin_client.get(reverse("paginas:home"))

        assert "R$ 90,00" in response.content.decode()
