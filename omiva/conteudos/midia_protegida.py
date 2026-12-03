"""Entrega de vídeos e arquivos pagos.

Fluxo em produção: o Traefik manda só settings.MIDIA_PROTEGIDA_URL ao nginx,
que valida o secure_link (parâmetros `e` e `s`) e faz proxy ao Django. A view
confere sessão, assinatura (`t`, amarrada a usuário e sessão) e posse a cada
requisição; só então responde com X-Accel-Redirect para o location `internal`
do nginx, que lê o arquivo de MIDIA_PROTEGIDA_ROOT. Nenhum caminho do disco
é exposto e não há URL pública que sirva o arquivo sem passar por aqui.
"""

import base64
import hashlib
import hmac
import time
from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404
from django.utils.crypto import salted_hmac
from django.utils.http import content_disposition_header

from omiva.conteudos.acesso import eh_equipe
from omiva.conteudos.acesso import filtro_conteudo_acessivel
from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.storage import resposta_de_entrega
from omiva.conteudos.storage import storage_midia_protegida

_SALT_TOKEN = "omiva.conteudos.midia_protegida.token"
_SALT_SEGREDO_PADRAO = "omiva.conteudos.midia_protegida.secure_link"


def pode_assistir_aula(usuario, aula_id):
    """A equipe, o dono do produto e quem o possui (ver acesso.py)."""
    if not usuario.is_authenticated:
        return False
    return (
        Aula.objects.filter(pk=aula_id)
        .filter(filtro_conteudo_acessivel(usuario, "modulo__produto"))
        .exists()
    )


def arquivos_baixaveis(usuario, arquivos):
    """Pks dos `arquivos` que o usuário pode baixar, numa consulta só: os
    dos produtos que ele acessa (ver acesso.py)."""
    pks = {arquivo.pk for arquivo in arquivos}
    if not usuario.is_authenticated or not pks:
        return set()
    if eh_equipe(usuario):
        return pks
    return set(
        Arquivo.objects.filter(pk__in=pks)
        .filter(filtro_conteudo_acessivel(usuario, "produto"))
        .values_list("pk", flat=True)
        .distinct()
    )


def pode_baixar_arquivo(usuario, arquivo):
    return arquivo.pk in arquivos_baixaveis(usuario, [arquivo])


def _segredo_secure_link():
    segredo = settings.MIDIA_PROTEGIDA_SECURE_LINK_SECRET
    if segredo:
        return segredo
    return salted_hmac(
        _SALT_SEGREDO_PADRAO, "secure_link", algorithm="sha256"
    ).hexdigest()


def _assinatura_secure_link(caminho, expira):
    """Mesmo cálculo do `secure_link_md5 "$secure_link_expires$uri <segredo>"`
    do nginx: MD5 binário em base64 url-safe, sem padding."""
    conteudo = f"{expira}{caminho} {_segredo_secure_link()}".encode()
    digest = hashlib.md5(conteudo, usedforsecurity=False).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _token_sessao(request, caminho, expira):
    valor = f"{caminho}|{expira}|{request.user.pk}|{request.session.session_key}"
    return salted_hmac(_SALT_TOKEN, valor, algorithm="sha256").hexdigest()


def assinar_url(request, caminho):
    """Acrescenta a `caminho` a assinatura do nginx e a do Django, válidas por
    MIDIA_PROTEGIDA_URL_VALIDADE_SEGUNDOS e só para este usuário e sessão."""
    expira = int(time.time()) + settings.MIDIA_PROTEGIDA_URL_VALIDADE_SEGUNDOS
    parametros = {
        "e": expira,
        "s": _assinatura_secure_link(caminho, expira),
        "t": _token_sessao(request, caminho, expira),
    }
    return f"{caminho}?{urlencode(parametros)}"


def url_assinada_valida(request):
    """Confere expiração e as duas assinaturas da URL da requisição.

    A do nginx também é conferida aqui para que o fluxo funcione igual sem o
    nginx na frente (desenvolvimento) e não dependa só da borda.
    """
    try:
        expira = int(request.GET.get("e", ""))
    except ValueError:
        return False
    if expira < time.time():
        return False
    caminho = request.path
    return hmac.compare_digest(
        request.GET.get("s", ""), _assinatura_secure_link(caminho, expira)
    ) and hmac.compare_digest(
        request.GET.get("t", ""), _token_sessao(request, caminho, expira)
    )


def resposta_midia_protegida(nome, *, content_type, nome_download=None):
    """Entrega o arquivo `nome` (relativo ao storage de mídia protegida).

    Só deve ser chamada depois de checar sessão, assinatura e posse.
    """
    if not nome or not storage_midia_protegida().exists(nome):
        raise Http404
    response = resposta_de_entrega(nome, content_type=content_type)
    if nome_download:
        response["Content-Disposition"] = content_disposition_header(
            as_attachment=True, filename=nome_download
        )
    response["Cache-Control"] = "private, no-store"
    return response
