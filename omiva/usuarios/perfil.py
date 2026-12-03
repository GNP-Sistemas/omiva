"""Dados exibidos na página de perfil de um usuário.

Recebe o usuário como parâmetro para servir tanto ao "Meu perfil" (o usuário
logado) quanto a telas da equipe que mostram o perfil de outro usuário.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from django.db.models import F
from django.db.models import OuterRef
from django.db.models import Subquery

from omiva.conteudos.models import Aula
from omiva.conteudos.models import Produto
from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.models import Progresso
from omiva.conteudos.progresso import anotar_progresso_produtos
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoHistorico

if TYPE_CHECKING:
    from omiva.usuarios.models import Usuario

LIMITE_CONTINUAR_ESTUDANDO = 5
LIMITE_PEDIDOS_RECENTES = 5

# status_novo de PedidoHistorico -> (rótulo, cor do badge do Bootstrap)
STATUS_PEDIDO = {
    "criado": ("Aguardando pagamento", "warning"),
    "pago": ("Pago", "success"),
    "cancelado": ("Cancelado", "secondary"),
    "em_disputa": ("Em disputa", "warning"),
    "estornado": ("Estornado", "info"),
    "contestado": ("Contestado", "danger"),
}


@dataclass(frozen=True)
class ResumoProgresso:
    aulas_liberadas: int
    aulas_concluidas: int
    produtos: int

    @property
    def percentual_concluido(self) -> int:
        if not self.aulas_liberadas:
            return 0
        return round(self.aulas_concluidas * 100 / self.aulas_liberadas)


@dataclass(frozen=True)
class Seguranca:
    email_verificado: bool
    mfa_ativo: bool


def _aulas_liberadas(usuario: Usuario):
    """Aulas dos cursos que o usuário possui."""
    return Aula.objects.filter(modulo__produto__posses__usuario=usuario)


def resumo_progresso(usuario: Usuario) -> ResumoProgresso:
    aulas_liberadas = _aulas_liberadas(usuario)
    return ResumoProgresso(
        aulas_liberadas=aulas_liberadas.count(),
        aulas_concluidas=Progresso.objects.filter(
            usuario=usuario,
            concluido=True,
            aula__in=aulas_liberadas.values("pk"),
        ).count(),
        produtos=ProdutoUsuario.objects.filter(usuario=usuario).count(),
    )


def continuar_estudando(usuario: Usuario) -> list[Aula]:
    """Aulas liberadas e ainda não concluídas, com `percentual` e
    `ultima_atividade`. As que têm atividade recente vêm primeiro; sem
    progresso registrado, as dos cursos comprados mais recentemente, na
    ordem do curso."""
    progresso = Progresso.objects.filter(usuario=usuario, aula=OuterRef("pk"))
    liberado_em = ProdutoUsuario.objects.filter(
        usuario=usuario, produto=OuterRef("modulo__produto")
    )
    return list(
        _aulas_liberadas(usuario)
        .exclude(
            pk__in=Progresso.objects.filter(usuario=usuario, concluido=True).values(
                "aula"
            )
        )
        .annotate(
            ultima_atividade=Subquery(progresso.values("data_atualizacao")[:1]),
            percentual=Subquery(progresso.values("percentual")[:1]),
            liberado_em=Subquery(liberado_em.values("data_criacao")[:1]),
        )
        .select_related("modulo__produto")
        .order_by(
            F("ultima_atividade").desc(nulls_last=True),
            "-liberado_em",
            "modulo__ordem",
            "modulo_id",
            "ordem",
            "pk",
        )[:LIMITE_CONTINUAR_ESTUDANDO]
    )


def progresso_por_curso(usuario: Usuario) -> list[Produto]:
    """Cursos que o usuário possui, com `total_aulas` e `aulas_concluidas`."""
    cursos = Produto.objects.filter(
        posses__usuario=usuario, tipo=Produto.Tipo.CURSO
    ).order_by("nome", "pk")
    return list(anotar_progresso_produtos(cursos, usuario))


def pedidos_recentes(usuario: Usuario) -> list[Pedido]:
    """Últimos pedidos do usuário, com `status_rotulo` e `status_cor` vindos
    do registro mais recente de PedidoHistorico."""
    ultimo_status = PedidoHistorico.objects.filter(pedido=OuterRef("pk")).order_by(
        "-data_criacao", "-pk"
    )
    pedidos = list(
        Pedido.objects.filter(usuario=usuario)
        .annotate(status=Subquery(ultimo_status.values("status_novo")[:1]))
        .order_by("-data_criacao")[:LIMITE_PEDIDOS_RECENTES]
    )
    for pedido in pedidos:
        pedido.status_rotulo, pedido.status_cor = STATUS_PEDIDO.get(
            pedido.status, (pedido.status or "", "secondary")
        )
    return pedidos


def email_verificado(usuario: Usuario) -> bool:
    return EmailAddress.objects.filter(
        user=usuario, email__iexact=usuario.email, verified=True
    ).exists()


def seguranca(usuario: Usuario) -> Seguranca:
    return Seguranca(
        email_verificado=email_verificado(usuario),
        mfa_ativo=Authenticator.objects.filter(user=usuario)
        .exclude(type=Authenticator.Type.RECOVERY_CODES)
        .exists(),
    )


def dados_perfil(usuario: Usuario) -> dict:
    """Contexto completo das seções do perfil."""
    return {
        "resumo": resumo_progresso(usuario),
        "continuar_estudando": continuar_estudando(usuario),
        "progresso_cursos": progresso_por_curso(usuario),
        "pedidos_recentes": pedidos_recentes(usuario),
        "seguranca": seguranca(usuario),
    }
