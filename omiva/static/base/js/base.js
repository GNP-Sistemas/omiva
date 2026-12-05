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

// <input data-mascara="cep|telefone|cpf|cnpj">: formata enquanto o usuário
// digita e também o valor que veio do servidor. O servidor aceita o valor com
// ou sem a pontuação. O CNPJ aceita letras (formato alfanumérico).
const aplicarPadrao = (caracteres, padrao) => {
  let resultado = ''
  let posicao = 0
  for (const simbolo of padrao) {
    if (posicao >= caracteres.length) {
      break
    }
    if (simbolo === '#') {
      resultado += caracteres[posicao]
      posicao += 1
    } else {
      resultado += simbolo
    }
  }
  return resultado
}

const soDigitos = (valor) => valor.replace(/\D/g, '')

const MASCARAS = {
  cep: (valor) => aplicarPadrao(soDigitos(valor).slice(0, 8), '#####-###'),
  cpf: (valor) => aplicarPadrao(soDigitos(valor).slice(0, 11), '###.###.###-##'),
  cnpj: (valor) => aplicarPadrao(
    valor.toUpperCase().replace(/[^0-9A-Z]/g, '').slice(0, 14),
    '##.###.###/####-##',
  ),
  telefone: (valor) => {
    const digitos = soDigitos(valor).slice(0, 11)
    return aplicarPadrao(
      digitos,
      digitos.length > 10 ? '(##) #####-####' : '(##) ####-####',
    )
  },
}

document.querySelectorAll('input[data-mascara]').forEach((campo) => {
  const mascara = MASCARAS[campo.dataset.mascara]
  if (!mascara) {
    return
  }
  campo.value = mascara(campo.value)
  campo.addEventListener('input', () => {
    campo.value = mascara(campo.value)
  })
})

// <button data-copiar="#id-do-campo">: copia o valor do campo para a área de
// transferência (ex.: o "copia e cola" do Pix) e troca o rótulo por um
// instante para confirmar.
document.querySelectorAll('[data-copiar]').forEach((botao) => {
  botao.addEventListener('click', async () => {
    const campo = document.querySelector(botao.dataset.copiar)
    if (!campo) {
      return
    }
    try {
      await navigator.clipboard.writeText(campo.value)
    } catch {
      campo.select()
      return
    }
    const rotulo = botao.textContent
    botao.textContent = botao.dataset.copiado || 'Copiado!'
    setTimeout(() => {
      botao.textContent = rotulo
    }, 2000)
  })
})
