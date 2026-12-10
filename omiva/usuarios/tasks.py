"""E-mails da suspensão e da reativação (#11), enfileirados por
core.emails.agendar_email depois do commit (ver usuarios.suspensoes)."""

from celery import shared_task

from omiva.core.emails import enviar_email
from omiva.core.emails import url_absoluta
from omiva.usuarios.models import Suspensao


def _url(registro: Suspensao) -> str:
    """O link do e-mail, ou "" quando não há o que abrir: o usuário
    suspenso não entra."""
    reativacao = registro.acao == Suspensao.Acao.REATIVACAO
    if registro.alvo == Suspensao.Alvo.USUARIO:
        return url_absoluta("account_login") if reativacao else ""
    if registro.alvo == Suspensao.Alvo.PRODUTOR:
        return url_absoluta("produtor_painel:painel")
    return url_absoluta("produtor:produto", pk=registro.produto_id)


@shared_task(bind=True, max_retries=5)
def enviar_email_suspensao(self, suspensao_id):
    """Ao atingido (no produtor e no produto, o dono). Só sai se o registro
    ainda for o último do alvo: suspender e reativar em seguida não manda o
    aviso de uma suspensão que já não vale."""
    registro = Suspensao.objects.select_related("usuario", "produto").get(
        pk=suspensao_id
    )
    ultimo = (
        Suspensao.objects.filter(
            alvo=registro.alvo,
            usuario_id=registro.usuario_id,
            produto_id=registro.produto_id,
        )
        .order_by("-data_criacao", "-pk")
        .values_list("pk", flat=True)
        .first()
    )
    if ultimo != registro.pk:
        return
    enviar_email(
        self,
        "usuarios/email/suspensao",
        registro.usuario.email,
        {
            "registro": registro,
            "suspensao": registro.acao == Suspensao.Acao.SUSPENSAO,
            "alvo": registro.alvo,
            "produto": registro.produto,
            "motivo": registro.motivo,
            "url": _url(registro),
        },
    )
