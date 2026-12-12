from __future__ import annotations

import csv
import io
from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.afiliados.tests.factories import tornar_recebedor
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.core.models import ConfiguracaoSistema
from omiva.financeiro import paineis
from omiva.financeiro.exportar import texto
from omiva.financeiro.models import Lancamento
from omiva.financeiro.templatetags.dinheiro import formatar_reais
from omiva.financeiro.tests.factories import vender
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL_PAINEL = reverse("produtor_painel:painel")
URL_CSV = reverse("produtor_painel:vendas_csv")
URL_EXTRATO = reverse("recebimentos:extrato")
URL_EXTRATO_CSV = reverse("recebimentos:extrato_csv")
URL_AGENDA = reverse("recebimentos:agenda")
URL_CONTESTAR = reverse("recebimentos:contestar")


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _csv(response):
    conteudo = response.content.decode("utf-8")
    assert conteudo.startswith("﻿")
    return list(csv.reader(io.StringIO(conteudo[1:]), delimiter=";"))


class TestFormatacao:
    @pytest.mark.parametrize(
        ("centavos", "esperado"),
        [(0, "R$ 0,00"), (123456, "R$ 1.234,56"), (-500, "-R$ 5,00")],
    )
    def test_reais(self, centavos, esperado):
        assert formatar_reais(centavos) == esperado

    @pytest.mark.parametrize(
        ("valor", "esperado"),
        [("=SOMA(A1)", "'=SOMA(A1)"), ("+55", "'+55"), ("@x", "'@x"), ("Ana", "Ana")],
    )
    def test_texto_do_csv_nao_vira_formula(self, valor, esperado):
        assert texto(valor) == esperado


class TestPainelDoProdutor:
    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(URL_PAINEL)

        assert response.status_code == HTTPStatus.FOUND
        assert "/contas/" in response.url

    @pytest.mark.parametrize("url", [URL_PAINEL, URL_CSV])
    def test_quem_nao_e_produtor_vai_para_quero_vender(self, client, url):
        client.force_login(UsuarioFactory())

        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("meu_perfil_vender")

    def test_e_a_pagina_inicial_da_area_do_produtor(self, client):
        produtor = ProdutorFactory()
        client.force_login(produtor.usuario)

        response = client.get("/produtor/")

        assert response.status_code == HTTPStatus.OK
        assert URL_PAINEL == "/produtor/"
        assert reverse("produtor:produtos") == "/produtor/produtos/"
        html = response.content.decode()
        assert 'aria-current="page"><i class="bi bi-graph-up me-2"></i>Painel' in html

    def test_mostra_so_as_vendas_do_produtor(self, client):
        produto = ProdutoFactory()
        venda = vender(produto, comprador_nome="Ana Compradora")
        vender(ProdutoFactory(), comprador_nome="Outro Comprador")
        client.force_login(produto.produtor.usuario)

        response = client.get(URL_PAINEL)

        html = response.content.decode()
        assert "Ana Compradora" in html
        assert venda.pedido.comprador_email in html
        assert "Outro Comprador" not in html
        assert response.context["resumo"].total.vendas == 1
        grafico = response.context["grafico"]
        assert len(grafico["rotulos"]) == 30
        assert sum(grafico["series"][1]["valores"]) == 1
        assert 'id="grafico-painel-dados"' in html
        assert 'data-grafico="grafico-painel-dados"' in html
        assert "chart.umd.min.js" in html
        assert "A liberar como produtor" in html
        assert "Saldo como produtor" not in html
        assert response.context["saldo"].a_liberar_centavos == (
            venda.rateio.produtor_centavos
        )

    def test_periodo_por_atalho_e_por_datas(self, client):
        produto = ProdutoFactory()
        vender(produto, aprovado_em=timezone.now() - timedelta(days=20))
        client.force_login(produto.produtor.usuario)

        assert client.get(URL_PAINEL, {"dias": 7}).context["resumo"].total.vendas == 0
        assert client.get(URL_PAINEL, {"dias": 30}).context["resumo"].total.vendas == 1
        dia = timezone.localdate() - timedelta(days=20)
        response = client.get(
            URL_PAINEL, {"inicio": dia.isoformat(), "fim": dia.isoformat()}
        )
        assert response.context["resumo"].total.vendas == 1
        assert response.context["form_periodo"].atalho is None

    @pytest.mark.parametrize(
        "parametros",
        [
            {"inicio": "2026-12-10", "fim": "2026-12-01"},
            {"inicio": "2025-01-01", "fim": "2026-12-01"},
            {"inicio": "2026-12-01"},
            {"dias": "45"},
        ],
    )
    def test_periodo_invalido_volta_aos_30_dias(self, client, parametros):
        client.force_login(ProdutorFactory().usuario)

        response = client.get(URL_PAINEL, parametros)

        assert response.status_code == HTTPStatus.OK
        assert response.context["periodo"] == paineis.Periodo.ultimos(30)
        assert "Mostrando os últimos 30 dias." in response.content.decode()

    def test_csv_das_vendas(self, client):
        afiliacao = AfiliacaoFactory()
        produto = afiliacao.produto
        venda = vender(produto, afiliacao=afiliacao, comprador_nome="=HIPERLINK()")
        vender(ProdutoFactory())
        client.force_login(produto.produtor.usuario)

        response = client.get(URL_CSV, {"dias": 7})

        assert response["Content-Type"] == "text/csv; charset=utf-8"
        assert "attachment;" in response["Content-Disposition"]
        cabecalho, *linhas = _csv(response)
        assert cabecalho[:3] == ["Aprovado em", "Pedido", "Produto"]
        [linha] = linhas
        dados = dict(zip(cabecalho, linha, strict=True))
        assert dados["Pedido"] == str(venda.pedido_id)
        assert dados["Comprador"] == "'=HIPERLINK()"
        assert dados["Valor (R$)"] == "100,00"
        assert dados["Sua parte (R$)"] == formatar_reais(
            venda.rateio.produtor_centavos
        ).removeprefix("R$ ").replace(".", "")
        assert dados["Afiliado"] == (
            afiliacao.usuario.nome_completo or afiliacao.usuario.email
        )
        assert "CPF" not in ";".join(cabecalho)


class TestExtrato:
    @pytest.mark.parametrize("url", [URL_EXTRATO, URL_EXTRATO_CSV, URL_AGENDA])
    def test_quem_nao_recebe_vai_para_os_dados_de_recebimento(self, client, url):
        client.force_login(UsuarioFactory())

        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("afiliados:recebimento")

    def test_lista_os_lancamentos_do_usuario(self, client):
        produto = ProdutoFactory(nome="Curso do Produtor")
        vender(produto)
        vender(ProdutoFactory(nome="Curso de Outro"))
        client.force_login(produto.produtor.usuario)

        response = client.get(URL_EXTRATO)

        html = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert "Curso do Produtor" in html
        assert "Curso de Outro" not in html
        assert "a liberar" in html
        assert 'aria-current="page">Extrato' in html

    def test_csv_bate_com_o_livro_razao(self, client):
        produto = ProdutoFactory()
        venda = vender(produto, meio="cartao", parcelas=3)
        produtor = produto.produtor.usuario
        client.force_login(produtor)

        cabecalho, *linhas = _csv(client.get(URL_EXTRATO_CSV))

        assert cabecalho == [
            "Data",
            "Tipo",
            "Produto",
            "Pedido",
            "Papel",
            "Parcela",
            "Valor (R$)",
            "Liberação",
        ]
        lancamentos = Lancamento.objects.filter(usuario=produtor)
        assert len(linhas) == lancamentos.count() == 3
        assert {linha[5] for linha in linhas} == {"1", "2", "3"}
        assert {linha[3] for linha in linhas} == {str(venda.pedido_id)}


class TestAgenda:
    def test_mostra_os_dias_a_liberar(self, client):
        produto = ProdutoFactory()
        venda = vender(produto)
        client.force_login(produto.produtor.usuario)

        response = client.get(URL_AGENDA)

        html = response.content.decode()
        [dia] = response.context["dias"]
        assert dia.centavos == venda.rateio.produtor_centavos
        assert dia.data.strftime("%d/%m/%Y") in html
        assert f"{URL_CONTESTAR}?data={dia.data.isoformat()}" in html

    def test_afiliado_ve_a_propria_agenda(self, client):
        afiliacao = AfiliacaoFactory()
        venda = vender(afiliacao.produto, afiliacao=afiliacao)
        client.force_login(afiliacao.usuario)

        response = client.get(URL_AGENDA)

        assert response.context["total_centavos"] == venda.rateio.afiliado_centavos


class TestContestar:
    def _recebedor(self, client):
        usuario = tornar_recebedor(UsuarioFactory(nome_completo="Rita Recebedora"))
        client.force_login(usuario)
        return usuario

    def test_formulario_vem_com_a_data(self, client):
        self._recebedor(client)
        amanha = timezone.localdate() + timedelta(days=1)

        response = client.get(URL_CONTESTAR, {"data": amanha.isoformat()})

        assert response.status_code == HTTPStatus.OK
        assert f'value="{amanha.isoformat()}"' in response.content.decode()

    def test_envia_o_email_para_o_contato_da_plataforma(
        self, client, django_capture_on_commit_callbacks
    ):
        usuario = self._recebedor(client)
        amanha = timezone.localdate() + timedelta(days=1)

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(
                URL_CONTESTAR,
                {"data": amanha.isoformat(), "motivo": "Falta a venda do pedido 12."},
            )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == URL_AGENDA
        assert _mensagens(response) == [
            "Contestação enviada à equipe. Responderemos pelo seu e-mail."
        ]
        [email] = mail.outbox
        assert email.to == [ConfiguracaoSistema.carregar().email_contato]
        assert amanha.strftime("%d/%m/%Y") in email.subject
        assert usuario.email in email.body
        assert "Falta a venda do pedido 12." in email.body

    def test_data_passada_e_recusada(self, client):
        self._recebedor(client)
        ontem = timezone.localdate() - timedelta(days=1)

        response = client.post(
            URL_CONTESTAR, {"data": ontem.isoformat(), "motivo": "Valor errado aqui."}
        )

        assert response.status_code == HTTPStatus.OK
        assert "A agenda só tem datas futuras" in response.content.decode()
        assert not mail.outbox

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_rate_limit(self, client):
        self._recebedor(client)
        dados = {
            "data": (timezone.localdate() + timedelta(days=1)).isoformat(),
            "motivo": "Valor errado aqui.",
        }
        for _ in range(5):
            client.post(URL_CONTESTAR, dados)

        response = client.post(URL_CONTESTAR, dados)

        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
