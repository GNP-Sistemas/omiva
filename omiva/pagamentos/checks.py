"""System checks do app pagamentos (rodam em `manage.py check`, `migrate`,
`runserver` e no boot do gunicorn via `django.setup()` + check no deploy).

O gateway padrão é escolhido no painel e validado pelo formulário da aba
(system checks não leem o banco). Aqui fica o que vale para o registro de
gateways e para qualquer provedor; os segredos de cada um são conferidos
pelo próprio adaptador (`configuracao_pendente`).
"""

from django.conf import settings
from django.core.checks import Error
from django.core.checks import Tags
from django.core.checks import Warning
from django.core.checks import register

from omiva.pagamentos.gateways import GATEWAYS
from omiva.pagamentos.gateways import PROVEDOR_FALSO
from omiva.pagamentos.gateways import classe_gateway

# Precisa ficar igual ao default de PAGAMENTOS_IDEMPOTENCY_PREFIX em
# config/settings/base.py: em produção esse setting é obrigatório (sem
# default), mas nada impede alguém de configurá-lo explicitamente com o
# mesmo valor do default por engano.
_PREFIXO_IDEMPOTENCIA_PADRAO = "omiva"


@register(Tags.security, deploy=False)
def verificar_configuracao_pagamentos(app_configs, **kwargs):
    """E002: gateway registrado sem as capacidades obrigatórias (split com
    vários recebedores e repasse controlado pela plataforma) ou com a chave
    do registro diferente de `provedor`. O rateio e a garantia dependem
    disso, então o boot recusa.

    E003: GatewayFalso registrado com DEBUG=False. Ele aprova pagamentos
    sem cobrar ninguém.

    W003: PAGAMENTOS_IDEMPOTENCY_PREFIX ainda no valor default fora de DEBUG,
    sinal de que o ambiente esqueceu de configurar um prefixo próprio. Se
    outro ambiente também usar o default, os dois colidem nas mesmas chaves
    de idempotência quando apontarem para a mesma conta do gateway.
    """
    erros = []
    for provedor in GATEWAYS:
        classe = classe_gateway(provedor)
        faltas = classe.capacidades.faltas_obrigatorias()
        if faltas:
            erros.append(
                Error(
                    f"O gateway {provedor!r} não tem capacidades obrigatórias: "
                    f"{', '.join(faltas)}.",
                    id="pagamentos.E002",
                )
            )
        if classe.provedor != provedor:
            erros.append(
                Error(
                    f"O gateway registrado como {provedor!r} declara provedor "
                    f"{classe.provedor!r}.",
                    id="pagamentos.E002",
                )
            )

    if PROVEDOR_FALSO in GATEWAYS and not settings.DEBUG:
        erros.append(
            Error(
                "O GatewayFalso está registrado com DEBUG=False: ele aprova "
                "pagamentos sem cobrar. Desligue PAGAMENTOS_GATEWAY_FALSO.",
                id="pagamentos.E003",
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
