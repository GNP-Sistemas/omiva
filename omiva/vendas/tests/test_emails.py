"""E-mail "pedido recebido" ao comprador (issue #245)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.vendas.models import PedidoItem
from omiva.vendas.tasks import enviar_email_pedido_criado
from omiva.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


class TestEmailPedidoCriado:
    def test_envia_o_resumo_com_o_link_do_pedido(self, mailoutbox, settings):
        settings.URL_BASE = "https://cursos.exemplo.com.br"
        produto = ProdutoFactory(nome="Curso de Teste", preco=Decimal("100.00"))
        pedido = PedidoFactory()
        PedidoItem.objects.create(pedido=pedido, produto=produto, preco=produto.preco)
        pedido.recalcular_preco()

        enviar_email_pedido_criado.delay(pedido.pk)

        (email,) = mailoutbox
        assert email.to == [pedido.usuario.email]
        assert email.subject.endswith(f"Pedido #{pedido.pk} recebido")
        html = email.alternatives[0].content
        url = "https://cursos.exemplo.com.br" + reverse(
            "vendas:pedido_detalhar", kwargs={"pk": pedido.pk}
        )
        prazo = timezone.localtime(pedido.prazo_pagamento).strftime("%d/%m/%Y %H:%M")
        for corpo in (email.body, html):
            assert f"pedido #{pedido.pk}" in corpo
            assert "Curso de Teste" in corpo
            assert "R$ 100,00" in corpo
            assert "Pagar agora" in corpo
            assert url in corpo
            assert f"conclua o pagamento até {prazo}" in corpo

    def test_pedido_sem_usuario_nao_envia(self, mailoutbox):
        pedido = PedidoFactory(usuario=None)

        enviar_email_pedido_criado.delay(pedido.pk)

        assert mailoutbox == []
