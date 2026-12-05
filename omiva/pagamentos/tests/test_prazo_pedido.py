"""Prazo de pagamento do pedido e cancelamento automático (issue #155)."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.core.models import ConfiguracaoVendas
from omiva.pagamentos import services
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.tasks import cancelar_pedidos_vencidos
from omiva.pagamentos.tests.factories import PagamentoFactory
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoItem
from omiva.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db

Status = Pagamento.Status


def _pedido_criado_ha(**delta):
    """data_criacao é auto_now_add: só dá para envelhecer via update()."""
    pedido = PedidoFactory()
    Pedido.objects.filter(pk=pedido.pk).update(
        data_criacao=timezone.now() - timedelta(**delta)
    )
    pedido.refresh_from_db()
    return pedido


class TestCancelarPedidosVencidos:
    def test_pedido_vencido_sem_pagamento_e_cancelado(self):
        pedido = _pedido_criado_ha(hours=25)

        assert services.cancelar_pedidos_vencidos() == 1

        pedido.refresh_from_db()
        assert pedido.cancelado_em is not None
        historico = pedido.historico.get()
        assert (historico.status_anterior, historico.status_novo) == (
            "criado",
            "cancelado",
        )

    def test_pedido_no_prazo_nao_e_tocado(self):
        pedido = _pedido_criado_ha(hours=23)

        assert services.cancelar_pedidos_vencidos() == 0

        pedido.refresh_from_db()
        assert pedido.cancelado_em is None

    @pytest.mark.parametrize(
        "status",
        [Status.APROVADO, Status.EM_DISPUTA, Status.ESTORNADO, Status.CHARGEBACK],
    )
    def test_pedido_pago_nao_e_cancelado(self, status):
        pedido = _pedido_criado_ha(days=10)
        PagamentoFactory(pedido=pedido, status=status)

        assert services.cancelar_pedidos_vencidos() == 0

        pedido.refresh_from_db()
        assert pedido.cancelado_em is None

    def test_cobranca_em_andamento_no_provedor_espera(self):
        """Sessão aberta (o provedor a expira no fim do prazo) ou boleto/pix
        aguardando: o pedido só é cancelado depois que ela se resolver."""
        pedido = _pedido_criado_ha(hours=25)
        pendente = PagamentoFactory(pedido=pedido, id_externo="cs_aberta")

        assert services.cancelar_pedidos_vencidos() == 0

        pendente.status = Status.CANCELADO
        pendente.save()
        assert services.cancelar_pedidos_vencidos() == 1

    def test_pendente_sem_cobranca_no_provedor_e_cancelado_junto(self):
        pedido = _pedido_criado_ha(hours=25)
        sem_cobranca = PagamentoFactory(pedido=pedido, id_externo="")

        assert services.cancelar_pedidos_vencidos() == 1

        sem_cobranca.refresh_from_db()
        assert sem_cobranca.status == Status.CANCELADO
        evento = sem_cobranca.eventos.get()
        assert evento.origem == PagamentoEvento.Origem.RECONCILIACAO
        assert evento.tipo_evento == "pedido_vencido"

    def test_pagamento_recusado_ou_cancelado_nao_impede(self):
        pedido = _pedido_criado_ha(hours=25)
        PagamentoFactory(pedido=pedido, status=Status.RECUSADO)
        PagamentoFactory(pedido=pedido, status=Status.CANCELADO)

        assert services.cancelar_pedidos_vencidos() == 1

    def test_pedido_ja_cancelado_nao_e_cancelado_de_novo(self):
        pedido = _pedido_criado_ha(hours=25)
        services.cancelar_pedidos_vencidos()

        assert services.cancelar_pedidos_vencidos() == 0
        assert pedido.historico.count() == 1

    def test_prazo_alterado_no_admin_vale_sem_deploy(self):
        pedido = _pedido_criado_ha(hours=25)
        configuracao = ConfiguracaoVendas.carregar()
        configuracao.pedido_prazo_pagamento_horas = 48
        configuracao.save()

        assert services.cancelar_pedidos_vencidos() == 0

        configuracao.pedido_prazo_pagamento_horas = 24
        configuracao.save()
        assert services.cancelar_pedidos_vencidos() == 1
        pedido.refresh_from_db()
        assert pedido.cancelado_em is not None

    def test_respeita_o_limite_do_mais_antigo_para_o_mais_novo(self):
        mais_antigo = _pedido_criado_ha(hours=30)
        mais_novo = _pedido_criado_ha(hours=25)

        assert services.cancelar_pedidos_vencidos(limite=1) == 1

        mais_antigo.refresh_from_db()
        mais_novo.refresh_from_db()
        assert mais_antigo.cancelado_em is not None
        assert mais_novo.cancelado_em is None


class TestAprovacaoDepoisDoCancelamento:
    def test_pagamento_vale_e_o_pedido_deixa_de_estar_cancelado(self, caplog):
        pedido = _pedido_criado_ha(hours=25)
        pedido.cancelado_em = timezone.now()
        pedido.save()
        produto = ProdutoFactory()
        PedidoItem.objects.create(pedido=pedido, produto=produto, preco=produto.preco)
        pagamento = PagamentoFactory(pedido=pedido)

        with caplog.at_level(logging.ERROR):
            services.aplicar_status(
                pagamento, Status.APROVADO, origem=PagamentoEvento.Origem.WEBHOOK
            )

        pedido.refresh_from_db()
        assert pedido.cancelado_em is None
        assert ProdutoUsuario.objects.filter(
            usuario=pedido.usuario, produto=produto
        ).exists()
        assert f"pedido #{pedido.pk}, cancelado em" in caplog.text


class TestTask:
    def test_task_roda_eager_e_devolve_quantos_cancelou(self):
        _pedido_criado_ha(hours=25)

        assert cancelar_pedidos_vencidos.delay().get() == 1

    def test_task_esta_agendada_no_beat(self):
        agenda = PeriodicTask.objects.get(name="pagamentos-cancelar-pedidos-vencidos")

        assert agenda.task == cancelar_pedidos_vencidos.name
        assert agenda.enabled
        assert agenda.interval.schedule.run_every == timedelta(minutes=10)


class TestPaginaDoPedido:
    @staticmethod
    def _get(client, pedido):
        client.force_login(pedido.usuario)
        return client.get(reverse("vendas:pedido_detalhar", kwargs={"pk": pedido.pk}))

    def test_no_prazo_mostra_os_meios_de_pagamento_e_o_prazo(self, client):
        pedido = _pedido_criado_ha(hours=1)

        conteudo = self._get(client, pedido).content.decode()

        assert "Pagar com Pix" in conteudo
        assert "Pagar com cartão" in conteudo
        assert "Pague até" in conteudo

    def test_vencido_esconde_pagar_agora(self, client):
        pedido = _pedido_criado_ha(hours=25)

        conteudo = self._get(client, pedido).content.decode()

        assert "Pagar com Pix" not in conteudo
        assert "O prazo para pagar este pedido terminou." in conteudo

    def test_cancelado_mostra_o_cancelamento(self, client):
        pedido = _pedido_criado_ha(hours=25)
        services.cancelar_pedidos_vencidos()

        conteudo = self._get(client, pedido).content.decode()

        assert "Pagar com Pix" not in conteudo
        assert "Pedido cancelado: o prazo para pagamento terminou." in conteudo

    def test_meus_pedidos_mostra_cancelado(self, client):
        pedido = _pedido_criado_ha(hours=25)
        services.cancelar_pedidos_vencidos()
        client.force_login(pedido.usuario)

        response = client.get(reverse("vendas:pedido_usuario_listar"))

        assert "cancelado" in response.content.decode()
