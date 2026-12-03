"""Upload em partes de vídeos e arquivos (issue #5).

O gunicorn roda com workers síncronos e timeout de 60 s: um vídeo de alguns
GB num único POST mataria o worker no meio e o prenderia enquanto durasse.
Por isso o navegador (static/conteudos/js/envio_em_partes.js) manda o
arquivo em partes de até TAMANHO_PARTE, cada uma numa requisição curta, e o
form da aula ou do arquivo só recebe o id do Envio completo.

1. `criar_envio`: confere extensão e tamanho contra o painel
   (ConfiguracaoConteudos) e registra o Envio.
2. `receber_parte`: grava cada parte na posição esperada, sob lock.
3. `consumir_envio`: move o conteúdo para o caminho definitivo e apaga o
   Envio.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from omiva.conteudos import storage
from omiva.conteudos.models import Envio
from omiva.core.models import ConfiguracaoConteudos
from omiva.core.models import extensoes_da_lista

MB = 1024 * 1024
TAMANHO_PARTE = 10 * MB
# Envios ainda incompletos que um usuário pode ter ao mesmo tempo: sem
# isso, anunciar vários envios grandes reservaria disco sem fim.
ENVIOS_INCOMPLETOS_POR_USUARIO = 10
# Envio parado há mais que isso é apagado por `limpar_envios_abandonados`.
VALIDADE_ENVIO = timedelta(hours=24)


def regras(finalidade):
    """(tamanho máximo em bytes, extensões aceitas com ponto) da finalidade,
    lidos do painel."""
    configuracao = ConfiguracaoConteudos.carregar()
    if finalidade == Envio.Finalidade.VIDEO:
        limite_mb, extensoes = (
            configuracao.video_tamanho_maximo_mb,
            configuracao.video_extensoes,
        )
    else:
        limite_mb, extensoes = (
            configuracao.arquivo_tamanho_maximo_mb,
            configuracao.arquivo_extensoes,
        )
    return limite_mb * MB, [f".{ext}" for ext in extensoes_da_lista(extensoes)]


def criar_envio(usuario, finalidade, nome, tamanho):
    if finalidade not in Envio.Finalidade.values:
        msg = "Finalidade de envio inválida."
        raise ValidationError(msg)
    nome = (nome or "").strip()[:255]
    if not nome:
        msg = "Informe o nome do arquivo."
        raise ValidationError(msg)
    limite, extensoes = regras(finalidade)
    envio = Envio(usuario=usuario, finalidade=finalidade, nome_original=nome)
    if envio.extensao not in extensoes:
        msg = f"Formato não aceito. Envie um destes: {', '.join(extensoes)}."
        raise ValidationError(msg)
    if not isinstance(tamanho, int) or tamanho < 0:
        msg = "Tamanho do arquivo inválido."
        raise ValidationError(msg)
    if tamanho == 0:
        msg = "O arquivo está vazio."
        raise ValidationError(msg)
    if tamanho > limite:
        msg = f"O arquivo passa do limite de {limite // MB} MB."
        raise ValidationError(msg)
    incompletos = Envio.objects.filter(
        usuario=usuario, recebido__lt=F("tamanho")
    ).count()
    if incompletos >= ENVIOS_INCOMPLETOS_POR_USUARIO:
        msg = "Há envios demais em andamento. Termine ou aguarde os atuais."
        raise ValidationError(msg)
    envio.tamanho = tamanho
    envio.save()
    return envio


class InicioDivergente(Exception):  # noqa: N818
    """A parte não começa onde o envio parou; `recebido` diz onde retomar."""

    def __init__(self, recebido):
        super().__init__(recebido)
        self.recebido = recebido


def receber_parte(usuario, envio_id, inicio, parte):
    """Grava `parte` (UploadedFile) no envio, a partir do byte `inicio`.

    Levanta Envio.DoesNotExist para envio de outro usuário ou inexistente,
    InicioDivergente quando `inicio` não é o total já recebido (parte
    repetida ou fora de ordem) e ValidationError para parte grande demais.
    """
    with transaction.atomic():
        envio = Envio.objects.select_for_update().get(pk=envio_id, usuario=usuario)
        if inicio != envio.recebido:
            raise InicioDivergente(envio.recebido)
        if parte.size == 0 or parte.size > TAMANHO_PARTE:
            msg = "Parte com tamanho inválido."
            raise ValidationError(msg)
        if inicio + parte.size > envio.tamanho:
            msg = "A parte passa do tamanho anunciado do arquivo."
            raise ValidationError(msg)
        storage.gravar_parte(envio.caminho, inicio, parte)
        envio.recebido = inicio + parte.size
        envio.save(update_fields=["recebido", "data_atualizacao"])
    return envio


def envio_completo(usuario, envio_id, finalidade):
    """O Envio completo do usuário, para o form que vai consumi-lo."""
    envio = Envio.objects.filter(
        pk=envio_id, usuario=usuario, finalidade=finalidade
    ).first()
    if envio is None:
        msg = "Envio não encontrado. Selecione o arquivo de novo."
        raise ValidationError(msg)
    if not envio.completo:
        msg = "O envio do arquivo não terminou. Aguarde ou selecione-o de novo."
        raise ValidationError(msg)
    return envio


def consumir_envio(envio, destino):
    """Move o conteúdo do envio para `destino` (nome na mídia protegida) e
    apaga o Envio. A mudança no disco é imediata: o vídeo precisa estar no
    lugar quando a geração do HLS for enfileirada no commit."""
    storage.mover(envio.caminho, destino)
    envio.delete()


def limpar_envios_abandonados():
    """Apaga envios parados há mais de VALIDADE_ENVIO e as partes gravadas.
    Devolve quantos foram apagados."""
    limite = timezone.now() - VALIDADE_ENVIO
    apagados = 0
    for envio in Envio.objects.filter(data_atualizacao__lt=limite):
        storage.apagar_agora(envio.caminho)
        envio.delete()
        apagados += 1
    return apagados
