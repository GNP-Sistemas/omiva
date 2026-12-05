from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.models import Lancamento
from omiva.financeiro.tests.factories import ContaRecebimentoFactory
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import RecebedorFalhou
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL = reverse("produtor_recebimentos:recebimentos")
URL_VERIFICAR = reverse("produtor_recebimentos:verificar_identidade")
URL_CRIAR = reverse("produtor_recebimentos:criar_conta")


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _logar(client, produtor):
    client.force_login(produtor.usuario)
    return produtor.usuario


class TestAcesso:
    @pytest.mark.parametrize("url", [URL, URL_VERIFICAR, URL_CRIAR])
    def test_quem_nao_e_produtor_nao_entra(self, client, url):
        client.force_login(UsuarioFactory())

        response = client.post(url) if url != URL else client.get(url)

        assert response.status_code in {HTTPStatus.FOUND, HTTPStatus.FORBIDDEN}
        assert not ContaRecebimento.objects.exists()

    def test_menu_do_produtor_tem_recebimentos(self, client):
        _logar(client, ProdutorFactory())

        assert URL in client.get(URL).content.decode()


class TestRecebimentos:
    def test_mostra_o_saldo_por_papel(self, client):
        usuario = _logar(client, ProdutorFactory())
        agora = timezone.now()
        for chave, papel, centavos, dias in (
            ("a", Papel.PRODUTOR, 8811, -1),
            ("b", Papel.PRODUTOR, 1000, 3),
            ("c", Papel.AFILIADO, 250, -1),
        ):
            Lancamento.objects.create(
                provedor="falso",
                usuario=usuario,
                papel=papel,
                tipo=Lancamento.Tipo.VENDA,
                centavos=centavos,
                liberado_em=agora + timedelta(days=dias),
                chave=chave,
            )

        response = client.get(URL)

        assert response.status_code == HTTPStatus.OK
        item = response.context["contas"][0]
        assert str(item["como_produtor"]["disponivel"]) == "88.11"
        assert str(item["como_produtor"]["a_liberar"]) == "10.00"
        assert str(item["como_afiliado"]["disponivel"]) == "2.50"
        assert str(item["saldo"]["disponivel"]) == "90.61"

    def test_conta_ativa(self, client):
        _logar(client, ProdutorFactory())

        html = client.get(URL).content.decode()

        assert "Sua identidade foi verificada" in html
        assert URL_VERIFICAR not in html

    def test_conta_pendente_oferece_a_verificacao_e_consulta_o_gateway(self, client):
        produtor = ProdutorFactory(conta_recebimento=False)
        conta = ContaRecebimentoFactory(
            usuario=produtor.usuario, situacao=SituacaoRecebedor.PENDENTE
        )
        _logar(client, produtor)

        html = client.get(URL).content.decode()

        assert URL_VERIFICAR in html
        assert "Seus produtos já estão à venda" in html
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.PENDENTE

    def test_sem_conta_oferece_criar(self, client):
        _logar(client, ProdutorFactory(conta_recebimento=False))

        html = client.get(URL).content.decode()

        assert URL_CRIAR in html
        assert "seus produtos não ficam à venda" in html

    def test_sem_gateway_padrao(self, client):
        _logar(client, ProdutorFactory())
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )

        html = client.get(URL).content.decode()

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

        assert response.url == URL
        assert _mensagens(response) == ["Você ainda não tem conta de recebimento."]

    def test_falha_no_gateway(self, client, monkeypatch):
        _logar(client, ProdutorFactory())

        def _falha(self, id_recebedor):
            raise RecebedorFalhou

        monkeypatch.setattr(GatewayFalso, "link_verificacao", _falha)

        response = client.post(URL_VERIFICAR)

        assert response.url == URL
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

        assert response.url == URL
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
