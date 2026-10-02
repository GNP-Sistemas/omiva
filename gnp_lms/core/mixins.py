from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin

# Toast genérico de form com erros (os erros detalhados ficam nos campos).
MENSAGEM_FORM_INVALIDO = "Corrija os erros indicados no formulário."


class MensagemSucessoMixin(SuccessMessageMixin):
    """SuccessMessageMixin com acesso ao objeto salvo/excluído.

    `success_message` pode usar `%(objeto)s` (str do objeto) além dos campos
    do form. Em DeleteView o objeto já foi excluído do banco, mas continua em
    memória com os campos preenchidos, então o nome sai certo.

    Ex.: success_message = 'Módulo "%(objeto)s" criado com sucesso.'

    Só funciona em views cujo form_valid chega ao do SuccessMessageMixin (via
    super()); views que montam a resposta por conta própria chamam
    messages.success diretamente.
    """

    def get_success_message(self, cleaned_data):
        return self.success_message % {**cleaned_data, "objeto": self.object}


class MensagemFormInvalidoMixin:
    """Toast de erro genérico quando o form volta com erros, além dos erros
    nos campos (em formulários longos o erro pode ficar fora da tela)."""

    mensagem_form_invalido = MENSAGEM_FORM_INVALIDO

    def form_invalid(self, form):
        messages.error(self.request, self.mensagem_form_invalido)
        return super().form_invalid(form)
