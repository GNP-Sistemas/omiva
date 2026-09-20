from django.core.management.base import BaseCommand

from gnp_lms.pagamentos import services


class Command(BaseCommand):
    help = (
        "Consulta o provedor sobre os pagamentos pendentes e corrige o status "
        "(mesma rotina da task periódica pagamentos.tasks.reconciliar_pagamentos_pendentes; "
        "útil para execução manual/suporte)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limite", type=int, default=100, help="Máximo de pagamentos por execução."
        )
        parser.add_argument(
            "--minutos",
            type=int,
            default=15,
            help="Só pagamentos sem atualização há mais de N minutos (dá tempo do webhook chegar).",
        )
        parser.add_argument(
            "--horas-sem-cobranca",
            type=int,
            default=24,
            help="Cancela pendentes sem cobrança no provedor criados há mais de N horas.",
        )

    def handle(self, *args, **options):
        resultado = services.reconciliar_pagamentos_pendentes(
            limite=options["limite"],
            minutos=options["minutos"],
        )
        cancelados = services.cancelar_pagamentos_sem_cobranca(
            horas=options["horas_sem_cobranca"],
            limite=options["limite"],
        )
        self.stdout.write(
            f"Verificados: {resultado['verificados']}; corrigidos: {resultado['corrigidos']}; "
            f"falhas de consulta: {resultado['falhas']}; cancelados sem cobrança: {cancelados}."
        )
        if resultado["corrigidos"]:
            self.stdout.write(
                self.style.WARNING(
                    "Pagamentos corrigidos pela reconciliação: confira se o webhook do provedor está chegando."
                )
            )
