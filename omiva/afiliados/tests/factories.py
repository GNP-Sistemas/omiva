from __future__ import annotations

import factory
from factory.django import DjangoModelFactory

from omiva.afiliados.models import Afiliacao
from omiva.conteudos.models import Produto
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.usuarios.tests.factories import UsuarioFactory


def tornar_recebedor(usuario, *, conta=True, **conta_kwargs):
    """Dados cadastrais (com um CPF só dele) e, com `conta`, conta de
    recebimento ativa no GatewayFalso."""
    from omiva.financeiro.tests.factories import ContaRecebimentoFactory
    from omiva.usuarios.tests.factories import DadosCadastraisFactory

    DadosCadastraisFactory(usuario=usuario, documento=f"{usuario.pk:011d}")
    if conta:
        ContaRecebimentoFactory(usuario=usuario, **conta_kwargs)
    return usuario


class AfiliacaoFactory(DjangoModelFactory[Afiliacao]):
    """Afiliação aprovada a um produto com afiliação aberta e 50% de
    comissão, de um afiliado com conta de recebimento ativa.
    `recebedor=False` cria o afiliado sem dados nem conta."""

    usuario = factory.SubFactory(UsuarioFactory)
    produto = factory.SubFactory(ProdutoFactory, afiliacao=Produto.Afiliacao.ABERTA)
    status = Afiliacao.Status.APROVADA

    class Meta:
        model = Afiliacao
        skip_postgeneration_save = True

    @factory.post_generation
    def recebedor(self, create, extracted, **kwargs):
        if create and extracted is not False:
            tornar_recebedor(self.usuario)
