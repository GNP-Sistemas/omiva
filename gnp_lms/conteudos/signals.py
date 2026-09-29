from django.db.models.signals import post_save
from django.dispatch import receiver

from gnp_lms.conteudos.models import Aula
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import ModuloUsuario


@receiver(post_save, sender=Aula)
def conceder_acesso_aula_aos_donos_do_modulo(sender, instance, created, **kwargs):
    """Libera uma aula recém-criada para quem já possui o módulo dela.

    Sem isso, comprar um módulo só libera as aulas existentes no momento da
    compra: uma aula adicionada depois ficaria invisível para quem já pagou
    pelo módulo até uma nova compra/reconciliação criar o AulaUsuario.
    """
    if not created:
        return

    usuarios_ids = ModuloUsuario.objects.filter(modulo=instance.modulo).values_list(
        "usuario_id", flat=True
    )
    AulaUsuario.objects.bulk_create(
        [
            AulaUsuario(usuario_id=usuario_id, aula=instance)
            for usuario_id in usuarios_ids
        ],
        ignore_conflicts=True,
    )
