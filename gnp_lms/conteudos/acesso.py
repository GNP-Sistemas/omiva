"""Posse de produtos e visibilidade das páginas públicas de detalhe de
módulo, arquivo e pacote (issues #198, #248 e #250).

Regra única das três páginas: produto à venda (`a_venda`) é visível para
qualquer visitante, logado ou não. Fora de venda (rascunho, inativo, preço 0,
arquivo não vendido avulso), só staff com `conteudos.view_<tipo>` e quem já
tem acesso a ele veem a página; os demais recebem 404.
"""

from gnp_lms.conteudos.midia_protegida import arquivos_baixaveis
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.conteudos.models import PacoteUsuario


def modulos_possuidos(usuario, modulos):
    """Pks dos `modulos` liberados para o usuário (ModuloUsuario)."""
    pks = {modulo.pk for modulo in modulos}
    if not usuario.is_authenticated or not pks:
        return set()
    return set(
        ModuloUsuario.objects.filter(usuario=usuario, modulo__in=pks).values_list(
            "modulo_id", flat=True
        )
    )


def posse_do_pacote(usuario, pacote, modulos, arquivos):
    """(pks dos módulos possuídos, pks dos arquivos possuídos, possui o pacote).

    `modulos` e `arquivos` são os itens do pacote, já carregados. Possui o
    pacote quem o comprou (PacoteUsuario) ou já tem todos os itens dele,
    comprados avulsos ou em outro pacote: PacoteUsuario é só histórico, o
    acesso vem de ModuloUsuario/ArquivoUsuario.
    """
    if not usuario.is_authenticated:
        return set(), set(), False
    modulos_pks = modulos_possuidos(usuario, modulos)
    arquivos_pks = arquivos_baixaveis(usuario, arquivos)
    tem_todos = bool(modulos or arquivos) and (
        len(modulos_pks) == len(modulos) and len(arquivos_pks) == len(arquivos)
    )
    possui = (
        tem_todos
        or PacoteUsuario.objects.filter(usuario=usuario, pacote=pacote).exists()
    )
    return modulos_pks, arquivos_pks, possui


def tem_acesso_ao_produto(usuario, produto):
    """Se o usuário já tem o produto. Para o módulo basta uma aula liberada
    (AulaUsuario): a página do módulo é por onde ele chega às aulas dele."""
    tipo = produto.tipo_produto
    if tipo == "modulo":
        return bool(modulos_possuidos(usuario, [produto])) or (
            usuario.is_authenticated
            and AulaUsuario.objects.filter(
                usuario=usuario, aula__modulo=produto
            ).exists()
        )
    if tipo == "arquivo":
        return bool(arquivos_baixaveis(usuario, [produto]))
    return posse_do_pacote(
        usuario, produto, list(produto.modulos.all()), list(produto.arquivos.all())
    )[2]


def pode_ver_produto(usuario, produto):
    return (
        produto.a_venda
        or usuario.has_perm(f"conteudos.view_{produto.tipo_produto}")
        or tem_acesso_ao_produto(usuario, produto)
    )
