from http import HTTPStatus

import pytest
from django.urls import reverse

from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.tests.factories import PagamentoFactory
from gnp_lms.usuarios.tests.factories import UsuarioFactory
from gnp_lms.vendas.admin import PedidoDescontoInline
from gnp_lms.vendas.admin import PedidoItemInline
from gnp_lms.vendas.tests.factories import PedidoFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def superuser(client):
    usuario = UsuarioFactory(is_staff=True, is_superuser=True)
    client.force_login(usuario)
    return usuario


@pytest.mark.parametrize("inline_cls", [PedidoItemInline, PedidoDescontoInline])
class TestInlinesBloqueados:
    def _request(self, superuser):
        class R:
            user = superuser

        return R()

    def _inline(self, inline_cls):
        from django.contrib.admin.sites import site

        return inline_cls(inline_cls.model, site)

    def test_editavel_sem_pagamento_aprovado(self, inline_cls, superuser):
        pedido = PedidoFactory()
        PagamentoFactory(pedido=pedido, status=Pagamento.Status.PENDENTE)
        inline = self._inline(inline_cls)
        request = self._request(superuser)

        assert inline.has_change_permission(request, pedido)
        assert inline.has_add_permission(request, pedido)
        assert inline.has_delete_permission(request, pedido)

    def test_bloqueado_com_pagamento_aprovado(self, inline_cls, superuser):
        pedido = PedidoFactory()
        PagamentoFactory(pedido=pedido, status=Pagamento.Status.APROVADO)
        inline = self._inline(inline_cls)
        request = self._request(superuser)

        assert not inline.has_change_permission(request, pedido)
        assert not inline.has_add_permission(request, pedido)
        assert not inline.has_delete_permission(request, pedido)


def test_pedido_change_view_abre_com_preco_readonly(client, superuser):
    pedido = PedidoFactory()

    response = client.get(reverse("admin:vendas_pedido_change", args=[pedido.pk]))

    assert response.status_code == HTTPStatus.OK
    assert "preco" in response.context["adminform"].readonly_fields
