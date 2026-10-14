from celery import shared_task

from gnp_lms.core.emails import enviar_email
from gnp_lms.core.emails import url_absoluta
from gnp_lms.vendas.models import Pedido


# Enfileirada por PedidoCheckoutView e PedidoAdminCriarView, depois do commit
# (core.emails.agendar_email).
@shared_task(bind=True, max_retries=5)
def enviar_email_pedido_criado(self, pedido_id):
    pedido = Pedido.objects.select_related("usuario").get(pk=pedido_id)
    if pedido.usuario is None:
        return
    enviar_email(
        self,
        "vendas/email/pedido_criado",
        pedido.usuario.email,
        {
            "pedido": pedido,
            "url_pedido": url_absoluta("vendas:pedido_detalhar", pk=pedido.pk),
        },
    )
