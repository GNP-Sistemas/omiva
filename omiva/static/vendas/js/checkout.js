// Checkout por produto (vendas/checkout.html).
//
// - Meio de pagamento: mantém data-meio no form com o meio escolhido e só
//   habilita os campos do cartão ([data-cartao-campos]) com o cartão. O JS de
//   tokenização do gateway olha data-meio e não roda com o Pix.
// - Cupom: o botão "Aplicar" consulta o endpoint do cupom (CheckoutCupomView)
//   e atualiza o preço e as parcelas sem recarregar. Sem JS, o cupom digitado
//   vale do mesmo jeito no envio do form.

document.querySelectorAll('form[data-checkout]').forEach((form) => {
  const camposCartao = form.querySelector('[data-cartao-campos]')

  const atualizarMeio = () => {
    const meio = form.querySelector('input[name="meio"]:checked')?.value || ''
    form.dataset.meio = meio
    if (camposCartao) {
      const cartao = meio === 'cartao'
      camposCartao.disabled = !cartao
      camposCartao.classList.toggle('d-none', !cartao)
    }
  }
  form.querySelectorAll('input[name="meio"]').forEach((radio) => {
    radio.addEventListener('change', atualizarMeio)
  })
  atualizarMeio()

  const botaoCupom = form.querySelector('[data-aplicar-cupom]')
  const campoCupom = form.querySelector('input[name="cupom"]')
  const avisoCupom = form.querySelector('[data-cupom-aviso]')
  if (!botaoCupom || !campoCupom || !avisoCupom) {
    return
  }

  const avisar = (texto, valido) => {
    avisoCupom.textContent = texto
    avisoCupom.classList.toggle('text-danger', !valido)
    avisoCupom.classList.toggle('text-success', valido)
    campoCupom.classList.toggle('is-invalid', !valido)
  }

  const preencherParcelas = (opcoes) => {
    const seletor = form.querySelector('select[name="parcelas"]')
    if (!seletor) {
      return
    }
    const atual = seletor.value
    seletor.replaceChildren(
      ...opcoes.map((opcao) => {
        const option = document.createElement('option')
        option.value = String(opcao.parcelas)
        option.textContent = opcao.rotulo
        option.selected = option.value === atual
        return option
      }),
    )
  }

  const aplicar = async () => {
    const dados = new FormData()
    dados.append('cupom', campoCupom.value)
    dados.append(
      'csrfmiddlewaretoken',
      form.querySelector('input[name="csrfmiddlewaretoken"]').value,
    )
    botaoCupom.disabled = true
    try {
      const resposta = await fetch(botaoCupom.dataset.url, {
        method: 'POST',
        body: dados,
        headers: { Accept: 'application/json' },
      })
      if (!resposta.ok) {
        throw new Error(String(resposta.status))
      }
      const resultado = await resposta.json()
      avisar(resultado.mensagem, resultado.valido)
      if (resultado.valido) {
        document.querySelectorAll('[data-checkout-preco]').forEach((preco) => {
          preco.textContent = resultado.preco
        })
        preencherParcelas(resultado.opcoes)
      }
    } catch {
      avisar('Não foi possível conferir o cupom agora. Tente de novo em instantes.', false)
    } finally {
      botaoCupom.disabled = false
    }
  }

  botaoCupom.addEventListener('click', aplicar)
  // Enter no campo do cupom aplica o cupom em vez de enviar a compra.
  campoCupom.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      aplicar()
    }
  })
})
