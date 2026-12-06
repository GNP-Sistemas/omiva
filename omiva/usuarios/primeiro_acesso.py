"""Link de primeiro acesso de quem comprou sem conta (#7).

A conta criada na aprovação do pagamento (vendas.compradores) não tem
senha. O e-mail de confirmação leva um link assinado para defini-la: o
clique prova que a pessoa é dona do e-mail, então o e-mail fica verificado
e a pessoa entra direto. O "redefinir senha" do allauth não serve aqui: o
link dele não marca o e-mail como verificado, e a verificação é
obrigatória (ACCOUNT_EMAIL_VERIFICATION).

O link vale `ConfiguracaoVendas.primeiro_acesso_validade_dias` e só uma
vez: a marca assinada muda quando a senha é definida ou a pessoa entra.
"""

from datetime import timedelta

from django.core import signing
from django.utils.crypto import constant_time_compare
from django.utils.crypto import salted_hmac

from omiva.core.emails import url_absoluta
from omiva.core.models import ConfiguracaoVendas
from omiva.usuarios.models import Usuario

_SALT = "omiva.usuarios.primeiro_acesso"


def _marca(usuario: Usuario) -> str:
    estado = f"{usuario.pk}|{usuario.password}|{usuario.last_login}"
    return salted_hmac(_SALT, estado, algorithm="sha256").hexdigest()


def link_primeiro_acesso(usuario: Usuario) -> str:
    """Link absoluto para `usuario` definir a senha."""
    token = signing.dumps(
        {"u": usuario.pk, "m": _marca(usuario)}, salt=_SALT, compress=True
    )
    return url_absoluta("usuarios:primeiro_acesso", token=token)


def usuario_do_token(token: str) -> Usuario | None:
    """A conta ativa de um link de primeiro acesso ainda válido, ou None
    (assinatura inválida, vencido ou já usado)."""
    dias = ConfiguracaoVendas.carregar().primeiro_acesso_validade_dias
    try:
        dados = signing.loads(token, salt=_SALT, max_age=timedelta(days=dias))
    except signing.BadSignature:
        return None
    if not isinstance(dados, dict):
        return None
    usuario = Usuario.objects.filter(pk=dados.get("u"), is_active=True).first()
    if usuario is None or not constant_time_compare(
        str(dados.get("m", "")), _marca(usuario)
    ):
        return None
    return usuario
