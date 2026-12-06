from celery import shared_task

from omiva.core.emails import enviar_email
from omiva.core.emails import url_absoluta
from omiva.core.models import ConfiguracaoVendas
from omiva.pagamentos import services
from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import Reembolso
from omiva.usuarios.primeiro_acesso import link_primeiro_acesso
from omiva.vendas.compradores import conta_nova

# Agendada pelo django-celery-beat (Periodic tasks no admin; entrada criada
# em pagamentos/migrations/0002_agendar_tarefas.py).
# acks_late: se o worker morrer no meio, a task volta para a fila — é segura
# de repetir porque cada linha é reconciliada em transação própria e a
# máquina de estados torna a aplicação idempotente.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def reconciliar_pagamentos_pendentes(limite=100, minutos=15, horas_sem_cobranca=24):
    resultado = services.reconciliar_pagamentos_pendentes(
        limite=limite, minutos=minutos
    )
    resultado["cancelados_sem_cobranca"] = services.cancelar_pagamentos_sem_cobranca(
        horas=horas_sem_cobranca,
        limite=limite,
    )
    return resultado


# Pagamentos APROVADO/EM_DISPUTA cujo webhook de estorno/disputa se perdeu
# (ver pagamentos/services.py). Agendada como a de cima.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def reconciliar_estornos_disputas(limite=100, dias=120):
    return services.reconciliar_estornos_disputas(limite=limite, dias=dias)


# Pedidos que venceram o prazo de pagamento sem serem pagos (issue #155).
# Agendada como as de cima.


@shared_task(acks_late=True, soft_time_limit=4 * 60, time_limit=5 * 60)
def cancelar_pedidos_vencidos(limite=100):
    return services.cancelar_pedidos_vencidos(limite=limite)


# Enfileirada por services.aplicar_status na aprovação (issue #245), depois do
# commit. Se, até a task rodar (ou numa nova tentativa), o pagamento deixou de
# estar aprovado (estorno, disputa), o e-mail não sai.


@shared_task(bind=True, max_retries=5)
def enviar_email_pagamento_confirmado(self, pagamento_id):
    pagamento = Pagamento.objects.select_related("pedido__usuario").get(pk=pagamento_id)
    pedido = pagamento.pedido
    if pagamento.status != Pagamento.Status.APROVADO or pedido.usuario is None:
        return
    contexto = {
        "pedido": pedido,
        "url_meus_conteudos": url_absoluta("conteudos:meus_conteudos"),
    }
    # Conta criada nesta compra (sem login): o e-mail leva o link para
    # definir a senha.
    if conta_nova(pedido.usuario):
        contexto["url_primeiro_acesso"] = link_primeiro_acesso(pedido.usuario)
        contexto["dias_primeiro_acesso"] = (
            ConfiguracaoVendas.carregar().primeiro_acesso_validade_dias
        )
    enviar_email(
        self,
        "pagamentos/email/pagamento_confirmado",
        pedido.usuario.email,
        contexto,
    )


# E-mails da garantia (issue #9), enfileirados depois do commit por
# services.solicitar_reembolso e pelos efeitos de services.aplicar_status.


@shared_task(bind=True, max_retries=5)
def enviar_email_reembolso_solicitado(self, reembolso_id):
    reembolso = Reembolso.objects.select_related("pagamento__pedido", "usuario").get(
        pk=reembolso_id
    )
    enviar_email(
        self,
        "pagamentos/email/reembolso_solicitado",
        reembolso.usuario.email,
        {
            "pedido": reembolso.pagamento.pedido,
            "pagamento": reembolso.pagamento,
            "valor": de_centavos(reembolso.centavos),
        },
    )


@shared_task(bind=True, max_retries=5)
def enviar_email_reembolso_concluido(self, pagamento_id):
    pagamento = Pagamento.objects.select_related("pedido__usuario").get(pk=pagamento_id)
    pedido = pagamento.pedido
    if pagamento.status != Pagamento.Status.ESTORNADO or not pedido.email_contato:
        return
    enviar_email(
        self,
        "pagamentos/email/reembolso_concluido",
        pedido.email_contato,
        {"pedido": pedido, "pagamento": pagamento},
    )


def _produtor(pagamento):
    """Dono da venda (o do rateio); None num pagamento sem rateio."""
    rateio = getattr(pagamento, "rateio", None)
    return rateio.produtor if rateio is not None else None


@shared_task(bind=True, max_retries=5)
def enviar_email_venda_reembolsada(self, pagamento_id):
    pagamento = Pagamento.objects.select_related("pedido").get(pk=pagamento_id)
    produtor = _produtor(pagamento)
    if pagamento.status != Pagamento.Status.ESTORNADO or produtor is None:
        return
    enviar_email(
        self,
        "pagamentos/email/venda_reembolsada",
        produtor.email,
        {
            "pedido": pagamento.pedido,
            "pagamento": pagamento,
            "reembolso": Reembolso.objects.filter(pagamento=pagamento).first(),
            "url_recebimentos": url_absoluta("produtor_recebimentos:recebimentos"),
        },
    )


@shared_task(bind=True, max_retries=5)
def enviar_email_contestacao(self, pagamento_id, status):
    """Ao produtor, quando a contestação abre (EM_DISPUTA) e quando o
    comprador ganha (CHARGEBACK). `status` é o da transição: o e-mail sai
    mesmo que o pagamento já tenha mudado de novo."""
    pagamento = Pagamento.objects.select_related("pedido").get(pk=pagamento_id)
    produtor = _produtor(pagamento)
    if produtor is None:
        return
    enviar_email(
        self,
        "pagamentos/email/contestacao",
        produtor.email,
        {
            "pedido": pagamento.pedido,
            "pagamento": pagamento,
            "perdida": status == Pagamento.Status.CHARGEBACK,
            "url_recebimentos": url_absoluta("produtor_recebimentos:recebimentos"),
        },
    )
