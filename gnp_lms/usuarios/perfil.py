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

from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import PacoteUsuario
from gnp_lms.conteudos.models import Progresso
from gnp_lms.conteudos.progresso import anotar_progresso_modulos
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoHistorico

if TYPE_CHECKING:
    from gnp_lms.usuarios.models import Usuario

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
    modulos: int
    pacotes: int

    @property
    def percentual_concluido(self) -> int:
        if not self.aulas_liberadas:
            return 0
        return round(self.aulas_concluidas * 100 / self.aulas_liberadas)


@dataclass(frozen=True)
class Seguranca:
    email_verificado: bool
    mfa_ativo: bool


def resumo_progresso(usuario: Usuario) -> ResumoProgresso:
    aulas_liberadas = AulaUsuario.objects.filter(usuario=usuario)
    return ResumoProgresso(
        aulas_liberadas=aulas_liberadas.count(),
        aulas_concluidas=Progresso.objects.filter(
            usuario=usuario,
            concluido=True,
            aula__in=aulas_liberadas.values("aula"),
        ).count(),
        modulos=ModuloUsuario.objects.filter(usuario=usuario).count(),
        pacotes=PacoteUsuario.objects.filter(usuario=usuario).count(),
    )


def continuar_estudando(usuario: Usuario) -> list[AulaUsuario]:
    """Aulas liberadas e ainda não concluídas. As que têm atividade recente
    vêm primeiro; sem progresso registrado, as liberadas mais recentemente."""
    progresso = Progresso.objects.filter(usuario=usuario, aula=OuterRef("aula"))
    return list(
        AulaUsuario.objects.filter(usuario=usuario)
        .exclude(aula__in=progresso.filter(concluido=True).values("aula"))
        .annotate(
            ultima_atividade=Subquery(progresso.values("data_atualizacao")[:1]),
            percentual=Subquery(progresso.values("percentual")[:1]),
        )
        .select_related("aula__modulo")
        .order_by(F("ultima_atividade").desc(nulls_last=True), "-data_criacao")[
            :LIMITE_CONTINUAR_ESTUDANDO
        ]
    )


def progresso_por_modulo(usuario: Usuario) -> list[Modulo]:
    """Módulos com aula liberada para o usuário, com `aulas_liberadas` e
    `aulas_concluidas`."""
    modulos = Modulo.objects.filter(
        pk__in=AulaUsuario.objects.filter(usuario=usuario).values("aula__modulo")
    ).order_by("nome")
    return list(anotar_progresso_modulos(modulos, usuario))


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


def seguranca(usuario: Usuario) -> Seguranca:
    return Seguranca(
        email_verificado=EmailAddress.objects.filter(
            user=usuario, email__iexact=usuario.email, verified=True
        ).exists(),
        mfa_ativo=Authenticator.objects.filter(user=usuario)
        .exclude(type=Authenticator.Type.RECOVERY_CODES)
        .exists(),
    )


def dados_perfil(usuario: Usuario) -> dict:
    """Contexto completo das seções do perfil."""
    return {
        "resumo": resumo_progresso(usuario),
        "continuar_estudando": continuar_estudando(usuario),
        "progresso_modulos": progresso_por_modulo(usuario),
        "pedidos_recentes": pedidos_recentes(usuario),
        "seguranca": seguranca(usuario),
    }
