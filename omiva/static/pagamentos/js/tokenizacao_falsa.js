// Tokenização do GatewayFalso (só ambiente local e testes). Faz o papel do
// JS de um provedor de verdade no formulário genérico de cartão
// (pagamento_checkout_cartao.html): lê os campos [data-cartao], que não têm
// "name" e nunca são enviados ao servidor, e preenche o campo token_cartao.
// Um cartão terminado em 0002 gera o token que o GatewayFalso recusa.
// No checkout por produto o form também tem o Pix: com data-meio diferente de
// "cartao", a tokenização não roda (docs/gateways.rst).

document.querySelectorAll('form[data-checkout-cartao]').forEach((form) => {
  form.addEventListener('submit', (event) => {
    if (form.dataset.meio && form.dataset.meio !== 'cartao') {
      return
    }
    const numero = (form.querySelector('[data-cartao="numero"]')?.value || '').replace(/\D/g, '')
    if (numero.length < 13) {
      event.preventDefault()
      form.querySelector('[data-cartao-erro]')?.classList.remove('d-none')
      form.querySelector('button[type=submit]').disabled = false
      return
    }
    form.querySelector('input[name="token_cartao"]').value = numero.endsWith('0002')
      ? 'tok_falso_recusar'
      : `tok_falso_${numero.slice(-4)}`
  })
})
