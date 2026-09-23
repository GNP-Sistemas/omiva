from django.core.management.base import BaseCommand

from gnp_lms.pagamentos import services


class Command(BaseCommand):
    help = (
        "Consulta a Stripe (refunds.list/disputes.list) sobre os pagamentos "
        "APROVADO/EM_DISPUTA e corrige o status (mesma rotina da task periódica "
        "pagamentos.tasks.reconciliar_estornos_disputas; útil para execução "
        "manual/suporte)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limite", type=int, default=100, help="Máximo de pagamentos por execução."
        )
        parser.add_argument(
            "--dias",
            type=int,
            default=120,
            help="Só pagamentos atualizados há menos de N dias (prazo típico de chargeback).",
        )

    def handle(self, *args, **options):
        resultado = services.reconciliar_estornos_disputas(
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
