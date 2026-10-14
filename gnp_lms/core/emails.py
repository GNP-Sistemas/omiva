"""E-mails transacionais ao cliente fora do allauth (pedido criado, pagamento
confirmado — issue #245).

Saem pelo mesmo AccountAdapter dos e-mails da conta: mesmo remetente, prefixo
de assunto, `sistema` no contexto e layout (account/email/base_message.*).
O template `<prefixo>` precisa de `<prefixo>_subject.txt`,
`<prefixo>_message.txt` e `<prefixo>_message.html`.

O envio roda numa task Celery, sem request: os links são montados com
`settings.URL_BASE`, o domínio desta stack.
"""

import logging

from allauth.account.adapter import get_adapter
from django.conf import settings
from django.db import transaction
from django.urls import reverse

logger = logging.getLogger(__name__)


def url_absoluta(viewname: str, **kwargs) -> str:
    return settings.URL_BASE + reverse(viewname, kwargs=kwargs)


def agendar_email(task, *args) -> None:
    """Enfileira `task` depois do commit: o e-mail só fala do que foi gravado.

    Uma falha ao enfileirar (broker fora do ar) fica no log e não chega a
    quem chamou: o pedido ou o pagamento já foram gravados, e um 500 no
    webhook não traria o e-mail de volta (a reentrega cai na deduplicação).
    """

    def _enfileirar():
        try:
            task.delay(*args)
        except Exception:
            logger.exception("Falha ao enfileirar o e-mail %s%r.", task.name, args)

    transaction.on_commit(_enfileirar)


def enviar_email(task, template_prefix: str, email: str, contexto: dict) -> None:
    """Envia o e-mail de dentro de uma task `bind=True`. Uma falha de SMTP ou
    de rede (OSError, que inclui SMTPException) reagenda a task com espera
    crescente; esgotado `task.max_retries`, fica no log e a task termina."""
    try:
        get_adapter().send_mail(template_prefix, email, contexto)
    except OSError as exc:
        tentativas = task.request.retries
        if tentativas >= task.max_retries:
            logger.exception(
                "Falha ao enviar o e-mail %s%r; desistindo após %s tentativas.",
                task.name,
                tuple(task.request.args or ()),
                tentativas + 1,
            )
            return
        raise task.retry(exc=exc, countdown=60 * 2**tentativas) from exc
