/* Project specific Javascript goes here. */

// Abre os toasts de mensagens (base/_mensagens.html). O script é carregado
// com defer, então o DOM já está pronto aqui.
document.querySelectorAll('#mensagens .toast').forEach((toast) => {
  bootstrap.Toast.getOrCreateInstance(toast).show()
})
