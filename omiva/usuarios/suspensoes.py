"""Suspender e reativar usuário, produtor e produto pela equipe (#11).

Toda suspensão e reativação passa por aqui: muda o estado do alvo, grava o
registro de auditoria (`Suspensao`) e agenda o e-mail ao atingido, tudo na
mesma transação. Os métodos `suspender`/`reativar` dos models são só o passo
interno, e o `is_active` do usuário não é editável no Django admin.

Efeitos de cada alvo:

- **Usuário** (`is_active=False`): não entra (a sessão aberta cai), os
  produtos dele saem da venda e os links de afiliado param de atribuir
  vendas. As vendas fechadas continuam no saldo dele.
- **Produtor**: entra, compra, vê a área do produtor e saca, mas os produtos
  saem da venda e ele não publica. As afiliações dele continuam.
- **Produto**: sai da venda; quem já comprou mantém o acesso.

Ninguém suspende a si mesmo nem um superusuário, e só um superusuário
suspende alguém da equipe.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from omiva.conteudos.models import Produto
from omiva.core.emails import agendar_email
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import Suspensao
from omiva.usuarios.models import Usuario


def motivo_para_nao_suspender(por: Usuario, atingido: Usuario) -> str:
    """Por que `por` não pode suspender nem reativar o que é de `atingido`,
    ou "" se pode. Vale para os três alvos: no produtor e no produto, o
    atingido é o dono."""
    if atingido.pk == por.pk:
        return "Você não pode suspender nem reativar a si mesmo."
    if atingido.is_superuser:
        return "Um superusuário não pode ser suspenso."
    if atingido.is_staff and not por.is_superuser:
        return "Só um superusuário suspende alguém da equipe."
    return ""


def _conferir(por: Usuario, atingido: Usuario) -> None:
    motivo = motivo_para_nao_suspender(por, atingido)
    if motivo:
        raise ValidationError(motivo)


def _motivo_obrigatorio(motivo: str) -> str:
    motivo = motivo.strip()
    if not motivo:
        msg = "Informe o motivo da suspensão."
        raise ValidationError(msg)
    return motivo


def _registrar(alvo, acao, usuario, *, por, motivo="", produto=None) -> Suspensao:
    from omiva.usuarios.tasks import enviar_email_suspensao

    registro = Suspensao.objects.create(
        alvo=alvo,
        acao=acao,
        usuario=usuario,
        produto=produto,
        motivo=motivo.strip(),
        por=por,
    )
    agendar_email(enviar_email_suspensao, registro.pk)
    return registro


# Usuário
# ------------------------------------------------------------------------------


@transaction.atomic
def suspender_usuario(usuario: Usuario, motivo: str, *, por: Usuario) -> Suspensao:
    usuario = Usuario.objects.select_for_update().get(pk=usuario.pk)
    _conferir(por, usuario)
    motivo = _motivo_obrigatorio(motivo)
    if not usuario.is_active:
        msg = "Este usuário já está suspenso."
        raise ValidationError(msg)
    usuario.is_active = False
    usuario.save(update_fields=["is_active"])
    return _registrar(
        Suspensao.Alvo.USUARIO,
        Suspensao.Acao.SUSPENSAO,
        usuario,
        por=por,
        motivo=motivo,
    )


@transaction.atomic
def reativar_usuario(usuario: Usuario, motivo: str = "", *, por: Usuario) -> Suspensao:
    usuario = Usuario.objects.select_for_update().get(pk=usuario.pk)
    _conferir(por, usuario)
    if usuario.is_active:
        msg = "Este usuário não está suspenso."
        raise ValidationError(msg)
    usuario.is_active = True
    usuario.save(update_fields=["is_active"])
    return _registrar(
        Suspensao.Alvo.USUARIO,
        Suspensao.Acao.REATIVACAO,
        usuario,
        por=por,
        motivo=motivo,
    )


# Produtor
# ------------------------------------------------------------------------------


@transaction.atomic
def suspender_produtor(produtor: Produtor, motivo: str, *, por: Usuario) -> Suspensao:
    produtor = (
        Produtor.objects.select_for_update(of=("self",))
        .select_related("usuario")
        .get(pk=produtor.pk)
    )
    _conferir(por, produtor.usuario)
    motivo = _motivo_obrigatorio(motivo)
    if produtor.suspenso:
        msg = "Este produtor já está suspenso."
        raise ValidationError(msg)
    produtor.suspender(motivo)
    return _registrar(
        Suspensao.Alvo.PRODUTOR,
        Suspensao.Acao.SUSPENSAO,
        produtor.usuario,
        por=por,
        motivo=motivo,
    )


@transaction.atomic
def reativar_produtor(
    produtor: Produtor, motivo: str = "", *, por: Usuario
) -> Suspensao:
    produtor = (
        Produtor.objects.select_for_update(of=("self",))
        .select_related("usuario")
        .get(pk=produtor.pk)
    )
    _conferir(por, produtor.usuario)
    if not produtor.suspenso:
        msg = "Este produtor não está suspenso."
        raise ValidationError(msg)
    produtor.reativar()
    return _registrar(
        Suspensao.Alvo.PRODUTOR,
        Suspensao.Acao.REATIVACAO,
        produtor.usuario,
        por=por,
        motivo=motivo,
    )


# Produto
# ------------------------------------------------------------------------------


@transaction.atomic
def suspender_produto(produto: Produto, motivo: str, *, por: Usuario) -> Suspensao:
    produto = (
        Produto.objects.select_for_update(of=("self",))
        .select_related("produtor__usuario")
        .get(pk=produto.pk)
    )
    _conferir(por, produto.produtor.usuario)
    motivo = _motivo_obrigatorio(motivo)
    if produto.suspenso:
        msg = "Este produto já está suspenso."
        raise ValidationError(msg)
    produto.suspender(motivo)
    return _registrar(
        Suspensao.Alvo.PRODUTO,
        Suspensao.Acao.SUSPENSAO,
        produto.produtor.usuario,
        por=por,
        motivo=motivo,
        produto=produto,
    )


@transaction.atomic
def reativar_produto(produto: Produto, motivo: str = "", *, por: Usuario) -> Suspensao:
    produto = (
        Produto.objects.select_for_update(of=("self",))
        .select_related("produtor__usuario")
        .get(pk=produto.pk)
    )
    _conferir(por, produto.produtor.usuario)
    if not produto.suspenso:
        msg = "Este produto não está suspenso."
        raise ValidationError(msg)
    produto.reativar()
    return _registrar(
        Suspensao.Alvo.PRODUTO,
        Suspensao.Acao.REATIVACAO,
        produto.produtor.usuario,
        por=por,
        motivo=motivo,
        produto=produto,
    )
