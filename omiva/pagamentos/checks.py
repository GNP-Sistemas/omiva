"""System checks do app pagamentos (rodam em `manage.py check`, `migrate`,
`runserver` e no boot do gunicorn via `django.setup()` + check no deploy).

Os segredos de cada gateway são conferidos pelo adaptador dele; aqui fica o
que vale para qualquer provedor.
"""

from django.conf import settings
from django.core.checks import Error
from django.core.checks import Tags
from django.core.checks import Warning
from django.core.checks import register

from omiva.pagamentos.gateways import GATEWAYS

# Precisa ficar igual ao default de PAGAMENTOS_IDEMPOTENCY_PREFIX em
# config/settings/base.py: em produção esse setting é obrigatório (sem
# default), mas nada impede alguém de configurá-lo explicitamente com o
# mesmo valor do default por engano.
_PREFIXO_IDEMPOTENCIA_PADRAO = "omiva"


@register(Tags.security, deploy=False)
def verificar_configuracao_pagamentos(app_configs, **kwargs):
    """E001: PAGAMENTOS_GATEWAY_PADRAO aponta para um provedor que não está
    em GATEWAYS. Toda tentativa de pagamento quebraria ao buscar o gateway.
    Vazio é permitido: o pagamento pelo site fica indisponível e a view
    avisa o usuário.

    W003: PAGAMENTOS_IDEMPOTENCY_PREFIX ainda no valor default fora de DEBUG,
    sinal de que o ambiente esqueceu de configurar um prefixo próprio. Se
    outro ambiente também usar o default, os dois colidem nas mesmas chaves
    de idempotência quando apontarem para a mesma conta do gateway.
    """
    erros = []
    gateway_padrao = getattr(settings, "PAGAMENTOS_GATEWAY_PADRAO", "")
    if gateway_padrao and gateway_padrao not in GATEWAYS:
        erros.append(
            Error(
                f"PAGAMENTOS_GATEWAY_PADRAO é {gateway_padrao!r}, que não está "
                "registrado em omiva.pagamentos.gateways.GATEWAYS.",
                id="pagamentos.E001",
            )
        )

    prefixo_idempotencia = getattr(settings, "PAGAMENTOS_IDEMPOTENCY_PREFIX", "")
    if not settings.DEBUG and prefixo_idempotencia == _PREFIXO_IDEMPOTENCIA_PADRAO:
        erros.append(
            Warning(
                "PAGAMENTOS_IDEMPOTENCY_PREFIX está no valor default "
                f"('{_PREFIXO_IDEMPOTENCIA_PADRAO}') com DEBUG=False: se outro "
                "ambiente também usar o default, ambos colidem nas mesmas "
                "chaves de idempotência do gateway.",
                id="pagamentos.W003",
            )
        )
    return erros
