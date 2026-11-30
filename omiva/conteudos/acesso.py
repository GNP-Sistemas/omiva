"""Posse de produtos e visibilidade das páginas públicas de detalhe de
módulo e arquivo (issues #198, #248 e #250).

Regra única das duas páginas: produto à venda (`a_venda`) é visível para
qualquer visitante, logado ou não. Fora de venda (rascunho, inativo, preço 0,
arquivo não vendido avulso), só staff com `conteudos.view_<tipo>` e quem já
tem acesso a ele veem a página; os demais recebem 404.
"""

from omiva.conteudos.midia_protegida import arquivos_baixaveis
from omiva.conteudos.models import AulaUsuario
from omiva.conteudos.models import ModuloUsuario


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
    return bool(arquivos_baixaveis(usuario, [produto]))


def pode_ver_produto(usuario, produto):
    return (
        produto.a_venda
        or usuario.has_perm(f"conteudos.view_{produto.tipo_produto}")
        or tem_acesso_ao_produto(usuario, produto)
    )
