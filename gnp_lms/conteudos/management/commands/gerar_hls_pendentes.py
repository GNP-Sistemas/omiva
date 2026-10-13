from django.core.management.base import BaseCommand

from gnp_lms.conteudos.models import Video
from gnp_lms.conteudos.tasks import gerar_hls_video


class Command(BaseCommand):
    help = (
        "Enfileira a geração do HLS (conteudos.tasks.gerar_hls_video) dos vídeos "
        "com status PENDENTE — os movidos pela migração 0012 ou cujo enfileiramento "
        "no upload se perdeu. Com --incluir-erros, tenta de novo os que falharam."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--incluir-erros",
            action="store_true",
            help="Também reprocessa os vídeos com status ERRO.",
        )

    def handle(self, *args, **options):
        status = [Video.StatusHLS.PENDENTE]
        if options["incluir_erros"]:
            status.append(Video.StatusHLS.ERRO)
        ids = list(
            Video.objects.filter(status_hls__in=status)
            .exclude(video_url="")
            .values_list("pk", flat=True)
        )
        for video_id in ids:
            gerar_hls_video.delay(video_id)
        self.stdout.write(f"Vídeos enfileirados: {len(ids)}.")
