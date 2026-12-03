// Upload em partes da área do produtor (issue #5; servidor em
// omiva/conteudos/envios.py). O arquivo escolhido não vai no POST do form:
// é enviado antes, em partes, e o form recebe só o id do envio completo no
// campo escondido indicado por data-envio-campo.
//
// Marcação: templates/conteudos/produtor/partials/_envio.html.

const TENTATIVAS_POR_PARTE = 5

const esperar = (ms) => new Promise((resolve) => { setTimeout(resolve, ms) })

const postar = (url, dados, csrf) => fetch(url, {
  method: 'POST',
  body: dados,
  headers: { 'X-CSRFToken': csrf },
  credentials: 'same-origin',
})

const lerJson = async (resposta) => {
  try {
    return await resposta.json()
  } catch {
    return {}
  }
}

const criarEnvio = async (bloco, arquivo, csrf) => {
  const dados = new FormData()
  dados.append('finalidade', bloco.dataset.envioFinalidade)
  dados.append('nome', arquivo.name)
  dados.append('tamanho', String(arquivo.size))
  const resposta = await postar(bloco.dataset.envioUrl, dados, csrf)
  const json = await lerJson(resposta)
  if (!resposta.ok) {
    throw new Error(json.erro || 'Não foi possível iniciar o envio.')
  }
  return json
}

// Manda a parte que começa em `inicio` e devolve quantos bytes o servidor
// já tem. Em 409 o servidor diz de onde continuar; falha de rede ou 5xx
// tenta de novo com espera crescente.
const enviarParte = async (envio, arquivo, inicio, csrf) => {
  const fim = Math.min(inicio + envio.tamanho_parte, arquivo.size)
  for (let tentativa = 1; tentativa <= TENTATIVAS_POR_PARTE; tentativa += 1) {
    const dados = new FormData()
    dados.append('inicio', String(inicio))
    dados.append('parte', arquivo.slice(inicio, fim), 'parte')
    let resposta = null
    try {
      resposta = await postar(envio.url_partes, dados, csrf)
    } catch {
      resposta = null
    }
    if (resposta && (resposta.ok || resposta.status === 409)) {
      return (await lerJson(resposta)).recebido
    }
    if (resposta && resposta.status < 500) {
      const json = await lerJson(resposta)
      throw new Error(json.erro || 'O envio foi recusado.')
    }
    await esperar(1000 * 2 ** (tentativa - 1))
  }
  throw new Error('A conexão falhou. Selecione o arquivo de novo para retomar do início.')
}

const iniciarEnvio = async (bloco, arquivo) => {
  const form = bloco.closest('form')
  const csrf = form.querySelector('input[name="csrfmiddlewaretoken"]').value
  const campo = form.querySelector(`input[name="${bloco.dataset.envioCampo}"]`)
  const botao = form.querySelector('button[type="submit"]')
  const progresso = bloco.querySelector('[data-envio-progresso]')
  const status = bloco.querySelector('[data-envio-status]')

  campo.value = ''
  botao.disabled = true
  progresso.classList.remove('d-none')
  progresso.value = 0
  status.className = 'small mt-1 text-muted'
  status.textContent = 'Enviando…'

  try {
    const envio = await criarEnvio(bloco, arquivo, csrf)
    let recebido = 0
    while (recebido < arquivo.size) {
      recebido = await enviarParte(envio, arquivo, recebido, csrf)
      const percentual = Math.floor((recebido / arquivo.size) * 100)
      progresso.value = percentual
      status.textContent = `Enviando… ${percentual}%`
    }
    campo.value = envio.id
    status.className = 'small mt-1 text-success'
    status.textContent = 'Envio concluído. Salve para confirmar.'
  } catch (erro) {
    progresso.classList.add('d-none')
    status.className = 'small mt-1 text-danger'
    status.textContent = erro.message
  } finally {
    botao.disabled = false
  }
}

document.querySelectorAll('[data-envio-url]').forEach((bloco) => {
  const seletor = bloco.querySelector('[data-envio-arquivo]')
  seletor.addEventListener('change', () => {
    if (seletor.files.length > 0) {
      iniciarEnvio(bloco, seletor.files[0])
    }
  })
})
