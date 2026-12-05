from __future__ import annotations

import factory
from factory.django import DjangoModelFactory

from omiva.financeiro.models import ContaRecebimento
from omiva.pagamentos.gateways import SituacaoRecebedor


class ContaRecebimentoFactory(DjangoModelFactory[ContaRecebimento]):
    usuario = factory.SubFactory("omiva.usuarios.tests.factories.UsuarioFactory")
    provedor = "falso"
    id_externo = factory.LazyAttribute(lambda conta: f"rec_falso_{conta.usuario.pk}")
    situacao = SituacaoRecebedor.ATIVA

    class Meta:
        model = ContaRecebimento
