"""Conta de quem comprou sem login (#7).

A conta só nasce quando o pagamento é aprovado (um Pix abandonado não deixa
conta vazia para trás). Se o e-mail do checkout já é de uma conta, a compra
vai para ela, sem login e sem a tela ter revelado que a conta existe.
"""

import logging

from allauth.account.models import EmailAddress
from django.db import IntegrityError
from django.db import transaction

from omiva.usuarios.models import Usuario

logger = logging.getLogger(__name__)


def vincular_conta(pedido) -> None:
    """Liga o pedido à conta do comprador: a do e-mail informado no
    checkout ou uma nova, sem senha (a pessoa a define pelo link de
    primeiro acesso do e-mail de confirmação). Idempotente; chamada por
    pagamentos.services.aplicar_status na aprovação, antes do acesso."""
    if pedido.usuario_id is not None:
        return
    email = pedido.comprador_email.strip().lower()
    if not email:
        logger.error("Pedido #%s aprovado sem comprador nem e-mail.", pedido.pk)
        return
    usuario = _conta_do_email(email)
    if usuario is None:
        try:
            with transaction.atomic():
                usuario = Usuario.objects.create_user(
                    email=email,
                    nome_completo=pedido.comprador_nome,
                    cpf=pedido.comprador_cpf,
                    telefone=pedido.comprador_telefone,
                )
                EmailAddress.objects.create(
                    user=usuario, email=email, primary=True, verified=False
                )
        except IntegrityError:
            # Outra aprovação com o mesmo e-mail criou a conta primeiro.
            usuario = _conta_do_email(email)
            if usuario is None:
                raise
    pedido.usuario = usuario
    pedido.save(update_fields=["usuario", "data_atualizacao"])


def _conta_do_email(email: str) -> Usuario | None:
    """A conta cujo e-mail principal é `email` ou que o tem verificado
    como e-mail secundário."""
    usuario = Usuario.objects.filter(email__iexact=email).first()
    if usuario is not None:
        return usuario
    endereco = (
        EmailAddress.objects.filter(email__iexact=email, verified=True)
        .select_related("user")
        .first()
    )
    return endereco.user if endereco else None


def conta_nova(usuario) -> bool:
    """Conta criada por uma compra e nunca acessada: ainda sem senha e sem
    login. É ela que recebe o link de primeiro acesso."""
    return usuario.last_login is None and not usuario.has_usable_password()
