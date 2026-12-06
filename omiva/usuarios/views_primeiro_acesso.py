"""Primeiro acesso de quem comprou sem conta (#7): definir a senha pelo
link do e-mail de confirmação (ver usuarios.primeiro_acesso)."""

from allauth.account.models import EmailAddress
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.forms import SetPasswordForm
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View
from django_ratelimit.decorators import ratelimit

from omiva.usuarios.primeiro_acesso import usuario_do_token

# O token sai da URL e vai para a sessão antes de a página aparecer, como no
# "redefinir senha" do Django: assim ele não vaza pelo Referer nem pelo
# histórico.
CHAVE_SESSAO = "primeiro_acesso_token"
_BACKEND = "allauth.account.auth_backends.AuthenticationBackend"


@method_decorator(
    ratelimit(key="ip", rate="30/m", method="GET", block=True), name="get"
)
class PrimeiroAcessoView(View):
    """Recebe o link do e-mail, guarda o token na sessão e manda para a
    página de definir a senha."""

    def get(self, request, *args, **kwargs):
        token = kwargs["token"]
        if usuario_do_token(token) is None:
            return _link_invalido(request)
        request.session[CHAVE_SESSAO] = token
        return redirect("usuarios:primeiro_acesso_senha")


@method_decorator(
    ratelimit(key="ip", rate="10/m", method="POST", block=True), name="post"
)
class PrimeiroAcessoSenhaView(View):
    """Define a senha, marca o e-mail como verificado (o clique no link
    prova que a pessoa é dona dele) e já faz o login."""

    template_name = "usuarios/primeiro_acesso.html"

    def dispatch(self, request, *args, **kwargs):
        self.usuario = usuario_do_token(request.session.get(CHAVE_SESSAO, ""))
        if self.usuario is None:
            return _link_invalido(request)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        return self._render(SetPasswordForm(self.usuario))

    def post(self, request, *args, **kwargs):
        form = SetPasswordForm(self.usuario, request.POST)
        if not form.is_valid():
            messages.error(request, "Confira os campos destacados.")
            return self._render(form)
        usuario = form.save()
        endereco, _criado = EmailAddress.objects.get_or_create(
            user=usuario, email__iexact=usuario.email, defaults={"email": usuario.email}
        )
        if not endereco.verified or not endereco.primary:
            endereco.verified = True
            endereco.primary = True
            endereco.save(update_fields=["verified", "primary"])
        request.session.pop(CHAVE_SESSAO, None)
        login(request, usuario, backend=_BACKEND)
        messages.success(request, "Senha definida. Bem-vindo à Omiva!")
        return redirect("conteudos:meus_conteudos")

    def _render(self, form):
        return render(
            self.request,
            self.template_name,
            {"form": form, "email": self.usuario.email},
        )


def _link_invalido(request):
    return render(request, "usuarios/primeiro_acesso_invalido.html", status=400)
