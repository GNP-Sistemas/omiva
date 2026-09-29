"""System checks do app pagamentos (rodam em `manage.py check`, `migrate`,
`runserver` e no boot do gunicorn via `django.setup()` + check no deploy).

Complementam config/settings/production.py, que já derruba o boot se uma
variável STRIPE_* estiver ausente: aqui pegamos o caso de ela existir mas
estar vazia, e o de uma chave de teste (sk_test_) ir parar em produção.
"""

from django.conf import settings
from django.core.checks import Error
from django.core.checks import Tags
from django.core.checks import Warning
from django.core.checks import register

_CHAVES_STRIPE = ("STRIPE_API_KEY", "STRIPE_PUBLIC_KEY", "STRIPE_WEBHOOK_SECRET")

# Precisa ficar igual ao default de STRIPE_IDEMPOTENCY_PREFIX em
# config/settings/base.py — em produção esse setting é obrigatório (sem
# default), mas nada impede alguém de configurá-lo explicitamente com o
# mesmo valor do default por engano.
_PREFIXO_IDEMPOTENCIA_PADRAO = "gnp-lms"


@register(Tags.security, deploy=False)
def verificar_configuracao_stripe(app_configs, **kwargs):
    """E001: gateway padrão é a Stripe e alguma chave está vazia. Em DEBUG
    (desenvolvimento) vira W001, para não bloquear `migrate`/`runserver` de
    quem não está mexendo com pagamentos.

    W002: chave de API de teste (sk_test_) fora de DEBUG — produção rodando
    em sandbox cobraria ninguém.

    W003: STRIPE_IDEMPOTENCY_PREFIX ainda no valor default fora de DEBUG —
    sinal de que o ambiente esqueceu de configurar um prefixo próprio (issue
    #118); se outro ambiente também usar o default, os dois colidem nas
    mesmas idempotency keys quando apontarem para o mesmo modo de chave.
    """
    erros = []
    if getattr(settings, "PAGAMENTOS_GATEWAY_PADRAO", "") != "stripe":
        return erros

    vazias = [chave for chave in _CHAVES_STRIPE if not getattr(settings, chave, "")]
    if vazias:
        mensagem = (
            "PAGAMENTOS_GATEWAY_PADRAO é 'stripe', mas estas variáveis estão vazias: "
            f"{', '.join(vazias)}. Sem elas nenhuma cobrança é criada e todo webhook é rejeitado "
            "(pagamentos ficam pendentes para sempre)."
        )
        if settings.DEBUG:
            erros.append(Warning(mensagem, id="pagamentos.W001"))
        else:
            erros.append(Error(mensagem, id="pagamentos.E001"))

    chave_api = getattr(settings, "STRIPE_API_KEY", "") or ""
    if not settings.DEBUG and chave_api.startswith("sk_test_"):
        erros.append(
            Warning(
                "STRIPE_API_KEY é uma chave de teste (sk_test_) com DEBUG=False: "
                "as cobranças não serão reais.",
                id="pagamentos.W002",
            )
        )

    prefixo_idempotencia = getattr(settings, "STRIPE_IDEMPOTENCY_PREFIX", "") or ""
    if not settings.DEBUG and prefixo_idempotencia == _PREFIXO_IDEMPOTENCIA_PADRAO:
        erros.append(
            Warning(
                "STRIPE_IDEMPOTENCY_PREFIX está no valor default "
                f"('{_PREFIXO_IDEMPOTENCIA_PADRAO}') com DEBUG=False: se outro "
                "ambiente também usar o default, ambos colidem nas mesmas "
                "idempotency keys da Stripe.",
                id="pagamentos.W003",
            )
        )
    return erros
