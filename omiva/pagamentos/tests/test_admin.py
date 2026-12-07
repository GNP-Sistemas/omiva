from __future__ import annotations

import logging
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.conftest import PROVEDOR_TESTE
from omiva.pagamentos.gateways import EstornoFalhou
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status
URL_CHANGELIST = reverse("admin:pagamentos_pagamento_changelist")


class GatewayEstornoFake(GatewayFalso):
    """Simula a idempotência do provedor: o mesmo Pagamento sempre recebe o
    mesmo refund id, e registra cada chamada."""

    provedor = PROVEDOR_TESTE

    def __init__(self, *, falha=False):
        super().__init__()
        self.falha = falha
        self.estornados = []

    def estornar(self, pagamento, *, centavos, rateio, chave):
        self.estornados.append(pagamento.pk)
        if self.falha:
            raise EstornoFalhou
        return f"re_{pagamento.pk}"


def _staff(*codenames):
    usuario = UsuarioFactory(is_staff=True)
    usuario.user_permissions.set(
        Permission.objects.filter(
            content_type__app_label="pagamentos", codename__in=codenames
        )
    )
    return usuario


@pytest.fixture
def operador(client):
    """Staff que enxerga pagamentos e tem a permissão customizada de estorno."""
    usuario = _staff("view_pagamento", "estornar_pagamento")
    client.force_login(usuario)
    return usuario


@pytest.fixture
def visualizador(client):
    """Staff que enxerga pagamentos mas não pode estornar."""
    usuario = _staff("view_pagamento")
    client.force_login(usuario)
    return usuario


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def _acoes_disponiveis(response):
    """Nomes das actions oferecidas na changelist. O admin nem monta o
    formulário de ações quando o usuário não tem nenhuma disponível."""
    form = response.context["action_form"]
    if form is None:
        return []
    return [nome for nome, _ in form.fields["action"].choices]


def _post_action(client, gateway, *pagamentos, confirmar=False):
    data = {"action": "estornar_total", "_selected_action": [p.pk for p in pagamentos]}
    if confirmar:
        data["confirmar"] = "sim"
    with patch("omiva.pagamentos.services.obter_gateway", return_value=gateway):
        return client.post(URL_CHANGELIST, data=data)


def _aprovado(**kwargs):
    kwargs.setdefault("id_transacao_externo", "pi_1")
    return PagamentoFactory(status=Status.APROVADO, **kwargs)


class TestPermissao:
    def test_sem_a_permissao_a_action_nao_aparece(self, client, visualizador):
        response = client.get(URL_CHANGELIST)

        assert response.status_code == HTTPStatus.OK
        assert "estornar_total" not in _acoes_disponiveis(response)

    def test_com_a_permissao_a_action_aparece(self, client, operador):
        response = client.get(URL_CHANGELIST)

        assert "estornar_total" in _acoes_disponiveis(response)

    def test_sem_a_permissao_o_post_nao_estorna(self, client, visualizador):
        pagamento = _aprovado()
        gateway = GatewayEstornoFake()

        _post_action(client, gateway, pagamento, confirmar=True)

        assert gateway.estornados == []
        assert not pagamento.eventos.exists()

    def test_superuser_tem_a_permissao(self, admin_client):
        pagamento = _aprovado()
        gateway = GatewayEstornoFake()

        with patch("omiva.pagamentos.services.obter_gateway", return_value=gateway):
            admin_client.post(
                URL_CHANGELIST,
                data={
                    "action": "estornar_total",
                    "_selected_action": [pagamento.pk],
                    "confirmar": "sim",
                },
            )

        assert gateway.estornados == [pagamento.pk]


class TestEstornarTotal:
    def test_pendente_e_recusado_sem_chamar_o_provedor(self, client, operador):
        pagamento = PagamentoFactory(
            status=Status.PENDENTE, id_transacao_externo="pi_1"
        )
        gateway = GatewayEstornoFake()

        response = _post_action(client, gateway, pagamento, confirmar=True)

        assert response.status_code == HTTPStatus.FOUND
        assert gateway.estornados == []
        assert not pagamento.eventos.exists()
        assert any(
            "não pode ser estornado" in m and "pendente" in m
            for m in _mensagens(response)
        )

    def test_aprovado_sem_id_transacao_e_recusado(self, client, operador):
        pagamento = _aprovado(id_transacao_externo="")
        gateway = GatewayEstornoFake()

        response = _post_action(client, gateway, pagamento, confirmar=True)

        assert gateway.estornados == []
        assert any("transação no provedor" in m for m in _mensagens(response))

    def test_primeiro_post_mostra_confirmacao_sem_estornar(self, client, operador):
        pagamento = _aprovado()
        gateway = GatewayEstornoFake()

        response = _post_action(client, gateway, pagamento)

        assert response.status_code == HTTPStatus.OK
        assert "admin/pagamentos/pagamento/estornar_total_confirmacao.html" in [
            t.name for t in response.templates
        ]
        assert gateway.estornados == []
        conteudo = response.content.decode()
        assert f"#{pagamento.pedido_id}" in conteudo
        assert pagamento.pedido.usuario.email in conteudo
        assert "100,00" in conteudo or "100.00" in conteudo
        assert 'name="confirmar" value="sim"' in conteudo

    def test_aprovado_confirmado_chama_estornar_uma_vez_e_registra(
        self, client, operador
    ):
        pagamento = _aprovado()
        gateway = GatewayEstornoFake()

        response = _post_action(client, gateway, pagamento, confirmar=True)

        assert response.status_code == HTTPStatus.FOUND
        assert gateway.estornados == [pagamento.pk]

        # O status não muda aqui: o webhook de Refund é a fonte da verdade.
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

        evento = pagamento.eventos.get()
        assert evento.origem == PagamentoEvento.Origem.ADMIN
        assert evento.tipo_evento == "app.estorno_solicitado"
        assert evento.payload == {
            "refund_id": f"re_{pagamento.pk}",
            "usuario_id": operador.pk,
            "centavos": 10000,
        }

        log = LogEntry.objects.get(object_id=str(pagamento.pk))
        assert log.user == operador
        assert f"re_{pagamento.pk}" in log.change_message

        assert any(
            "Estorno solicitado" in m and "provedor confirmar" in m
            for m in _mensagens(response)
        )

    def test_rodar_duas_vezes_gera_o_mesmo_refund_id(self, client, operador):
        """Enquanto o webhook não confirma, o pagamento segue APROVADO e a
        ação pode ser repetida; a idempotência do gateway garante que o
        provedor devolve o mesmo estorno em vez de criar um segundo."""
        pagamento = _aprovado()
        gateway = GatewayEstornoFake()

        _post_action(client, gateway, pagamento, confirmar=True)
        _post_action(client, gateway, pagamento, confirmar=True)

        assert gateway.estornados == [pagamento.pk, pagamento.pk]
        refund_ids = {e.payload["refund_id"] for e in pagamento.eventos.all()}
        assert refund_ids == {f"re_{pagamento.pk}"}

    def test_selecao_mista_estorna_so_os_aprovados(self, client, operador):
        aprovado = _aprovado()
        pendente = PagamentoFactory(status=Status.PENDENTE)
        gateway = GatewayEstornoFake()

        response = _post_action(client, gateway, aprovado, pendente, confirmar=True)

        assert gateway.estornados == [aprovado.pk]
        mensagens = _mensagens(response)
        assert any(f"#{pendente.pk} não pode ser estornado" in m for m in mensagens)
        assert any("Estorno solicitado para 1 pagamento" in m for m in mensagens)

    def test_falha_no_provedor_nao_registra_evento(self, client, operador, caplog):
        pagamento = _aprovado()
        gateway = GatewayEstornoFake(falha=True)

        with caplog.at_level(logging.ERROR, logger="omiva.pagamentos.admin"):
            response = _post_action(client, gateway, pagamento, confirmar=True)

        assert gateway.estornados == [pagamento.pk]
        assert not pagamento.eventos.exists()
        assert not LogEntry.objects.exists()
        assert any("não aceitou o estorno" in m for m in _mensagens(response))
        assert "Falha ao solicitar o estorno" in caplog.text
        assert caplog.records[0].levelno == logging.ERROR
        assert caplog.records[0].exc_info is not None


class TestEndurecimentoAdmin:
    def _superuser(self, client):
        usuario = UsuarioFactory(is_staff=True, is_superuser=True)
        client.force_login(usuario)
        return usuario

    def test_post_de_mudanca_de_status_nao_altera_o_pagamento(self, client):
        self._superuser(client)
        pagamento = PagamentoFactory(status=Status.PENDENTE)

        client.post(
            reverse("admin:pagamentos_pagamento_change", args=[pagamento.pk]),
            data={"status": Status.APROVADO, "valor": "1.00"},
        )

        pagamento.refresh_from_db()
        assert pagamento.status == Status.PENDENTE
        assert pagamento.valor == 100

    def test_nao_e_possivel_adicionar_pagamento(self, client):
        self._superuser(client)

        response = client.get(reverse("admin:pagamentos_pagamento_add"))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_delete_de_evento_retorna_403(self, client):
        self._superuser(client)
        pagamento = PagamentoFactory()
        evento = PagamentoEvento.objects.create(
            pagamento=pagamento, origem="webhook", tipo_evento="x", payload={}
        )

        response = client.post(
            reverse("admin:pagamentos_pagamentoevento_delete", args=[evento.pk]),
            data={"post": "yes"},
        )

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert PagamentoEvento.objects.filter(pk=evento.pk).exists()

    def test_change_de_evento_retorna_403(self, client):
        self._superuser(client)
        pagamento = PagamentoFactory()
        evento = PagamentoEvento.objects.create(
            pagamento=pagamento, origem="webhook", tipo_evento="x", payload={}
        )

        response = client.post(
            reverse("admin:pagamentos_pagamentoevento_change", args=[evento.pk]),
            data={"tipo_evento": "y"},
        )

        assert response.status_code == HTTPStatus.FORBIDDEN


class GatewayEstornoParcialFake(GatewayEstornoFake):
    def __init__(self):
        super().__init__()
        self.valores = []

    def estornar(self, pagamento, *, centavos, rateio, chave):
        self.valores.append(centavos)
        return super().estornar(
            pagamento, centavos=centavos, rateio=rateio, chave=chave
        )


def _post_parcial(client, gateway, *pagamentos, valor=None):
    data = {
        "action": "estornar_parcial",
        "_selected_action": [p.pk for p in pagamentos],
    }
    if valor is not None:
        data.update({"confirmar": "sim", "valor": valor})
    with patch("omiva.pagamentos.services.obter_gateway", return_value=gateway):
        return client.post(URL_CHANGELIST, data=data)


class TestEstornarParcial:
    def test_sem_a_permissao_a_action_nao_aparece(self, client, visualizador):
        response = client.get(URL_CHANGELIST)

        assert "estornar_parcial" not in _acoes_disponiveis(response)

    def test_primeiro_post_pede_o_valor(self, client, operador):
        pagamento = _aprovado()
        gateway = GatewayEstornoParcialFake()

        response = _post_parcial(client, gateway, pagamento)

        assert response.status_code == HTTPStatus.OK
        assert "Ainda pode ser estornado: R$ 100" in response.content.decode()
        assert gateway.valores == []

    def test_confirmado_estorna_so_o_valor(self, client, operador):
        pagamento = _aprovado()
        gateway = GatewayEstornoParcialFake()

        response = _post_parcial(client, gateway, pagamento, valor="30.00")

        assert response.status_code == HTTPStatus.FOUND
        assert gateway.valores == [3000]
        assert any("Estorno de R$ 30.00 solicitado" in m for m in _mensagens(response))
        assert LogEntry.objects.filter(object_id=str(pagamento.pk)).exists()
        pagamento.refresh_from_db()
        assert pagamento.status == Status.APROVADO

    def test_valor_acima_do_que_resta_e_recusado(self, client, operador):
        pagamento = _aprovado()
        gateway = GatewayEstornoParcialFake()

        response = _post_parcial(client, gateway, pagamento, valor="100.01")

        assert gateway.valores == []
        assert any("Valor de estorno inválido" in m for m in _mensagens(response))

    def test_um_pagamento_por_vez(self, client, operador):
        gateway = GatewayEstornoParcialFake()

        response = _post_parcial(client, gateway, _aprovado(), _aprovado())

        assert gateway.valores == []
        assert _mensagens(response) == [
            "Selecione um pagamento só para o estorno parcial."
        ]

    def test_pendente_e_recusado(self, client, operador):
        pagamento = PagamentoFactory(
            status=Status.PENDENTE, id_transacao_externo="pi_1"
        )
        gateway = GatewayEstornoParcialFake()

        response = _post_parcial(client, gateway, pagamento, valor="10.00")

        assert gateway.valores == []
        assert any("não pode ser estornado" in m for m in _mensagens(response))
