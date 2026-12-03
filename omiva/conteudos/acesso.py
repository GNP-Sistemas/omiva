"""Posse de produtos e quem vê e acessa o quê.

- Posse: um ProdutoUsuario por usuário e produto, que dá acesso a tudo do
  produto (aulas, vídeos e arquivos).
- Página pública do produto: produto à venda (`a_venda`) é visível para
  qualquer visitante, logado ou não. Fora de venda (rascunho, suspenso,
  preço 0, dono inativo), só a staff com `conteudos.view_produto`, o dono e
  quem já o possui veem a página; os demais recebem 404.
- Conteúdo (aulas, vídeos e arquivos): a equipe, o dono e quem possui o
  produto. Produto suspenso continua acessível para quem já comprou.
"""

from django.db.models import Q

from omiva.conteudos.models import ProdutoUsuario


def eh_equipe(usuario):
    return usuario.is_staff or usuario.is_superuser


def produtos_possuidos(usuario, produtos):
    """Pks dos `produtos` que o usuário possui, numa consulta só."""
    pks = {produto.pk for produto in produtos}
    if not usuario.is_authenticated or not pks:
        return set()
    return set(
        ProdutoUsuario.objects.filter(usuario=usuario, produto__in=pks).values_list(
            "produto_id", flat=True
        )
    )


def possui_produto(usuario, produto):
    return bool(produtos_possuidos(usuario, [produto]))


def eh_dono(usuario, produto):
    return usuario.is_authenticated and produto.produtor.usuario_id == usuario.pk


def pode_acessar_conteudo(usuario, produto):
    """Se o usuário assiste às aulas e baixa os arquivos do produto."""
    return usuario.is_authenticated and (
        eh_equipe(usuario)
        or eh_dono(usuario, produto)
        or possui_produto(usuario, produto)
    )


def filtro_conteudo_acessivel(usuario, caminho_produto):
    """Q que restringe um queryset de aulas ou arquivos ao que o usuário
    (autenticado) acessa; `caminho_produto` é o lookup até o Produto (ex.:
    "modulo__produto"). A equipe acessa tudo."""
    if eh_equipe(usuario):
        return Q()
    return Q(**{f"{caminho_produto}__posses__usuario": usuario}) | Q(
        **{f"{caminho_produto}__produtor__usuario": usuario}
    )


def pode_ver_produto(usuario, produto):
    return (
        produto.a_venda
        or usuario.has_perm("conteudos.view_produto")
        or eh_dono(usuario, produto)
        or possui_produto(usuario, produto)
    )
