from django.core.management.base import BaseCommand

from gnp_lms.pagamentos import services


class Command(BaseCommand):
    help = (
        "Busca na Stripe eventos de estorno/disputa não entregues por webhook "
        "(delivery_success=False) e os reprocessa (mesma rotina da task periódica "
        "pagamentos.tasks.reconciliar_eventos_nao_entregues; útil para execução "
        "manual/suporte)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limite", type=int, default=200, help="Máximo de eventos por execução."
        )
        parser.add_argument(
            "--dias",
            type=int,
            default=3,
            help="Só eventos criados há menos de N dias (limitado a 30 pela API da Stripe).",
        )

    def handle(self, *args, **options):
        resultado = services.reconciliar_eventos_nao_entregues(
            limite=options["limite"],
            dias=options["dias"],
        )
        self.stdout.write(
            f"Verificados: {resultado['verificados']}; corrigidos: {resultado['corrigidos']}; "
            f"falhas de consulta: {resultado['falhas']}."
        )
        if resultado["corrigidos"]:
            self.stdout.write(
                self.style.WARNING(
                    "Pagamentos corrigidos pela reconciliação: confira se o webhook "
                    "de estorno/disputa do provedor está chegando."
                )
            )
