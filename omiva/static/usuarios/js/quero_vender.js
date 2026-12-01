// Formulário "Quero vender" (usuarios/quero_vender.html): mostra só os campos
// do tipo de pessoa escolhido e preenche o endereço pelo CEP com o ViaCEP.
// Sem JS, todos os campos aparecem e o servidor ignora os do outro tipo.
const form = document.querySelector('form[data-dados-cadastrais]')

if (form) {
  const alternarTipoPessoa = () => {
    const marcado = form.querySelector('input[name="tipo_pessoa"]:checked')
    form.querySelectorAll('[data-tipo-pessoa]').forEach((grupo) => {
      grupo.hidden = marcado !== null && grupo.dataset.tipoPessoa !== marcado.value
    })
  }
  form.querySelectorAll('input[name="tipo_pessoa"]').forEach((radio) => {
    radio.addEventListener('change', alternarTipoPessoa)
  })
  alternarTipoPessoa()

  // Campos do ViaCEP -> data-endereco-campo do formulário.
  const CAMPOS_VIACEP = {
    logradouro: 'logradouro',
    bairro: 'bairro',
    localidade: 'cidade',
    uf: 'uf',
  }

  form.querySelectorAll('[data-endereco]').forEach((grupo) => {
    const campo = (nome) => grupo.querySelector(`[data-endereco-campo="${nome}"]`)
    const cep = campo('cep')
    let ultimoConsultado = ''

    cep.addEventListener('input', async () => {
      const digitos = cep.value.replace(/\D/g, '')
      if (digitos.length !== 8 || digitos === ultimoConsultado) {
        return
      }
      ultimoConsultado = digitos
      try {
        const resposta = await fetch(`https://viacep.com.br/ws/${digitos}/json/`)
        if (!resposta.ok) {
          return
        }
        const endereco = await resposta.json()
        if (endereco.erro) {
          return
        }
        Object.entries(CAMPOS_VIACEP).forEach(([origem, destino]) => {
          if (endereco[origem]) {
            campo(destino).value = endereco[origem]
          }
        })
        campo('numero').focus()
      } catch {
        // ViaCEP fora do ar ou bloqueado: o usuário preenche o endereço à mão.
      }
    })
  })
}
