from __future__ import annotations

import re
from http import HTTPStatus

import pytest
from django.db import connection
from django.urls import reverse
from django.urls import reverse_lazy
from django.test.utils import CaptureQueriesContext

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Modulo
from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.core.models import ConfiguracaoSistema
from omiva.paginas.views import LIMITE_SUGESTOES
from omiva.paginas.views import LIMITE_VITRINE_HOME
from omiva.paginas.views import CatalogoView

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

    def test_home_exibe_preco_do_arquivo(self, client):
        ArquivoFactory(disponivel_avulso=True, preco=100)

        response = client.get(reverse("paginas:home"))

        assert response.status_code == HTTPStatus.OK
        assert "R$ 100,00" in response.content.decode()

    def test_footer_usa_nome_do_sistema(self, client):
        configuracao = ConfiguracaoSistema.carregar()
        configuracao.nome_sistema = "Escola Nova"
        configuracao.save()

        response = client.get(reverse("paginas:home"))

        conteudo = response.content.decode()
        assert "Omiva" not in conteudo
        assert conteudo.count("Escola Nova") >= 3  # título, navbar e footer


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
        "fora_de_venda": [
            ModuloFactory(nome="Matemática inativa", ativo=False, preco=100),
            ModuloFactory(nome="Matemática sem preço", preco=0),
            ArquivoFactory(
                nome="Matemática não avulso", disponivel_avulso=False, preco=20
            ),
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
    """Sugestão e card levam a `get_absolute_url`, que aponta para a página de
    detalhe de cada tipo (issues #246 e #248)."""

    @pytest.mark.parametrize(
        ("factory", "tipo"),
        [
            (ModuloFactory, "modulo"),
            (ArquivoFactory, "arquivo"),
        ],
    )
    def test_leva_a_pagina_de_detalhe(self, factory, tipo):
        produto = factory()

        assert produto.get_absolute_url() == reverse(
            f"conteudos:{tipo}_detalhar", kwargs={"pk": produto.pk}
        )


class TestCatalogoView:
    url = reverse_lazy("paginas:catalogo")

    def test_sem_filtro_lista_os_dois_tipos_a_venda(self, client):
        produtos = _produtos_a_venda()

        response = client.get(self.url)

        assert response.status_code == HTTPStatus.OK
        assert set(response.context["produtos"]) == {
            produtos["modulo"],
            produtos["arquivo"],
        }

    @pytest.mark.parametrize("tipo", ["modulo", "arquivo"])
    def test_filtra_por_tipo_com_e_sem_termo(self, client, tipo):
        produtos = _produtos_a_venda()

        sem_termo = client.get(self.url, {"tipo": tipo})
        com_termo = client.get(self.url, {"tipo": tipo, "q": "matematica"})

        assert list(sem_termo.context["produtos"]) == [produtos[tipo]]
        assert list(com_termo.context["produtos"]) == [produtos[tipo]]
        assert com_termo.context["tipo"] == tipo

    def test_busca_sem_acento_acha_os_dois_tipos(self, client):
        produtos = _produtos_a_venda()
        ModuloFactory(nome="Português", descricao="Gramática.", preco=100)

        response = client.get(self.url, {"q": "matematica"})

        assert set(response.context["produtos"]) == {
            produtos["modulo"],
            produtos["arquivo"],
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
        assert len(response.context["produtos"]) == 2

    def test_cards_mostram_preco_e_levam_ao_detalhe(self, client):
        produtos = _produtos_a_venda()

        conteudo = client.get(self.url).content.decode()

        assert "R$ 100,00" in conteudo
        for tipo in ("modulo", "arquivo"):
            assert f'href="{produtos[tipo].get_absolute_url()}"' in conteudo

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
            ModuloFactory(nome=f"Extra {i}", descricao="x", preco=10)
            ArquivoFactory(nome=f"Arquivo extra {i}", disponivel_avulso=True, preco=5)

        with django_assert_max_num_queries(poucos):
            client.get(self.url)

    def test_rota_antiga_de_modulos_redireciona(self, client):
        response = client.get(reverse("conteudos:modulo_listar"))

        assert response.status_code == HTTPStatus.MOVED_PERMANENTLY
        assert response["Location"] == f"{self.url}?tipo=modulo"


class TestCatalogoSugestoesView:
    url = reverse_lazy("paginas:catalogo_sugestoes")

    def test_sugere_os_dois_tipos_a_venda_sem_acento(self, client):
        produtos = _produtos_a_venda()

        response = client.get(self.url, {"q": "matematica"})

        assert response.status_code == HTTPStatus.OK
        sugestoes = response.json()["sugestoes"]
        assert {s["nome"] for s in sugestoes} == {
            produtos["modulo"].nome,
            produtos["arquivo"].nome,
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


class TestVitrinesDaHome:
    """Issue #247: as seções da home são faixas com rolagem horizontal, com
    até LIMITE_VITRINE_HOME itens e um "Ver todos" para o catálogo."""

    url = reverse_lazy("paginas:home")

    @staticmethod
    def _produtos(quantidade, inicio=0):
        for i in range(inicio, inicio + quantidade):
            ModuloFactory(nome=f"Módulo {i:02}", descricao="x", preco=10, em_alta=True)
            ArquivoFactory(nome=f"Arquivo {i:02}", disponivel_avulso=True, preco=5)

    def test_cada_secao_mostra_ate_o_limite_em_ordem_alfabetica(self, client):
        self._produtos(LIMITE_VITRINE_HOME + 2)

        response = client.get(self.url)

        for chave in ("modulos_em_alta", "arquivos_disponiveis"):
            nomes = [p.nome for p in response.context[chave]]
            assert len(nomes) == LIMITE_VITRINE_HOME
            assert nomes == sorted(nomes)

    def test_ver_todos_leva_ao_catalogo_filtrado(self, client):
        self._produtos(1)

        conteudo = client.get(self.url).content.decode()

        catalogo = reverse("paginas:catalogo")
        assert f'href="{catalogo}?tipo=modulo"' in conteudo
        assert f'href="{catalogo}?tipo=arquivo"' in conteudo

    def test_faixa_sem_carousel_do_bootstrap_e_ids_ascii(self, client):
        self._produtos(1)

        conteudo = client.get(self.url).content.decode()

        assert "carousel" not in conteudo
        for id_ in ("vitrine-modulos-em-alta", "vitrine-arquivos"):
            assert f'id="{id_}"' in conteudo
        assert all(id_.isascii() for id_ in re.findall(r'id="([^"]*)"', conteudo))

    def test_setas_comecam_ocultas_e_home_js_e_carregado(self, client):
        self._produtos(1)

        conteudo = client.get(self.url).content.decode()

        assert "paginas/js/home.js" in conteudo
        setas = re.findall(
            r"<button[^>]*data-vitrine-(?:anterior|proximo)[^>]*>", conteudo
        )
        assert len(setas) == 4  # duas seções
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

        with django_assert_max_num_queries(poucos):
            client.get(self.url)
