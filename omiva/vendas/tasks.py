from celery import shared_task

from omiva.core.emails import enviar_email
from omiva.core.emails import url_absoluta
from omiva.vendas.models import Pedido


# E-mail "pedido recebido" ao comprador. Enfileirado depois do commit
# (core.emails.agendar_email) por quem fecha o pedido: o checkout por produto
# da #7.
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
