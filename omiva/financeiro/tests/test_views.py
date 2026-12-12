from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from omiva.core.models import ConfiguracaoPagamentos
from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.financeiro import services
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Lancamento
from omiva.financeiro.models import Repasse
from omiva.financeiro.tests.factories import ContaRecebimentoFactory
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import RecebedorFalhou
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL = reverse("recebimentos:recebimentos")
URL_CONTA = reverse("recebimentos:conta")
URL_SAQUE = reverse("recebimentos:saque")
URL_EXTRATO = reverse("recebimentos:extrato")
URL_AGENDA = reverse("recebimentos:agenda")
URL_CONTESTAR = reverse("recebimentos:contestar")
URL_VERIFICAR = reverse("recebimentos:verificar_identidade")
URL_CRIAR = reverse("recebimentos:criar_conta")
ABAS = [URL, URL_SAQUE, URL_CONTA, URL_EXTRATO, URL_AGENDA]


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _logar(client, produtor):
    client.force_login(produtor.usuario)
    return produtor.usuario


class TestAcesso:
    @pytest.mark.parametrize(
        ("metodo", "url"),
        [("get", url) for url in [*ABAS, URL_CONTESTAR]]
        + [("post", URL_VERIFICAR), ("post", URL_CRIAR), ("post", URL_SAQUE)],
    )
    def test_quem_nao_recebe_vai_para_os_dados_de_recebimento(
        self, client, metodo, url
    ):
        client.force_login(UsuarioFactory())

        response = getattr(client, metodo)(url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("afiliados:recebimento")
        assert not ContaRecebimento.objects.exists()

    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(URL)

        assert response.status_code == HTTPStatus.FOUND
        assert "/contas/" in response.url

    def test_afiliado_com_dados_de_recebimento_entra(self, client):
        """#10: os recebimentos servem também ao afiliado, que não é
        produtor."""
        afiliado = UsuarioFactory()
        DadosCadastraisFactory(usuario=afiliado)
        ContaRecebimentoFactory(usuario=afiliado)
        client.force_login(afiliado)

        response = client.get(URL)

        assert response.status_code == HTTPStatus.OK
        assert "Como afiliado" in response.content.decode()
        assert "Como produtor" not in response.content.decode()

    def test_endereco_antigo_redireciona(self, client):
        response = client.get("/produtor/recebimentos/")

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == URL == "/recebimentos/"

    @pytest.mark.parametrize(
        "rota", ["produtor_painel:painel", "afiliados:painel", "meu_perfil"]
    )
    def test_areas_e_perfil_levam_aos_recebimentos(self, client, rota):
        _logar(client, ProdutorFactory())

        assert f'href="{URL}"' in client.get(reverse(rota)).content.decode()


class TestLayout:
    @pytest.mark.parametrize("url", [*ABAS, URL_CONTESTAR])
    def test_abas_no_layout_proprio(self, client, url):
        _logar(client, ProdutorFactory())

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        nomes = [template.name for template in response.templates]
        assert "financeiro/recebimentos_base.html" in nomes
        assert "usuarios/perfil_base.html" not in nomes
        html = response.content.decode()
        for aba in ABAS:
            assert f'href="{aba}' in html
        assert html.count('aria-current="page"') == 1

    @pytest.mark.parametrize(
        ("url", "aba"),
        [
            (URL, "Resumo"),
            (URL_SAQUE, "Saque"),
            (URL_CONTA, "Conta de recebimento"),
            (URL_EXTRATO, "Extrato"),
            (URL_AGENDA, "Agenda de recebíveis"),
            (URL_CONTESTAR, "Agenda de recebíveis"),
        ],
    )
    def test_destaca_a_aba_atual(self, client, url, aba):
        _logar(client, ProdutorFactory())

        assert f'aria-current="page">{aba}</a>' in client.get(url).content.decode()

    def test_produtor_e_afiliado_volta_as_duas_areas(self, client):
        afiliacao = AfiliacaoFactory()
        ProdutorFactory(usuario=afiliacao.usuario, conta_recebimento=False)
        client.force_login(afiliacao.usuario)

        html = client.get(URL).content.decode()

        assert reverse("produtor_painel:painel") in html
        assert reverse("afiliados:painel") in html

    def test_so_produtor_volta_a_area_do_produtor(self, client):
        _logar(client, ProdutorFactory())

        html = client.get(URL).content.decode()

        assert reverse("produtor_painel:painel") in html
        assert reverse("afiliados:painel") not in html

    def test_so_afiliado_volta_a_area_do_afiliado(self, client):
        afiliado = UsuarioFactory()
        DadosCadastraisFactory(usuario=afiliado)
        ContaRecebimentoFactory(usuario=afiliado)
        client.force_login(afiliado)

        html = client.get(URL).content.decode()

        assert reverse("produtor_painel:painel") not in html
        assert reverse("afiliados:painel") in html

    def test_periodo_passa_entre_o_resumo_e_o_extrato(self, client):
        _logar(client, ProdutorFactory())

        html = client.get(URL, {"dias": "7", "page": "2"}).content.decode()

        assert f'href="{URL_EXTRATO}?dias=7"' in html
        assert f'href="{URL}?dias=7"' in html
        assert f'href="{URL_SAQUE}"' in html
        html = client.get(
            URL_EXTRATO, {"inicio": "2026-11-01", "fim": "2026-11-30"}
        ).content.decode()
        assert f'href="{URL}?inicio=2026-11-01&amp;fim=2026-11-30"' in html


def _lancar(usuario, chave, centavos, *, papel=Papel.PRODUTOR, tipo=None, dias=3):
    return Lancamento.objects.create(
        provedor="falso",
        usuario=usuario,
        papel=papel,
        tipo=tipo or Lancamento.Tipo.VENDA,
        centavos=centavos,
        liberado_em=timezone.now() + timedelta(days=dias),
        chave=chave,
    )


class TestResumo:
    def test_cards_por_papel_e_total(self, client):
        afiliacao = AfiliacaoFactory()
        ProdutorFactory(usuario=afiliacao.usuario, conta_recebimento=False)
        usuario = afiliacao.usuario
        client.force_login(usuario)
        _lancar(usuario, "a", 8811, dias=-1)
        _lancar(usuario, "b", 1000)
        _lancar(usuario, "c", -300, tipo=Lancamento.Tipo.ESTORNO)
        _lancar(usuario, "d", 250, papel=Papel.AFILIADO, dias=-1)
        _lancar(usuario, "e", 400, papel=Papel.AFILIADO)
        _lancar(usuario, "f", -5000, papel="", tipo=Lancamento.Tipo.REPASSE, dias=-1)
        _lancar(UsuarioFactory(), "g", 99999)

        response = client.get(URL)

        produtor, afiliado = response.context["cards"]
        assert produtor["rotulo"] == "Como produtor"
        assert produtor["movimento"].entrou_centavos == 9811
        assert produtor["movimento"].descontos_centavos == -300
        assert produtor["a_liberar_centavos"] == 700
        assert afiliado["rotulo"] == "Como afiliado"
        assert afiliado["movimento"].entrou_centavos == 650
        assert afiliado["a_liberar_centavos"] == 400
        total = response.context["total"]
        assert total == services.saldo(usuario, "falso")
        assert total.disponivel_centavos == 8811 + 250 - 5000
        assert total.a_liberar_centavos == 700 + 400
        html = response.content.decode()
        assert "R$ 98,11" in html
        assert "-R$ 3,00 em reembolsos e contestações" in html
        assert "R$ 40,61" in html

    def test_so_produtor_ve_o_card_de_produtor_e_o_total(self, client):
        _logar(client, ProdutorFactory())

        response = client.get(URL)

        assert [card["rotulo"] for card in response.context["cards"]] == [
            "Como produtor"
        ]
        html = response.content.decode()
        assert "Como afiliado" not in html
        assert "Disponível para saque" in html

    def test_afiliado_sem_afiliacao_ve_os_numeros_zerados(self, client):
        afiliado = UsuarioFactory()
        DadosCadastraisFactory(usuario=afiliado)
        ContaRecebimentoFactory(usuario=afiliado)
        client.force_login(afiliado)

        response = client.get(URL)

        (card,) = response.context["cards"]
        assert card["rotulo"] == "Como afiliado"
        assert card["movimento"].entrou_centavos == 0
        assert card["a_liberar_centavos"] == 0

    def test_grafico_do_periodo_empilha_entradas_e_descontos(self, client):
        afiliacao = AfiliacaoFactory()
        ProdutorFactory(usuario=afiliacao.usuario, conta_recebimento=False)
        usuario = afiliacao.usuario
        client.force_login(usuario)
        _lancar(usuario, "a", 1000)
        _lancar(usuario, "b", 200, papel=Papel.AFILIADO)
        _lancar(usuario, "c", -300, tipo=Lancamento.Tipo.ESTORNO)
        _lancar(
            usuario, "d", -50, papel=Papel.AFILIADO, tipo=Lancamento.Tipo.CHARGEBACK
        )
        _lancar(usuario, "e", -900, papel="", tipo=Lancamento.Tipo.REPASSE)

        response = client.get(URL, {"dias": "7"})

        grafico = response.context["grafico_movimento"]
        assert grafico["empilhado"] is True
        assert len(grafico["rotulos"]) == 7
        series = {serie["rotulo"]: serie["valores"] for serie in grafico["series"]}
        assert list(series) == [
            "Como produtor",
            "Como afiliado",
            "Reembolsos",
            "Contestações",
        ]
        assert series["Como produtor"][-1] == 10.0
        assert series["Como afiliado"][-1] == 2.0
        assert series["Reembolsos"][-1] == -3.0
        assert series["Contestações"][-1] == -0.5
        assert sum(sum(valores) for valores in series.values()) == 8.5
        html = response.content.decode()
        assert 'id="grafico-movimento-dados"' in html
        assert 'data-grafico="grafico-agenda-dados"' in html
        assert "financeiro/js/grafico.js" in html

    def test_periodo_deixa_fora_o_que_entrou_antes(self, client):
        usuario = _logar(client, ProdutorFactory())
        antigo = _lancar(usuario, "a", 1000)
        Lancamento.objects.filter(pk=antigo.pk).update(
            data_criacao=timezone.now() - timedelta(days=10)
        )

        sete = client.get(URL, {"dias": "7"})
        trinta = client.get(URL, {"dias": "30"})

        assert sete.context["cards"][0]["movimento"].entrou_centavos == 0
        assert sete.context["cards"][0]["a_liberar_centavos"] == 1000
        assert trinta.context["cards"][0]["movimento"].entrou_centavos == 1000

    def test_grafico_da_agenda_e_o_que_vem_depois(self, client):
        usuario = _logar(client, ProdutorFactory())
        _lancar(usuario, "a", 1000, dias=2)
        _lancar(usuario, "b", 4000, dias=45)

        response = client.get(URL)

        grafico = response.context["grafico_agenda"]
        assert len(grafico["rotulos"]) == 30
        assert [serie["rotulo"] for serie in grafico["series"]] == ["Como produtor"]
        assert sum(grafico["series"][0]["valores"]) == 10.0
        assert response.context["agenda_depois_centavos"] == 4000
        assert "Depois de 30 dias: R$ 40,00" in response.content.decode()

    def test_conta_pendente_avisa_e_leva_a_conta(self, client):
        produtor = ProdutorFactory(conta_recebimento=False)
        ContaRecebimentoFactory(
            usuario=produtor.usuario, situacao=SituacaoRecebedor.PENDENTE
        )
        _logar(client, produtor)

        html = client.get(URL).content.decode()

        assert "Verifique sua identidade para poder sacar o saldo." in html
        assert URL_CONTA in html

    def test_conta_ativa_sem_aviso(self, client):
        _logar(client, ProdutorFactory())

        html = client.get(URL).content.decode()

        assert "Ver a conta de recebimento" not in html


class TestConta:
    def test_conta_ativa(self, client):
        _logar(client, ProdutorFactory())

        html = client.get(URL_CONTA).content.decode()

        assert "Sua identidade foi verificada" in html
        assert URL_VERIFICAR not in html

    def test_conta_pendente_oferece_a_verificacao_e_consulta_o_gateway(self, client):
        produtor = ProdutorFactory(conta_recebimento=False)
        conta = ContaRecebimentoFactory(
            usuario=produtor.usuario, situacao=SituacaoRecebedor.PENDENTE
        )
        _logar(client, produtor)

        html = client.get(URL_CONTA).content.decode()

        assert URL_VERIFICAR in html
        assert "Seus produtos já estão à venda" in html
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.PENDENTE

    def test_sem_conta_oferece_criar(self, client):
        _logar(client, ProdutorFactory(conta_recebimento=False))

        html = client.get(URL_CONTA).content.decode()

        assert URL_CRIAR in html
        assert "seus produtos não ficam à venda" in html

    def test_sem_gateway_padrao(self, client):
        _logar(client, ProdutorFactory())
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )

        html = client.get(URL_CONTA).content.decode()

        assert "a plataforma não ativou um gateway" in html


class TestVerificar:
    def test_leva_ao_link_do_gateway(self, client):
        produtor = ProdutorFactory(conta_recebimento=False)
        conta = ContaRecebimentoFactory(
            usuario=produtor.usuario, situacao=SituacaoRecebedor.PENDENTE
        )
        _logar(client, produtor)

        response = client.post(URL_VERIFICAR)

        assert response.url == reverse(
            "pagamentos:gateway_falso_recebedor",
            kwargs={"id_recebedor": conta.id_externo},
        )
        assert _mensagens(response) == [
            "Conclua a verificação de identidade no gateway."
        ]

    def test_sem_conta(self, client):
        _logar(client, ProdutorFactory(conta_recebimento=False))

        response = client.post(URL_VERIFICAR)

        assert response.url == URL_CONTA
        assert _mensagens(response) == ["Você ainda não tem conta de recebimento."]

    def test_falha_no_gateway(self, client, monkeypatch):
        _logar(client, ProdutorFactory())

        def _falha(self, id_recebedor):
            raise RecebedorFalhou

        monkeypatch.setattr(GatewayFalso, "link_verificacao", _falha)

        response = client.post(URL_VERIFICAR)

        assert response.url == URL_CONTA
        assert "Não foi possível abrir a verificação agora" in _mensagens(response)[0]

    def test_get_nao_e_permitido(self, client):
        _logar(client, ProdutorFactory())

        assert client.get(URL_VERIFICAR).status_code == HTTPStatus.METHOD_NOT_ALLOWED


class TestCriarConta:
    def test_cria_a_conta_no_gateway_padrao(
        self, client, django_capture_on_commit_callbacks
    ):
        usuario = _logar(client, ProdutorFactory(conta_recebimento=False))

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(URL_CRIAR)

        assert response.url == URL_CONTA
        assert "Estamos criando sua conta" in _mensagens(response)[0]
        assert ContaRecebimento.objects.get(usuario=usuario).provedor == "falso"

    def test_quem_ja_tem_conta_nao_agenda(
        self, client, django_capture_on_commit_callbacks
    ):
        _logar(client, ProdutorFactory())

        with django_capture_on_commit_callbacks() as callbacks:
            client.post(URL_CRIAR)

        assert callbacks == []

    def test_sem_gateway_padrao(self, client):
        _logar(client, ProdutorFactory(conta_recebimento=False))
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )

        response = client.post(URL_CRIAR)

        assert _mensagens(response) == ["Os recebimentos ainda não estão disponíveis."]
        assert not ContaRecebimento.objects.exists()


def _com_disponivel(usuario, centavos, chave="venda"):
    Lancamento.objects.create(
        provedor="falso",
        usuario=usuario,
        papel=Papel.PRODUTOR,
        tipo=Lancamento.Tipo.VENDA,
        centavos=centavos,
        liberado_em=timezone.now() - timedelta(days=1),
        chave=chave,
    )


def _sacar(client, valor, chave="2b7c3c5e-0b7a-4c1e-9d8f-1a2b3c4d5e6f"):
    return client.post(URL_SAQUE, {"provedor": "falso", "chave": chave, "valor": valor})


class TestSaque:
    def test_formulario_vem_com_o_disponivel(self, client):
        usuario = _logar(client, ProdutorFactory())
        _com_disponivel(usuario, 12345)

        response = client.get(URL_SAQUE)

        (item,) = response.context["contas"]
        assert item["saque"].initial["valor"] == Decimal("123.45")
        assert f'action="{URL_SAQUE}"' in response.content.decode()

    @pytest.mark.parametrize(
        ("situacao", "centavos"),
        [(SituacaoRecebedor.PENDENTE, 5000), (SituacaoRecebedor.ATIVA, 999)],
    )
    def test_sem_conta_ativa_ou_abaixo_do_minimo_nao_oferece(
        self, client, situacao, centavos
    ):
        usuario = _logar(client, ProdutorFactory())
        ContaRecebimento.objects.filter(usuario=usuario).update(situacao=situacao)
        _com_disponivel(usuario, centavos)

        response = client.get(URL_SAQUE)

        assert response.context["contas"][0]["saque"] is None
        html = response.content.decode()
        assert f'action="{URL_SAQUE}"' not in html
        if situacao == SituacaoRecebedor.PENDENTE:
            assert "depois da verificação de identidade" in html
        else:
            assert "O saque mínimo é de R$ 10,00." in html

    def test_saca_e_lista(self, client):
        usuario = _logar(client, ProdutorFactory())
        _com_disponivel(usuario, 10000)

        response = _sacar(client, "60,00")

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == URL_SAQUE
        assert _mensagens(response) == [
            "Saque solicitado. Avisaremos por e-mail quando ele for concluído."
        ]
        repasse = Repasse.objects.get()
        assert repasse.usuario == usuario
        assert repasse.centavos == 6000
        assert (
            repasse.chave == f"saque-{usuario.pk}-2b7c3c5e-0b7a-4c1e-9d8f-1a2b3c4d5e6f"
        )
        pagina = client.get(URL_SAQUE)
        assert list(pagina.context["saques"]) == [repasse]
        assert "R$ 60,00" in pagina.content.decode()

    def test_mesmo_envio_nao_saca_duas_vezes(self, client):
        usuario = _logar(client, ProdutorFactory())
        _com_disponivel(usuario, 10000)

        _sacar(client, "60,00")
        _sacar(client, "60,00")

        assert Repasse.objects.count() == 1

    @pytest.mark.parametrize(
        ("valor", "mensagem"),
        [
            ("100,01", "O valor passa do saldo disponível para saque."),
            ("9,99", "O saque mínimo é R$ 10,00."),
            ("abc", "Informe um valor válido para o saque."),
        ],
    )
    def test_valor_recusado(self, client, valor, mensagem):
        usuario = _logar(client, ProdutorFactory())
        _com_disponivel(usuario, 10000)

        response = _sacar(client, valor)

        assert _mensagens(response) == [mensagem]
        assert not Repasse.objects.exists()

    def test_saldo_negativo_avisa_e_nao_oferece(self, client):
        usuario = _logar(client, ProdutorFactory())
        _com_disponivel(usuario, -500)

        response = client.get(URL_SAQUE)

        assert response.context["contas"][0]["saque"] is None
        assert "Seu saldo está negativo" in response.content.decode()
        assert _mensagens(_sacar(client, "10,00")) == [
            "O valor passa do saldo disponível para saque."
        ]

    def test_conta_de_outro_gateway_que_nao_tem(self, client):
        usuario = _logar(client, ProdutorFactory())
        _com_disponivel(usuario, 10000)

        response = client.post(
            URL_SAQUE,
            {
                "provedor": "outro",
                "chave": "2b7c3c5e-0b7a-4c1e-9d8f-1a2b3c4d5e6f",
                "valor": "20,00",
            },
        )

        assert _mensagens(response) == ["A conta de recebimento não está ativa."]
        assert not Repasse.objects.exists()

    def test_quem_nao_recebe_nao_saca(self, client):
        client.force_login(UsuarioFactory())

        response = _sacar(client, "10,00")

        assert response.status_code == HTTPStatus.FOUND
        assert not Repasse.objects.exists()

    def test_afiliado_saca(self, client):
        afiliado = UsuarioFactory()
        DadosCadastraisFactory(usuario=afiliado)
        ContaRecebimentoFactory(usuario=afiliado)
        _com_disponivel(afiliado, 10000)
        client.force_login(afiliado)

        _sacar(client, "20,00")

        assert Repasse.objects.get().usuario == afiliado

    @pytest.mark.usefixtures("ratelimit_ligado")
    def test_rate_limit(self, client):
        _logar(client, ProdutorFactory())
        for _ in range(5):
            _sacar(client, "10,00")

        assert _sacar(client, "10,00").status_code == HTTPStatus.TOO_MANY_REQUESTS
