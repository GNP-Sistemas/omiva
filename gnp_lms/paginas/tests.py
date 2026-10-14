from __future__ import annotations

import re
from http import HTTPStatus

import pytest
from django.db import connection
from django.urls import reverse
from django.urls import reverse_lazy
from django.test.utils import CaptureQueriesContext

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.tests.factories import ArquivoFactory
from gnp_lms.conteudos.tests.factories import ModuloFactory
from gnp_lms.conteudos.tests.factories import PacoteFactory
from gnp_lms.core.models import ConfiguracaoSistema
from gnp_lms.paginas.views import LIMITE_SUGESTOES
from gnp_lms.paginas.views import LIMITE_VITRINE_HOME
from gnp_lms.paginas.views import CatalogoView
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
        assert re.search(rf'name="pacote_id"\s+value="{ativo.pk}"', conteudo)
        assert "Pacote inativo" not in conteudo

    def test_home_sem_pacotes_nao_exibe_secao(self, client):
        response = client.get(reverse("paginas:home"))

        assert "vitrine-pacotes" not in response.content.decode()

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


def _produtos_a_venda():
    """Um produto à venda de cada tipo e um fora de venda de cada regra de
    `a_venda()` (inativo, preço 0, arquivo não avulso), todos com
    "Matemática" no nome."""
    return {
        "modulo": ModuloFactory(
            nome="Matemática básica", descricao="Contas.", preco=100
        ),
        "arquivo": ArquivoFactory(
            nome="Matemática exercícios", disponivel_avulso=True, preco=20
        ),
        "pacote": PacoteFactory(nome="Pacote Matemática", descricao="Tudo.", preco=150),
        "fora_de_venda": [
            ModuloFactory(nome="Matemática inativa", ativo=False, preco=100),
            ModuloFactory(nome="Matemática sem preço", preco=0),
            ArquivoFactory(
                nome="Matemática não avulso", disponivel_avulso=False, preco=20
            ),
            PacoteFactory(nome="Matemática pacote inativo", ativo=False, preco=50),
            PacoteFactory(nome="Matemática pacote sem preço", preco=0),
        ],
    }


class TestProdutoQuerySetBuscar:
    def test_ignora_acentos_e_maiusculas(self):
        modulo = ModuloFactory(nome="Matemática", descricao="x", preco=100)

        assert list(Modulo.objects.buscar("MATEMATICA")) == [modulo]
        assert list(Modulo.objects.buscar("matemática")) == [modulo]

    def test_casar_no_nome_vem_antes_de_casar_na_descricao(self):
        na_descricao = ModuloFactory(nome="Álgebra", descricao="Usa geometria.")
        no_nome = ModuloFactory(nome="Geometria", descricao="Formas.")

        assert list(Modulo.objects.buscar("geometria")) == [no_nome, na_descricao]

    def test_so_nome_ignora_descricao(self):
        ModuloFactory(nome="Álgebra", descricao="Usa geometria.")

        assert list(Modulo.objects.buscar("geometria", so_nome=True)) == []

    def test_arquivo_busca_so_no_nome(self):
        arquivo = ArquivoFactory(nome="Planilha de geometria")

        assert list(Arquivo.objects.buscar("geometria")) == [arquivo]

    def test_termo_vazio_nao_filtra_e_ordena_por_nome_sem_acento(self):
        zeta = ModuloFactory(nome="Zeta", descricao="x")
        algebra = ModuloFactory(nome="Álgebra", descricao="x")
        beta = ModuloFactory(nome="beta", descricao="x")

        assert list(Modulo.objects.buscar("  ")) == [algebra, beta, zeta]


class TestGetAbsoluteUrl:
    """Sugestão e card levam a `get_absolute_url`: quando arquivo e pacote
    ganharem página de detalhe, só esse método muda (issue #246)."""

    def test_modulo_leva_ao_detalhe(self):
        modulo = ModuloFactory()

        assert modulo.get_absolute_url() == reverse(
            "conteudos:modulo_detalhar", kwargs={"pk": modulo.pk}
        )

    @pytest.mark.parametrize(
        ("factory", "tipo"), [(ArquivoFactory, "arquivo"), (PacoteFactory, "pacote")]
    )
    def test_arquivo_e_pacote_levam_ao_catalogo_filtrado(self, factory, tipo):
        produto = factory(nome="Kit & cia")

        assert produto.get_absolute_url() == (
            f"{reverse('paginas:catalogo')}?tipo={tipo}&q=Kit+%26+cia"
        )


class TestCatalogoView:
    url = reverse_lazy("paginas:catalogo")

    def test_sem_filtro_lista_os_tres_tipos_a_venda(self, client):
        produtos = _produtos_a_venda()

        response = client.get(self.url)

        assert response.status_code == HTTPStatus.OK
        assert set(response.context["produtos"]) == {
            produtos["modulo"],
            produtos["arquivo"],
            produtos["pacote"],
        }

    @pytest.mark.parametrize("tipo", ["modulo", "arquivo", "pacote"])
    def test_filtra_por_tipo_com_e_sem_termo(self, client, tipo):
        produtos = _produtos_a_venda()

        sem_termo = client.get(self.url, {"tipo": tipo})
        com_termo = client.get(self.url, {"tipo": tipo, "q": "matematica"})

        assert list(sem_termo.context["produtos"]) == [produtos[tipo]]
        assert list(com_termo.context["produtos"]) == [produtos[tipo]]
        assert com_termo.context["tipo"] == tipo

    def test_busca_sem_acento_acha_os_tres_tipos(self, client):
        produtos = _produtos_a_venda()
        ModuloFactory(nome="Português", descricao="Gramática.", preco=100)

        response = client.get(self.url, {"q": "matematica"})

        assert set(response.context["produtos"]) == {
            produtos["modulo"],
            produtos["arquivo"],
            produtos["pacote"],
        }

    def test_nunca_mostra_produto_fora_de_venda(self, client):
        produtos = _produtos_a_venda()

        conteudo = client.get(self.url, {"q": "matematica"}).content.decode()

        for produto in produtos["fora_de_venda"]:
            assert produto.nome not in conteudo

    def test_tipo_desconhecido_lista_tudo(self, client):
        _produtos_a_venda()

        response = client.get(self.url, {"tipo": "aula"})

        assert response.context["tipo"] is None
        assert len(response.context["produtos"]) == 3

    def test_cards_mostram_promocao_e_compra(self, client):
        produtos = _produtos_a_venda()
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="percentual", valor=10
        )
        PromocaoItem.objects.create(promocao=promocao, modulo=produtos["modulo"])

        conteudo = client.get(self.url).content.decode()

        assert "R$ 90,00" in conteudo
        assert produtos["modulo"].get_absolute_url() in conteudo
        for tipo in ("arquivo", "pacote"):
            assert re.search(
                rf'name="{tipo}_id"\s+value="{produtos[tipo].pk}"', conteudo
            )

    def test_pagina_os_resultados(self, client):
        for i in range(CatalogoView.paginate_by + 1):
            ModuloFactory(nome=f"Módulo {i:02}", descricao="x", preco=10)

        primeira = client.get(self.url)
        segunda = client.get(self.url, {"page": 2})

        assert len(primeira.context["produtos"]) == CatalogoView.paginate_by
        assert len(segunda.context["produtos"]) == 1

    def test_sem_n_mais_1_nos_cards(self, client, django_assert_max_num_queries):
        _produtos_a_venda()
        client.get(self.url)  # aquece sessão/configuração do sistema

        with django_assert_max_num_queries(20) as consultas:
            client.get(self.url)
        poucos = len(consultas)

        for i in range(5):
            modulo = ModuloFactory(nome=f"Extra {i}", descricao="x", preco=10)
            pacote = PacoteFactory(nome=f"Pacote extra {i}", descricao="x", preco=10)
            pacote.modulos.add(modulo)
            ArquivoFactory(nome=f"Arquivo extra {i}", disponivel_avulso=True, preco=5)

        with django_assert_max_num_queries(poucos):
            client.get(self.url)

    def test_rota_antiga_de_modulos_redireciona(self, client):
        response = client.get(reverse("conteudos:modulo_listar"))

        assert response.status_code == HTTPStatus.MOVED_PERMANENTLY
        assert response["Location"] == f"{self.url}?tipo=modulo"


class TestCatalogoSugestoesView:
    url = reverse_lazy("paginas:catalogo_sugestoes")

    def test_sugere_os_tres_tipos_a_venda_sem_acento(self, client):
        produtos = _produtos_a_venda()

        response = client.get(self.url, {"q": "matematica"})

        assert response.status_code == HTTPStatus.OK
        sugestoes = response.json()["sugestoes"]
        assert {s["nome"] for s in sugestoes} == {
            produtos["modulo"].nome,
            produtos["arquivo"].nome,
            produtos["pacote"].nome,
        }

    def test_formato_da_sugestao(self, client):
        modulo = ModuloFactory(nome="Geometria", descricao="x", preco=100)

        sugestoes = client.get(self.url, {"q": "geo"}).json()["sugestoes"]

        assert sugestoes == [
            {
                "tipo": "modulo",
                "tipo_rotulo": "Módulo",
                "nome": "Geometria",
                "url": modulo.get_absolute_url(),
                "preco": "R$ 100,00",
            }
        ]

    def test_preco_da_sugestao_considera_promocao(self, client):
        arquivo = ArquivoFactory(nome="Geometria", disponivel_avulso=True, preco=100)
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="percentual", valor=10
        )
        PromocaoItem.objects.create(promocao=promocao, arquivo=arquivo)

        sugestoes = client.get(self.url, {"q": "geo"}).json()["sugestoes"]

        assert sugestoes[0]["preco"] == "R$ 90,00"

    def test_olha_so_o_nome(self, client):
        ModuloFactory(nome="Álgebra", descricao="Usa geometria.", preco=100)

        assert client.get(self.url, {"q": "geometria"}).json()["sugestoes"] == []

    def test_limita_a_quantidade(self, client):
        for i in range(LIMITE_SUGESTOES + 2):
            ModuloFactory(nome=f"Geometria {i:02}", descricao="x", preco=10)

        sugestoes = client.get(self.url, {"q": "geometria"}).json()["sugestoes"]

        assert len(sugestoes) == LIMITE_SUGESTOES

    @pytest.mark.parametrize("termo", ["", " ", "g", " g "])
    def test_termo_curto_nao_consulta_produtos(self, client, termo):
        ModuloFactory(nome="Geometria", descricao="x", preco=10)

        with CaptureQueriesContext(connection) as consultas:
            response = client.get(self.url, {"q": termo})

        assert response.json() == {"sugestoes": []}
        assert not [c for c in consultas if "conteudos_" in c["sql"]]

    def test_nunca_sugere_produto_fora_de_venda(self, client):
        produtos = _produtos_a_venda()

        nomes = {
            s["nome"]
            for s in client.get(self.url, {"q": "matematica"}).json()["sugestoes"]
        }

        assert not nomes & {p.nome for p in produtos["fora_de_venda"]}

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_rate_limit_por_ip(self, client):
        for _ in range(60):
            assert client.get(self.url, {"q": "g"}).status_code == HTTPStatus.OK

        assert client.get(self.url, {"q": "g"}).status_code == (
            HTTPStatus.TOO_MANY_REQUESTS
        )


class TestBuscaNaHome:
    def test_formulario_envia_para_o_catalogo(self, client):
        conteudo = client.get(reverse("paginas:home")).content.decode()

        assert f'action="{reverse("paginas:catalogo")}"' in conteudo
        assert 'name="q"' in conteudo
        assert (
            f'data-busca-sugestoes="{reverse("paginas:catalogo_sugestoes")}"'
            in conteudo
        )
        assert "paginas/js/busca.js" in conteudo

    def test_card_em_alta_mostra_preco_promocional(self, client):
        modulo = ModuloFactory(em_alta=True, preco=200)
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="fixo", valor=50
        )
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)

        response = client.get(reverse("paginas:home"))

        assert list(response.context["modulos_em_alta"]) == [modulo]
        assert response.content.decode().count("R$ 150,00") == 2  # alta e promoção


class TestVitrinesDaHome:
    """Issue #247: as seções da home são faixas com rolagem horizontal, com
    até LIMITE_VITRINE_HOME itens e um "Ver todos" para o catálogo."""

    url = reverse_lazy("paginas:home")

    @staticmethod
    def _produtos(quantidade, inicio=0):
        for i in range(inicio, inicio + quantidade):
            ModuloFactory(nome=f"Módulo {i:02}", descricao="x", preco=10, em_alta=True)
            ArquivoFactory(nome=f"Arquivo {i:02}", disponivel_avulso=True, preco=5)
            PacoteFactory(nome=f"Pacote {i:02}", descricao="x", preco=20)

    def test_cada_secao_mostra_ate_o_limite_em_ordem_alfabetica(self, client):
        self._produtos(LIMITE_VITRINE_HOME + 2)

        response = client.get(self.url)

        for chave in ("modulos_em_alta", "arquivos_disponiveis", "pacotes_disponiveis"):
            nomes = [p.nome for p in response.context[chave]]
            assert len(nomes) == LIMITE_VITRINE_HOME
            assert nomes == sorted(nomes)

    def test_ver_todos_leva_ao_catalogo_filtrado(self, client):
        self._produtos(1)
        modulo = Modulo.objects.get()
        promocao = Promocao.objects.create(
            nome="Promo", ativo=True, tipo="fixo", valor=1
        )
        PromocaoItem.objects.create(promocao=promocao, modulo=modulo)

        conteudo = client.get(self.url).content.decode()

        catalogo = reverse("paginas:catalogo")
        assert conteudo.count(f'href="{catalogo}?tipo=modulo"') == 2
        assert f'href="{catalogo}?tipo=arquivo"' in conteudo
        assert f'href="{catalogo}?tipo=pacote"' in conteudo

    def test_faixa_sem_carousel_do_bootstrap_e_ids_ascii(self, client):
        self._produtos(1)

        conteudo = client.get(self.url).content.decode()

        assert "carousel" not in conteudo
        for id_ in ("vitrine-modulos-em-alta", "vitrine-arquivos", "vitrine-pacotes"):
            assert f'id="{id_}"' in conteudo
        assert all(id_.isascii() for id_ in re.findall(r'id="([^"]*)"', conteudo))

    def test_setas_comecam_ocultas_e_home_js_e_carregado(self, client):
        self._produtos(1)

        conteudo = client.get(self.url).content.decode()

        assert "paginas/js/home.js" in conteudo
        setas = re.findall(
            r"<button[^>]*data-vitrine-(?:anterior|proximo)[^>]*>", conteudo
        )
        assert len(setas) == 6  # três seções
        assert all(" hidden" in seta for seta in setas)

    def test_selo_em_alta_so_na_secao_em_alta(self, client):
        ModuloFactory(nome="Destaque", descricao="x", preco=10, em_alta=True)
        ArquivoFactory(nome="Planilha", disponivel_avulso=True, preco=5)

        conteudo = client.get(self.url).content.decode()

        assert conteudo.count("bi-fire me-1") == 1

    def test_sem_n_mais_1(self, client, django_assert_max_num_queries):
        self._produtos(1)
        client.get(self.url)
        with django_assert_max_num_queries(30) as consultas:
            client.get(self.url)
        poucos = len(consultas)

        self._produtos(6, inicio=1)
        Pacote.objects.first().modulos.add(*Modulo.objects.all()[:3])

        with django_assert_max_num_queries(poucos):
            client.get(self.url)
