from __future__ import annotations

import pytest
from django.urls import reverse

from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.core.models import ConfiguracaoSistema
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

pytestmark = pytest.mark.django_db


class TestHomePageView:
    def test_lista_apenas_arquivos_disponiveis_avulso(self, client):
        disponivel = ArquivoFactory(disponivel_avulso=True, preco=100)
        ArquivoFactory(disponivel_avulso=False, preco=100)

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

    def test_lista_apenas_pacotes_ativos(self, client):
        ativo = PacoteFactory(nome="Pacote ativo", ativo=True, preco=150)
        ativo.modulos.add(ModuloFactory(nome="Módulo incluso"))
        PacoteFactory(nome="Pacote inativo", ativo=False)

        response = client.get(reverse("paginas:home"))

        assert list(response.context["pacotes_disponiveis"]) == [ativo]
        conteudo = response.content.decode()
        assert "Pacote ativo" in conteudo
        assert "Módulo incluso" in conteudo
        assert "R$ 150,00" in conteudo
        assert f'name="pacote_id" value="{ativo.pk}"' in conteudo
        assert "Pacote inativo" not in conteudo

    def test_home_sem_pacotes_nao_exibe_secao(self, client):
        response = client.get(reverse("paginas:home"))

        assert "carouselPacotes" not in response.content.decode()

    def test_footer_usa_nome_do_sistema(self, client):
        configuracao = ConfiguracaoSistema.carregar()
        configuracao.nome_sistema = "Escola Nova"
        configuracao.save()

        response = client.get(reverse("paginas:home"))

        conteudo = response.content.decode()
        assert "MJ Cursos" not in conteudo
        assert conteudo.count("Escola Nova") >= 3  # título, navbar e footer

    def test_card_de_modulo_em_promocao_leva_ao_modulo(self, client):
        modulo = ModuloFactory(preco=200)
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="fixo", valor=50
        )
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)

        response = client.get(reverse("paginas:home"))

        conteudo = response.content.decode()
        assert list(response.context["modulos_em_promocao"]) == [modulo]
        assert "-30%" not in conteudo
        assert "R$ 150,00" in conteudo
        assert (
            reverse("conteudos:modulo_detalhar", kwargs={"pk": modulo.pk}) in conteudo
        )
