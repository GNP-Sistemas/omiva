"""Navegação por papel (#31): o menu do topo e os menus laterais do perfil,
da área do produtor e da Área do afiliado."""

from __future__ import annotations

import re

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db


def _links(html: str) -> list[str]:
    return [
        re.sub(r"<[^>]+>", "", texto).strip()
        for texto in re.findall(r"<a\b[^>]*>(.*?)</a>", html, re.DOTALL)
    ]


def topo(html: str) -> str:
    """O lado direito do menu do topo (o da conta)."""
    bloco = html.split('<ul class="navbar-nav mb-2 mb-md-0">', 1)[1]
    return bloco.split("</ul>", 1)[0]


def menu_do_topo(html: str) -> list[str]:
    return _links(topo(html))


def menu_lateral(html: str, rotulo: str) -> list[str]:
    bloco = html.split(f'aria-label="{rotulo}">', 1)[1]
    return _links(bloco.split("</nav>", 1)[0])


def item_ativo(html: str, rotulo: str) -> str | None:
    bloco = html.split(f'aria-label="{rotulo}">', 1)[1].split("</nav>", 1)[0]
    ativo = re.search(r'aria-current="page">(.*?)</a>', bloco, re.DOTALL)
    return re.sub(r"<[^>]+>", "", ativo.group(1)).strip() if ativo else None


def comprador():
    return UsuarioFactory()


def afiliado():
    return DadosCadastraisFactory().usuario


def produtor():
    usuario = DadosCadastraisFactory().usuario
    ProdutorFactory(usuario=usuario)
    return usuario


def equipe():
    usuario = UsuarioFactory(is_staff=True)
    usuario.user_permissions.add(Permission.objects.get(codename="view_usuario"))
    return usuario


class TestMenuDoTopo:
    def test_anonimo(self, client):
        assert menu_do_topo(client.get("/").text) == ["Cadastrar-se", "Entrar"]

    @pytest.mark.parametrize(
        ("fabricar", "esperado"),
        [
            (
                comprador,
                [
                    "Quero vender",
                    "Área do afiliado",
                    "Meus conteúdos",
                    "Meu perfil",
                    "Sair",
                ],
            ),
            (
                equipe,
                [
                    "Quero vender",
                    "Área do afiliado",
                    "Meus conteúdos",
                    "Meu perfil",
                    "Sair",
                ],
            ),
            (afiliado, ["Área do afiliado", "Meus conteúdos", "Meu perfil", "Sair"]),
            (
                produtor,
                [
                    "Área do produtor",
                    "Área do afiliado",
                    "Meus conteúdos",
                    "Meu perfil",
                    "Sair",
                ],
            ),
        ],
        ids=["comprador", "equipe", "afiliado", "produtor"],
    )
    def test_itens_e_ordem_por_papel(self, client, fabricar, esperado):
        """Sem "Meus pedidos" e sem "Recebimentos"; "Quero vender" só para
        quem não é produtor nem afiliado."""
        client.force_login(fabricar())

        assert menu_do_topo(client.get("/").text) == esperado

    def test_area_do_afiliado_leva_a_vitrine(self, client):
        client.force_login(comprador())

        html = client.get("/").text

        assert f'href="{reverse("afiliados:vitrine")}"' in html

    @pytest.mark.parametrize(
        ("rota", "ativo"),
        [
            ("afiliados:painel", "Área do afiliado"),
            ("afiliados:vitrine", "Área do afiliado"),
            ("produtor_painel:painel", "Área do produtor"),
            ("produtor:produtos", "Área do produtor"),
            ("produtor_dados:dados", "Área do produtor"),
            ("meu_perfil", None),
        ],
    )
    def test_destaca_a_area_atual(self, client, rota, ativo):
        usuario = produtor()
        client.force_login(usuario)

        bloco = topo(client.get(reverse(rota)).text)
        destacado = re.search(r'aria-current="page">([^<]*)<', bloco)

        assert (destacado.group(1).strip() if destacado else None) == ativo

    def test_destaca_quero_vender(self, client):
        client.force_login(comprador())

        bloco = topo(client.get(reverse("meu_perfil_vender")).text)

        assert 'aria-current="page">Quero vender' in bloco


class TestMenuDoPerfil:
    ROTULO = "Opções da conta"

    def test_comprador(self, client):
        client.force_login(comprador())

        itens = menu_lateral(client.get(reverse("meu_perfil")).text, self.ROTULO)

        assert "Meus pedidos" in itens
        assert "Quero vender" in itens
        assert "Afiliados" not in itens
        assert "Dados de recebimento" not in itens
        assert "Recebimentos" not in itens

    def test_afiliado_ve_quero_vender_e_recebimentos(self, client):
        client.force_login(afiliado())

        itens = menu_lateral(client.get(reverse("meu_perfil")).text, self.ROTULO)

        assert "Quero vender" in itens
        assert "Recebimentos" in itens
        assert "Dados de recebimento" not in itens

    def test_produtor_nao_ve_os_dados_de_produtor(self, client):
        client.force_login(produtor())

        itens = menu_lateral(client.get(reverse("meu_perfil")).text, self.ROTULO)

        assert "Quero vender" not in itens
        assert "Dados de produtor" not in itens
        assert "Recebimentos" in itens


class TestMenuDoProdutor:
    ROTULO = "Área do produtor"

    def test_itens_e_destaque(self, client):
        client.force_login(produtor())

        html = client.get(reverse("produtor_dados:dados")).text

        assert menu_lateral(html, self.ROTULO) == [
            "Painel",
            "Produtos",
            "Cupons",
            "Dados de produtor",
            "Recebimentos",
        ]
        assert item_ativo(html, self.ROTULO) == "Dados de produtor"


class TestMenuDoAfiliado:
    ROTULO = "Área do afiliado"

    def test_quem_nao_recebe_nao_ve_recebimentos(self, client):
        client.force_login(comprador())

        html = client.get(reverse("afiliados:vitrine")).text

        assert menu_lateral(html, self.ROTULO) == [
            "Painel",
            "Vitrine",
            "Minhas afiliações",
            "Dados de recebimento",
        ]
        assert item_ativo(html, self.ROTULO) == "Vitrine"

    def test_afiliado_ve_recebimentos(self, client):
        client.force_login(afiliado())

        html = client.get(reverse("afiliados:recebimento")).text

        assert menu_lateral(html, self.ROTULO)[-1] == "Recebimentos"
        assert item_ativo(html, self.ROTULO) == "Dados de recebimento"

    def test_produtor_edita_os_dados_na_area_do_produtor(self, client):
        client.force_login(produtor())

        html = client.get(reverse("afiliados:minhas")).text
        bloco = html.split(f'aria-label="{self.ROTULO}">', 1)[1].split("</nav>")[0]

        assert f'href="{reverse("produtor_dados:dados")}"' in bloco
        assert f'href="{reverse("afiliados:recebimento")}"' not in bloco
        assert item_ativo(html, self.ROTULO) == "Minhas afiliações"
