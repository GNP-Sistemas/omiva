from __future__ import annotations

import pytest
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

pytestmark = pytest.mark.django_db


class TestHomePageView:
    def test_lista_apenas_arquivos_disponiveis_avulso(self, client):
        disponivel = ArquivoFactory(disponivel_avulso=True)
        ArquivoFactory(disponivel_avulso=False)

        response = client.get(reverse("paginas:home"))

        assert list(response.context["arquivos_disponiveis"]) == [disponivel]

    def test_home_sem_arquivos_disponiveis_nao_lista_nenhum(self, client):
        ArquivoFactory(disponivel_avulso=False)

        response = client.get(reverse("paginas:home"))

        assert list(response.context["arquivos_disponiveis"]) == []
        assert b"Descri\xc3\xa7\xc3\xa3o breve do arquivo" not in response.content

    def test_home_exibe_preco_promocional_do_arquivo(self, client):
        arquivo = ArquivoFactory(disponivel_avulso=True, preco=100)
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="percentual", valor=10
        )
        PromocaoItem.objects.create(promocao=promocao, arquivo=arquivo)

        response = client.get(reverse("paginas:home"))

        assert response.status_code == 200
        conteudo = response.content.decode()
        assert "Promoção" in conteudo
        assert "R$ 90,00" in conteudo
