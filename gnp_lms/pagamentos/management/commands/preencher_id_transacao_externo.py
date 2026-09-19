from django.core.management.base import BaseCommand

from gnp_lms.pagamentos import services


class Command(BaseCommand):
    help = (
        "Consulta o provedor para preencher Pagamento.id_transacao_externo (na Stripe, o "
        "PaymentIntent) dos pagamentos APROVADO que ainda não o têm — os anteriores à "
        "criação do campo. Sem ele o estorno pelo admin não é possível. Idempotente: pode "
        "ser repetido até 'verificados' chegar a zero."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limite", type=int, default=100, help="Máximo de pagamentos por execução."
        )

    def handle(self, *args, **options):
        resultado = services.preencher_ids_transacao(limite=options["limite"])
        self.stdout.write(
            f"Verificados: {resultado['verificados']}; preenchidos: {resultado['preenchidos']}; "
            f"falhas de consulta: {resultado['falhas']}."
        )
        if resultado["verificados"] and resultado["verificados"] == options["limite"]:
            self.stdout.write(
                self.style.NOTICE("Limite atingido: rode de novo para continuar.")
            )
