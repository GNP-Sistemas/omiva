// Checkout da Stripe (Payment Element). A configuração vem do servidor pelo
// json_script #stripe-config (pagamentos/pagamento_checkout_stripe.html).
window.addEventListener('DOMContentLoaded', async () => {
  const config = JSON.parse(document.getElementById('stripe-config').textContent)
  const stripe = Stripe(config.publicKey)
  const form = document.getElementById('payment-form')
  const submitButton = document.getElementById('submit')
  const submitLabel = document.getElementById('submit-label')
  const spinner = document.getElementById('spinner')
  const messageBox = document.getElementById('payment-message')

  function setLoading(isLoading) {
    submitButton.disabled = isLoading
    spinner.classList.toggle('d-none', !isLoading)
    submitLabel.classList.toggle('d-none', isLoading)
  }

  // O client_secret já vem pronto do servidor (a Checkout Session foi
  // criada ao renderizar esta página), então é passado como string, não
  // como Promise/fetch — ver "Renderização do lado do servidor" nos
  // docs da Stripe.
  const checkout = stripe.initCheckoutElementsSdk({
    clientSecret: config.clientSecret,
  })

  checkout.on('change', (session) => {
    submitButton.disabled = !session.canConfirm
  })

  let actions
  const loadActionsResult = await checkout.loadActions()
  if (loadActionsResult.type === 'success') {
    actions = loadActionsResult.actions
  }

  const paymentElement = checkout.createPaymentElement()
  paymentElement.mount('#payment-element')

  form.addEventListener('submit', async (event) => {
    event.preventDefault()
    setLoading(true)

    const confirmResult = await actions.confirm()

    // Só chega aqui em caso de erro imediato (ex.: cartão recusado).
    // Em caso de sucesso, o Stripe redireciona para return_url.
    if (confirmResult.type === 'error') {
      messageBox.textContent = confirmResult.error.message
      messageBox.classList.remove('d-none')
      setLoading(false)
    }
  })
})
