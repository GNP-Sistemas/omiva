/* Project specific Javascript goes here. */

// Abre os toasts de mensagens (base/_mensagens.html). O script é carregado
// com defer, então o DOM já está pronto aqui.
document.querySelectorAll('#mensagens .toast').forEach((toast) => {
  bootstrap.Toast.getOrCreateInstance(toast).show()
})

// <form data-confirmar-remocao="mensagem">: pede confirmação antes de enviar
// quando há algum checkbox *_remover marcado (ex.: arquivos_remover).
document.querySelectorAll('form[data-confirmar-remocao]').forEach((form) => {
  form.addEventListener('submit', (event) => {
    const marcados = form.querySelectorAll('input[name$="_remover"]:checked')
    if (marcados.length > 0 && !window.confirm(form.dataset.confirmarRemocao)) {
      event.preventDefault()
    }
  })
})

// <form data-desabilitar-ao-enviar>: desabilita o botão de envio no submit
// para evitar clique duplo.
document.querySelectorAll('form[data-desabilitar-ao-enviar]').forEach((form) => {
  form.addEventListener('submit', () => {
    form.querySelector('button[type=submit]').disabled = true
  })
})
