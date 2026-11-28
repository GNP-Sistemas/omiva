// Caixa de busca do catálogo (home e página do catálogo, issue #246). O
// formulário [data-busca-sugestoes] funciona sozinho (GET para o catálogo);
// este script só acrescenta as sugestões enquanto o usuário digita, lidas do
// endpoint cuja URL vem no próprio atributo (CatalogoSugestoesView).
//
// Espera ATRASO_MS sem digitação antes de consultar, cancela a consulta
// anterior que ainda não voltou e não consulta com menos de
// MINIMO_CARACTERES (o servidor também ignora). Setas navegam, Enter abre a
// sugestão marcada (sem nenhuma marcada, envia a busca) e Esc fecha.

const ATRASO_MS = 250
const MINIMO_CARACTERES = 2

document.querySelectorAll('[data-busca-sugestoes]').forEach((form) => {
  const url = form.dataset.buscaSugestoes
  const campo = form.querySelector('input[name="q"]')
  const lista = form.querySelector('[role="listbox"]')
  let timer = null
  let controle = null
  let ativa = -1

  const opcoes = () => lista.querySelectorAll('[role="option"]')

  const marcar = (indice) => {
    const itens = opcoes()
    ativa = indice
    itens.forEach((item, i) => {
      item.classList.toggle('active', i === ativa)
      item.setAttribute('aria-selected', i === ativa ? 'true' : 'false')
    })
    if (ativa >= 0) {
      campo.setAttribute('aria-activedescendant', itens[ativa].id)
      itens[ativa].scrollIntoView({ block: 'nearest' })
    } else {
      campo.removeAttribute('aria-activedescendant')
    }
  }

  const fechar = () => {
    lista.hidden = true
    lista.replaceChildren()
    campo.setAttribute('aria-expanded', 'false')
    marcar(-1)
  }

  const mostrar = (sugestoes) => {
    lista.replaceChildren()
    ativa = -1
    if (sugestoes.length === 0) {
      fechar()
      return
    }
    sugestoes.forEach((sugestao, i) => {
      const item = document.createElement('a')
      item.id = `${lista.id}-${i}`
      item.href = sugestao.url
      item.className = 'list-group-item list-group-item-action busca-sugestao'
      item.setAttribute('role', 'option')
      item.setAttribute('aria-selected', 'false')
      item.tabIndex = -1

      const tipo = document.createElement('span')
      tipo.className = 'badge text-bg-light busca-sugestao-tipo'
      tipo.textContent = sugestao.tipo_rotulo
      const nome = document.createElement('span')
      nome.className = 'busca-sugestao-nome'
      nome.textContent = sugestao.nome
      const preco = document.createElement('span')
      preco.className = 'busca-sugestao-preco text-brand fw-bold'
      preco.textContent = sugestao.preco

      item.append(tipo, nome, preco)
      lista.append(item)
    })
    lista.hidden = false
    campo.setAttribute('aria-expanded', 'true')
  }

  const consultar = async (termo) => {
    controle?.abort()
    controle = new AbortController()
    try {
      const resposta = await fetch(`${url}?${new URLSearchParams({ q: termo })}`, {
        headers: { Accept: 'application/json' },
        signal: controle.signal,
      })
      if (!resposta.ok) {
        // 429 (rate limit) ou erro: a busca pelo formulário continua valendo.
        fechar()
        return
      }
      const dados = await resposta.json()
      if (campo.value.trim() === termo) {
        mostrar(dados.sugestoes)
      }
    } catch (erro) {
      if (erro.name !== 'AbortError') {
        fechar()
      }
    }
  }

  campo.addEventListener('input', () => {
    clearTimeout(timer)
    const termo = campo.value.trim()
    if (termo.length < MINIMO_CARACTERES) {
      controle?.abort()
      fechar()
      return
    }
    timer = setTimeout(() => consultar(termo), ATRASO_MS)
  })

  campo.addEventListener('keydown', (evento) => {
    const total = opcoes().length
    if (lista.hidden || total === 0) {
      return
    }
    if (evento.key === 'ArrowDown') {
      evento.preventDefault()
      marcar((ativa + 1) % total)
    } else if (evento.key === 'ArrowUp') {
      evento.preventDefault()
      marcar(ativa <= 0 ? total - 1 : ativa - 1)
    } else if (evento.key === 'Escape') {
      evento.preventDefault()
      fechar()
    } else if (evento.key === 'Enter' && ativa >= 0) {
      evento.preventDefault()
      window.location.assign(opcoes()[ativa].href)
    }
  })

  document.addEventListener('click', (evento) => {
    if (!form.contains(evento.target)) {
      fechar()
    }
  })
})
